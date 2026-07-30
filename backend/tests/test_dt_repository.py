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
                {"part_id": 1, "layer": 1, "power_w": 100},
                {"part_id": 1, "layer": 2, "power_w": 110},
                {"part_id": 2, "layer": 1, "power_w": 120},
                {"part_id": 2, "layer": 2, "power_w": 130},
            ]
        ).to_csv(
            processed / "xypt_points_master_registered.csv",
            index=False,
        )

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


if __name__ == "__main__":
    unittest.main()
