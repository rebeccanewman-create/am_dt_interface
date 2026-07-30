"""Validated function tools exposed to the language model."""

from __future__ import annotations

import json
from typing import Any, Callable

from .dt_repository import DTRepository


def _function_tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
                "additionalProperties": False,
            },
        },
    }


DATASET_PROPERTY = {
    "type": "string",
    "description": (
        "Structured dataset name returned by get_package_overview. Common "
        "names are melt_pool, xypt, xct, part_summary, layer_summary, "
        "xct_part_summary, and xct_slice_summary. Additional package CSVs "
        "appear as table_<filename>."
    ),
}


TOOL_DEFINITIONS = [
    _function_tool(
        "get_package_overview",
        "Inspect package identity, validation status, geometry, coordinate system, available datasets, columns, and row counts. Use this first when the question is broad or asks what data exists.",
        {},
    ),
    _function_tool(
        "get_data_source_info",
        "Inspect one dataset's path, schema, numeric columns, row count, and sample rows before choosing an unfamiliar metric.",
        {"dataset": DATASET_PROPERTY},
        ["dataset"],
    ),
    _function_tool(
        "get_geometry_info",
        "Inspect the actual CAD or XCT STL geometry: file, triangle count, bounds, dimensions, surface area, and volume magnitude. Use for geometric size/bounds questions, not GD&T semantics.",
        {
            "geometry_type": {
                "type": "string",
                "enum": ["cad", "xct"],
                "default": "cad",
            },
            "part_id": {
                "type": ["integer", "null"],
                "minimum": 1,
                "description": "Required only to select one XCT part surface.",
            },
        },
    ),
    _function_tool(
        "explain_metric",
        "Get the engineering meaning, unit, and limitations of a metric. Use this before interpreting an unfamiliar signal.",
        {
            "metric": {
                "type": "string",
                "description": "Metric or column name, such as intensity_score, spreading_score, heatmap_value, candidate_score, power_w, or registered_xct_z.",
            }
        },
        ["metric"],
    ),
    _function_tool(
        "summarize_part",
        "Summarize all available melt-pool, XYPT, and XCT measurements for one part.",
        {
            "part_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Part identifier.",
            }
        },
        ["part_id"],
    ),
    _function_tool(
        "summarize_layer",
        "Summarize available melt-pool, XYPT, and XCT data for one part and one layer.",
        {
            "part_id": {
                "type": "integer",
                "minimum": 1,
            },
            "layer": {
                "type": "integer",
                "minimum": 1,
            },
        },
        ["part_id", "layer"],
    ),
    _function_tool(
        "aggregate_dataset",
        "Calculate a validated statistic from any available numeric column, optionally grouped and filtered by part/layer. Use this for counts, ranges, averages, maxima, minima, and custom comparisons.",
        {
            "dataset": DATASET_PROPERTY,
            "metric": {
                "type": "string",
                "description": "Exact numeric column or a supported alias such as intensity, spread, heatmap, power, score, or signal.",
            },
            "statistic": {
                "type": "string",
                "enum": ["mean", "median", "min", "max", "std", "sum", "count"],
                "default": "mean",
            },
            "group_by": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 3,
                "description": "Exact grouping columns, commonly part_id or layer.",
            },
            "part_id": {
                "type": ["integer", "null"],
                "minimum": 1,
            },
            "layer_start": {
                "type": ["integer", "null"],
                "minimum": 1,
            },
            "layer_end": {
                "type": ["integer", "null"],
                "minimum": 1,
            },
            "display_eligible_only": {
                "type": "boolean",
                "default": True,
            },
            "order": {
                "type": "string",
                "enum": ["asc", "desc"],
                "default": "desc",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "default": 20,
            },
        },
        ["dataset", "metric"],
    ),
    _function_tool(
        "compare_parts",
        "Compare Parts 1-4 using the same dataset, metric, and statistic.",
        {
            "dataset": DATASET_PROPERTY,
            "metric": {"type": "string"},
            "statistic": {
                "type": "string",
                "enum": ["mean", "median", "min", "max", "std", "sum", "count"],
                "default": "mean",
            },
        },
        ["dataset", "metric"],
    ),
    _function_tool(
        "rank_layers",
        "Rank layers by a selected metric and statistic, across all parts or within one part.",
        {
            "dataset": DATASET_PROPERTY,
            "metric": {"type": "string"},
            "statistic": {
                "type": "string",
                "enum": ["mean", "median", "min", "max", "std", "sum", "count"],
                "default": "mean",
            },
            "part_id": {
                "type": ["integer", "null"],
                "minimum": 1,
            },
            "order": {
                "type": "string",
                "enum": ["asc", "desc"],
                "default": "desc",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 5,
            },
        },
        ["dataset", "metric"],
    ),
    _function_tool(
        "analyze_relationship",
        "Calculate a layer-level Pearson correlation between two available signals, including signals from different datasets. Use only for association, never for causal claims.",
        {
            "dataset_x": DATASET_PROPERTY,
            "metric_x": {"type": "string"},
            "dataset_y": DATASET_PROPERTY,
            "metric_y": {"type": "string"},
            "part_id": {
                "type": ["integer", "null"],
                "minimum": 1,
            },
            "layer_start": {
                "type": ["integer", "null"],
                "minimum": 1,
            },
            "layer_end": {
                "type": ["integer", "null"],
                "minimum": 1,
            },
        },
        ["dataset_x", "metric_x", "dataset_y", "metric_y"],
    ),
    _function_tool(
        "get_registration_quality",
        "Inspect XCT datum registration, transforms, fitted planes, material-containment counts, display eligibility, and stated limitations.",
        {
            "part_id": {
                "type": ["integer", "null"],
                "minimum": 1,
            }
        },
    ),
    _function_tool(
        "search_package_metadata",
        "Search manifest, validation, registration, and XYPT report fields for provenance, coordinate systems, transformations, cautions, methods, or file relationships.",
        {
            "query": {
                "type": "string",
                "minLength": 2,
            }
        },
        ["query"],
    ),
]


class DTToolRegistry:
    def __init__(self, repository: DTRepository):
        self.repository = repository
        self.handlers: dict[str, Callable[..., dict[str, Any]]] = {
            "get_package_overview": repository.package_overview,
            "get_data_source_info": repository.get_data_source_info,
            "get_geometry_info": repository.geometry_info,
            "explain_metric": repository.explain_metric,
            "summarize_part": repository.summarize_part,
            "summarize_layer": repository.summarize_layer,
            "aggregate_dataset": repository.aggregate_dataset,
            "compare_parts": repository.compare_parts,
            "rank_layers": repository.rank_layers,
            "analyze_relationship": repository.analyze_relationship,
            "get_registration_quality": repository.registration_quality,
            "search_package_metadata": repository.search_metadata,
        }

    @property
    def definitions(self) -> list[dict[str, Any]]:
        return TOOL_DEFINITIONS

    def execute(
        self,
        name: str,
        arguments: dict[str, Any] | str | None,
    ) -> dict[str, Any]:
        if name not in self.handlers:
            return {
                "tool": name,
                "error": True,
                "summary": f"Unknown tool '{name}'.",
                "data": None,
                "evidence": [],
                "limitations": [],
            }

        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as error:
                return {
                    "tool": name,
                    "error": True,
                    "summary": f"Invalid JSON arguments: {error}.",
                    "data": None,
                    "evidence": [],
                    "limitations": [],
                }

        if arguments is None:
            arguments = {}

        if not isinstance(arguments, dict):
            return {
                "tool": name,
                "error": True,
                "summary": "Tool arguments must be a JSON object.",
                "data": None,
                "evidence": [],
                "limitations": [],
            }

        try:
            return self.handlers[name](**arguments)
        except (TypeError, ValueError, KeyError, OSError) as error:
            return {
                "tool": name,
                "error": True,
                "summary": str(error),
                "data": None,
                "evidence": [],
                "limitations": [
                    "The tool rejected the request rather than guessing missing fields."
                ],
            }
