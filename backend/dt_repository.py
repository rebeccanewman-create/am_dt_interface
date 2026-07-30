"""Read-only access to structured AM digital-twin package data."""

from __future__ import annotations

import json
import math
import re
import struct
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


DATASET_PATTERNS = {
    "melt_pool": [
        "processed/meltpool_points_master_registered.csv",
        "processed/meltpool_points_master_registered*.csv",
        "processed/meltpool_points_master.csv",
        "**/meltpool_points_master_registered*.csv",
        "**/meltpool_points_master.csv",
    ],
    "xypt": [
        "processed/xypt_points_master_registered.csv",
        "**/xypt_points_master_registered.csv",
    ],
    "xct": [
        "processed/xct_candidate_points.csv",
        "**/xct_candidate_points.csv",
    ],
    "part_summary": [
        "processed/part_summary.csv",
        "**/part_summary.csv",
    ],
    "layer_summary": [
        "processed/layer_summary.csv",
        "**/layer_summary.csv",
    ],
    "xct_part_summary": [
        "processed/xct_part_summary.csv",
        "**/xct_part_summary.csv",
    ],
    "xct_slice_summary": [
        "processed/xct_slice_summary.csv",
        "**/xct_slice_summary.csv",
    ],
}


MANIFEST_FILE_KEYS = {
    "melt_pool": [
        "melt_pool_points_registered",
        "melt_pool_points",
    ],
    "xypt": ["xypt_points_registered"],
    "part_summary": ["part_summary"],
    "layer_summary": ["layer_summary"],
}


METRIC_ALIASES = {
    "melt_pool": {
        "intensity": ["intensity_score", "intensity_score_layer", "mean_intensity"],
        "brightness": ["intensity_score", "intensity_score_layer", "mean_intensity"],
        "spread": ["spreading_score", "spreading_score_layer", "hot_fraction", "hot_area_px"],
        "spreading": ["spreading_score", "spreading_score_layer", "hot_fraction", "hot_area_px"],
        "heatmap": ["heatmap_value", "heatmap_value_layer"],
        "combined": ["heatmap_value", "heatmap_value_layer"],
        "power": ["power_w"],
        "distance": ["distance_to_xct_material_mm"],
        "x": ["registered_xct_x", "x_local", "x_machine"],
        "y": ["registered_xct_y", "y_local", "y_machine"],
        "z": ["registered_xct_z", "z_mm"],
    },
    "xypt": {
        "power": ["power_w"],
        "trigger": ["trigger"],
        "x": ["registered_xct_x", "x_local", "x_machine"],
        "y": ["registered_xct_y", "y_local", "y_machine"],
        "z": ["registered_xct_z", "z_mm"],
    },
    "xct": {
        "score": ["candidate_score"],
        "candidate": ["candidate_score"],
        "signal": ["xct_signal", "mean_xct_signal"],
        "density": ["xct_signal", "candidate_score"],
        "distance": ["distance_to_stl_surface_mm", "distance_to_box_surface_mm"],
        "z": ["z_mm", "registered_stl_z"],
    },
    "part_summary": {
        "intensity": ["avg_intensity_score"],
        "spread": ["avg_spreading_score"],
        "heatmap": ["avg_heatmap_value"],
        "points": ["point_count"],
        "layers": ["layer_count"],
    },
    "layer_summary": {
        "intensity": ["avg_intensity_score"],
        "spread": ["avg_spreading_score"],
        "heatmap": ["avg_heatmap_value"],
        "points": ["point_count"],
    },
    "xct_part_summary": {
        "candidate_fraction": ["avg_candidate_fraction", "max_candidate_fraction"],
        "candidate_pixels": ["total_candidate_pixels"],
        "signal": ["avg_xct_signal", "avg_material_signal"],
    },
}


METRIC_DEFINITIONS = {
    "intensity_score": {
        "meaning": "Normalized relative brightness derived from melt-pool imagery.",
        "unit": "dimensionless",
        "limitation": "It is not calibrated temperature.",
    },
    "spreading_score": {
        "meaning": "Normalized hot-pixel area used as a relative melt-pool spread proxy.",
        "unit": "dimensionless",
        "limitation": "It is not a direct physical melt-pool width.",
    },
    "heatmap_value": {
        "meaning": "Combined relative melt-pool intensity and spreading signal.",
        "unit": "dimensionless",
        "limitation": "It is not absolute defect proof.",
    },
    "candidate_score": {
        "meaning": "Relative XCT low-density candidate score.",
        "unit": "dimensionless",
        "limitation": "It identifies candidates, not confirmed pores or defects.",
    },
    "xct_signal": {
        "meaning": "Normalized XCT grayscale signal at a sampled location.",
        "unit": "dimensionless",
        "limitation": "It is not a calibrated material-density measurement.",
    },
    "power_w": {
        "meaning": "Recorded laser-power command or measurement.",
        "unit": "W",
        "limitation": "Interpretation depends on the source XYPT/machine record.",
    },
    "registered_xct_x": {
        "meaning": "X coordinate registered into the XCT part datum frame.",
        "unit": "mm",
        "limitation": "Accuracy is limited by the registration transform and source-data uncertainty.",
    },
    "registered_xct_y": {
        "meaning": "Y coordinate registered into the XCT part datum frame.",
        "unit": "mm",
        "limitation": "Accuracy is limited by the registration transform and source-data uncertainty.",
    },
    "registered_xct_z": {
        "meaning": "Z coordinate registered into the XCT part datum frame.",
        "unit": "mm",
        "limitation": "The EDM cut/reference offset can place some original build layers outside the retained XCT material.",
    },
}


def _json_clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_clean(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
        return value if math.isfinite(value) else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if pd.isna(value):
        return None
    return value


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class DTRepository:
    """Loads only files within one configured DT package."""

    def __init__(self, package_dir: Path | str):
        self.package_dir = Path(package_dir).resolve()
        self._dataframes: dict[str, pd.DataFrame] = {}
        self.manifest = self._load_optional_json(self.package_dir / "manifest.json")
        self.validation_report = self._load_optional_json(
            self.package_dir / "validation_report.json"
        )
        self.registration_report = self._load_optional_json(
            self.package_dir / "processed" / "xct_registration_report.json"
        )
        self.xypt_report = self._load_optional_json(
            self.package_dir / "processed" / "xypt_overlay_report.json"
        )
        self.dataset_paths = self._discover_dataset_paths()

    @property
    def ready(self) -> bool:
        return self.package_dir.exists() and bool(self.manifest)

    def _load_optional_json(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _inside_package(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.package_dir)
            return True
        except ValueError:
            return False

    def _manifest_candidate(self, dataset: str) -> Path | None:
        files = self.manifest.get("files", {})
        if not isinstance(files, dict):
            return None

        for key in MANIFEST_FILE_KEYS.get(dataset, []):
            raw_path = files.get(key)
            if not raw_path:
                continue
            candidate = (self.package_dir / str(raw_path)).resolve()
            if self._inside_package(candidate) and candidate.exists():
                return candidate
        return None

    def _discover_dataset_paths(self) -> dict[str, Path]:
        discovered: dict[str, Path] = {}

        for dataset, patterns in DATASET_PATTERNS.items():
            manifest_candidate = self._manifest_candidate(dataset)
            if manifest_candidate:
                discovered[dataset] = manifest_candidate
                continue

            matches: list[Path] = []
            for pattern in patterns:
                matches.extend(
                    path.resolve()
                    for path in self.package_dir.glob(pattern)
                    if path.is_file() and self._inside_package(path)
                )

            if matches:
                matches = list(dict.fromkeys(matches))
                matches.sort(
                    key=lambda path: (
                        "sample" in path.name.lower(),
                        -path.stat().st_size,
                    )
                )
                discovered[dataset] = matches[0]

        xct_files = (
            self.manifest.get("xct", {})
            .get("processed_files", {})
        )
        if isinstance(xct_files, dict):
            mapping = {
                "xct": "candidate_points",
                "xct_part_summary": "part_summary",
                "xct_slice_summary": "slice_summary",
            }
            for dataset, key in mapping.items():
                raw_path = xct_files.get(key)
                if not raw_path:
                    continue
                candidate = (self.package_dir / str(raw_path)).resolve()
                if (
                    self._inside_package(candidate)
                    and candidate.exists()
                ):
                    discovered[dataset] = candidate

        # Catalog every additional CSV inside the package. Known engineering
        # datasets keep their friendly names; other tables receive a stable
        # table_<filename> name and remain subject to the same read-only
        # validation.
        claimed_paths = {path.resolve() for path in discovered.values()}
        for path in sorted(self.package_dir.rglob("*.csv")):
            resolved = path.resolve()
            if (
                not path.is_file()
                or not self._inside_package(path)
                or resolved in claimed_paths
            ):
                continue

            clean_stem = re.sub(
                r"[^a-z0-9]+",
                "_",
                path.stem.lower(),
            ).strip("_")
            base_name = f"table_{clean_stem or 'data'}"
            dataset_name = base_name
            suffix = 2
            while dataset_name in discovered:
                dataset_name = f"{base_name}_{suffix}"
                suffix += 1

            discovered[dataset_name] = resolved
            claimed_paths.add(resolved)

        return discovered

    def available_datasets(self) -> list[str]:
        return sorted(self.dataset_paths)

    def load_dataset(self, dataset: str) -> pd.DataFrame:
        if dataset not in self.dataset_paths:
            raise ValueError(
                f"Dataset '{dataset}' is unavailable. Available datasets: "
                f"{', '.join(self.available_datasets()) or 'none'}."
            )

        if dataset not in self._dataframes:
            path = self.dataset_paths[dataset]
            frame = pd.read_csv(path, low_memory=False)
            frame.columns = [str(column).strip() for column in frame.columns]
            self._dataframes[dataset] = frame

        return self._dataframes[dataset]

    def _evidence(
        self,
        dataset: str | None,
        description: str,
        row_count: int | None = None,
    ) -> list[dict[str, Any]]:
        if dataset is None:
            source = "manifest.json"
        else:
            path = self.dataset_paths.get(dataset)
            source = (
                str(path.relative_to(self.package_dir))
                if path
                else dataset
            )

        item: dict[str, Any] = {
            "source": source,
            "description": description,
        }
        if row_count is not None:
            item["rows_used"] = int(row_count)
        return [item]

    def _result(
        self,
        tool: str,
        summary: str,
        data: Any,
        evidence: list[dict[str, Any]],
        limitations: list[str] | None = None,
        viewer_action: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return _json_clean(
            {
                "tool": tool,
                "summary": summary,
                "data": data,
                "evidence": evidence,
                "limitations": limitations or [],
                "viewer_action": viewer_action,
            }
        )

    def package_overview(self) -> dict[str, Any]:
        status = (
            self.validation_report
            or self.manifest.get("package_status", {})
        )
        build_id = self.manifest.get("build_id", "unknown")
        rows = []

        for dataset in self.available_datasets():
            path = self.dataset_paths[dataset]
            try:
                frame = self.load_dataset(dataset)
                row_count = len(frame)
                columns = list(frame.columns)
            except Exception as error:  # pragma: no cover - defensive
                row_count = None
                columns = []
                error_text = str(error)
            else:
                error_text = None

            rows.append(
                {
                    "dataset": dataset,
                    "path": str(path.relative_to(self.package_dir)),
                    "rows": row_count,
                    "columns": columns,
                    "error": error_text,
                }
            )

        summary = (
            f"Build {build_id} has {len(rows)} structured datasets available "
            f"to the query service."
        )

        package_files = [
            {
                "path": str(path.relative_to(self.package_dir)),
                "size_bytes": path.stat().st_size,
                "suffix": path.suffix.lower(),
            }
            for path in sorted(self.package_dir.rglob("*"))
            if path.is_file() and self._inside_package(path)
        ]

        return self._result(
            tool="get_package_overview",
            summary=summary,
            data={
                "build_id": build_id,
                "digital_twin_definition": self.manifest.get(
                    "digital_twin_definition",
                    {},
                ),
                "geometry": self.manifest.get("build_geometry", {}),
                "canonical_coordinate_system": self.manifest.get(
                    "canonical_coordinate_system",
                    self.manifest.get("xct", {})
                    .get("registration", {})
                    .get("canonical_coordinate_system"),
                ),
                "status": status,
                "datasets": rows,
                "package_files": package_files,
            },
            evidence=self._evidence(
                None,
                "Package manifest, status, and discovered structured files.",
            ),
            limitations=[
                "Only files inside the configured package directory are accessible.",
                "Unavailable raw video/TIFF content is represented only by processed metadata and CSV outputs.",
            ],
        )

    def get_data_source_info(self, dataset: str) -> dict[str, Any]:
        frame = self.load_dataset(dataset)
        path = self.dataset_paths[dataset]
        numeric_columns = [
            column
            for column in frame.columns
            if pd.api.types.is_numeric_dtype(frame[column])
        ]

        sample = frame.head(3).replace({np.nan: None}).to_dict(
            orient="records"
        )

        return self._result(
            tool="get_data_source_info",
            summary=(
                f"{dataset} contains {len(frame):,} rows and "
                f"{len(frame.columns)} columns."
            ),
            data={
                "dataset": dataset,
                "path": str(path.relative_to(self.package_dir)),
                "rows": len(frame),
                "columns": list(frame.columns),
                "numeric_columns": numeric_columns,
                "sample_rows": sample,
            },
            evidence=self._evidence(
                dataset,
                "Dataset schema and first three rows.",
                min(3, len(frame)),
            ),
        )

    def geometry_info(
        self,
        geometry_type: str = "cad",
        part_id: int | None = None,
    ) -> dict[str, Any]:
        geometry_type = geometry_type.strip().lower()
        paths: list[tuple[int | None, Path]] = []

        if geometry_type == "cad":
            raw_path = (
                self.manifest.get("files", {}).get("geometry")
                or self.manifest.get("build_geometry", {})
                .get("geometry_file")
            )
            if raw_path:
                candidate = (self.package_dir / str(raw_path)).resolve()
                if self._inside_package(candidate) and candidate.exists():
                    paths.append((None, candidate))
        elif geometry_type == "xct":
            surface_files = (
                self.manifest.get("xct", {}).get("surface_files", [])
            )
            if isinstance(surface_files, list):
                for item in surface_files:
                    if not isinstance(item, dict):
                        continue
                    item_part = _safe_int(item.get("part_id"))
                    if part_id is not None and item_part != int(part_id):
                        continue
                    raw_path = item.get("package_path")
                    if not raw_path:
                        continue
                    candidate = (
                        self.package_dir / str(raw_path)
                    ).resolve()
                    if (
                        self._inside_package(candidate)
                        and candidate.exists()
                    ):
                        paths.append((item_part, candidate))

            if not paths:
                for candidate in sorted(
                    self.package_dir.glob("xct_surfaces/*.stl")
                ):
                    match = re.search(
                        r"part[_\s-]*(\d+)",
                        candidate.name.lower(),
                    )
                    item_part = int(match.group(1)) if match else None
                    if part_id is not None and item_part != int(part_id):
                        continue
                    paths.append((item_part, candidate.resolve()))
        else:
            raise ValueError("geometry_type must be 'cad' or 'xct'.")

        if not paths:
            raise ValueError(
                f"No {geometry_type.upper()} STL was found"
                + (
                    f" for Part {part_id}."
                    if part_id is not None
                    else "."
                )
            )

        geometry_rows = []
        evidence = []
        for item_part, path in paths:
            metrics = self._inspect_stl(path)
            geometry_rows.append(
                {
                    "part_id": item_part,
                    "path": str(path.relative_to(self.package_dir)),
                    **metrics,
                }
            )
            evidence.append(
                {
                    "source": str(path.relative_to(self.package_dir)),
                    "description": (
                        "STL triangle geometry, bounds, dimensions, "
                        "surface area, and signed-volume magnitude."
                    ),
                }
            )

        return self._result(
            tool="get_geometry_info",
            summary=(
                f"Inspected {len(geometry_rows)} "
                f"{geometry_type.upper()} STL file(s)."
            ),
            data={
                "geometry_type": geometry_type,
                "parts": geometry_rows,
            },
            evidence=evidence,
            limitations=[
                "STL contains tessellated surface geometry, not design tolerances, material properties, or semantic GD&T features.",
                "Volume is meaningful only for a closed, consistently oriented mesh; this lightweight inspection does not prove watertightness.",
            ],
            viewer_action={"part_id": part_id},
        )

    @staticmethod
    def _inspect_stl(path: Path) -> dict[str, Any]:
        file_size = path.stat().st_size
        with path.open("rb") as handle:
            header = handle.read(80)
            count_bytes = handle.read(4)

        binary_count = (
            struct.unpack("<I", count_bytes)[0]
            if len(count_bytes) == 4
            else -1
        )
        expected_size = 84 + max(binary_count, 0) * 50

        if binary_count >= 0 and expected_size == file_size:
            dtype = np.dtype(
                [
                    ("normal", "<f4", (3,)),
                    ("vertices", "<f4", (3, 3)),
                    ("attribute", "<u2"),
                ]
            )
            records = np.fromfile(
                path,
                dtype=dtype,
                offset=84,
                count=binary_count,
            )
            triangles = records["vertices"].astype(
                np.float64,
                copy=False,
            )
            vertices = triangles.reshape(-1, 3)
            minimum = vertices.min(axis=0)
            maximum = vertices.max(axis=0)
            cross = np.cross(
                triangles[:, 1] - triangles[:, 0],
                triangles[:, 2] - triangles[:, 0],
            )
            surface_area = float(0.5 * np.linalg.norm(cross, axis=1).sum())
            signed_volume = float(
                np.einsum(
                    "ij,ij->i",
                    triangles[:, 0],
                    np.cross(triangles[:, 1], triangles[:, 2]),
                ).sum()
                / 6.0
            )
            return {
                "format": "binary_stl",
                "file_size_bytes": file_size,
                "triangle_count": int(binary_count),
                "bounds_min": minimum.tolist(),
                "bounds_max": maximum.tolist(),
                "dimensions": (maximum - minimum).tolist(),
                "surface_area_square_units": surface_area,
                "signed_volume_magnitude_cubic_units": abs(signed_volume),
            }

        vertices_list: list[list[float]] = []
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                stripped = line.strip().lower()
                if not stripped.startswith("vertex "):
                    continue
                parts = stripped.split()
                if len(parts) >= 4:
                    try:
                        vertices_list.append(
                            [float(parts[1]), float(parts[2]), float(parts[3])]
                        )
                    except ValueError:
                        continue

        if len(vertices_list) < 3:
            raise ValueError(f"Could not parse STL geometry: {path.name}")

        vertices = np.asarray(vertices_list, dtype=np.float64)
        triangle_count = len(vertices) // 3
        triangles = vertices[: triangle_count * 3].reshape(-1, 3, 3)
        minimum = vertices.min(axis=0)
        maximum = vertices.max(axis=0)
        cross = np.cross(
            triangles[:, 1] - triangles[:, 0],
            triangles[:, 2] - triangles[:, 0],
        )
        surface_area = float(0.5 * np.linalg.norm(cross, axis=1).sum())
        signed_volume = float(
            np.einsum(
                "ij,ij->i",
                triangles[:, 0],
                np.cross(triangles[:, 1], triangles[:, 2]),
            ).sum()
            / 6.0
        )
        return {
            "format": "ascii_stl",
            "file_size_bytes": file_size,
            "triangle_count": int(triangle_count),
            "bounds_min": minimum.tolist(),
            "bounds_max": maximum.tolist(),
            "dimensions": (maximum - minimum).tolist(),
            "surface_area_square_units": surface_area,
            "signed_volume_magnitude_cubic_units": abs(signed_volume),
        }

    def explain_metric(self, metric: str) -> dict[str, Any]:
        clean_metric = str(metric).strip()
        manifest_metrics = self.manifest.get("metrics", {})

        definition = None
        matched_name = clean_metric

        if isinstance(manifest_metrics, dict):
            definition = manifest_metrics.get(clean_metric)

        if definition is None:
            definition = METRIC_DEFINITIONS.get(clean_metric)

        if definition is None:
            for dataset, aliases in METRIC_ALIASES.items():
                for alias, candidates in aliases.items():
                    if clean_metric.lower() in {alias, *candidates}:
                        matched_name = candidates[0]
                        definition = METRIC_DEFINITIONS.get(candidates[0])
                        if definition:
                            break
                if definition:
                    break

        if definition is None:
            available = sorted(
                set(METRIC_DEFINITIONS)
                | set(manifest_metrics if isinstance(manifest_metrics, dict) else {})
            )
            return self._result(
                tool="explain_metric",
                summary=f"No definition was found for '{clean_metric}'.",
                data={"available_metric_definitions": available},
                evidence=self._evidence(
                    None,
                    "Manifest metric definitions and built-in DT definitions.",
                ),
                limitations=[
                    "A missing definition should not be guessed from the column name alone."
                ],
            )

        return self._result(
            tool="explain_metric",
            summary=f"{matched_name}: {definition.get('meaning', 'Definition available in data.')}",
            data={"metric": matched_name, **definition},
            evidence=self._evidence(
                None,
                "Metric definition and stated caution.",
            ),
            limitations=[
                str(
                    definition.get(
                        "caution",
                        definition.get("limitation", ""),
                    )
                )
            ],
        )

    def _resolve_metric(self, dataset: str, metric: str) -> str:
        frame = self.load_dataset(dataset)
        columns = list(frame.columns)
        clean = str(metric).strip()

        if clean in columns:
            return clean

        lower_lookup = {column.lower(): column for column in columns}
        if clean.lower() in lower_lookup:
            return lower_lookup[clean.lower()]

        candidates = (
            METRIC_ALIASES.get(dataset, {}).get(clean.lower(), [])
        )
        for candidate in candidates:
            if candidate in columns:
                return candidate

        raise ValueError(
            f"Metric '{metric}' was not found in {dataset}. "
            f"Numeric columns: {', '.join(self.numeric_columns(dataset))}."
        )

    def numeric_columns(self, dataset: str) -> list[str]:
        frame = self.load_dataset(dataset)
        return [
            column
            for column in frame.columns
            if pd.api.types.is_numeric_dtype(frame[column])
        ]

    def _layer_column(self, frame: pd.DataFrame) -> str | None:
        for candidate in [
            "layer",
            "estimated_layer",
            "representative_layer",
            "slice_index",
        ]:
            if candidate in frame.columns:
                return candidate
        return None

    def _filter(
        self,
        frame: pd.DataFrame,
        part_id: int | None = None,
        layer_start: int | None = None,
        layer_end: int | None = None,
        display_eligible_only: bool = True,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        filtered = frame
        applied: dict[str, Any] = {}

        if part_id is not None and "part_id" in filtered.columns:
            filtered = filtered[
                pd.to_numeric(
                    filtered["part_id"],
                    errors="coerce",
                ) == int(part_id)
            ]
            applied["part_id"] = int(part_id)

        layer_column = self._layer_column(filtered)
        if layer_column:
            numeric_layer = pd.to_numeric(
                filtered[layer_column],
                errors="coerce",
            )
            if layer_start is not None:
                filtered = filtered[numeric_layer >= int(layer_start)]
                numeric_layer = pd.to_numeric(
                    filtered[layer_column],
                    errors="coerce",
                )
                applied["layer_start"] = int(layer_start)
            if layer_end is not None:
                filtered = filtered[numeric_layer <= int(layer_end)]
                applied["layer_end"] = int(layer_end)
            applied["layer_column"] = layer_column

        if (
            display_eligible_only
            and "display_eligible" in filtered.columns
        ):
            eligible = (
                filtered["display_eligible"]
                .astype(str)
                .str.strip()
                .str.lower()
                .isin({"true", "1", "yes"})
            )
            filtered = filtered[eligible]
            applied["display_eligible_only"] = True

        return filtered, applied

    def aggregate_dataset(
        self,
        dataset: str,
        metric: str,
        statistic: str = "mean",
        group_by: list[str] | None = None,
        part_id: int | None = None,
        layer_start: int | None = None,
        layer_end: int | None = None,
        display_eligible_only: bool = True,
        order: str = "desc",
        limit: int = 20,
    ) -> dict[str, Any]:
        frame = self.load_dataset(dataset)
        metric_column = self._resolve_metric(dataset, metric)
        group_by = group_by or []

        missing_groups = [
            column
            for column in group_by
            if column not in frame.columns
        ]
        if missing_groups:
            raise ValueError(
                f"Grouping columns are missing from {dataset}: "
                f"{', '.join(missing_groups)}."
            )

        filtered, applied = self._filter(
            frame,
            part_id=part_id,
            layer_start=layer_start,
            layer_end=layer_end,
            display_eligible_only=display_eligible_only,
        )
        numeric = pd.to_numeric(
            filtered[metric_column],
            errors="coerce",
        )
        working = filtered.copy()
        working["_metric_value"] = numeric
        working = working.dropna(subset=["_metric_value"])

        statistic = statistic.lower()
        allowed_statistics = {
            "mean": "mean",
            "median": "median",
            "min": "min",
            "max": "max",
            "std": "std",
            "sum": "sum",
            "count": "count",
        }
        if statistic not in allowed_statistics:
            raise ValueError(
                "statistic must be mean, median, min, max, std, sum, or count."
            )

        if group_by:
            grouped = (
                working.groupby(group_by, dropna=False)["_metric_value"]
                .agg(allowed_statistics[statistic])
                .reset_index(name=f"{statistic}_{metric_column}")
            )
            ascending = order.lower() == "asc"
            value_column = f"{statistic}_{metric_column}"
            grouped = grouped.sort_values(
                value_column,
                ascending=ascending,
            ).head(max(1, min(int(limit), 100)))
            data = grouped.to_dict(orient="records")
        else:
            series = working["_metric_value"]
            if statistic == "count":
                value = int(series.count())
            else:
                value = getattr(series, allowed_statistics[statistic])()
            data = {
                "dataset": dataset,
                "metric": metric_column,
                "statistic": statistic,
                "value": _json_clean(value),
            }

        return self._result(
            tool="aggregate_dataset",
            summary=(
                f"Calculated {statistic} {metric_column} from "
                f"{len(working):,} matching {dataset} rows."
            ),
            data={
                "result": data,
                "filters": applied,
                "group_by": group_by,
                "metric_column": metric_column,
            },
            evidence=self._evidence(
                dataset,
                (
                    f"{statistic} aggregation of {metric_column}; "
                    f"filters={applied or 'none'}; "
                    f"group_by={group_by or 'none'}."
                ),
                len(working),
            ),
            limitations=self._metric_limitations(metric_column),
        )

    def _metric_limitations(self, metric: str) -> list[str]:
        definition = METRIC_DEFINITIONS.get(metric, {})
        limitation = definition.get("limitation")
        return [limitation] if limitation else []

    def summarize_part(self, part_id: int) -> dict[str, Any]:
        sections: dict[str, Any] = {}
        evidence: list[dict[str, Any]] = []

        for dataset in ["melt_pool", "xypt", "xct"]:
            if dataset not in self.dataset_paths:
                continue
            frame = self.load_dataset(dataset)
            filtered, applied = self._filter(
                frame,
                part_id=part_id,
                display_eligible_only=True,
            )
            section: dict[str, Any] = {
                "rows": len(filtered),
                "filters": applied,
            }

            for alias in METRIC_ALIASES.get(dataset, {}):
                try:
                    column = self._resolve_metric(dataset, alias)
                except ValueError:
                    continue
                numeric = pd.to_numeric(
                    filtered[column],
                    errors="coerce",
                ).dropna()
                if numeric.empty:
                    continue
                section[column] = {
                    "mean": float(numeric.mean()),
                    "min": float(numeric.min()),
                    "max": float(numeric.max()),
                }

            sections[dataset] = section
            evidence.extend(
                self._evidence(
                    dataset,
                    f"All available display-eligible rows for Part {part_id}.",
                    len(filtered),
                )
            )

        return self._result(
            tool="summarize_part",
            summary=(
                f"Summarized Part {part_id} across "
                f"{len(sections)} available point datasets."
            ),
            data={"part_id": int(part_id), "datasets": sections},
            evidence=evidence,
            limitations=[
                "Summaries describe available measurements and candidate signals; they do not establish causation or certify part quality."
            ],
            viewer_action={"part_id": int(part_id)},
        )

    def summarize_layer(self, part_id: int, layer: int) -> dict[str, Any]:
        sections: dict[str, Any] = {}
        evidence: list[dict[str, Any]] = []

        for dataset in ["melt_pool", "xypt", "xct"]:
            if dataset not in self.dataset_paths:
                continue
            frame = self.load_dataset(dataset)
            layer_column = self._layer_column(frame)
            if not layer_column:
                continue
            filtered, applied = self._filter(
                frame,
                part_id=part_id,
                layer_start=layer,
                layer_end=layer,
                display_eligible_only=True,
            )
            numeric_summary: dict[str, Any] = {}
            for column in self.numeric_columns(dataset):
                if column in {
                    "part_id",
                    layer_column,
                    "frame_index",
                    "source_file_row",
                }:
                    continue
                values = pd.to_numeric(
                    filtered[column],
                    errors="coerce",
                ).dropna()
                if values.empty:
                    continue
                numeric_summary[column] = {
                    "mean": float(values.mean()),
                    "min": float(values.min()),
                    "max": float(values.max()),
                }

            sections[dataset] = {
                "rows": len(filtered),
                "layer_column": layer_column,
                "metrics": numeric_summary,
            }
            evidence.extend(
                self._evidence(
                    dataset,
                    (
                        f"Display-eligible rows for Part {part_id}, "
                        f"{layer_column} {layer}."
                    ),
                    len(filtered),
                )
            )

        return self._result(
            tool="summarize_layer",
            summary=(
                f"Summarized Part {part_id}, Layer {layer} across "
                f"{len(sections)} available datasets."
            ),
            data={
                "part_id": int(part_id),
                "layer": int(layer),
                "datasets": sections,
            },
            evidence=evidence,
            limitations=[
                "XCT slice/layer correspondence is estimated from registered Z position and layer thickness."
            ],
            viewer_action={
                "part_id": int(part_id),
                "layer_start": int(layer),
                "layer_end": int(layer),
            },
        )

    def compare_parts(
        self,
        dataset: str,
        metric: str,
        statistic: str = "mean",
    ) -> dict[str, Any]:
        return self.aggregate_dataset(
            dataset=dataset,
            metric=metric,
            statistic=statistic,
            group_by=["part_id"],
            order="desc",
            limit=20,
        )

    def rank_layers(
        self,
        dataset: str,
        metric: str,
        statistic: str = "mean",
        part_id: int | None = None,
        order: str = "desc",
        limit: int = 5,
    ) -> dict[str, Any]:
        frame = self.load_dataset(dataset)
        layer_column = self._layer_column(frame)
        if not layer_column:
            raise ValueError(f"{dataset} has no recognized layer column.")

        group_by = [layer_column]
        if part_id is None and "part_id" in frame.columns:
            group_by.insert(0, "part_id")

        result = self.aggregate_dataset(
            dataset=dataset,
            metric=metric,
            statistic=statistic,
            group_by=group_by,
            part_id=part_id,
            order=order,
            limit=limit,
        )
        result["tool"] = "rank_layers"
        result["viewer_action"] = {"part_id": part_id}
        return result

    def analyze_relationship(
        self,
        dataset_x: str,
        metric_x: str,
        dataset_y: str,
        metric_y: str,
        part_id: int | None = None,
        layer_start: int | None = None,
        layer_end: int | None = None,
    ) -> dict[str, Any]:
        frame_x = self.load_dataset(dataset_x)
        frame_y = self.load_dataset(dataset_y)
        column_x = self._resolve_metric(dataset_x, metric_x)
        column_y = self._resolve_metric(dataset_y, metric_y)
        layer_x = self._layer_column(frame_x)
        layer_y = self._layer_column(frame_y)

        if not layer_x or not layer_y:
            raise ValueError(
                "Both datasets need a recognized layer column for relationship analysis."
            )

        filtered_x, filters_x = self._filter(
            frame_x,
            part_id=part_id,
            layer_start=layer_start,
            layer_end=layer_end,
            display_eligible_only=True,
        )
        filtered_y, filters_y = self._filter(
            frame_y,
            part_id=part_id,
            layer_start=layer_start,
            layer_end=layer_end,
            display_eligible_only=True,
        )

        keys_x = [layer_x]
        keys_y = [layer_y]
        if "part_id" in filtered_x.columns and "part_id" in filtered_y.columns:
            keys_x.insert(0, "part_id")
            keys_y.insert(0, "part_id")

        x_work = filtered_x[keys_x + [column_x]].copy()
        y_work = filtered_y[keys_y + [column_y]].copy()
        x_work[column_x] = pd.to_numeric(x_work[column_x], errors="coerce")
        y_work[column_y] = pd.to_numeric(y_work[column_y], errors="coerce")

        x_grouped = (
            x_work.dropna(subset=[column_x])
            .groupby(keys_x, dropna=False)[column_x]
            .mean()
            .reset_index(name="x_value")
        )
        y_grouped = (
            y_work.dropna(subset=[column_y])
            .groupby(keys_y, dropna=False)[column_y]
            .mean()
            .reset_index(name="y_value")
        )

        if layer_y != layer_x:
            y_grouped = y_grouped.rename(columns={layer_y: layer_x})
            keys_y = [
                layer_x if key == layer_y else key
                for key in keys_y
            ]

        merge_keys = [
            key
            for key in keys_x
            if key in y_grouped.columns
        ]
        joined = x_grouped.merge(
            y_grouped,
            on=merge_keys,
            how="inner",
        ).dropna(subset=["x_value", "y_value"])

        if len(joined) < 3:
            correlation = None
            interpretation = "Not enough matched layers for correlation."
        else:
            correlation = float(
                joined["x_value"].corr(joined["y_value"])
            )
            magnitude = abs(correlation)
            strength = (
                "strong"
                if magnitude >= 0.7
                else "moderate"
                if magnitude >= 0.4
                else "weak"
            )
            direction = "positive" if correlation >= 0 else "negative"
            interpretation = (
                f"{strength} {direction} layer-level association"
            )

        return self._result(
            tool="analyze_relationship",
            summary=(
                f"Compared layer-mean {column_x} with layer-mean "
                f"{column_y} across {len(joined):,} matched layer records."
            ),
            data={
                "dataset_x": dataset_x,
                "metric_x": column_x,
                "dataset_y": dataset_y,
                "metric_y": column_y,
                "matched_layer_records": len(joined),
                "pearson_correlation": correlation,
                "interpretation": interpretation,
                "filters_x": filters_x,
                "filters_y": filters_y,
                "sample": joined.head(20).to_dict(orient="records"),
            },
            evidence=(
                self._evidence(
                    dataset_x,
                    f"Layer means for {column_x}.",
                    len(filtered_x),
                )
                + self._evidence(
                    dataset_y,
                    f"Layer means for {column_y}.",
                    len(filtered_y),
                )
            ),
            limitations=[
                "Correlation does not establish causation.",
                "Layer-level aggregation can hide within-layer variation.",
                "Cross-dataset results depend on registration and layer correspondence.",
            ],
            viewer_action={
                "part_id": part_id,
                "layer_start": layer_start,
                "layer_end": layer_end,
            },
        )

    def registration_quality(
        self,
        part_id: int | None = None,
    ) -> dict[str, Any]:
        report = self.registration_report
        registration = self.manifest.get("coordinate_registration", {})
        parts = report.get("parts", {}) if isinstance(report, dict) else {}

        if part_id is not None:
            selected = parts.get(str(part_id), {})
            part_data = {str(part_id): selected} if selected else {}
        else:
            part_data = parts

        summary_rows = []
        for key, value in part_data.items():
            counts = value.get("point_counts", {})
            total = _safe_int(counts.get("total")) or 0
            display = _safe_int(counts.get("display_eligible")) or 0
            inside = _safe_int(counts.get("inside_material")) or 0
            summary_rows.append(
                {
                    "part_id": _safe_int(key),
                    "total": total,
                    "inside_material": inside,
                    "display_eligible": display,
                    "display_eligible_fraction": (
                        display / total if total else None
                    ),
                    "inside_material_fraction": (
                        inside / total if total else None
                    ),
                    "datum_planes_mm": value.get("surface", {})
                    .get("fitted_planes_mm", {}),
                    "transform": value.get("melt_pool_to_xct", {}),
                }
            )

        return self._result(
            tool="get_registration_quality",
            summary=(
                f"Registration evidence is available for "
                f"{len(summary_rows)} part(s)."
            ),
            data={
                "canonical_coordinate_system": report.get(
                    "canonical_coordinate_system",
                    registration.get("canonical_coordinate_system"),
                ),
                "registration_reference": report.get(
                    "registration_reference"
                ),
                "mode": report.get("mode"),
                "boundary_tolerance_mm": report.get(
                    "boundary_tolerance_mm"
                ),
                "parts": summary_rows,
                "display_policy": registration.get("display_policy", {}),
            },
            evidence=[
                {
                    "source": "processed/xct_registration_report.json",
                    "description": "Registration transforms, datum surfaces, and point-classification counts.",
                },
                {
                    "source": "manifest.json",
                    "description": "Canonical coordinate frame and display policy.",
                },
            ],
            limitations=[
                "Display eligibility is a classification policy, not a direct registration-uncertainty estimate.",
                "Points outside retained XCT material can reflect EDM removal, registration residuals, or measurement/process differences.",
                "A rigorous accuracy claim requires independent fiducials or quantified registration residuals.",
            ],
            viewer_action={"part_id": part_id},
        )

    def search_metadata(self, query: str) -> dict[str, Any]:
        words = [
            word
            for word in re.findall(r"[a-z0-9_]+", query.lower())
            if len(word) >= 3
        ]

        documents = {
            "manifest.json": self.manifest,
            "validation_report.json": self.validation_report,
            "processed/xct_registration_report.json": self.registration_report,
            "processed/xypt_overlay_report.json": self.xypt_report,
        }

        for path in sorted(self.package_dir.rglob("*.json")):
            if not path.is_file() or not self._inside_package(path):
                continue
            source = str(path.relative_to(self.package_dir))
            if source in documents or path.stat().st_size > 10_000_000:
                continue
            document = self._load_optional_json(path)
            if document:
                documents[source] = document

        matches: list[dict[str, Any]] = []

        def walk(value: Any, path: str, source: str) -> None:
            if len(matches) >= 50:
                return
            if isinstance(value, dict):
                for key, item in value.items():
                    walk(item, f"{path}.{key}" if path else str(key), source)
                return
            if isinstance(value, list):
                for index, item in enumerate(value[:100]):
                    walk(item, f"{path}[{index}]", source)
                return

            text = str(value)
            haystack = f"{path} {text}".lower()
            score = sum(word in haystack for word in words)
            if score:
                matches.append(
                    {
                        "source": source,
                        "path": path,
                        "value": text[:1000],
                        "matched_terms": score,
                    }
                )

        for source, document in documents.items():
            walk(document, "", source)

        matches.sort(
            key=lambda item: item["matched_terms"],
            reverse=True,
        )

        return self._result(
            tool="search_package_metadata",
            summary=(
                f"Found {len(matches)} metadata fields matching "
                f"'{query}'."
            ),
            data={"query": query, "matches": matches[:20]},
            evidence=[
                {
                    "source": source,
                    "description": "Searched structured package metadata.",
                }
                for source, document in documents.items()
                if document
            ],
            limitations=[
                "This searches structured JSON metadata, not the content of raw TIFF or AVI files."
            ],
        )
