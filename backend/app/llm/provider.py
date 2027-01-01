"""Swappable LLM provider abstractions (Groq cloud and offline fixture-backed fake)."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.config import get_settings
from app.core.errors import AppError, LLMInvalidOutput
from app.services.quota import consume_llm_quota, get_active_quota_org_id

logger = logging.getLogger(__name__)

DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parents[2] / "evals" / "fixtures"

_ROLE_MARKERS: tuple[tuple[str, str], ...] = (
    ("medical scribe ai", "scribe"),
    ("clinical documentation auditor ai", "auditor"),
    ("medical billing and coding specialist ai", "billing"),
    ("clinical transcription assistant", "refiner"),
)


def detect_agent_role(system: str) -> str:
    """Infer the pipeline role ('scribe', 'auditor', 'billing', 'refiner') from system prompt."""
    lower = system.lower()
    for marker, role in _ROLE_MARKERS:
        if marker in lower:
            return role
    return "unknown"


@runtime_checkable
class LLMProvider(Protocol):
    """Minimal structured JSON completion contract for all CURA agents."""

    async def complete_json(
        self,
        system: str,
        user: str,
        *,
        model: str,
        max_tokens: int,
    ) -> dict[str, Any]:
        """Complete a system/user prompt pair and return a parsed JSON object."""
        ...


class GroqProvider:
    """Production LLM provider backed by Groq Cloud via langchain-groq."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._parser: Any = None
        self._llm_cache: dict[tuple[str, int], Any] = {}
        self.reset_usage()

    def reset_usage(self) -> None:
        """Clear accumulated token and request counters."""
        self.call_count = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.usage_by_call: list[dict[str, Any]] = []

    def snapshot_usage(self) -> dict[str, int]:
        """Return cumulative request and token usage counts."""
        return {
            "calls": self.call_count,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }

    def build_llm(
        self,
        *,
        model: str,
        max_tokens: int,
        temperature: float = 0.0,
        timeout_seconds: float | None = None,
    ) -> Any:
        """Build or reuse a ChatGroq client configured with model/temperature/timeout."""
        from langchain_groq import ChatGroq

        settings = get_settings()
        effective_key = self._api_key if self._api_key is not None else settings.GROQ_API_KEY
        effective_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else (
                self._timeout_seconds
                if self._timeout_seconds is not None
                else settings.LLM_TIMEOUT_SECONDS
            )
        )
        llm = ChatGroq(
            api_key=effective_key,
            model_name=model,
            temperature=temperature,
            max_tokens=max_tokens,
            request_timeout=effective_timeout,
        )
        self._llm_cache[(model, max_tokens)] = llm
        return llm

    def _record_usage(self, response: Any, model: str, role: str) -> None:
        self.call_count += 1
        prompt_toks = 0
        completion_toks = 0
        total_toks = 0

        usage_meta = getattr(response, "usage_metadata", None)
        if isinstance(usage_meta, dict):
            prompt_toks = int(
                usage_meta.get("input_tokens") or usage_meta.get("prompt_tokens") or 0
            )
            completion_toks = int(
                usage_meta.get("output_tokens") or usage_meta.get("completion_tokens") or 0
            )
            total_toks = int(usage_meta.get("total_tokens") or (prompt_toks + completion_toks))
        else:
            resp_meta = getattr(response, "response_metadata", None)
            if isinstance(resp_meta, dict):
                token_usage = resp_meta.get("token_usage") or resp_meta.get("usage") or {}
                if isinstance(token_usage, dict):
                    prompt_toks = int(token_usage.get("prompt_tokens") or 0)
                    completion_toks = int(token_usage.get("completion_tokens") or 0)
                    total_toks = int(
                        token_usage.get("total_tokens") or (prompt_toks + completion_toks)
                    )

        self.prompt_tokens += prompt_toks
        self.completion_tokens += completion_toks
        self.total_tokens += total_toks
        self.usage_by_call.append(
            {
                "role": role,
                "model": model,
                "prompt_tokens": prompt_toks,
                "completion_tokens": completion_toks,
                "total_tokens": total_toks,
            }
        )

    async def complete_json(
        self,
        system: str,
        user: str,
        *,
        model: str,
        max_tokens: int,
    ) -> dict[str, Any]:
        """Invoke Groq with system/user prompts and parse the JSON object response."""
        from langchain_core.messages import HumanMessage, SystemMessage
        from langchain_core.output_parsers import JsonOutputParser

        await consume_llm_quota(org_id=get_active_quota_org_id())

        llm = self._llm_cache.get((model, max_tokens))
        if llm is None:
            llm = self.build_llm(model=model, max_tokens=max_tokens)

        role = detect_agent_role(system)
        response = await llm.ainvoke([SystemMessage(content=system), HumanMessage(content=user)])
        self._record_usage(response, model=model, role=role)

        if isinstance(response, dict):
            return response

        raw_content = getattr(response, "content", response)
        if not isinstance(raw_content, str):
            raise LLMInvalidOutput("Groq response content must be a string")

        if self._parser is None:
            self._parser = JsonOutputParser()
        parsed = self._parser.parse(raw_content)
        if not isinstance(parsed, dict):
            raise LLMInvalidOutput("Groq parsed output must be a JSON object")
        return parsed


class FakeProvider:
    """Offline evaluation provider reading canned agent JSON outputs from fixture files."""

    def __init__(
        self,
        *,
        case_id: str | None = None,
        fixtures_dir: Path | str | None = None,
    ) -> None:
        self._case_id = case_id
        self._fixtures_dir = (
            Path(fixtures_dir) if fixtures_dir is not None else DEFAULT_FIXTURES_DIR
        )
        self.reset_usage()

    def set_case(self, case_id: str) -> None:
        """Bind the active evaluation case identifier used to resolve `<case_id>.json`."""
        self._case_id = case_id

    def reset_usage(self) -> None:
        """Clear accumulated request and token counters."""
        self.call_count = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.usage_by_call: list[dict[str, Any]] = []

    def snapshot_usage(self) -> dict[str, int]:
        """Return cumulative simulated request and token usage counts."""
        return {
            "calls": self.call_count,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }

    def _load_fixture(self) -> dict[str, Any]:
        if not self._case_id:
            raise LLMInvalidOutput("FakeProvider requires an active case_id")
        fixture_path = self._fixtures_dir / f"{self._case_id}.json"
        if not fixture_path.exists():
            raise FileNotFoundError(f"Missing evaluation fixture: {fixture_path}")
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise LLMInvalidOutput(f"Fixture {fixture_path} must be a JSON object")
        return data

    async def complete_json(
        self,
        system: str,
        user: str,
        *,
        model: str,
        max_tokens: int,
    ) -> dict[str, Any]:
        """Return the canned JSON payload for the inferred agent role in the active fixture."""
        fixture = self._load_fixture()
        role = detect_agent_role(system)

        usage_block = fixture.get("usage", {})
        role_usage = usage_block.get(role, {}) if isinstance(usage_block, dict) else {}
        prompt_toks = int(role_usage.get("prompt_tokens", 0)) if isinstance(role_usage, dict) else 0
        completion_toks = (
            int(role_usage.get("completion_tokens", 0)) if isinstance(role_usage, dict) else 0
        )
        total_toks = (
            int(role_usage.get("total_tokens", prompt_toks + completion_toks))
            if isinstance(role_usage, dict)
            else 0
        )

        self.call_count += 1
        self.prompt_tokens += prompt_toks
        self.completion_tokens += completion_toks
        self.total_tokens += total_toks
        self.usage_by_call.append(
            {
                "role": role,
                "model": model,
                "case_id": self._case_id,
                "prompt_tokens": prompt_toks,
                "completion_tokens": completion_toks,
                "total_tokens": total_toks,
            }
        )

        if role in fixture:
            payload = fixture[role]
            if isinstance(payload, dict) and payload.get("_raise_error"):
                raise AppError(str(payload.get("_raise_error")))
            if not isinstance(payload, dict):
                raise LLMInvalidOutput(f"Fixture role '{role}' payload must be a JSON object")
            return copy.deepcopy(payload)

        if any(r in fixture for r in ("scribe", "auditor", "billing", "refiner")):
            raise LLMInvalidOutput(
                f"Fixture '{self._case_id}' does not define payload for role '{role}'"
            )

        return copy.deepcopy(fixture)


def get_llm_provider(
    provider_name: str = "groq",
    *,
    case_id: str | None = None,
    fixtures_dir: Path | str | None = None,
) -> LLMProvider:
    """Factory returning the configured LLMProvider implementation."""
    normalized = (provider_name or "groq").strip().lower()
    if normalized == "fake":
        return FakeProvider(case_id=case_id, fixtures_dir=fixtures_dir)
    if normalized == "groq":
        return GroqProvider()
    raise ValueError(f"Unsupported LLM provider: {provider_name!r}")
