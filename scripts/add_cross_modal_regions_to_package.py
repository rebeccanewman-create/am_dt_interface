"""
Create a non-destructive DT package with shared cross-modal region columns.

The script copies an existing registered viewer package, adds the same
canonical coordinate and region columns to the melt-pool, XYPT, and XCT point
CSVs, and writes:

    processed/cross_modal_region_summary.csv
    processed/cross_modal_link_report.json

The shared cross_modal_region_id is a 3D spatial cell in the canonical XCT
part coordinate system. It supports spatial association; it is not evidence
of causation or a quantified registration-uncertainty statement.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


DATASETS = {
    "melt_pool": {
        "manifest_keys": [
            "melt_pool_points_registered",
            "melt_pool_points",
        ],
        "fallbacks": [
            "processed/meltpool_points_master_registered.csv",
            "processed/meltpool_points_master.csv",
        ],
        "coordinates": [
            ("registered_xct_x", "registered_xct_y", "registered_xct_z"),
            ("x_local", "y_local", "z_mm"),
        ],
        "layer_columns": ["layer"],
    },
    "xypt": {
        "manifest_keys": ["xypt_points_registered"],
        "fallbacks": [
            "processed/xypt_points_master_registered.csv",
        ],
        "coordinates": [
            ("registered_xct_x", "registered_xct_y", "registered_xct_z"),
            ("x_local", "y_local", "z_mm"),
        ],
        "layer_columns": ["layer"],
    },
    "xct": {
        "manifest_keys": [],
        "fallbacks": [
            "processed/xct_candidate_points.csv",
        ],
        # XCT part-local coordinates are already the canonical reference.
        "coordinates": [
            ("x_local", "y_local", "z_mm"),
            ("registered_stl_x", "registered_stl_y", "registered_stl_z"),
        ],
        "layer_columns": ["estimated_layer", "layer"],
    },
}


COMMON_COLUMNS = [
    "cross_modal_dataset",
    "cross_modal_part_id",
    "cross_modal_source_layer",
    "cross_modal_x_mm",
    "cross_modal_y_mm",
    "cross_modal_z_mm",
    "cross_modal_x_bin",
    "cross_modal_y_bin",
    "cross_modal_z_bin",
    "cross_modal_region_id",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Copy a registered viewer package and add shared spatial-region "
            "columns and a cross-modal summary for melt-pool, XYPT, and XCT."
        )
    )
    parser.add_argument(
        "--package",
        type=Path,
        required=True,
        help="Existing registered viewer package containing manifest.json.",
    )
    parser.add_argument(
        "--output-name",
        default="viewer_dt_package_cross_modal",
        help="Base name for the non-destructive output package.",
    )
    parser.add_argument(
        "--xy-cell-size-mm",
        type=float,
        default=0.25,
        help="X/Y region-cell width in canonical millimetres. Default: 0.25.",
    )
    parser.add_argument(
        "--z-cell-size-mm",
        type=float,
        default=0.10,
        help="Z region-cell height in canonical millimetres. Default: 0.10.",
    )
    return parser.parse_args()


def unique_folder(parent: Path, base_name: str) -> Path:
    candidate = parent / base_name
    counter = 1
    while candidate.exists():
        candidate = parent / f"{base_name}_{counter:03d}"
        counter += 1
    return candidate


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError):
        return {}


def resolve_dataset_path(
    package: Path,
    manifest: dict[str, Any],
    dataset: str,
) -> Path | None:
    config = DATASETS[dataset]
    files = manifest.get("files", {})
    if isinstance(files, dict):
        for key in config["manifest_keys"]:
            raw = files.get(key)
            if not raw:
                continue
            candidate = (package / str(raw)).resolve()
            try:
                candidate.relative_to(package.resolve())
            except ValueError:
                continue
            if candidate.is_file():
                return candidate

    xct_processed = (
        manifest.get("xct", {})
        .get("processed_files", {})
    )
    if dataset == "xct" and isinstance(xct_processed, dict):
        raw = xct_processed.get("candidate_points")
        if raw:
            candidate = (package / str(raw)).resolve()
            if candidate.is_file():
                return candidate

    for relative in config["fallbacks"]:
        candidate = package / relative
        if candidate.is_file():
            return candidate
    return None


def choose_coordinate_columns(
    frame: pd.DataFrame,
    dataset: str,
) -> tuple[str, str, str]:
    for columns in DATASETS[dataset]["coordinates"]:
        if all(column in frame.columns for column in columns):
            return columns
    expected = " or ".join(
        ", ".join(columns)
        for columns in DATASETS[dataset]["coordinates"]
    )
    raise ValueError(
        f"{dataset} has no recognized canonical coordinate columns. "
        f"Expected {expected}."
    )


def choose_layer_column(
    frame: pd.DataFrame,
    dataset: str,
) -> str | None:
    for column in DATASETS[dataset]["layer_columns"]:
        if column in frame.columns:
            return column
    return None


def make_region_ids(
    part: pd.Series,
    x_bin: pd.Series,
    y_bin: pd.Series,
    z_bin: pd.Series,
) -> pd.Series:
    return (
        "P"
        + part.astype("int64").astype(str).str.zfill(2)
        + "_X"
        + x_bin.astype("int64").map(lambda value: f"{value:+05d}")
        + "_Y"
        + y_bin.astype("int64").map(lambda value: f"{value:+05d}")
        + "_Z"
        + z_bin.astype("int64").map(lambda value: f"{value:+05d}")
    )


def add_common_columns(
    frame: pd.DataFrame,
    dataset: str,
    xy_cell_size_mm: float,
    z_cell_size_mm: float,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    frame = frame.copy()
    x_column, y_column, z_column = choose_coordinate_columns(frame, dataset)
    layer_column = choose_layer_column(frame, dataset)

    if "part_id" not in frame.columns:
        raise ValueError(f"{dataset} is missing required part_id.")

    part = pd.to_numeric(frame["part_id"], errors="coerce")
    x = pd.to_numeric(frame[x_column], errors="coerce")
    y = pd.to_numeric(frame[y_column], errors="coerce")
    z = pd.to_numeric(frame[z_column], errors="coerce")
    if layer_column:
        source_layer = pd.to_numeric(
            frame[layer_column],
            errors="coerce",
        )
    else:
        source_layer = pd.Series(np.nan, index=frame.index)

    valid = (
        part.notna()
        & x.notna()
        & y.notna()
        & z.notna()
        & np.isfinite(x)
        & np.isfinite(y)
        & np.isfinite(z)
    )

    frame["cross_modal_dataset"] = dataset
    frame["cross_modal_part_id"] = part.astype("Int64")
    frame["cross_modal_source_layer"] = source_layer.astype("Int64")
    frame["cross_modal_x_mm"] = x
    frame["cross_modal_y_mm"] = y
    frame["cross_modal_z_mm"] = z

    x_bin = pd.Series(pd.NA, index=frame.index, dtype="Int64")
    y_bin = pd.Series(pd.NA, index=frame.index, dtype="Int64")
    z_bin = pd.Series(pd.NA, index=frame.index, dtype="Int64")
    x_bin.loc[valid] = np.floor(
        x.loc[valid] / xy_cell_size_mm
    ).astype("int64")
    y_bin.loc[valid] = np.floor(
        y.loc[valid] / xy_cell_size_mm
    ).astype("int64")
    z_bin.loc[valid] = np.floor(
        z.loc[valid] / z_cell_size_mm
    ).astype("int64")

    frame["cross_modal_x_bin"] = x_bin
    frame["cross_modal_y_bin"] = y_bin
    frame["cross_modal_z_bin"] = z_bin
    frame["cross_modal_region_id"] = ""
    frame.loc[valid, "cross_modal_region_id"] = make_region_ids(
        part.loc[valid],
        x_bin.loc[valid],
        y_bin.loc[valid],
        z_bin.loc[valid],
    )

    report = {
        "dataset": dataset,
        "rows": int(len(frame)),
        "valid_canonical_rows": int(valid.sum()),
        "invalid_canonical_rows": int((~valid).sum()),
        "coordinate_columns": {
            "x": x_column,
            "y": y_column,
            "z": z_column,
        },
        "source_layer_column": layer_column,
        "unique_regions": int(
            frame.loc[valid, "cross_modal_region_id"].nunique()
        ),
    }
    return frame, report


def first_existing(
    frame: pd.DataFrame,
    columns: list[str],
) -> str | None:
    return next((column for column in columns if column in frame.columns), None)


def aggregate_dataset(
    frame: pd.DataFrame,
    dataset: str,
) -> pd.DataFrame:
    valid = frame["cross_modal_region_id"].astype(str).str.len() > 0
    working = frame.loc[valid].copy()
    keys = [
        "cross_modal_part_id",
        "cross_modal_x_bin",
        "cross_modal_y_bin",
        "cross_modal_z_bin",
        "cross_modal_region_id",
    ]
    grouped = working.groupby(keys, dropna=False)
    summary = grouped.size().rename(
        f"{dataset}_point_count"
    ).to_frame()

    metrics: dict[str, list[tuple[str, str]]] = {
        "melt_pool": [
            ("intensity", ["intensity_score", "intensity_score_layer", "mean_intensity"]),
            ("spreading", ["spreading_score", "spreading_score_layer", "hot_fraction"]),
            ("heatmap", ["heatmap_value", "heatmap_value_layer"]),
            ("power_w", ["power_w"]),
        ],
        "xypt": [
            ("power_w", ["power_w"]),
            ("trigger", ["trigger"]),
        ],
        "xct": [
            ("candidate_score", ["candidate_score"]),
            ("xct_signal", ["xct_signal", "mean_xct_signal"]),
            ("surface_distance_mm", ["distance_to_stl_surface_mm", "distance_to_box_surface_mm"]),
        ],
    }

    for output_name, candidates in metrics.get(dataset, []):
        column = first_existing(working, candidates)
        if not column:
            continue
        numeric = pd.to_numeric(working[column], errors="coerce")
        metric_frame = working[keys].copy()
        metric_frame["_value"] = numeric
        metric_group = metric_frame.groupby(keys, dropna=False)["_value"]
        summary[f"{dataset}_mean_{output_name}"] = metric_group.mean()
        summary[f"{dataset}_max_{output_name}"] = metric_group.max()

    layer_column = "cross_modal_source_layer"
    if layer_column in working.columns:
        layer_numeric = pd.to_numeric(
            working[layer_column],
            errors="coerce",
        )
        layer_frame = working[keys].copy()
        layer_frame["_layer"] = layer_numeric
        layer_group = layer_frame.groupby(keys, dropna=False)["_layer"]
        summary[f"{dataset}_source_layer_min"] = layer_group.min()
        summary[f"{dataset}_source_layer_max"] = layer_group.max()

    return summary.reset_index()


def combine_summaries(
    summaries: dict[str, pd.DataFrame],
    xy_cell_size_mm: float,
    z_cell_size_mm: float,
) -> pd.DataFrame:
    keys = [
        "cross_modal_part_id",
        "cross_modal_x_bin",
        "cross_modal_y_bin",
        "cross_modal_z_bin",
        "cross_modal_region_id",
    ]
    combined: pd.DataFrame | None = None
    for summary in summaries.values():
        if combined is None:
            combined = summary
        else:
            combined = combined.merge(summary, on=keys, how="outer")

    if combined is None:
        return pd.DataFrame()

    count_columns = [
        column
        for column in combined.columns
        if column.endswith("_point_count")
    ]
    for column in count_columns:
        combined[column] = (
            pd.to_numeric(combined[column], errors="coerce")
            .fillna(0)
            .astype("int64")
        )

    combined["region_center_x_mm"] = (
        pd.to_numeric(combined["cross_modal_x_bin"])
        + 0.5
    ) * xy_cell_size_mm
    combined["region_center_y_mm"] = (
        pd.to_numeric(combined["cross_modal_y_bin"])
        + 0.5
    ) * xy_cell_size_mm
    combined["region_center_z_mm"] = (
        pd.to_numeric(combined["cross_modal_z_bin"])
        + 0.5
    ) * z_cell_size_mm

    for dataset in DATASETS:
        count_column = f"{dataset}_point_count"
        combined[f"has_{dataset}"] = (
            combined[count_column] > 0
            if count_column in combined.columns
            else False
        )

    presence_columns = [f"has_{dataset}" for dataset in DATASETS]
    combined["modality_count"] = combined[presence_columns].sum(axis=1)
    combined["has_all_three_modalities"] = (
        combined["modality_count"] == 3
    )
    combined["has_melt_pool_and_xct"] = (
        combined["has_melt_pool"] & combined["has_xct"]
    )
    combined["has_xypt_and_xct"] = (
        combined["has_xypt"] & combined["has_xct"]
    )
    combined["modalities_present"] = combined.apply(
        lambda row: "|".join(
            dataset
            for dataset in DATASETS
            if bool(row[f"has_{dataset}"])
        ),
        axis=1,
    )
    combined["part_id"] = combined["cross_modal_part_id"].astype("Int64")

    preferred = [
        "part_id",
        *keys,
        "region_center_x_mm",
        "region_center_y_mm",
        "region_center_z_mm",
        "modalities_present",
        "modality_count",
        "has_all_three_modalities",
        "has_melt_pool_and_xct",
        "has_xypt_and_xct",
        *presence_columns,
    ]
    remaining = [
        column
        for column in combined.columns
        if column not in preferred
    ]
    return combined[preferred + remaining].sort_values(
        keys,
        kind="stable",
    )


def update_manifest(
    package: Path,
    manifest: dict[str, Any],
    report: dict[str, Any],
) -> None:
    files = manifest.setdefault("files", {})
    files["cross_modal_region_summary"] = (
        "processed/cross_modal_region_summary.csv"
    )
    files["cross_modal_link_report"] = (
        "processed/cross_modal_link_report.json"
    )
    manifest["cross_modal_linkage"] = {
        "method": "canonical_xct_frame_3d_spatial_cells",
        "xy_cell_size_mm": report["xy_cell_size_mm"],
        "z_cell_size_mm": report["z_cell_size_mm"],
        "shared_columns": COMMON_COLUMNS,
        "datasets": report["datasets"],
        "summary_file": "processed/cross_modal_region_summary.csv",
        "report_file": "processed/cross_modal_link_report.json",
        "interpretation": (
            "Rows sharing cross_modal_region_id occupy the same configured "
            "3D cell in the canonical XCT coordinate system."
        ),
        "limitations": [
            "A shared region indicates spatial co-location within the configured cell size, not causation.",
            "Results depend on registration accuracy and the chosen X/Y/Z cell sizes.",
            "Points close to a cell boundary can fall into neighboring IDs even when physically close.",
        ],
    }
    (package / "manifest.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    source_package = args.package.resolve()
    if not source_package.is_dir():
        raise FileNotFoundError(f"Package not found: {source_package}")
    if args.xy_cell_size_mm <= 0 or args.z_cell_size_mm <= 0:
        raise ValueError("Cell sizes must be greater than zero.")

    source_manifest = load_json(source_package / "manifest.json")
    if not source_manifest:
        raise ValueError(
            f"Package has no readable manifest.json: {source_package}"
        )

    output_package = unique_folder(
        source_package.parent,
        args.output_name,
    )
    print("Copying source package:")
    print(f"  from: {source_package}")
    print(f"  to:   {output_package}")
    shutil.copytree(source_package, output_package)

    manifest = load_json(output_package / "manifest.json")
    summaries: dict[str, pd.DataFrame] = {}
    dataset_reports: dict[str, Any] = {}
    processed = output_package / "processed"
    processed.mkdir(exist_ok=True)

    for dataset in DATASETS:
        path = resolve_dataset_path(output_package, manifest, dataset)
        if path is None:
            print(f"WARNING: {dataset} CSV was not found.")
            dataset_reports[dataset] = {
                "available": False,
                "error": "dataset_not_found",
            }
            continue

        print(f"Processing {dataset}: {path.name}")
        frame = pd.read_csv(path, low_memory=False)
        frame.columns = [str(column).strip() for column in frame.columns]
        frame, dataset_report = add_common_columns(
            frame,
            dataset,
            xy_cell_size_mm=float(args.xy_cell_size_mm),
            z_cell_size_mm=float(args.z_cell_size_mm),
        )
        frame.to_csv(path, index=False)
        summaries[dataset] = aggregate_dataset(frame, dataset)
        dataset_report["available"] = True
        dataset_report["path"] = str(
            path.relative_to(output_package)
        )
        dataset_reports[dataset] = dataset_report
        print(
            f"  rows={len(frame):,}; "
            f"regions={dataset_report['unique_regions']:,}"
        )
        del frame

    if not summaries:
        raise RuntimeError("No cross-modal datasets were available.")

    combined = combine_summaries(
        summaries,
        xy_cell_size_mm=float(args.xy_cell_size_mm),
        z_cell_size_mm=float(args.z_cell_size_mm),
    )
    summary_path = processed / "cross_modal_region_summary.csv"
    combined.to_csv(summary_path, index=False)

    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_package": str(source_package),
        "output_package": str(output_package),
        "canonical_coordinate_system": "xct_part_mm",
        "method": "canonical_xct_frame_3d_spatial_cells",
        "xy_cell_size_mm": float(args.xy_cell_size_mm),
        "z_cell_size_mm": float(args.z_cell_size_mm),
        "shared_columns": COMMON_COLUMNS,
        "datasets": dataset_reports,
        "region_counts": {
            "total": int(len(combined)),
            "all_three_modalities": int(
                combined["has_all_three_modalities"].sum()
            ),
            "melt_pool_and_xct": int(
                combined["has_melt_pool_and_xct"].sum()
            ),
            "xypt_and_xct": int(
                combined["has_xypt_and_xct"].sum()
            ),
        },
        "limitations": [
            "Spatial co-location is an association, not causation.",
            "The selected cell sizes are analysis parameters, not measured registration uncertainty.",
            "Cell-boundary effects should be checked with sensitivity analyses using other cell sizes.",
        ],
    }
    report_path = processed / "cross_modal_link_report.json"
    report_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )
    update_manifest(output_package, manifest, report)

    print("\nDONE")
    print(f"New package: {output_package}")
    print(f"Cross-modal summary: {summary_path}")
    print(f"Cross-modal report: {report_path}")
    print(f"Regions: {len(combined):,}")
    print(
        "Regions with all three modalities: "
        f"{int(combined['has_all_three_modalities'].sum()):,}"
    )
    print("The original package was not changed.")


if __name__ == "__main__":
    main()
