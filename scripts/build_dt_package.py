from pathlib import Path
from datetime import datetime, timezone
import json
import shutil

import numpy as np
import pandas as pd


# ============================================================
# SETTINGS
# ============================================================

PROJECT_ROOT = Path(r"C:\Users\rpn\OneDrive - NIST\dt_project")

DATA_DIR = PROJECT_ROOT / "data"
INTERFACE_DIR = PROJECT_ROOT / "interface"

MASTER_CSV = DATA_DIR / "processed" / "meltpool_points_master.csv"

# The package folder that your website should upload.
PACKAGE_BASE_DIR = PROJECT_ROOT / "viewer_test"
PACKAGE_NAME = "viewer_dt_package_aligned"
PACKAGE_DIR = PACKAGE_BASE_DIR / PACKAGE_NAME

# Change this if your STL has a different name/location.
STL_FILE = INTERFACE_DIR / "geometry" / "OverhangPart_9x5x5mm.STL"

BUILD_ID = "OverhangPart_X4"
EXPECTED_LAYERS = 250
EXPECTED_PARTS = [1, 2, 3, 4]
LAYER_THICKNESS_MM = 0.02

PART_CORNERS = {
    1: {"x": -6.0, "y": 11.0},
    2: {"x": -2.0, "y": 2.0},
    3: {"x": 2.0, "y": -7.0},
    4: {"x": 6.0, "y": -16.0},
}

COORDINATE_ALIGNMENT = {
    "method": "normalized_3d_axis_alignment",

    # "x" means rotate around the long direction of the STL,
    # as if you are looking at the square end face.
    "rotation_axis": "x",
    "rotation_ccw_deg": 90,

    "flip_x": False,
    "flip_y": False,
    "flip_z": True,

    "notes": (
        "Maps local AM part coordinates to the STL. "
        "rotation_axis='x' means the alignment rotates the depth/height plane, "
        "which is useful when the STL square end face is rotated relative to the AM coordinate data."
    )
}
# ============================================================
# HELPERS
# ============================================================

def normalize_series(series):
    values = pd.to_numeric(series, errors="coerce")

    min_value = values.min()
    max_value = values.max()

    if pd.isna(min_value) or pd.isna(max_value) or max_value == min_value:
        return pd.Series(np.zeros(len(values)), index=values.index)

    return (values - min_value) / (max_value - min_value)


def require_file(path, label):
    if not path.exists():
        raise FileNotFoundError(f"{label} was not found: {path}")


def find_stl_file():
    if STL_FILE.exists():
        return STL_FILE

    print("STL_FILE path did not work. Searching interface folder for an STL...")

    stl_files = list(INTERFACE_DIR.rglob("*.STL")) + list(INTERFACE_DIR.rglob("*.stl"))

    if not stl_files:
        raise FileNotFoundError(
            "No STL file was found. Put your STL in interface/geometry or update STL_FILE."
        )

    return stl_files[0]


def prepare_package_folder():
    """
    Creates a clean package folder without deleting locked folders.
    If viewer_dt_package_aligned already exists, it creates:
    viewer_dt_package_aligned_001, viewer_dt_package_aligned_002, etc.
    """

    global PACKAGE_DIR

    candidate = PACKAGE_DIR
    counter = 1

    while candidate.exists():
        candidate = PACKAGE_BASE_DIR / f"{PACKAGE_NAME}_{counter:03d}"
        counter += 1

    PACKAGE_DIR = candidate
    (PACKAGE_DIR / "processed").mkdir(parents=True, exist_ok=True)

    print(f"Using package folder: {PACKAGE_DIR}")


def load_and_clean_master_csv():
    require_file(MASTER_CSV, "Master melt pool CSV")

    df = pd.read_csv(MASTER_CSV)

    # Make sure required columns exist.
    required_columns = ["part_id", "layer"]

    for column in required_columns:
        if column not in df.columns:
            raise ValueError(f"Required column missing from master CSV: {column}")

    # Convert important columns to numbers.
    numeric_columns = [
        "part_id",
        "layer",
        "frame_index",
        "x_machine",
        "y_machine",
        "x_local",
        "y_local",
        "z_mm",
        "power_w",
        "hot_area_px",
        "hot_fraction",
        "mean_intensity",
        "max_intensity",
        "spreading_score",
        "intensity_score",
        "heatmap_value",
        "spreading_score_layer",
        "intensity_score_layer",
        "heatmap_value_layer",
    ]

    for column in numeric_columns:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    # If score columns are missing, create them from available raw columns.
    if "intensity_score" not in df.columns:
        if "mean_intensity" in df.columns:
            df["intensity_score"] = normalize_series(df["mean_intensity"])
        else:
            raise ValueError("Missing intensity_score and mean_intensity.")

    if "spreading_score" not in df.columns:
        if "hot_area_px" in df.columns:
            df["spreading_score"] = normalize_series(df["hot_area_px"])
        else:
            raise ValueError("Missing spreading_score and hot_area_px.")

    if "heatmap_value" not in df.columns:
        df["heatmap_value"] = 0.5 * df["intensity_score"] + 0.5 * df["spreading_score"]

    # Remove unusable rows.
    df = df.dropna(
        subset=[
            "part_id",
            "layer",
            "intensity_score",
            "spreading_score",
            "heatmap_value",
        ]
    ).copy()

    df["part_id"] = df["part_id"].astype(int)
    df["layer"] = df["layer"].astype(int)

    return df


def build_part_summary(df):
    part_summary = df.groupby("part_id").agg(
        point_count=("part_id", "size"),
        layer_count=("layer", "nunique"),

        avg_intensity_score=("intensity_score", "mean"),
        min_intensity_score=("intensity_score", "min"),
        max_intensity_score=("intensity_score", "max"),
        std_intensity_score=("intensity_score", "std"),

        avg_spreading_score=("spreading_score", "mean"),
        min_spreading_score=("spreading_score", "min"),
        max_spreading_score=("spreading_score", "max"),
        std_spreading_score=("spreading_score", "std"),

        avg_heatmap_value=("heatmap_value", "mean"),
        min_heatmap_value=("heatmap_value", "min"),
        max_heatmap_value=("heatmap_value", "max"),
        std_heatmap_value=("heatmap_value", "std"),
    ).reset_index()

    part_summary = part_summary.fillna(0)
    return part_summary


def build_layer_summary(df):
    layer_summary = df.groupby(["part_id", "layer"]).agg(
        point_count=("part_id", "size"),

        avg_intensity_score=("intensity_score", "mean"),
        max_intensity_score=("intensity_score", "max"),

        avg_spreading_score=("spreading_score", "mean"),
        max_spreading_score=("spreading_score", "max"),

        avg_heatmap_value=("heatmap_value", "mean"),
        max_heatmap_value=("heatmap_value", "max"),
        std_heatmap_value=("heatmap_value", "std"),
    ).reset_index()

    layer_summary = layer_summary.fillna(0)
    return layer_summary


def build_top_signal_layers(layer_summary):
    top_signal_layers = (
        layer_summary
        .sort_values(["part_id", "avg_heatmap_value"], ascending=[True, False])
        .groupby("part_id")
        .head(10)
        .sort_values(["part_id", "avg_heatmap_value"], ascending=[True, False])
        .reset_index(drop=True)
    )

    return top_signal_layers


def build_validation_report(df, part_summary, layer_summary):
    layers_found = sorted(df["layer"].unique().tolist())
    parts_found = sorted(df["part_id"].unique().tolist())

    expected_layer_set = set(range(1, EXPECTED_LAYERS + 1))
    actual_layer_set = set(layers_found)

    missing_layers = sorted(expected_layer_set - actual_layer_set)
    extra_layers = sorted(actual_layer_set - expected_layer_set)

    missing_parts = sorted(set(EXPECTED_PARTS) - set(parts_found))
    extra_parts = sorted(set(parts_found) - set(EXPECTED_PARTS))

    issues = []

    if missing_layers:
        issues.append(f"Missing {len(missing_layers)} expected layer(s).")

    if missing_parts:
        issues.append(f"Missing expected part(s): {missing_parts}")

    if extra_layers:
        issues.append(f"Unexpected layer number(s): {extra_layers}")

    if extra_parts:
        issues.append(f"Unexpected part number(s): {extra_parts}")

    heatmap_min = float(df["heatmap_value"].min())
    heatmap_max = float(df["heatmap_value"].max())

    if heatmap_min < -0.001 or heatmap_max > 1.001:
        issues.append("heatmap_value is outside the expected 0–1 range.")

    rows_by_layer = df.groupby("layer").size()

    report = {
        "build_id": BUILD_ID,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "valid" if not issues else "warning",
        "issues": issues,

        "expected": {
            "layers": EXPECTED_LAYERS,
            "parts": EXPECTED_PARTS,
        },

        "actual": {
            "total_points": int(len(df)),
            "layers_found": int(len(layers_found)),
            "layer_min": int(min(layers_found)) if layers_found else None,
            "layer_max": int(max(layers_found)) if layers_found else None,
            "parts_found": parts_found,
            "missing_layers_count": int(len(missing_layers)),
            "missing_layers_preview": missing_layers[:25],
            "missing_parts": missing_parts,
        },

        "point_distribution": {
            "avg_points_per_layer": float(rows_by_layer.mean()),
            "min_points_per_layer": int(rows_by_layer.min()),
            "max_points_per_layer": int(rows_by_layer.max()),
        },

        "metric_ranges": {
            "intensity_score_min": float(df["intensity_score"].min()),
            "intensity_score_max": float(df["intensity_score"].max()),
            "spreading_score_min": float(df["spreading_score"].min()),
            "spreading_score_max": float(df["spreading_score"].max()),
            "heatmap_value_min": heatmap_min,
            "heatmap_value_max": heatmap_max,
        }
    }

    return report


def highest_part(part_summary, column):
    row = part_summary.loc[part_summary[column].idxmax()]

    return {
        "part_id": int(row["part_id"]),
        "value": float(row[column]),
    }


def build_query_index(part_summary, layer_summary):
    query_index = {
        "description": "LLM-ready query index for the AM digital twin package.",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),

        "supported_tools": {
            "get_package_status": {
                "description": "Returns validation and completeness status for the DT package.",
                "source": "validation_report.json",
                "arguments": []
            },
            "compare_parts": {
                "description": "Compares Parts 1–4 by intensity, spread, or combined heatmap value.",
                "source": "processed/part_summary.csv",
                "arguments": ["metric"]
            },
            "get_part_summary": {
                "description": "Returns summary statistics for one part.",
                "source": "processed/part_summary.csv",
                "arguments": ["part_id"]
            },
            "get_layer_summary": {
                "description": "Returns summary statistics for one part and layer.",
                "source": "processed/layer_summary.csv",
                "arguments": ["part_id", "layer"]
            },
            "get_top_layers": {
                "description": "Returns layers with the highest average signal.",
                "source": "processed/layer_summary.csv",
                "arguments": ["metric", "part_id", "n"]
            },
            "explain_metric": {
                "description": "Explains what intensity_score, spreading_score, and heatmap_value mean.",
                "source": "manifest.json",
                "arguments": ["metric"]
            }
        },

        "suggested_questions": [
            "Which part had the highest average intensity?",
            "Which part had the highest average spread?",
            "Which part had the highest combined heatmap value?",
            "What layers had the highest heatmap values for Part 1?",
            "What does intensity score mean?",
            "Is the DT package complete?",
            "Summarize Part 3."
        ],

        "precomputed_answers": {
            "highest_average_intensity": highest_part(part_summary, "avg_intensity_score"),
            "highest_average_spread": highest_part(part_summary, "avg_spreading_score"),
            "highest_average_heatmap": highest_part(part_summary, "avg_heatmap_value"),
        }
    }

    return query_index


def build_manifest(df, part_summary, validation_report, stl_file):
    parts = []

    for _, row in part_summary.iterrows():
        part_id = int(row["part_id"])
        corner = PART_CORNERS.get(part_id, {"x": None, "y": None})

        parts.append({
            "part_id": part_id,
            "machine_corner_xy_mm": [corner["x"], corner["y"]],
            "point_count": int(row["point_count"]),
            "layer_count": int(row["layer_count"]),
            "avg_intensity_score": float(row["avg_intensity_score"]),
            "avg_spreading_score": float(row["avg_spreading_score"]),
            "avg_heatmap_value": float(row["avg_heatmap_value"]),
        })

    manifest = {
        "build_id": BUILD_ID,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),

        "coordinate_alignment": COORDINATE_ALIGNMENT,

        "digital_twin_definition": {
            "description": (
                "This DT package connects part geometry, layer information, "
                "machine-position data, and melt pool image-derived metrics "
                "into a structured package for visualization, analytics, and AI-assisted querying."
            ),
            "test_case": "AM Metrology Testbed Overhang Part X4",
            "data_type": "Relative melt pool intensity/spreading, not calibrated temperature."
        },

        "build_geometry": {
            "geometry_file": stl_file.name,
            "expected_parts": EXPECTED_PARTS,
            "layer_thickness_mm": LAYER_THICKNESS_MM,
            "expected_layers": EXPECTED_LAYERS,
        },

        "files": {
            "geometry": stl_file.name,
            "melt_pool_points": "processed/meltpool_points_master.csv",
            "part_summary": "processed/part_summary.csv",
            "layer_summary": "processed/layer_summary.csv",
            "top_signal_layers": "processed/top_signal_layers.csv",
            "validation_report": "validation_report.json",
            "query_index": "dt_query_index.json"
        },

        "metrics": {
            "intensity_score": {
                "meaning": "Normalized relative brightness of the melt pool image.",
                "range": "Usually 0–1",
                "caution": "This is not calibrated temperature."
            },
            "spreading_score": {
                "meaning": "Normalized hot-pixel area, used as a relative melt pool spread/size proxy.",
                "range": "Usually 0–1",
                "caution": "This is a camera-image feature, not a direct physical melt pool width."
            },
            "heatmap_value": {
                "meaning": "Combined signal using intensity_score and spreading_score.",
                "range": "Usually 0–1",
                "caution": "Useful for relative comparison, not absolute defect proof."
            }
        },

        "parts": parts,

        "package_status": {
            "status": validation_report["status"],
            "total_points": validation_report["actual"]["total_points"],
            "layers_found": validation_report["actual"]["layers_found"],
            "parts_found": validation_report["actual"]["parts_found"],
            "issues": validation_report["issues"]
        }
    }

    return manifest


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)


# ============================================================
# MAIN
# ============================================================

def main():
    print("Building AM Digital Twin package")
    print("=" * 80)

    stl_file = find_stl_file()

    print(f"Project root: {PROJECT_ROOT}")
    print(f"Master CSV:   {MASTER_CSV}")
    print(f"STL file:     {stl_file}")
    print(f"Package dir:  {PACKAGE_DIR}")
    print()

    prepare_package_folder()

    df = load_and_clean_master_csv()

    part_summary = build_part_summary(df)
    layer_summary = build_layer_summary(df)
    top_signal_layers = build_top_signal_layers(layer_summary)

    validation_report = build_validation_report(df, part_summary, layer_summary)
    manifest = build_manifest(df, part_summary, validation_report, stl_file)
    query_index = build_query_index(part_summary, layer_summary)

    # Copy STL.
    shutil.copy2(stl_file, PACKAGE_DIR / stl_file.name)

    # Write processed files.
    df.to_csv(PACKAGE_DIR / "processed" / "meltpool_points_master.csv", index=False)
    part_summary.to_csv(PACKAGE_DIR / "processed" / "part_summary.csv", index=False)
    layer_summary.to_csv(PACKAGE_DIR / "processed" / "layer_summary.csv", index=False)
    top_signal_layers.to_csv(PACKAGE_DIR / "processed" / "top_signal_layers.csv", index=False)

    # Write map/query files.
    write_json(PACKAGE_DIR / "manifest.json", manifest)
    write_json(PACKAGE_DIR / "validation_report.json", validation_report)
    write_json(PACKAGE_DIR / "dt_query_index.json", query_index)

    print("DONE")
    print("=" * 80)
    print(f"Package created at: {PACKAGE_DIR}")
    print()
    print("Files created:")
    print(f"- {stl_file.name}")
    print("- manifest.json")
    print("- validation_report.json")
    print("- dt_query_index.json")
    print("- processed/meltpool_points_master.csv")
    print("- processed/part_summary.csv")
    print("- processed/layer_summary.csv")
    print("- processed/top_signal_layers.csv")
    print()
    print("Validation status:", validation_report["status"])

    if validation_report["issues"]:
        print("Issues:")
        for issue in validation_report["issues"]:
            print("-", issue)

    print()
    print("Summary:")
    print(f"- Points: {len(df):,}")
    print(f"- Layers found: {df['layer'].nunique()}")
    print(f"- Parts found: {sorted(df['part_id'].unique().tolist())}")
    print()
    print("Upload this folder to the website:")
    print(PACKAGE_DIR)


if __name__ == "__main__":
    main()