"""Process-wide settings/engine singletons for the HTTP app.

Lazy so that unit tests can import the app without a database, and so that
uvicorn started with PYTHONPATH=backend finds the real .env at the repo root.
"""

from __future__ import annotations

import os

from app.config import Settings
from app.dotenv import load_dotenv

_settings: Settings | None = None
_engine = None


def configure(settings: Settings | None = None, engine=None) -> None:
    """Test seam: inject settings/engine; None resets to lazy real ones."""
    global _settings, _engine
    _settings, _engine = settings, engine


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        load_dotenv()
        s = Settings.from_env()
        s.validate()
        s.validate_generation_contract()
        _settings = s
    return _settings


def get_engine():
    global _engine
    if _engine is None:
        from app.db import build_engine
        _engine = build_engine(get_settings())
    return _engine


def auth_config() -> dict:
    """JWT secret/TTL/cookie policy; never returned to the client."""
    s = get_settings()
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET is required for the HTTP API")
    ttl = int(os.environ.get("JWT_TTL_SECONDS", "3600"))
    secure = os.environ.get("COOKIE_SECURE", "false").strip().lower() in ("true", "1", "yes")
    return {"secret": secret, "ttl": ttl, "secure": secure,
            "cookie_name": "session", "prompt_version": s.prompt_version}
