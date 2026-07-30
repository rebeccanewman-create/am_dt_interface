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

        if any(
            word in text
            for word in [
                "register",
                "align",
                "outside",
                "hidden",
                "coordinate",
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
        dataset = self._detect_dataset(text)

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
                    {"part_id": part_id, "layer": layer},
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
                    {"part_id": part_id},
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
        if "xypt" in text or "path" in text or "machine position" in text:
            return "xypt"
        if "xct" in text or "candidate" in text or "density" in text:
            return "xct"
        return "melt_pool"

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
