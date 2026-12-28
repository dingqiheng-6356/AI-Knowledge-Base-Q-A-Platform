"""Real OpenAI-compatible Chat Completions provider (Gate 2 generation side).

Contract from ARCHITECTURE.md §4.3: GenerationProvider.generate(messages,
prompt_version) -> text, recording provider/model/latency/errors. No test
double, hash, keyword search or canned answer is ever substituted for a real
model response.
"""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from contextvars import ContextVar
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

# Gate 6 TTFT experiment ONLY. A ContextVar lets the opt-in experiment header
# reach the provider WITHOUT touching any frozen RAG source file (chat.py is in
# logs/gate5_frozen_config.json's source_sha256 set). Default None => payload
# stays byte-for-byte the current production payload.
_EXPERIMENT_THINKING: ContextVar[bool | None] = ContextVar(
    "gate6_ttft_enable_thinking", default=None)


def set_experiment_thinking(value: bool | None):
    """Set the single experiment variable for this request's context."""
    return _EXPERIMENT_THINKING.set(value)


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

    def generate_stream(self, messages: list[dict], prompt_version: str):
        """Optional real streaming transport. Base provider refuses to fake it."""
        raise ProviderError("streaming generation is not supported by this provider")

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

    def generate_stream(self, messages: list[dict], prompt_version: str,
                        *, enable_thinking: bool | None = None) -> "GenerationStream":
        """Gate 6 A2: real stream:true call, exposing delta.content as an iterator.

        ``enable_thinking`` is the Gate 6 TTFT experiment's ONLY variable: the
        vendor's official hybrid-thinking switch (qwen3.8-flash defaults ON).
        None means the payload is byte-for-byte the current production payload.
        """
        if not messages:
            raise ProviderError("generate_stream() requires at least one message")
        return GenerationStream(self, messages, prompt_version,
                                enable_thinking=enable_thinking)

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


class GenerationStream:
    """Real streaming Chat Completions response (Gate 6 batch A).

    Iterating yields ONLY ``choices[0].delta.content`` as it arrives from the
    provider. ``reasoning_content`` (internal thinking) is counted but NEVER
    forwarded to a student. On exhaustion ``.result`` is the same
    GenerationResult shape as the non-streaming path, built from the exact
    concatenation of the deltas, so final citation validation and DB writes
    use identical semantics.

    No internal retry: replaying a partially forwarded stream would duplicate
    text. A failed stream raises ProviderError, and the turn stays retryable
    through the same client_request_id.
    """

    def __init__(self, provider: OpenAICompatibleChatProvider,
                 messages: list[dict], prompt_version: str,
                 *, enable_thinking: bool | None = None):
        self.provider = provider
        self.messages = messages
        self.prompt_version = prompt_version
        self.enable_thinking = (enable_thinking if enable_thinking is not None
                               else _EXPERIMENT_THINKING.get())
        self.result: GenerationResult | None = None
        self.delta_count = 0
        self.started_at: float | None = None

    def _validate_identity(self, response_model: str | None, text: str,
                           latency_ms: float, *, usage: dict,
                           reasoning_seen: bool, finish_reason: str | None) -> GenerationResult:
        s = self.provider.settings
        if not text.strip():
            # Thinking models may emit ONLY reasoning_content; never show it.
            raise ProviderError("Chat stream content is empty")
        if not response_model:
            raise ProviderError(
                f"{ERROR_GENERATION_IDENTITY_UNVERIFIED}: stream has no verifiable model identity"
            )
        if not s.generation_identity_matches(response_model):
            raise ProviderError(
                f"{ERROR_GENERATION_MODEL_MISMATCH}: stream model '{response_model}' "
                f"!= configured '{s.generation_model}' / '{s.generation_model_version}'"
            )
        return GenerationResult(
            text=text.strip(), provider=s.generation_provider, model=s.generation_model,
            model_version=s.generation_model_version, base_url_id=s.generation_base_url_id,
            prompt_version=self.prompt_version, latency_ms=latency_ms,
            response_model=response_model, identity_verified=True, usage=usage,
            metadata={"endpoint": "/chat/completions", "stream": True,
                      "delta_count": self.delta_count,
                      "finish_reason": finish_reason,
                      "reasoning_content_present": reasoning_seen,
                      "reasoning_content_forwarded": False,
                      "enable_thinking": self.enable_thinking,
                      "stream_retry_policy": "no_partial_replay"},
        )

    def __iter__(self):
        s = self.provider.settings
        payload = {
            "model": s.generation_model,
            "messages": self.messages,
            "temperature": s.generation_temperature,
            "max_tokens": s.generation_max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if self.enable_thinking is not None:
            # Official vendor extension (non-OpenAI-standard), passed as a
            # top-level HTTP body field - see "深度思考" docs for qwen3.8-flash.
            payload["enable_thinking"] = self.enable_thinking
        self.started_at = started = time.perf_counter()
        parts: list[str] = []
        response_model: str | None = None
        usage: dict = {}
        reasoning_seen = False
        finish_reason: str | None = None
        try:
            with httpx.Client(timeout=s.generation_timeout_seconds) as client:
                with client.stream("POST", self.provider._url, json=payload,
                                   headers=self.provider._headers) as response:
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            body = json.loads(raw)
                        except ValueError as exc:
                            raise ProviderError("Chat stream sent invalid SSE JSON") from exc
                        if not isinstance(body, dict):
                            raise ProviderError("Chat stream chunk is not a JSON object")
                        if isinstance(body.get("model"), str):
                            response_model = body["model"]
                        if isinstance(body.get("usage"), dict) and body["usage"]:
                            usage = body["usage"]
                        choices = body.get("choices")
                        if not isinstance(choices, list) or not choices:
                            continue
                        choice = choices[0] if isinstance(choices[0], dict) else {}
                        delta = choice.get("delta")
                        if not isinstance(delta, dict):
                            continue
                        if delta.get("reasoning_content") is not None:
                            reasoning_seen = True   # ignored, never forwarded
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            parts.append(content)
                            self.delta_count += 1
                            yield content
        except (httpx.HTTPError, OSError) as exc:
            raise ProviderError(f"GENERATION_FAILED: stream {type(exc).__name__}") from exc
        self.result = self._validate_identity(
            response_model, "".join(parts), (time.perf_counter() - started) * 1000,
            usage=usage, reasoning_seen=reasoning_seen, finish_reason=finish_reason,
        )
