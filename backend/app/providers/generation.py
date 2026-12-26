"""Real OpenAI-compatible Chat Completions provider (Gate 2 generation side).

Contract from ARCHITECTURE.md §4.3: GenerationProvider.generate(messages,
prompt_version) -> text, recording provider/model/latency/errors. No test
double, hash, keyword search or canned answer is ever substituted for a real
model response.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

try:
    import httpx
except ImportError:  # structured blocker, never a fake transport
    httpx = None

from app.config import Settings
from app.providers.base import ProviderError

ERROR_GENERATION_MODEL_MISMATCH = "GENERATION_MODEL_MISMATCH"
ERROR_GENERATION_IDENTITY_UNVERIFIED = "GENERATION_MODEL_IDENTITY_UNVERIFIED"
PROBE_QUESTION = "只回复两个字：可用"


@dataclass(frozen=True)
class GenerationResult:
    text: str
    provider: str
    model: str
    model_version: str
    base_url_id: str
    prompt_version: str
    latency_ms: float
    response_model: str | None = None
    identity_verified: bool = False
    usage: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)


class GenerationProvider(ABC):
    @abstractmethod
    def generate(self, messages: list[dict], prompt_version: str) -> GenerationResult:
        """Call the real model with an OpenAI-style message list."""

    def probe(self) -> GenerationResult:
        """Real short call used for connectivity/identity confirmation."""
        return self.generate([{"role": "user", "content": PROBE_QUESTION}], "connectivity-probe")


class OpenAICompatibleChatProvider(GenerationProvider):
    def __init__(self, settings: Settings):
        settings.validate_generation_contract()
        if httpx is None:
            raise ProviderError("httpx is not installed: real generation cannot run")
        self.settings = settings
        self._headers = {
            "Authorization": f"Bearer {settings.generation_api_key}",
            "Content-Type": "application/json",
        }
        self._url = settings.generation_base_url.rstrip("/") + "/chat/completions"

    def generate(self, messages: list[dict], prompt_version: str) -> GenerationResult:
        if not messages:
            raise ProviderError("generate() requires at least one message")
        payload = {
            "model": self.settings.generation_model,
            "messages": messages,
            "temperature": self.settings.generation_temperature,
            "max_tokens": self.settings.generation_max_tokens,
            "stream": False,
        }
        last_error: Exception | None = None
        started = time.perf_counter()
        for attempt in range(self.settings.generation_max_retries + 1):
            try:
                with httpx.Client(timeout=self.settings.generation_timeout_seconds) as client:
                    response = client.post(self._url, json=payload, headers=self._headers)
                    response.raise_for_status()
                    body = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt < self.settings.generation_max_retries:
                    time.sleep(min(2 ** attempt, 8))
                continue
            # Parsing / identity checks are OUTSIDE the retry loop: a wrong model
            # or an unusable response is a hard rejection, never silently retried.
            return self._parse(body, prompt_version, (time.perf_counter() - started) * 1000)
        raise ProviderError(
            f"Generation provider failed after retries: {type(last_error).__name__}"
        )

    def _parse(self, body: dict, prompt_version: str, latency_ms: float) -> GenerationResult:
        if not isinstance(body, dict):
            raise ProviderError("Chat response is not a JSON object")
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ProviderError("Chat response has no choices")
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise ProviderError("Chat response has no message")
        text = message.get("content")
        if not isinstance(text, str) or not text.strip():
            # Thinking models may put everything into reasoning_content; that is
            # NOT an answer and must not be presented as one.
            raise ProviderError("Chat response content is empty")

        response_model = body.get("model")
        if response_model is not None and not isinstance(response_model, str):
            raise ProviderError("Chat response model field is not a string")
        if not response_model:
            raise ProviderError(
                f"{ERROR_GENERATION_IDENTITY_UNVERIFIED}: response has no verifiable model identity"
            )
        if not self.settings.generation_identity_matches(response_model):
            raise ProviderError(
                f"{ERROR_GENERATION_MODEL_MISMATCH}: response model '{response_model}' "
                f"!= configured '{self.settings.generation_model}' / "
                f"'{self.settings.generation_model_version}'"
            )
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        s = self.settings
        return GenerationResult(
            text=text.strip(), provider=s.generation_provider, model=s.generation_model,
            model_version=s.generation_model_version, base_url_id=s.generation_base_url_id,
            prompt_version=prompt_version, latency_ms=latency_ms,
            response_model=response_model, identity_verified=True, usage=usage,
            metadata={"endpoint": "/chat/completions",
                      "finish_reason": choices[0].get("finish_reason"),
                      "reasoning_content_present": bool(message.get("reasoning_content"))},
        )
