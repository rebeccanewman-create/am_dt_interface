"""OpenAI-compatible chat-completions client with function-tool support."""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx

from .config import Settings


SYSTEM_PROMPT = """
You are the AI assistant inside the NIST AM Digital Twin Explorer.

Your job is to answer two categories of questions:
1. Questions about the loaded additive-manufacturing build, parts, layers,
   geometry, melt-pool signals, XYPT machine-position/path data, XCT
   inspection candidates, registration, provenance, and validation.
2. General additive-manufacturing or engineering questions.

For category 1, you MUST use one or more supplied tools before stating a
factual result. Never invent a value, source, file, unit, coordinate mapping,
or validation result. If a requested dataset is absent, say so.

Reasoning requirements:
- Separate measured/recorded observations from interpretations and hypotheses.
- Treat intensity and spreading as relative image-derived signals, not
  temperature or physical melt-pool dimensions.
- Treat XCT candidate points as possible low-density regions, not confirmed
  pores or defects.
- Treat correlations as associations, not causation.
- Do not predict strength, failure, porosity, or quality unless a validated
  model and required labels are explicitly present in the package.
- Registration/display eligibility is not the same as quantified positional
  uncertainty.
- Cite the relevant source paths in your prose when practical. The interface
  will also display a separate evidence list.
- Be clear, concise, and useful to a student or engineer.
- If the user asks for a recommendation, label it as a recommendation and
  explain what additional validation would be required.

Use package metadata tools for questions about coordinate systems,
transformations, methods, provenance, limitations, and data availability.
Use numeric tools for every quantitative comparison or calculation.

Retrieval policy:
- Do not use summarize_part or summarize_layer when the user requests a
  particular row, column, point, frame, slice, region, identifier, coordinate,
  or recorded value. Use get_data_source_info when the schema is unfamiliar,
  then query_dataset_rows.
- Use calculate_dataset_columns for calculations over complete filtered
  columns. Do not calculate from a short sample returned by a row-query tool.
- Use calculate_xypt_path_length for XYPT path-length questions. Do not sum
  distances in prose, and do not connect across segment breaks.
- Summary tools are for broad overviews only. They must not replace exact
  record retrieval or deterministic computation.
- Summary results include a data_access map. Treat it as a directory to the
  underlying records, not as a boundary on what can be inspected. If the
  summary does not contain the precise evidence needed to answer the question,
  call query_dataset_rows or calculate_dataset_columns in the next tool round
  using the dataset, columns, and default filters in data_access.
- Never say that data is unavailable merely because a field was omitted from
  a summary. Check data_access or get_data_source_info first.
- Access to package datasets persists throughout the conversation through the
  tools. Re-query the authoritative file for follow-up questions rather than
  relying on memory of an earlier summary.
- If a tool reports that more matching rows exist, do not imply that the
  returned page is the complete dataset.
""".strip()


class LLMProviderError(RuntimeError):
    pass


class OpenAICompatibleLLM:
    """Works with OpenAI-compatible /chat/completions providers."""

    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def configured(self) -> bool:
        return self.settings.llm_configured

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            **self.settings.extra_headers,
        }
        if self.settings.api_key:
            headers[self.settings.api_key_header] = (
                f"{self.settings.api_key_prefix}{self.settings.api_key}"
            )
        return headers

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with httpx.Client(
                timeout=self.settings.timeout_seconds,
                follow_redirects=True,
            ) as client:
                response = client.post(
                    self.settings.chat_url,
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.HTTPError as error:
            raise LLMProviderError(
                f"Could not reach the configured LLM endpoint: {error}"
            ) from error

        if response.status_code >= 400:
            body = response.text[:2000]
            raise LLMProviderError(
                f"LLM endpoint returned HTTP {response.status_code}: {body}"
            )

        try:
            data = response.json()
        except ValueError as error:
            raise LLMProviderError(
                "LLM endpoint did not return JSON."
            ) from error

        if not isinstance(data, dict) or not data.get("choices"):
            raise LLMProviderError(
                "The endpoint response is not OpenAI-compatible: "
                "missing choices[0].message."
            )
        return data

    def _base_payload(
        self,
        messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "model": self.settings.model,
            "messages": messages,
            "temperature": self.settings.temperature,
        }

    def chat_with_tools(
        self,
        question: str,
        history: list[dict[str, str]],
        tool_definitions: list[dict[str, Any]],
        execute_tool: Callable[
            [str, dict[str, Any] | str | None],
            dict[str, Any],
        ],
        client_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        context_text = json.dumps(
            client_context or {},
            ensure_ascii=False,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "system",
                "content": (
                    "Current viewer context (may be empty and is not itself "
                    f"measurement evidence): {context_text}"
                ),
            },
            *history[-12:],
            {"role": "user", "content": question},
        ]

        trace: list[dict[str, Any]] = []
        all_results: list[dict[str, Any]] = []

        for round_index in range(self.settings.max_tool_rounds):
            payload = self._base_payload(messages)
            payload.update(
                {
                    "tools": tool_definitions,
                    "tool_choice": "auto",
                }
            )
            data = self._post(payload)
            message = data["choices"][0].get("message", {})
            tool_calls = message.get("tool_calls") or []

            assistant_message: dict[str, Any] = {
                "role": "assistant",
                "content": message.get("content"),
            }
            if tool_calls:
                assistant_message["tool_calls"] = tool_calls
            messages.append(assistant_message)

            if not tool_calls:
                return {
                    "answer": message.get("content") or "No answer was returned.",
                    "tool_trace": trace,
                    "tool_results": all_results,
                    "provider_model": data.get("model", self.settings.model),
                    "mode": "native_tools",
                }

            for call in tool_calls:
                function = call.get("function", {})
                name = function.get("name", "")
                raw_arguments = function.get("arguments", "{}")
                result = execute_tool(name, raw_arguments)
                all_results.append(result)
                trace.append(
                    {
                        "round": round_index + 1,
                        "tool": name,
                        "arguments": self._parse_arguments(raw_arguments),
                        "summary": result.get("summary"),
                        "error": bool(result.get("error")),
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id"),
                        "content": json.dumps(
                            result,
                            ensure_ascii=False,
                        ),
                    }
                )

        raise LLMProviderError(
            "The model exceeded the permitted tool-call rounds."
        )

    def chat_with_context(
        self,
        question: str,
        history: list[dict[str, str]],
        grounded_results: list[dict[str, Any]],
        client_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        grounding = json.dumps(
            grounded_results,
            ensure_ascii=False,
        )
        context_text = json.dumps(
            client_context or {},
            ensure_ascii=False,
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "system",
                "content": (
                    "Native tool calling is not being used. Answer only from "
                    "the following deterministic tool results for DT-specific "
                    f"claims:\n{grounding}\n\nViewer context: {context_text}"
                ),
            },
            *history[-12:],
            {"role": "user", "content": question},
        ]
        data = self._post(self._base_payload(messages))
        message = data["choices"][0].get("message", {})
        return {
            "answer": message.get("content") or "No answer was returned.",
            "tool_trace": [
                {
                    "round": 1,
                    "tool": result.get("tool"),
                    "arguments": {},
                    "summary": result.get("summary"),
                    "error": bool(result.get("error")),
                }
                for result in grounded_results
            ],
            "tool_results": grounded_results,
            "provider_model": data.get("model", self.settings.model),
            "mode": "grounded_context",
        }

    @staticmethod
    def _parse_arguments(raw: Any) -> Any:
        if isinstance(raw, dict):
            return raw
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return raw
