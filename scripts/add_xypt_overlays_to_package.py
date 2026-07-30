"""
Build full-resolution XYPT point/path data and add it to a DT viewer package.

The script is intentionally non-destructive:

1. It reads one XYPT CSV per layer from PROJECT_ROOT/data/raw/xypt.
2. It keeps trigger-ordered XYPT points (trigger == 2 by default).
3. It assigns each point to one of the four Overhang Part X4 footprints.
4. It uniformly samples 1000 ordered points per part by default.
5. It converts machine XY to part-local millimetres.
6. It applies the existing authoritative per-part melt-pool-to-XCT matrix from
   the registered package manifest/report.
7. It copies the source package and writes:

     processed/xypt_points_master_registered.csv
     processed/xypt_overlay_report.json

The CSV contains a connect_from_previous flag. The browser only draws a path
segment when that flag is true, so it never connects different layers, parts,
or gaps between part footprints.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd


XYPT_DATA_START_ROW = 102
LAYER_THICKNESS_MM = 0.02
PART_LENGTH_X_MM = 9.0
PART_WIDTH_Y_MM = 5.0
PART_MARGIN_MM = 0.40

PART_CORNERS = {
    1: {"x": -6.0, "y": 11.0},
    2: {"x": -2.0, "y": 2.0},
    3: {"x": 2.0, "y": -7.0},
    4: {"x": 6.0, "y": -16.0},
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Add full-resolution, registered XYPT point and scan-path data "
            "to an existing DT package."
        )
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        required=True,
        help="Root dt_project folder containing data and viewer_test.",
    )
    parser.add_argument(
        "--package",
        type=Path,
        required=True,
        help="Existing registered viewer package to copy.",
    )
    parser.add_argument(
        "--xypt-root",
        type=Path,
        default=None,
        help="XYPT folder. Default: PROJECT_ROOT/data/raw/xypt",
    )
    parser.add_argument(
        "--output-name",
        default="viewer_dt_package_xypt",
        help="Base name for the new non-destructive output package.",
    )
    parser.add_argument("--layer-start", type=int, default=1)
    parser.add_argument("--layer-end", type=int, default=250)
    parser.add_argument(
        "--trigger-value",
        type=float,
        default=2.0,
        help="XYPT trigger value to retain. Default: 2.",
    )
    parser.add_argument(
        "--all-rows",
        action="store_true",
        help="Retain every valid XYPT row instead of trigger-selected rows.",
    )
    parser.add_argument(
        "--expected-points-per-layer",
        type=int,
        default=4000,
        help="Used for validation warnings only.",
    )
    parser.add_argument(
        "--points-per-part",
        type=int,
        default=1000,
        help=(
            "Uniformly retain this many ordered points for each part and "
            "layer. Use 0 to keep every assigned point. Default: 1000."
        ),
    )
    parser.add_argument(
        "--data-start-row",
        type=int,
        default=XYPT_DATA_START_ROW,
        help="One-based spreadsheet row where numeric XYPT data starts.",
    )
    return parser.parse_args()


def unique_folder(parent: Path, base_name: str) -> Path:
    candidate = parent / base_name
    counter = 1

    while candidate.exists():
        candidate = parent / f"{base_name}_{counter:03d}"
        counter += 1

    return candidate


def find_xypt_file(xypt_root: Path, layer: int) -> Path | None:
    layer_token = f"L{layer:04d}".lower()
    candidates = sorted(
        (
            path
            for path in xypt_root.rglob("*")
            if path.is_file()
            and path.suffix.lower() in {".csv", ".txt"}
            and layer_token in path.name.lower()
        ),
        key=lambda path: natural_key(path),
    )
    return candidates[0] if candidates else None


def natural_key(path: Path) -> list[object]:
    return [
        int(piece) if piece.isdigit() else piece.lower()
        for piece in re.split(r"(\d+)", str(path))
    ]


def read_xypt_rows(
    path: Path,
    data_start_row: int,
    trigger_value: float,
    all_rows: bool,
) -> tuple[pd.DataFrame, dict]:
    dataframe = pd.read_csv(
        path,
        header=None,
        skiprows=data_start_row - 1,
        sep=",",
        engine="python",
        on_bad_lines="skip",
    )
    dataframe = dataframe.dropna(axis=1, how="all")

    if len(dataframe.columns) < 4:
        raise ValueError(
            f"{path.name}: expected four XYPT columns, "
            f"found {len(dataframe.columns)}."
        )

    dataframe = dataframe.iloc[:, :4].copy()
    dataframe.columns = ["x_machine", "y_machine", "power_w", "trigger"]
    dataframe["source_file_row"] = (
        np.arange(len(dataframe), dtype=int) + data_start_row
    )

    for column in ("x_machine", "y_machine", "power_w", "trigger"):
        dataframe[column] = pd.to_numeric(dataframe[column], errors="coerce")

    raw_count = len(dataframe)
    dataframe = dataframe.dropna(
        subset=["x_machine", "y_machine", "power_w", "trigger"]
    ).reset_index(drop=True)
    valid_count = len(dataframe)

    selection_method = "all_valid_rows"

    if not all_rows:
        selected = dataframe[
            np.isclose(dataframe["trigger"], trigger_value)
        ].copy()
        selection_method = f"trigger_equals_{trigger_value:g}"

        if selected.empty:
            selected = dataframe[dataframe["trigger"] > 0].copy()
            selection_method = "fallback_trigger_greater_than_zero"

        dataframe = selected

    dataframe = dataframe.reset_index(drop=True)
    dataframe["layer_point_index"] = np.arange(len(dataframe), dtype=int)

    return dataframe, {
        "raw_rows_after_skip": int(raw_count),
        "valid_numeric_rows": int(valid_count),
        "selected_rows": int(len(dataframe)),
        "selection_method": selection_method,
    }


def assign_part(x_machine: float, y_machine: float) -> dict | None:
    for part_id, corner in PART_CORNERS.items():
        x_local = x_machine - corner["x"]
        y_local = y_machine - corner["y"]
        inside_x = (
            -PART_MARGIN_MM
            <= x_local
            <= PART_LENGTH_X_MM + PART_MARGIN_MM
        )
        inside_y = (
            -PART_MARGIN_MM
            <= y_local
            <= PART_WIDTH_Y_MM + PART_MARGIN_MM
        )

        if inside_x and inside_y:
            return {
                "part_id": part_id,
                "x_local": x_local,
                "y_local": y_local,
            }

    return None


def build_layer_records(
    layer: int,
    xypt_rows: pd.DataFrame,
    source_file: Path,
    points_per_part: int,
) -> tuple[list[dict], int, dict[int, int]]:
    candidate_records: list[dict] = []
    unassigned = 0
    z_mm = (layer - 1) * LAYER_THICKNESS_MM

    for row in xypt_rows.itertuples(index=False):
        part = assign_part(float(row.x_machine), float(row.y_machine))

        if part is None:
            unassigned += 1
            continue

        part_id = int(part["part_id"])
        candidate_records.append(
            {
                "part_id": part_id,
                "layer": int(layer),
                "source_layer_point_index": int(row.layer_point_index),
                "source_file": source_file.name,
                "source_file_row": int(row.source_file_row),
                "x_machine": float(row.x_machine),
                "y_machine": float(row.y_machine),
                "x_local": float(part["x_local"]),
                "y_local": float(part["y_local"]),
                "z_mm": float(z_mm),
                "power_w": float(row.power_w),
                "trigger": float(row.trigger),
            }
        )

    available_by_part = {
        part_id: sum(
            record["part_id"] == part_id
            for record in candidate_records
        )
        for part_id in PART_CORNERS
    }
    records: list[dict] = []

    for part_id in PART_CORNERS:
        part_records = [
            record
            for record in candidate_records
            if record["part_id"] == part_id
        ]
        part_records.sort(
            key=lambda record: record["source_layer_point_index"]
        )

        if points_per_part > 0 and len(part_records) > points_per_part:
            sample_indices = np.linspace(
                0,
                len(part_records) - 1,
                num=points_per_part,
                dtype=int,
            )
            part_records = [
                part_records[int(index)]
                for index in sample_indices
            ]

        for point_index, original_record in enumerate(part_records):
            record = dict(original_record)
            record["layer_point_index"] = int(point_index)
            record["part_point_index"] = int(point_index)
            record["path_segment_id"] = 0
            
            # Smart connection logic: Only connect if this point is 
            # immediately adjacent to the previous point in the original CSV
            if point_index > 0:
                prev_record = part_records[point_index - 1]
                are_consecutive = (
                    record["source_layer_point_index"] == 
                    prev_record["source_layer_point_index"] + 1
                )
                record["connect_from_previous"] = are_consecutive
            else:
                record["connect_from_previous"] = False
                
            records.append(record)

    return records, unassigned, available_by_part


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_part_matrices(package: Path) -> dict[int, list[float]]:
    manifest_path = package / "manifest.json"
    report_path = package / "processed" / "xct_registration_report.json"
    matrices: dict[int, list[float]] = {}

    if manifest_path.exists():
        manifest = load_json(manifest_path)
        per_part = (
            manifest.get("coordinate_registration", {})
            .get("per_part", {})
        )

        for part_id in PART_CORNERS:
            value = (
                per_part.get(str(part_id), {})
                .get("source_to_canonical", {})
                .get("melt_pool", {})
            )
            matrix = value.get("matrix") if isinstance(value, dict) else value

            if valid_matrix(matrix):
                matrices[part_id] = [float(item) for item in matrix]

    if len(matrices) < len(PART_CORNERS) and report_path.exists():
        report = load_json(report_path)

        for part_id in PART_CORNERS:
            if part_id in matrices:
                continue

            matrix = (
                report.get("parts", {})
                .get(str(part_id), {})
                .get("melt_pool_to_xct", {})
                .get("matrix")
            )

            if valid_matrix(matrix):
                matrices[part_id] = [float(item) for item in matrix]

    missing = sorted(set(PART_CORNERS) - set(matrices))

    if missing:
        raise ValueError(
            "The registered package does not contain authoritative "
            f"melt-pool-to-XCT matrices for Parts {missing}."
        )

    return matrices


def valid_matrix(value) -> bool:
    if not isinstance(value, list) or len(value) != 16:
        return False

    try:
        return all(np.isfinite(float(item)) for item in value)
    except (TypeError, ValueError):
        return False


def transform_part_rows(
    dataframe: pd.DataFrame,
    matrices: dict[int, list[float]],
) -> pd.DataFrame:
    dataframe = dataframe.copy()
    dataframe["registered_xct_x"] = np.nan
    dataframe["registered_xct_y"] = np.nan
    dataframe["registered_xct_z"] = np.nan

    for part_id, matrix_values in matrices.items():
        mask = dataframe["part_id"].astype(int) == part_id
        source = dataframe.loc[
            mask,
            ["x_local", "y_local", "z_mm"],
        ].to_numpy(dtype=float)

        if not len(source):
            continue

        matrix = np.asarray(matrix_values, dtype=float).reshape(4, 4)
        homogeneous = np.column_stack([source, np.ones(len(source))])
        registered = homogeneous @ matrix.T

        dataframe.loc[mask, "registered_xct_x"] = registered[:, 0]
        dataframe.loc[mask, "registered_xct_y"] = registered[:, 1]
        dataframe.loc[mask, "registered_xct_z"] = registered[:, 2]

    return dataframe


def update_manifest(
    package: Path,
    report: dict,
    output_csv: Path,
    output_report: Path,
) -> None:
    manifest_path = package / "manifest.json"
    manifest = load_json(manifest_path) if manifest_path.exists() else {}
    manifest.setdefault("files", {})[
        "xypt_points_registered"
    ] = str(output_csv.relative_to(package)).replace("\\", "/")
    manifest["files"][
        "xypt_overlay_report"
    ] = str(output_report.relative_to(package)).replace("\\", "/")
    manifest["xypt_overlay"] = {
        "available": True,
        "coordinate_system": "xct_part_mm",
        "point_file": "processed/xypt_points_master_registered.csv",
        "path_definition": (
            "Connect consecutive retained XYPT rows only when they belong "
            "to the same part and layer, and only when their source index "
            "indicates they were fired consecutively."
        ),
        "selection_method": report["selection"],
        "layer_range": [
            report["layer_start"],
            report["layer_end"],
        ],
        "total_registered_points": report["total_registered_points"],
        "parts": report["parts"],
        "caution": (
            "XYPT positions represent machine/process coordinates. Path "
            "segments show acquisition order between retained trigger rows."
        ),
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    project_root = args.project_root.resolve()
    source_package = args.package.resolve()
    xypt_root = (
        args.xypt_root.resolve()
        if args.xypt_root
        else (project_root / "data" / "raw" / "xypt").resolve()
    )

    if not source_package.exists():
        raise FileNotFoundError(f"Package not found: {source_package}")

    if not xypt_root.exists():
        raise FileNotFoundError(f"XYPT folder not found: {xypt_root}")

    matrices = load_part_matrices(source_package)
    output_package = unique_folder(
        source_package.parent,
        args.output_name,
    )
    print("Copying registered package:")
    print(f"  from: {source_package}")
    print(f"  to:   {output_package}")
    shutil.copytree(source_package, output_package)

    all_records: list[dict] = []
    layer_reports: list[dict] = []
    missing_layers: list[int] = []

    for layer in range(args.layer_start, args.layer_end + 1):
        path = find_xypt_file(xypt_root, layer)

        if path is None:
            print(f"WARNING: no XYPT file found for layer {layer}")
            missing_layers.append(layer)
            continue

        rows, read_report = read_xypt_rows(
            path,
            data_start_row=args.data_start_row,
            trigger_value=args.trigger_value,
            all_rows=args.all_rows,
        )
        records, unassigned, available_by_part = build_layer_records(
            layer,
            rows,
            path,
            points_per_part=max(0, int(args.points_per_part)),
        )
        all_records.extend(records)
        assigned_by_part = {
            str(part_id): int(
                sum(record["part_id"] == part_id for record in records)
            )
            for part_id in PART_CORNERS
        }
        layer_report = {
            "layer": int(layer),
            "source_file": str(path),
            **read_report,
            "assigned_points": int(len(records)),
            "unassigned_selected_points": int(unassigned),
            "available_assigned_by_part": {
                str(part_id): int(count)
                for part_id, count in available_by_part.items()
            },
            "assigned_by_part": assigned_by_part,
        }
        layer_reports.append(layer_report)

        expected = args.expected_points_per_layer
        difference = abs(len(records) - expected)
        warning = difference > max(10, int(expected * 0.05))
        suffix = "  WARNING: unexpected count" if warning else ""
        print(
            f"Layer {layer:>3}: triggered={len(rows):>6,}, "
            f"retained={len(records):>5,}, "
            f"unassigned={unassigned:>4,}{suffix}"
        )

    if not all_records:
        raise RuntimeError("No registered XYPT records were created.")

    dataframe = pd.DataFrame(all_records)
    dataframe = transform_part_rows(dataframe, matrices)
    dataframe = dataframe.sort_values(
        ["layer", "part_id", "layer_point_index"],
        kind="stable",
    ).reset_index(drop=True)

    processed = output_package / "processed"
    processed.mkdir(exist_ok=True)
    output_csv = processed / "xypt_points_master_registered.csv"
    output_report = processed / "xypt_overlay_report.json"
    dataframe.to_csv(output_csv, index=False)

    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_package": str(source_package),
        "output_package": str(output_package),
        "xypt_root": str(xypt_root),
        "canonical_coordinate_system": "xct_part_mm",
        "selection": (
            "all_valid_rows"
            if args.all_rows
            else f"trigger == {args.trigger_value:g}; fallback trigger > 0"
        ),
        "points_per_part_per_layer": int(args.points_per_part),
        "path_rule": (
            "Connect to immediately previous retained XYPT row only when "
            "both rows are assigned to the same part and layer, and only "
            "when their source index indicates they were fired consecutively."
        ),
        "layer_start": int(args.layer_start),
        "layer_end": int(args.layer_end),
        "layers_processed": int(len(layer_reports)),
        "missing_layers": missing_layers,
        "total_registered_points": int(len(dataframe)),
        "parts": {
            str(part_id): {
                "points": int(
                    (dataframe["part_id"].astype(int) == part_id).sum()
                ),
                "layers": int(
                    dataframe.loc[
                        dataframe["part_id"].astype(int) == part_id,
                        "layer",
                    ].nunique()
                ),
            }
            for part_id in PART_CORNERS
        },
        "columns": list(dataframe.columns),
        "layers": layer_reports,
    }
    output_report.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )
    update_manifest(output_package, report, output_csv, output_report)

    print("\nDONE")
    print(f"New package: {output_package}")
    print(f"XYPT points: {output_csv}")
    print(f"XYPT report: {output_report}")
    print(f"Registered rows: {len(dataframe):,}")
    print("The original registered package was not changed.")


if __name__ == "__main__":
    main()