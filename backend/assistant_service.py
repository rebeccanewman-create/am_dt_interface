"""Conversation orchestration and evidence collection."""

from __future__ import annotations

import re
import threading
import uuid
from typing import Any

from .config import Settings
from .dt_repository import DTRepository
from .dt_tools import DTToolRegistry
from .llm_client import LLMProviderError, OpenAICompatibleLLM


class DTAssistantService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.repository = DTRepository(settings.package_dir)
        self.tools = DTToolRegistry(self.repository)
        self.llm = OpenAICompatibleLLM(settings)
        self.histories: dict[str, list[dict[str, str]]] = {}
        self._lock = threading.Lock()

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.repository.ready else "package_not_ready",
            "package_ready": self.repository.ready,
            "package_dir": str(self.repository.package_dir),
            "build_id": self.repository.manifest.get("build_id"),
            "available_datasets": self.repository.available_datasets(),
            "llm_configured": self.llm.configured,
            "llm_model": self.settings.model or None,
            "tool_mode": self.settings.tool_mode,
        }

    def clear_conversation(self, conversation_id: str) -> None:
        with self._lock:
            self.histories.pop(conversation_id, None)

    def ask(
        self,
        question: str,
        conversation_id: str | None = None,
        client_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise ValueError("Question cannot be empty.")
        if len(question) > 8000:
            raise ValueError("Question is too long.")
        if not self.repository.ready:
            raise ValueError(
                "The configured DT package is not ready. Set DT_PACKAGE_DIR "
                "to a package containing manifest.json."
            )

        conversation_id = conversation_id or str(uuid.uuid4())
        history = self.histories.get(conversation_id, [])

        if not self.llm.configured:
            result = self._offline_answer(question)
        elif self.settings.tool_mode == "context":
            grounded = self._select_grounding(question)
            result = self.llm.chat_with_context(
                question,
                history,
                grounded,
                client_context,
            )
        else:
            try:
                result = self.llm.chat_with_tools(
                    question=question,
                    history=history,
                    tool_definitions=self.tools.definitions,
                    execute_tool=self.tools.execute,
                    client_context=client_context,
                )
            except LLMProviderError:
                if self.settings.tool_mode != "auto":
                    raise
                grounded = self._select_grounding(question)
                result = self.llm.chat_with_context(
                    question,
                    history,
                    grounded,
                    client_context,
                )

        evidence, limitations, viewer_action = self._collect_support(
            result.get("tool_results", [])
        )
        answer = str(result.get("answer", "")).strip()

        with self._lock:
            updated = [
                *history,
                {"role": "user", "content": question},
                {"role": "assistant", "content": answer},
            ]
            self.histories[conversation_id] = updated[-20:]

        return {
            "conversation_id": conversation_id,
            "answer": answer,
            "evidence": evidence,
            "limitations": limitations,
            "tool_trace": result.get("tool_trace", []),
            "viewer_action": viewer_action,
            "mode": result.get("mode", "offline"),
            "provider_model": result.get("provider_model"),
        }

    def _offline_answer(self, question: str) -> dict[str, Any]:
        results = self._select_grounding(question)
        successful = [
            result
            for result in results
            if not result.get("error")
        ]
        if not successful:
            answer = (
                "I could not answer that from the configured DT tools. "
                "The private LLM is not configured, so general and multi-step "
                "reasoning questions are unavailable."
            )
        else:
            answer = " ".join(
                str(result.get("summary", ""))
                for result in successful
                if result.get("summary")
            )
            answer += (
                " The private LLM is not configured, so this is a direct "
                "deterministic tool result rather than an AI interpretation."
            )

        return {
            "answer": answer,
            "tool_results": results,
            "tool_trace": [
                {
                    "round": 1,
                    "tool": result.get("tool"),
                    "arguments": {},
                    "summary": result.get("summary"),
                    "error": bool(result.get("error")),
                }
                for result in results
            ],
            "mode": "offline_tools",
            "provider_model": None,
        }

    def _select_grounding(
        self,
        question: str,
    ) -> list[dict[str, Any]]:
        """Choose useful deterministic context when native tools are absent."""
        text = question.lower()
        part_match = re.search(r"\bpart\s*(\d+)\b", text)
        layer_match = re.search(r"\blayer\s*(\d+)\b", text)
        part_id = int(part_match.group(1)) if part_match else None
        layer = int(layer_match.group(1)) if layer_match else None
        dataset = self._detect_dataset(text)

        if (
            dataset == "xypt"
            and layer is not None
            and any(
                phrase in text
                for phrase in [
                    "path length",
                    "scan length",
                    "total path",
                    "total distance",
                    "distance traveled",
                    "distance travelled",
                ]
            )
        ):
            return [
                self.tools.execute(
                    "calculate_xypt_path_length",
                    {
                        "part_id": part_id,
                        "layer": layer,
                        "coordinate_system": "registered_xct",
                    },
                )
            ]

        calculation_operation = self._detect_calculation_operation(text)
        if calculation_operation:
            try:
                available_columns = self.repository.dataset_columns(dataset)
            except ValueError:
                available_columns = []
            calculation_columns = self._detect_requested_columns(
                text,
                available_columns,
            )
            calculation_columns = [
                column
                for column in calculation_columns
                if column not in {
                    "part_id",
                    "layer",
                    "part_point_index",
                    "layer_point_index",
                    "frame_index",
                    "slice_index",
                }
            ]
            if not calculation_columns:
                try:
                    calculation_columns = [
                        self.repository._resolve_metric(
                            dataset,
                            self._detect_metric(text),
                        )
                    ]
                except ValueError:
                    calculation_columns = []

            if calculation_columns:
                filters = []
                if part_id is not None and "part_id" in available_columns:
                    filters.append(
                        {
                            "column": "part_id",
                            "operator": "eq",
                            "value": part_id,
                        }
                    )
                layer_column = next(
                    (
                        column
                        for column in [
                            "layer",
                            "estimated_layer",
                            "representative_layer",
                            "slice_index",
                        ]
                        if column in available_columns
                    ),
                    None,
                )
                if layer is not None and layer_column:
                    filters.append(
                        {
                            "column": layer_column,
                            "operator": "eq",
                            "value": layer,
                        }
                    )
                return [
                    self.tools.execute(
                        "calculate_dataset_columns",
                        {
                            "dataset": dataset,
                            "columns": calculation_columns[:10],
                            "operation": calculation_operation,
                            "filters": filters,
                        },
                    )
                ]

        row_match = re.search(
            r"\b(?:data\s*)?row\s*(?:number\s*)?#?\s*(\d+)\b",
            text,
        )
        point_match = re.search(
            r"\b(?:point|frame|slice|candidate)\s*"
            r"(?:number|index)?\s*#?\s*(\d+)\b",
            text,
        )
        wants_exact_record = (
            row_match is not None
            or point_match is not None
            or any(
                phrase in text
                for phrase in [
                    "show the row",
                    "return the row",
                    "exact record",
                    "recorded value",
                    "specific point",
                    "point coordinate",
                    "point's coordinate",
                ]
            )
        )

        if wants_exact_record:
            try:
                available_columns = self.repository.dataset_columns(dataset)
            except ValueError:
                available_columns = []

            filters: list[dict[str, Any]] = []
            if part_id is not None and "part_id" in available_columns:
                filters.append(
                    {
                        "column": "part_id",
                        "operator": "eq",
                        "value": part_id,
                    }
                )
            layer_column = next(
                (
                    column
                    for column in [
                        "layer",
                        "estimated_layer",
                        "representative_layer",
                        "slice_index",
                    ]
                    if column in available_columns
                ),
                None,
            )
            if layer is not None and layer_column:
                filters.append(
                    {
                        "column": layer_column,
                        "operator": "eq",
                        "value": layer,
                    }
                )

            if point_match:
                point_value = int(point_match.group(1))
                point_column = next(
                    (
                        column
                        for column in [
                            "part_point_index",
                            "frame_index",
                            "point_index",
                            "layer_point_index",
                            "candidate_index",
                            "slice_index",
                        ]
                        if column in available_columns
                    ),
                    None,
                )
                if point_column:
                    filters.append(
                        {
                            "column": point_column,
                            "operator": "eq",
                            "value": point_value,
                        }
                    )

            requested_columns = self._detect_requested_columns(
                text,
                available_columns,
            )
            return [
                self.tools.execute(
                    "query_dataset_rows",
                    {
                        "dataset": dataset,
                        "row_number": (
                            int(row_match.group(1))
                            if row_match
                            else None
                        ),
                        "filters": filters,
                        "columns": requested_columns or None,
                        "limit": 20,
                    },
                )
            ]

        if any(
            phrase in text
            for phrase in [
                "cross modal",
                "cross-modal",
                "overlap",
                "co-locat",
                "connect xct",
                "near xct",
                "xct region",
            ]
        ):
            return [
                self.tools.execute(
                    "analyze_cross_modal_regions",
                    {
                        "part_id": part_id,
                        "require_all_three": (
                            "all three" in text
                            or "all modalities" in text
                        ),
                        "limit": 20,
                    },
                )
            ]

        if any(
            word in text
            for word in [
                "register",
                "align",
                "outside",
                "hidden",
                "coordinate system",
                "coordinate frame",
                "coordinate mapping",
                "datum",
                "accur",
            ]
        ):
            return [
                self.tools.execute(
                    "get_registration_quality",
                    {"part_id": part_id},
                )
            ]

        if any(
            word in text
            for word in [
                "geometry",
                "dimension",
                "bounds",
                "surface area",
                "volume",
                "triangle",
                "stl",
            ]
        ):
            geometry_type = "xct" if "xct" in text else "cad"
            return [
                self.tools.execute(
                    "get_geometry_info",
                    {
                        "geometry_type": geometry_type,
                        "part_id": part_id,
                    },
                )
            ]

        if any(
            phrase in text
            for phrase in [
                "what data",
                "what file",
                "package",
                "status",
                "available",
                "digital twin",
            ]
        ):
            return [self.tools.execute("get_package_overview", {})]

        metric = self._detect_metric(text)

        if any(
            phrase in text
            for phrase in ["what does", "define", "meaning", "explain"]
        ):
            return [
                self.tools.execute(
                    "explain_metric",
                    {"metric": metric},
                )
            ]

        if part_id is not None and layer is not None:
            return [
                self.tools.execute(
                    "summarize_layer",
                    {
                        "part_id": part_id,
                        "layer": layer,
                        "requested_columns": (
                            self._summary_requested_columns(text)
                        ),
                        "include_data_access": True,
                    },
                )
            ]

        if "correlat" in text or "relationship" in text:
            dataset_y = "xct" if dataset != "xct" else "melt_pool"
            metric_y = "score" if dataset_y == "xct" else "heatmap"
            return [
                self.tools.execute(
                    "analyze_relationship",
                    {
                        "dataset_x": dataset,
                        "metric_x": metric,
                        "dataset_y": dataset_y,
                        "metric_y": metric_y,
                        "part_id": part_id,
                    },
                )
            ]

        if "top" in text and "layer" in text:
            return [
                self.tools.execute(
                    "rank_layers",
                    {
                        "dataset": dataset,
                        "metric": metric,
                        "part_id": part_id,
                        "limit": 5,
                    },
                )
            ]

        if any(
            word in text
            for word in ["compare", "highest", "lowest", "most", "least"]
        ):
            return [
                self.tools.execute(
                    "compare_parts",
                    {
                        "dataset": dataset,
                        "metric": metric,
                        "statistic": "mean",
                    },
                )
            ]

        if part_id is not None:
            return [
                self.tools.execute(
                    "summarize_part",
                    {
                        "part_id": part_id,
                        "requested_columns": (
                            self._summary_requested_columns(text)
                        ),
                        "include_data_access": True,
                    },
                )
            ]

        return [
            self.tools.execute("get_package_overview", {}),
            self.tools.execute(
                "search_package_metadata",
                {"query": question},
            ),
        ]

    @staticmethod
    def _detect_dataset(text: str) -> str:
        if "cross modal" in text or "cross-modal" in text:
            return "cross_modal"
        if "xct slice summary" in text:
            return "xct_slice_summary"
        if "xct part summary" in text:
            return "xct_part_summary"
        if "layer summary" in text:
            return "layer_summary"
        if "part summary" in text:
            return "part_summary"
        if "xypt" in text or "path" in text or "machine position" in text:
            return "xypt"
        if "xct" in text or "candidate" in text or "density" in text:
            return "xct"
        return "melt_pool"

    @staticmethod
    def _detect_requested_columns(
        text: str,
        available_columns: list[str],
    ) -> list[str]:
        requested = []
        normalized_text = re.sub(r"[^a-z0-9]+", " ", text.lower())

        for column in available_columns:
            normalized_column = re.sub(
                r"[^a-z0-9]+",
                " ",
                column.lower(),
            ).strip()
            if (
                column.lower() in text.lower()
                or (
                    normalized_column
                    and normalized_column in normalized_text
                )
            ):
                requested.append(column)

        if "coordinate" in text:
            for column in [
                "part_id",
                "layer",
                "part_point_index",
                "layer_point_index",
                "frame_index",
                "slice_index",
                "registered_xct_x",
                "registered_xct_y",
                "registered_xct_z",
                "x_local",
                "y_local",
                "z_mm",
                "x_machine",
                "y_machine",
            ]:
                if column in available_columns and column not in requested:
                    requested.append(column)

        return requested

    def _summary_requested_columns(self, text: str) -> list[str] | None:
        requested: list[str] = []
        for dataset in ["melt_pool", "xypt", "xct"]:
            if dataset not in self.repository.dataset_paths:
                continue
            try:
                available = self.repository.dataset_columns(dataset)
            except ValueError:
                continue
            for column in self._detect_requested_columns(text, available):
                if column not in requested:
                    requested.append(column)
        return requested or None

    @staticmethod
    def _detect_calculation_operation(text: str) -> str | None:
        patterns = [
            ("std", ["standard deviation", "std"]),
            ("median", ["median"]),
            ("mean", ["average", "mean"]),
            ("range", ["numeric range", "value range"]),
            ("sum", ["sum", "add up", "total of"]),
            ("count", ["how many", "count"]),
            ("max", ["maximum", "max value"]),
            ("min", ["minimum", "min value"]),
        ]
        for operation, phrases in patterns:
            if any(phrase in text for phrase in phrases):
                return operation
        return None

    @staticmethod
    def _detect_metric(text: str) -> str:
        candidates = [
            "intensity",
            "spread",
            "heatmap",
            "power",
            "trigger",
            "score",
            "signal",
            "distance",
        ]
        for candidate in candidates:
            if candidate in text:
                return candidate
        return "heatmap"

    @staticmethod
    def _collect_support(
        tool_results: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[str], dict[str, Any] | None]:
        evidence: list[dict[str, Any]] = []
        limitations: list[str] = []
        viewer_action: dict[str, Any] = {}
        seen_evidence: set[tuple[str, str]] = set()

        for result in tool_results:
            for item in result.get("evidence", []) or []:
                key = (
                    str(item.get("source", "")),
                    str(item.get("description", "")),
                )
                if key not in seen_evidence:
                    evidence.append(item)
                    seen_evidence.add(key)

            for limitation in result.get("limitations", []) or []:
                if limitation and limitation not in limitations:
                    limitations.append(str(limitation))

            action = result.get("viewer_action")
            if isinstance(action, dict):
                viewer_action.update(
                    {
                        key: value
                        for key, value in action.items()
                        if value is not None
                    }
                )

        return evidence, limitations, viewer_action or None
