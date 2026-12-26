"""Environment-driven configuration and the embedding-space fingerprint contract."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

from app.constants import CHUNKER_VERSION

PROBE_TEXT = "课程知识库向量空间探针"  # fixed short text; probe is a REAL model call


class ConfigError(RuntimeError):
    """Missing/invalid configuration; must be reported as a blocker, never worked around."""


def compute_space_id(*, provider: str, model: str, model_version: str, dim: int,
                     base_url_id: str, normalize_mode: str, pooling_mode: str) -> str:
    """sha256 fingerprint of everything that defines a comparable vector space."""
    parts = [provider, model, model_version, str(dim), base_url_id, normalize_mode, pooling_mode]
    normalized = "|".join(p.strip().lower() for p in parts)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def _int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name, str(default))
    if not raw.isdigit() or int(raw) < minimum:
        raise ConfigError(f"{name} must be an integer >= {minimum}")
    return int(raw)


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is required")
    return value


def _float(name: str, default: float, *, minimum: float = 0.0, maximum: float = 2.0) -> float:
    raw = os.environ.get(name, str(default))
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "true" if default else "false").strip().lower()
    if raw not in ("true", "false", "1", "0", "yes", "no"):
        raise ConfigError(f"{name} must be a boolean")
    return raw in ("true", "1", "yes")


@dataclass(frozen=True)
class Settings:
    database_url: str
    embedding_provider: str
    embedding_base_url: str
    embedding_base_url_id: str
    embedding_model: str
    embedding_model_version: str
    embedding_dim: int
    embedding_api_key: str
    normalize_mode: str
    pooling_mode: str
    embedding_timeout_seconds: int
    embedding_batch_size: int
    embedding_max_retries: int
    chunk_size: int
    chunk_overlap: int
    chunker_version: str
    top_k: int
    lease_ttl_seconds: int
    lease_renew_interval_seconds: int
    max_attempts: int
    ingest_dir: str
    doc_storage_dir: str
    turn_lease_ttl_seconds: int
    generation_timeout_seconds: int
    turn_lease_renew_interval_seconds: int
    # ---- Gate 2 generation side (§4.3 Provider 合同 / §5.2 提示词留痕) ----
    generation_provider: str = ""
    generation_base_url: str = ""
    generation_base_url_id: str = ""
    generation_model: str = ""
    generation_model_version: str = ""
    generation_api_key: str = ""
    generation_max_tokens: int = 800
    generation_temperature: float = 0.0
    generation_max_retries: int = 2
    prompt_version: str = "grounded-v3"
    recent_messages: int = 6
    max_question_chars: int = 2000
    # Explicit, non-silent opt-in for providers that do not return a model identity.
    allow_unverified_identity: bool = False

    @property
    def space_id(self) -> str:
        return compute_space_id(
            provider=self.embedding_provider,
            model=self.embedding_model,
            model_version=self.embedding_model_version,
            dim=self.embedding_dim,
            base_url_id=self.embedding_base_url_id,
            normalize_mode=self.normalize_mode,
            pooling_mode=self.pooling_mode,
        )

    def identity_matches(self, observed: str | None) -> bool:
        """An observed model identity must equal one of the configured model names."""
        if not observed:
            return False
        value = observed.strip().lower()
        return value in (self.embedding_model.strip().lower(),
                         self.embedding_model_version.strip().lower())

    @classmethod
    def from_env(cls) -> "Settings":
        obj = cls(
            database_url=_required("DATABASE_URL"),
            embedding_provider=_required("EMBEDDING_PROVIDER"),
            embedding_base_url=_required("EMBEDDING_BASE_URL"),
            embedding_base_url_id=_required("EMBEDDING_BASE_URL_ID"),
            embedding_model=_required("EMBEDDING_MODEL"),
            embedding_model_version=_required("EMBEDDING_MODEL_VERSION"),
            embedding_dim=_int("EMBEDDING_DIM", 0, minimum=1),
            embedding_api_key=os.environ.get("EMBEDDING_API_KEY", "").strip(),
            normalize_mode=os.environ.get("EMBEDDING_NORMALIZE_MODE", "none"),
            pooling_mode=os.environ.get("EMBEDDING_POOLING_MODE", "provider_default"),
            embedding_timeout_seconds=_int("EMBEDDING_TIMEOUT_SECONDS", 60),
            embedding_batch_size=_int("EMBEDDING_BATCH_SIZE", 16),
            embedding_max_retries=_int("EMBEDDING_MAX_RETRIES", 3, minimum=0),
            chunk_size=_int("CHUNK_SIZE", 800),
            chunk_overlap=_int("CHUNK_OVERLAP", 120, minimum=0),
            chunker_version=os.environ.get("CHUNKER_VERSION", CHUNKER_VERSION),
            top_k=_int("TOP_K", 5),
            lease_ttl_seconds=_int("LEASE_TTL_SECONDS", 900),
            lease_renew_interval_seconds=_int("LEASE_RENEW_INTERVAL_SECONDS", 120),
            max_attempts=_int("MAX_ATTEMPTS", 3),
            ingest_dir=os.environ.get("INGEST_DIR", "/data/ingest"),
            doc_storage_dir=os.environ.get("DOC_STORAGE_DIR", "/data/storage"),
            turn_lease_ttl_seconds=_int("TURN_LEASE_TTL_SECONDS", 120),
            generation_timeout_seconds=_int("GENERATION_TIMEOUT_SECONDS", 90),
            turn_lease_renew_interval_seconds=_int("TURN_LEASE_RENEW_INTERVAL_SECONDS", 30),
            allow_unverified_identity=_bool("EMBEDDING_ALLOW_UNVERIFIED_IDENTITY", False),
            generation_provider=os.environ.get("GENERATION_PROVIDER", "").strip(),
            generation_base_url=os.environ.get("GENERATION_BASE_URL", "").strip(),
            generation_base_url_id=os.environ.get("GENERATION_BASE_URL_ID", "").strip(),
            generation_model=os.environ.get("GENERATION_MODEL", "").strip(),
            generation_model_version=os.environ.get("GENERATION_MODEL_VERSION", "").strip(),
            generation_api_key=os.environ.get("GENERATION_API_KEY", "").strip(),
            generation_max_tokens=_int("GENERATION_MAX_TOKENS", 800),
            generation_temperature=_float("GENERATION_TEMPERATURE", 0.0),
            generation_max_retries=_int("GENERATION_MAX_RETRIES", 2, minimum=0),
            prompt_version=os.environ.get("PROMPT_VERSION", "grounded-v3").strip(),
            recent_messages=_int("RECENT_MESSAGES", 6),
            max_question_chars=_int("MAX_QUESTION_CHARS", 2000),
        )
        obj.validate_ingest_contract()
        return obj

    def validate_ingest_contract(self) -> None:
        """Reject illegal chunking/lease relations at startup (Gate 1 review P0-2)."""
        if self.chunk_overlap >= self.chunk_size:
            raise ConfigError("CHUNK_OVERLAP must be < CHUNK_SIZE")
        if not self.chunker_version.strip():
            raise ConfigError("CHUNKER_VERSION must not be empty")
        if self.lease_renew_interval_seconds >= self.lease_ttl_seconds:
            raise ConfigError("LEASE_RENEW_INTERVAL_SECONDS must be < LEASE_TTL_SECONDS")
        if self.max_attempts < 1 or self.embedding_batch_size < 1:
            raise ConfigError("MAX_ATTEMPTS and EMBEDDING_BATCH_SIZE must be >= 1")
        if self.embedding_timeout_seconds > self.lease_ttl_seconds:
            raise ConfigError("EMBEDDING_TIMEOUT_SECONDS must be <= LEASE_TTL_SECONDS")

    def validate_turn_lease_contract(self) -> None:
        """Gate 1 clarification: generation timeout + margin must stay inside the turn lease."""
        # Hard timeout + one renewal margin must fit inside the lease; /chat also
        # heartbeat-renews every TURN_LEASE_RENEW_INTERVAL_SECONDS (Gate 2 contract).
        if self.generation_timeout_seconds + self.turn_lease_renew_interval_seconds > self.turn_lease_ttl_seconds:
            raise ConfigError(
                "TURN_LEASE_TTL_SECONDS must be >= GENERATION_TIMEOUT_SECONDS + "
                "TURN_LEASE_RENEW_INTERVAL_SECONDS"
            )

    def worst_case_generation_seconds(self) -> int:
        """Upper bound of one /chat generation path, including retries/backoff.

        Used by the Gate 2 P0-B tests to prove a single lease CANNOT cover the
        worst case and heartbeat renewal is therefore mandatory:
        (max_retries+1) * generation_timeout + backoff + embedding_timeout.
        """
        backoff = sum(min(2 ** attempt, 8)
                      for attempt in range(max(0, self.generation_max_retries)))
        return ((self.generation_max_retries + 1) * self.generation_timeout_seconds
                + backoff + self.embedding_timeout_seconds)

    def validate_generation_contract(self) -> None:
        """Generation-side blocker checks; only chat commands call this (§4.3, §5.2)."""
        for name, value in (
            ("GENERATION_PROVIDER", self.generation_provider),
            ("GENERATION_BASE_URL", self.generation_base_url),
            ("GENERATION_BASE_URL_ID", self.generation_base_url_id),
            ("GENERATION_MODEL", self.generation_model),
            ("GENERATION_MODEL_VERSION", self.generation_model_version),
            ("GENERATION_API_KEY", self.generation_api_key),
            ("PROMPT_VERSION", self.prompt_version),
        ):
            if not value:
                raise ConfigError(f"{name} is required for generation; report the blocker, never fake a model")
        if self.generation_provider != "openai_compatible":
            raise ConfigError(f"Unknown GENERATION_PROVIDER: {self.generation_provider}")
        if self.generation_timeout_seconds > self.turn_lease_ttl_seconds:
            raise ConfigError("GENERATION_TIMEOUT_SECONDS must be <= TURN_LEASE_TTL_SECONDS")
        if self.recent_messages < 1 or self.max_question_chars < 1:
            raise ConfigError("RECENT_MESSAGES and MAX_QUESTION_CHARS must be >= 1")

    def generation_identity_matches(self, observed: str | None) -> bool:
        """Chat response model must equal one of the configured model names (P0-3 analogue)."""
        if not observed:
            return False
        value = observed.strip().lower()
        return value in (self.generation_model.strip().lower(),
                         self.generation_model_version.strip().lower())

    def validate(self) -> None:
        self.validate_ingest_contract()
        self.validate_turn_lease_contract()

    def public_dict(self) -> dict:
        """For logs/evidence: never includes a key."""
        return {
            "provider": self.embedding_provider,
            "model": self.embedding_model,
            "model_version": self.embedding_model_version,
            "dim": self.embedding_dim,
            "base_url_id": self.embedding_base_url_id,
            "space_id": self.space_id,
            "chunker_version": self.chunker_version,
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "model_identity_verification": "independent" if not self.allow_unverified_identity else "opt-in-degraded",
            "generation_provider": self.generation_provider,
            "generation_model": self.generation_model,
            "generation_model_version": self.generation_model_version,
            "generation_base_url_id": self.generation_base_url_id,
            "prompt_version": self.prompt_version,
            "top_k": self.top_k,
        }
