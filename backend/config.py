"""Environment-based configuration for the private DT query backend."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Load a small .env file without adding another runtime dependency."""
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_float(value: str | None, default: float) -> float:
    try:
        return float(value) if value is not None else default
    except ValueError:
        return default


def _as_int(value: str | None, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    package_dir: Path
    api_key: str
    base_url: str
    model: str
    chat_path: str
    api_key_header: str
    api_key_prefix: str
    extra_headers: dict[str, str]
    tool_mode: str
    timeout_seconds: float
    max_tool_rounds: int
    temperature: float
    allowed_origins: list[str]
    debug: bool

    @property
    def llm_configured(self) -> bool:
        return bool(self.api_key and self.base_url and self.model)

    @property
    def chat_url(self) -> str:
        return f"{self.base_url.rstrip('/')}/{self.chat_path.lstrip('/')}"


def load_settings() -> Settings:
    project_root = Path(__file__).resolve().parents[1]
    _load_dotenv(project_root / ".env")

    package_value = os.getenv("DT_PACKAGE_DIR", "").strip()
    package_dir = Path(package_value).expanduser() if package_value else project_root

    api_key = (
        os.getenv("NIST_LLM_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()

    base_url = (
        os.getenv("NIST_LLM_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip()

    model = (
        os.getenv("NIST_LLM_MODEL")
        or os.getenv("OPENAI_MODEL")
        or ""
    ).strip()

    raw_headers = os.getenv("NIST_LLM_EXTRA_HEADERS", "{}")
    try:
        extra_headers = json.loads(raw_headers)
        if not isinstance(extra_headers, dict):
            extra_headers = {}
        extra_headers = {
            str(key): str(value)
            for key, value in extra_headers.items()
        }
    except json.JSONDecodeError:
        extra_headers = {}

    raw_origins = os.getenv(
        "DT_ALLOWED_ORIGINS",
        ",".join(
            [
                "http://127.0.0.1:5500",
                "http://localhost:5500",
                "http://127.0.0.1:8000",
                "http://localhost:8000",
                "https://rebeccanewman-create.github.io",
            ]
        ),
    )

    api_key_prefix = os.getenv(
        "NIST_LLM_API_KEY_PREFIX",
        "Bearer ",
    )
    if api_key_prefix == "Bearer":
        api_key_prefix = "Bearer "

    return Settings(
        package_dir=package_dir.resolve(),
        api_key=api_key,
        base_url=base_url,
        model=model,
        chat_path=os.getenv("NIST_LLM_CHAT_PATH", "/chat/completions"),
        api_key_header=os.getenv(
            "NIST_LLM_API_KEY_HEADER",
            "Authorization",
        ),
        api_key_prefix=api_key_prefix,
        extra_headers=extra_headers,
        tool_mode=os.getenv("DT_LLM_TOOL_MODE", "auto").strip().lower(),
        timeout_seconds=_as_float(
            os.getenv("DT_LLM_TIMEOUT_SECONDS"),
            90.0,
        ),
        max_tool_rounds=_as_int(
            os.getenv("DT_LLM_MAX_TOOL_ROUNDS"),
            8,
        ),
        temperature=_as_float(
            os.getenv("DT_LLM_TEMPERATURE"),
            0.1,
        ),
        allowed_origins=[
            item.strip()
            for item in raw_origins.split(",")
            if item.strip()
        ],
        debug=_as_bool(os.getenv("DT_QUERY_DEBUG"), False),
    )
