"""Config loading must fail fast, and say exactly what is missing.

A misconfigured run that reaches the agent surfaces later as an opaque tool
error, so these tests pin the failure to startup and pin the message to
something the user can act on.
"""

from __future__ import annotations

import pytest

from catalogpilot.config import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_GMS_URL,
    ConfigError,
    load_config,
)

REQUIRED = {
    "GOOGLE_API_KEY": "test-key",
    "DATAHUB_GMS_TOKEN": "test-token",
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Start every test from an empty environment and ignore any real .env."""
    for name in ("GOOGLE_API_KEY", "DATAHUB_GMS_TOKEN", "DATAHUB_GMS_URL", "GEMINI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    # load_dotenv() would otherwise pull in the developer's real .env and mask
    # the missing-variable cases these tests exist to check.
    monkeypatch.setattr("catalogpilot.config.load_dotenv", lambda *a, **k: False)


def test_loads_when_required_vars_present(monkeypatch):
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)

    config = load_config()

    assert config.google_api_key == "test-key"
    assert config.gms_token == "test-token"
    assert config.gemini_model == DEFAULT_GEMINI_MODEL
    assert config.gms_url == DEFAULT_GMS_URL


@pytest.mark.parametrize("missing", sorted(REQUIRED))
def test_missing_required_var_names_itself(monkeypatch, missing):
    for name, value in REQUIRED.items():
        if name != missing:
            monkeypatch.setenv(name, value)

    with pytest.raises(ConfigError) as excinfo:
        load_config()

    assert missing in str(excinfo.value)


def test_missing_key_message_says_where_to_get_one(monkeypatch):
    monkeypatch.setenv("DATAHUB_GMS_TOKEN", "test-token")

    with pytest.raises(ConfigError) as excinfo:
        load_config()

    assert "aistudio.google.com" in str(excinfo.value)


def test_missing_token_message_says_how_to_generate_one(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")

    with pytest.raises(ConfigError) as excinfo:
        load_config()

    message = str(excinfo.value)
    assert "quickstart" in message
    assert "Access Tokens" in message


def test_blank_var_is_treated_as_missing(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "   ")
    monkeypatch.setenv("DATAHUB_GMS_TOKEN", "test-token")

    with pytest.raises(ConfigError, match="GOOGLE_API_KEY"):
        load_config()


def test_gms_url_without_scheme_is_rejected(monkeypatch):
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DATAHUB_GMS_URL", "localhost:8080")

    with pytest.raises(ConfigError, match="http://"):
        load_config()


def test_trailing_slash_is_stripped_from_gms_url(monkeypatch):
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DATAHUB_GMS_URL", "http://localhost:8080/")

    assert load_config().gms_url == "http://localhost:8080"


def test_model_can_be_overridden(monkeypatch):
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-pro")

    assert load_config().gemini_model == "gemini-2.5-pro"
