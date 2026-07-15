import json
import os
from dataclasses import dataclass
from typing import Any


DEFAULT_REGION_CHANNEL_MAP = {
    "regions": {
        "AMER": "amer-risk-alerts",
        "EMEA": "emea-risk-alerts",
        "APAC": "apac-risk-alerts",
    }
}


@dataclass(frozen=True)
class Settings:
    arr_threshold: int
    details_base_url: str
    region_channel_map: dict[str, dict[str, str]]
    slack_webhook_base_url: str | None
    slack_webhook_url: str | None
    database_url: str
    slack_timeout_seconds: float
    slack_max_retries: int
    slack_backoff_seconds: float
    slack_max_backoff_seconds: float
    support_notification_destination: str

    @property
    def region_channels(self) -> dict[str, str]:
        return self.region_channel_map["regions"]


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value)


def _get_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return float(value)


def _parse_region_channel_map(raw: str | None) -> dict[str, dict[str, str]]:
    data: Any = DEFAULT_REGION_CHANNEL_MAP if not raw else json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("REGION_CHANNEL_MAP must be a JSON object")
    if "default" in data:
        raise ValueError("REGION_CHANNEL_MAP must not define a default channel")

    regions = data.get("regions")
    if not isinstance(regions, dict) or not regions:
        raise ValueError('REGION_CHANNEL_MAP must have a non-empty "regions" object')

    normalized: dict[str, str] = {}
    for region, channel in regions.items():
        if not isinstance(region, str) or not region.strip():
            raise ValueError("REGION_CHANNEL_MAP region keys must be non-empty strings")
        if not isinstance(channel, str) or not channel.strip():
            raise ValueError("REGION_CHANNEL_MAP channels must be non-empty strings")
        normalized[region] = channel

    return {"regions": normalized}


def load_settings() -> Settings:
    return Settings(
        arr_threshold=_get_int("ARR_THRESHOLD", 50000),
        details_base_url=os.getenv(
            "DETAILS_BASE_URL", "https://app.yourcompany.com/accounts"
        ).rstrip("/"),
        region_channel_map=_parse_region_channel_map(os.getenv("REGION_CHANNEL_MAP")),
        slack_webhook_base_url=os.getenv("SLACK_WEBHOOK_BASE_URL") or None,
        slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL") or None,
        database_url=os.getenv("DATABASE_URL", "sqlite:///./risk_alerts.db"),
        slack_timeout_seconds=_get_float("SLACK_TIMEOUT_SECONDS", 5.0),
        slack_max_retries=_get_int("SLACK_MAX_RETRIES", 3),
        slack_backoff_seconds=_get_float("SLACK_BACKOFF_SECONDS", 0.5),
        slack_max_backoff_seconds=_get_float("SLACK_MAX_BACKOFF_SECONDS", 10.0),
        support_notification_destination=os.getenv(
            "SUPPORT_NOTIFICATION_DESTINATION", "support@example.test"
        ),
    )
