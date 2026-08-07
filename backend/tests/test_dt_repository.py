"""Smoke tests that use a generated, non-sensitive DT package."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from backend.dt_repository import DTRepository
from backend.dt_tools import DTToolRegistry


class DTRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.package = Path(self.temp_dir.name)
        processed = self.package / "processed"
        processed.mkdir()

        manifest = {
            "build_id": "test-build",
            "package_status": {"status": "valid"},
            "build_geometry": {
                "expected_parts": [1, 2],
                "expected_layers": 2,
            },
            "files": {
                "melt_pool_points_registered": (
                    "processed/meltpool_points_master_registered.csv"
                ),
                "xypt_points_registered": (
                    "processed/xypt_points_master_registered.csv"
                ),
            },
            "metrics": {
                "intensity_score": {
                    "meaning": "Relative brightness.",
                    "caution": "Not temperature.",
                }
            },
        }
        (self.package / "manifest.json").write_text(
            json.dumps(manifest),
            encoding="utf-8",
        )

        pd.DataFrame(
            [
                {
                    "part_id": 1,
                    "layer": 1,
                    "intensity_score": 0.2,
                    "heatmap_value": 0.3,
                    "display_eligible": True,
                },
                {
                    "part_id": 1,
                    "layer": 2,
                    "intensity_score": 0.4,
                    "heatmap_value": 0.5,
                    "display_eligible": True,
                },
                {
                    "part_id": 2,
                    "layer": 1,
                    "intensity_score": 0.8,
                    "heatmap_value": 0.7,
                    "display_eligible": True,
                },
                {
                    "part_id": 2,
                    "layer": 2,
                    "intensity_score": 0.6,
                    "heatmap_value": 0.6,
                    "display_eligible": True,
                },
            ]
        ).to_csv(
            processed / "meltpool_points_master_registered.csv",
            index=False,
        )

        pd.DataFrame(
            [
                {
                    "part_id": 1,
                    "layer": 1,
                    "part_point_index": 0,
                    "power_w": 100,
                    "registered_xct_x": 0,
                    "registered_xct_y": 0,
                    "registered_xct_z": 0,
                    "path_segment_id": 0,
                    "connect_from_previous": False,
                },
                {
                    "part_id": 1,
                    "layer": 1,
                    "part_point_index": 1,
                    "power_w": 100,
                    "registered_xct_x": 3,
                    "registered_xct_y": 0,
                    "registered_xct_z": 0,
                    "path_segment_id": 0,
                    "connect_from_previous": True,
                },
                {
                    "part_id": 1,
                    "layer": 1,
                    "part_point_index": 2,
                    "power_w": 100,
                    "registered_xct_x": 3,
                    "registered_xct_y": 4,
                    "registered_xct_z": 0,
                    "path_segment_id": 0,
                    "connect_from_previous": True,
                },
                {
                    "part_id": 1,
                    "layer": 2,
                    "part_point_index": 0,
                    "power_w": 110,
                    "registered_xct_x": 0,
                    "registered_xct_y": 0,
                    "registered_xct_z": 0.02,
                    "path_segment_id": 0,
                    "connect_from_previous": False,
                },
                {
                    "part_id": 2,
                    "layer": 1,
                    "part_point_index": 0,
                    "power_w": 120,
                    "registered_xct_x": 0,
                    "registered_xct_y": 0,
                    "registered_xct_z": 0,
                    "path_segment_id": 0,
                    "connect_from_previous": False,
                },
                {
                    "part_id": 2,
                    "layer": 2,
                    "part_point_index": 0,
                    "power_w": 130,
                    "registered_xct_x": 0,
                    "registered_xct_y": 0,
                    "registered_xct_z": 0.02,
                    "path_segment_id": 0,
                    "connect_from_previous": False,
                },
            ]
        ).to_csv(
            processed / "xypt_points_master_registered.csv",
            index=False,
        )

        pd.DataFrame(
            [
                {
                    "part_id": 1,
                    "layer": 1,
                    "point_count": 3,
                    "avg_intensity_score": 0.2,
                },
                {
                    "part_id": 1,
                    "layer": 2,
                    "point_count": 1,
                    "avg_intensity_score": 0.4,
                },
            ]
        ).to_csv(processed / "layer_summary.csv", index=False)

        self.repository = DTRepository(self.package)
        self.tools = DTToolRegistry(self.repository)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_overview_discovers_data(self) -> None:
        result = self.repository.package_overview()
        self.assertEqual(result["data"]["build_id"], "test-build")
        self.assertIn("melt_pool", self.repository.available_datasets())
        self.assertIn("xypt", self.repository.available_datasets())

    def test_compare_parts(self) -> None:
        result = self.repository.compare_parts(
            "melt_pool",
            "intensity",
        )
        rows = result["data"]["result"]
        self.assertEqual(rows[0]["part_id"], 2)
        self.assertAlmostEqual(rows[0]["mean_intensity_score"], 0.7)

    def test_cross_dataset_relationship(self) -> None:
        result = self.repository.analyze_relationship(
            "melt_pool",
            "intensity",
            "xypt",
            "power",
        )
        self.assertEqual(result["data"]["matched_layer_records"], 4)
        self.assertIsNotNone(result["data"]["pearson_correlation"])

    def test_unknown_metric_is_rejected(self) -> None:
        result = self.tools.execute(
            "compare_parts",
            {
                "dataset": "melt_pool",
                "metric": "invented_quality",
            },
        )
        self.assertTrue(result["error"])

    def test_query_exact_row_and_columns(self) -> None:
        result = self.repository.query_dataset_rows(
            dataset="xypt",
            filters=[
                {"column": "part_id", "operator": "eq", "value": 1},
                {"column": "layer", "operator": "eq", "value": 1},
                {
                    "column": "part_point_index",
                    "operator": "eq",
                    "value": 1,
                },
            ],
            columns=[
                "registered_xct_x",
                "registered_xct_y",
                "registered_xct_z",
            ],
        )
        row = result["data"]["rows"][0]
        self.assertEqual(row["registered_xct_x"], 3)
        self.assertEqual(row["registered_xct_y"], 0)

    def test_query_summary_record(self) -> None:
        result = self.repository.query_dataset_rows(
            dataset="layer_summary",
            filters=[
                {"column": "part_id", "operator": "eq", "value": 1},
                {"column": "layer", "operator": "eq", "value": 2},
            ],
            columns=["point_count", "avg_intensity_score"],
        )
        self.assertEqual(result["data"]["rows"][0]["point_count"], 1)

    def test_calculate_filtered_column_sum(self) -> None:
        result = self.repository.calculate_dataset_columns(
            dataset="xypt",
            columns=["power_w"],
            operation="sum",
            filters=[
                {"column": "part_id", "operator": "eq", "value": 1},
                {"column": "layer", "operator": "eq", "value": 1},
            ],
        )
        self.assertEqual(
            result["data"]["results"]["power_w"]["value"],
            300,
        )

    def test_calculate_xypt_path_length(self) -> None:
        result = self.repository.calculate_xypt_path_length(
            part_id=1,
            layer=1,
        )
        self.assertAlmostEqual(
            result["data"]["path_length_3d_mm"],
            7.0,
        )
        self.assertEqual(result["data"]["valid_segments"], 2)

        all_parts = self.repository.calculate_xypt_path_length(
            part_id=None,
            layer=1,
        )
        self.assertAlmostEqual(
            all_parts["data"]["path_length_3d_mm"],
            7.0,
        )
        self.assertEqual(len(all_parts["data"]["parts"]), 2)

    def test_summary_retains_underlying_data_access(self) -> None:
        result = self.repository.summarize_layer(
            part_id=1,
            layer=1,
            requested_columns=["power_w", "registered_xct_x"],
        )
        access = result["data"]["data_access"]["xypt"]
        self.assertEqual(access["exact_row_tool"], "query_dataset_rows")
        self.assertEqual(
            access["calculation_tool"],
            "calculate_dataset_columns",
        )
        self.assertIn("registered_xct_x", access["available_columns"])
        self.assertEqual(access["matching_rows"], 3)
        self.assertIn(
            "power_w",
            result["data"]["datasets"]["xypt"]["metrics"],
        )


if __name__ == "__main__":
    unittest.main()
