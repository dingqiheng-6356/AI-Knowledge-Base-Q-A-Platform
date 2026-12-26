"""Provider contract. Implementations must call a real embedding model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.config import PROBE_TEXT, compute_space_id


class ProviderError(RuntimeError):
    """Real provider failed or is not configured. Report as blocker; never fake vectors."""


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    # Config-declared identity (NOT proof of what the API actually ran).
    provider: str
    model: str
    model_version: str
    base_url_id: str
    normalize_mode: str
    pooling_mode: str
    latency_ms: float
    # Identity OBSERVED in the real API response. None => not independently verified.
    response_model: str | None = None
    metadata: dict = field(default_factory=dict)

    @property
    def measured_dim(self) -> int:
        return len(self.vectors[0]) if self.vectors else 0

    @property
    def identity_verified(self) -> bool:
        """True only when the observed response model equals the configured model."""
        return bool(self.response_model) and (
            self.response_model.strip().lower() in
            (self.model.strip().lower(), self.model_version.strip().lower())
        )

    @property
    def space_id(self) -> str:
        """Fingerprint built from the OBSERVED model and the MEASURED dimension.

        Every other component still comes from configuration (the API cannot
        report them). None of the identity fields are silently copied from the
        configuration and then compared to themselves.
        """
        return compute_space_id(
            provider=self.provider,
            model=self.response_model or self.model,
            model_version=self.model_version,
            dim=self.measured_dim,
            base_url_id=self.base_url_id,
            normalize_mode=self.normalize_mode,
            pooling_mode=self.pooling_mode,
        )

    @property
    def observed_space_id(self) -> str | None:
        """None when the API did not expose a model identity (no claim possible)."""
        return self.space_id if self.identity_verified else None


class EmbeddingProvider(ABC):
    """No random/hash/test-double implementations are permitted (RAG red line)."""

    @abstractmethod
    def embed(self, texts: list[str]) -> EmbeddingResult:
        """Call the real model; return vectors plus measured dimension and identity."""

    def probe(self) -> EmbeddingResult:
        """Real short-text call used at startup to verify dimension and fingerprint."""
        return self.embed([PROBE_TEXT])
