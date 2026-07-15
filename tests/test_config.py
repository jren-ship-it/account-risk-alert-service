import json

import pytest

from app.config import load_settings


def test_load_settings_defaults(monkeypatch):
    for name in [
        "ARR_THRESHOLD",
        "DETAILS_BASE_URL",
        "REGION_CHANNEL_MAP",
        "SLACK_WEBHOOK_BASE_URL",
        "SLACK_WEBHOOK_URL",
        "DATABASE_URL",
        "SLACK_TIMEOUT_SECONDS",
        "SLACK_MAX_RETRIES",
        "SLACK_BACKOFF_SECONDS",
        "SLACK_MAX_BACKOFF_SECONDS",
        "SUPPORT_NOTIFICATION_DESTINATION",
    ]:
        monkeypatch.delenv(name, raising=False)

    settings = load_settings()

    assert settings.arr_threshold == 50000
    assert settings.details_base_url == "https://app.yourcompany.com/accounts"
    assert settings.region_channels == {
        "AMER": "amer-risk-alerts",
        "EMEA": "emea-risk-alerts",
        "APAC": "apac-risk-alerts",
    }
    assert settings.database_url == "sqlite:///./risk_alerts.db"
    assert settings.support_notification_destination == "support@example.test"


def test_load_settings_parses_environment(monkeypatch):
    monkeypatch.setenv("ARR_THRESHOLD", "75000")
    monkeypatch.setenv("DETAILS_BASE_URL", "https://example.test/accounts/")
    monkeypatch.setenv(
        "REGION_CHANNEL_MAP",
        json.dumps({"regions": {"NA": "north-america-risk"}}),
    )
    monkeypatch.setenv("SLACK_WEBHOOK_BASE_URL", "http://localhost:9000/slack/webhook")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.test/abc")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./custom.db")
    monkeypatch.setenv("SLACK_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("SLACK_MAX_RETRIES", "4")
    monkeypatch.setenv("SLACK_BACKOFF_SECONDS", "0.25")
    monkeypatch.setenv("SLACK_MAX_BACKOFF_SECONDS", "6")
    monkeypatch.setenv("SUPPORT_NOTIFICATION_DESTINATION", "ops@example.test")

    settings = load_settings()

    assert settings.arr_threshold == 75000
    assert settings.details_base_url == "https://example.test/accounts"
    assert settings.region_channels == {"NA": "north-america-risk"}
    assert settings.slack_webhook_base_url == "http://localhost:9000/slack/webhook"
    assert settings.slack_webhook_url == "https://hooks.slack.test/abc"
    assert settings.database_url == "sqlite:///./custom.db"
    assert settings.slack_timeout_seconds == 2.5
    assert settings.slack_max_retries == 4
    assert settings.slack_backoff_seconds == 0.25
    assert settings.slack_max_backoff_seconds == 6
    assert settings.support_notification_destination == "ops@example.test"


def test_region_channel_map_rejects_default_channel(monkeypatch):
    monkeypatch.setenv(
        "REGION_CHANNEL_MAP",
        json.dumps({"default": "risk-alerts", "regions": {"AMER": "amer-risk-alerts"}}),
    )

    with pytest.raises(ValueError, match="default channel"):
        load_settings()
