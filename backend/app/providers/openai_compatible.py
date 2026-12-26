"""Real OpenAI-compatible embeddings provider (HTTP call to a configured endpoint)."""

from __future__ import annotations

import math
import time

try:
    import httpx
except ImportError:  # structured blocker; never substitute a fake transport
    httpx = None

from app.config import Settings
from app.constants import ERROR_MODEL_IDENTITY_MISMATCH
from app.providers.base import EmbeddingProvider, EmbeddingResult, ProviderError


class OpenAICompatibleEmbeddingProvider(EmbeddingProvider):
    def __init__(self, settings: Settings):
        if not settings.embedding_api_key:
            raise ProviderError("EMBEDDING_API_KEY is missing: real Embedding cannot run")
        if httpx is None:
            raise ProviderError("httpx is not installed: real Embedding cannot run")
        self.settings = settings
        # Never log or expose the key.
        self._headers = {
            "Authorization": f"Bearer {settings.embedding_api_key}",
            "Content-Type": "application/json",
        }
        self._url = settings.embedding_base_url.rstrip("/") + "/embeddings"

    def embed(self, texts: list[str]) -> EmbeddingResult:
        if not texts:
            raise ProviderError("embed() requires at least one text")
        payload = {"model": self.settings.embedding_model, "input": texts}
        last_error: Exception | None = None
        started = time.perf_counter()
        for attempt in range(self.settings.embedding_max_retries + 1):
            try:
                with httpx.Client(timeout=self.settings.embedding_timeout_seconds) as client:
                    response = client.post(self._url, json=payload, headers=self._headers)
                    response.raise_for_status()
                    body = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt < self.settings.embedding_max_retries:
                    time.sleep(min(2 ** attempt, 8))
                continue
            # _parse is OUTSIDE the retry loop: identity/validation failures are
            # hard rejections, never retried and never written to pgvector.
            return self._parse(body, len(texts), (time.perf_counter() - started) * 1000)
        raise ProviderError(f"Embedding provider failed after retries: {type(last_error).__name__}")

    def _parse(self, body: dict, expected: int, latency_ms: float) -> EmbeddingResult:
        """Validate a REAL response: count, order, finite values, dim, model identity."""
        if not isinstance(body, dict):
            raise ProviderError("Embedding response is not a JSON object")
        data = body.get("data")
        if not isinstance(data, list) or len(data) != expected:
            raise ProviderError("Embedding response count does not match input count")
        ordered = sorted(data, key=lambda item: item.get("index", 0) if isinstance(item, dict) else -1)
        if [item.get("index") for item in ordered] != list(range(expected)):
            raise ProviderError("Embedding response indices are missing or duplicated")

        vectors: list[list[float]] = []
        for item in ordered:
            vec = item.get("embedding")
            if not isinstance(vec, list) or not vec:
                raise ProviderError("Embedding response contains an empty vector")
            try:
                floats = [float(x) for x in vec]
            except (TypeError, ValueError) as exc:
                raise ProviderError("Embedding response contains a non-numeric value") from exc
            if not all(math.isfinite(x) for x in floats):
                raise ProviderError("Embedding response contains a non-finite value")
            vectors.append(floats)
        dims = {len(v) for v in vectors}
        if len(dims) != 1:
            raise ProviderError("Inconsistent embedding dimensions in one response")

        # --- Independent model identity check (Gate 1 review P0-3) ---
        response_model = body.get("model")
        if response_model is not None and not isinstance(response_model, str):
            raise ProviderError("Embedding response model field is not a string")
        identity_status = "not_independently_verified"
        if response_model:
            if not self.settings.identity_matches(response_model):
                raise ProviderError(
                    f"{ERROR_MODEL_IDENTITY_MISMATCH}: response model '{response_model}' "
                    f"!= configured model '{self.settings.embedding_model}' / "
                    f"'{self.settings.embedding_model_version}'"
                )
            identity_status = "verified"

        s = self.settings
        return EmbeddingResult(
            vectors=vectors,
            provider=s.embedding_provider,
            model=s.embedding_model,
            model_version=s.embedding_model_version,
            base_url_id=s.embedding_base_url_id,
            normalize_mode=s.normalize_mode,
            pooling_mode=s.pooling_mode,
            latency_ms=latency_ms,
            response_model=response_model,
            metadata={"endpoint": "/embeddings", "batch": expected,
                      "response_model": response_model,
                      "model_identity_status": identity_status},
        )
