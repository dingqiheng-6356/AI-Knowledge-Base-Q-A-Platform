"""Provider package. Only the abstract contract is imported eagerly so that
pure-logic [A] tests can run without third-party database dependencies.
Import `app.providers.registry` explicitly for real provider construction/probe.
"""

from app.providers.base import EmbeddingProvider, EmbeddingResult, ProviderError

__all__ = ["EmbeddingProvider", "EmbeddingResult", "ProviderError"]
