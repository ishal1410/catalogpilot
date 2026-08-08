"""Environment configuration for CatalogPilot.

Everything CatalogPilot needs is free: a Gemini API key from AI Studio (no
billing account) and a local DataHub Core instance from `datahub docker
quickstart`. This module loads those settings and fails fast with a message
that names the missing variable, so a misconfigured run never reaches the
agent and surfaces as a confusing tool error later.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GMS_URL = "http://localhost:8080"

# Where to point the user when a variable is missing. Keyed by variable name so
# the error message can be actionable rather than generic.
_HINTS = {
    "GOOGLE_API_KEY": (
        "Get a free Gemini API key at https://aistudio.google.com/apikey "
        "(no credit card required), then put it in .env as GOOGLE_API_KEY=..."
    ),
    "DATAHUB_GMS_TOKEN": (
        "Start DataHub with `datahub docker quickstart`, open "
        "http://localhost:9002 (datahub/datahub), then Settings -> Access "
        "Tokens -> Generate new token, and put it in .env as "
        "DATAHUB_GMS_TOKEN=..."
    ),
}


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or unusable."""


@dataclass(frozen=True)
class Config:
    """Validated settings for one CatalogPilot run."""

    google_api_key: str
    gemini_model: str
    gms_url: str
    gms_token: str


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        hint = _HINTS.get(name, f"Set {name} in your .env file.")
        raise ConfigError(f"{name} is not set. {hint}")
    return value


def load_config() -> Config:
    """Read and validate configuration from .env / the environment.

    Raises:
        ConfigError: naming the first missing variable and how to obtain it.
    """
    load_dotenv()

    gms_url = os.environ.get("DATAHUB_GMS_URL", "").strip() or DEFAULT_GMS_URL
    if not gms_url.startswith(("http://", "https://")):
        raise ConfigError(
            f"DATAHUB_GMS_URL must start with http:// or https:// (got {gms_url!r}). "
            f"For the local quickstart use {DEFAULT_GMS_URL}."
        )

    return Config(
        google_api_key=_require("GOOGLE_API_KEY"),
        gemini_model=os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL,
        gms_url=gms_url.rstrip("/"),
        gms_token=_require("DATAHUB_GMS_TOKEN"),
    )
