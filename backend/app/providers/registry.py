"""Provider selection and startup probe (real model call + fingerprint verification)."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.config import Settings
from app.constants import (ERROR_DIM_MISMATCH, ERROR_EMBEDDING_SPACE_MISMATCH,
                           ERROR_MODEL_IDENTITY_UNVERIFIED)
from app.providers.base import EmbeddingProvider, EmbeddingResult, ProviderError
from app.providers.openai_compatible import OpenAICompatibleEmbeddingProvider
from app.sql import text


@dataclass
class ProbeReport:
    ok: bool
    code: str = "OK"
    message: str = ""
    space_id: str = ""
    measured_dim: int = 0
    details: dict = field(default_factory=dict)

    def public_dict(self) -> dict:
        return {"ok": self.ok, "code": self.code, "message": self.message,
                "space_id": self.space_id, "measured_dim": self.measured_dim, "details": self.details}


def build_provider(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider == "openai_compatible":
        return OpenAICompatibleEmbeddingProvider(settings)
    raise ProviderError(f"Unknown EMBEDDING_PROVIDER: {settings.embedding_provider}")


def build_generation_provider(settings: Settings) -> "GenerationProvider":
    """Gate 2: the real chat provider is chosen by GENERATION_PROVIDER."""
    from app.providers.generation import GenerationProvider, OpenAICompatibleChatProvider
    if settings.generation_provider == "openai_compatible":
        return OpenAICompatibleChatProvider(settings)
    raise ProviderError(f"Unknown GENERATION_PROVIDER: {settings.generation_provider}")


def verify_probe(settings: Settings, result: EmbeddingResult) -> ProbeReport:
    """Compare the OBSERVED identity/space against configuration, not config to itself."""
    common = {"provider": result.provider, "configured_model": result.model,
              "observed_model": result.response_model,
              "model_identity_verified": result.identity_verified,
              "measured_dim": result.measured_dim}
    if result.measured_dim != settings.embedding_dim:
        return ProbeReport(False, ERROR_DIM_MISMATCH,
                           "probe measured dimension differs from EMBEDDING_DIM",
                           settings.space_id, result.measured_dim, common)
    if not result.identity_verified:
        # Provider did not expose a usable model identity in the real response.
        degraded = settings.allow_unverified_identity
        return ProbeReport(
            degraded,
            "OK_IDENTITY_UNVERIFIED" if degraded else ERROR_MODEL_IDENTITY_UNVERIFIED,
            "模型身份未独立验证：服务商未返回可核对的 model 字段；"
            + ("显式 opt-in 降级通过，不构成完整指纹校验" if degraded
               else "拒绝启动，不能宣称已完成完整 embedding_space_id 校验"),
            settings.space_id, result.measured_dim,
            {**common, "observed_space_id": None,
             "full_fingerprint_verified": False})
    if result.observed_space_id != settings.space_id:
        return ProbeReport(False, ERROR_EMBEDDING_SPACE_MISMATCH,
                           "observed space_id differs from configured space_id",
                           settings.space_id, result.measured_dim,
                           {**common, "observed_space_id": result.observed_space_id,
                            "configured_space_id": settings.space_id})
    return ProbeReport(True, "OK",
                       "probe verified against a real model; model identity independently verified",
                       settings.space_id, result.measured_dim,
                       {**common, "observed_space_id": result.observed_space_id,
                        "model_version": result.model_version,
                        "base_url_id": result.base_url_id,
                        "full_fingerprint_verified": True,
                        "latency_ms": round(result.latency_ms, 2)})


def check_current_versions(settings: Settings, engine) -> ProbeReport:
    """Config changed without full rebuild -> refuse retrieval (503 contract for Gate 2)."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT id, embedding_space_id, embedding_dim FROM document_versions "
                "WHERE is_current AND status='ready'"
            )).mappings().all()
    except Exception as exc:  # DB unavailable is a blocker, not a silent pass
        return ProbeReport(False, "DB_UNAVAILABLE", f"cannot verify version fingerprints: {type(exc).__name__}",
                           settings.space_id, 0)
    for row in rows:
        if row["embedding_space_id"] != settings.space_id or row["embedding_dim"] != settings.embedding_dim:
            return ProbeReport(False, ERROR_EMBEDDING_SPACE_MISMATCH,
                               "configured space differs from ready/current versions; full rebuild required",
                               settings.space_id, settings.embedding_dim,
                               {"version_id": row["id"], "version_space_id": row["embedding_space_id"]})
    return ProbeReport(True, "OK", "ready/current versions match configured space",
                       settings.space_id, settings.embedding_dim,
                       {"current_versions": len(rows)})


def run_startup_probe(settings: Settings, engine=None) -> ProbeReport:
    """Calls the real model. Missing credentials raise ProviderError (never fake vectors)."""
    provider = build_provider(settings)
    report = verify_probe(settings, provider.probe())
    if not report.ok:
        return report
    if engine is not None:
        version_report = check_current_versions(settings, engine)
        if not version_report.ok:
            return version_report
        report.details.update(version_report.details)
    return report
