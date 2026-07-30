"""FastAPI entry point for the AM Digital Twin AI query service."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .assistant_service import DTAssistantService
from .config import load_settings
from .llm_client import LLMProviderError


settings = load_settings()
assistant_service = DTAssistantService(settings)

app = FastAPI(
    title="AM Digital Twin Query API",
    version="1.0.0",
    description=(
        "Private read-only tool service and LLM orchestration layer for the "
        "AM Digital Twin Explorer."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    conversation_id: str | None = Field(default=None, max_length=200)
    client_context: dict[str, Any] = Field(default_factory=dict)


class ToolRunRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


@app.get("/")
def root() -> dict[str, Any]:
    return {
        "service": "AM Digital Twin Query API",
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
def health() -> dict[str, Any]:
    return assistant_service.health()


@app.get("/api/package")
def package_overview() -> dict[str, Any]:
    try:
        return assistant_service.repository.package_overview()
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/tools")
def list_tools() -> dict[str, Any]:
    return {
        "tools": assistant_service.tools.definitions,
        "available_datasets": (
            assistant_service.repository.available_datasets()
        ),
    }


@app.post("/api/tools/run")
def run_tool(request: ToolRunRequest) -> dict[str, Any]:
    return assistant_service.tools.execute(
        request.name,
        request.arguments,
    )


@app.post("/api/chat")
def chat(request: ChatRequest) -> dict[str, Any]:
    try:
        return assistant_service.ask(
            question=request.question,
            conversation_id=request.conversation_id,
            client_context=request.client_context,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except LLMProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/conversations/{conversation_id}/clear")
def clear_conversation(conversation_id: str) -> dict[str, Any]:
    assistant_service.clear_conversation(conversation_id)
    return {"cleared": True, "conversation_id": conversation_id}
