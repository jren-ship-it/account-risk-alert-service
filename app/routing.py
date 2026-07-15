from dataclasses import dataclass
from typing import Mapping


UNKNOWN_REGION = "unknown_region"


@dataclass(frozen=True)
class RoutingResult:
    success: bool
    channel: str | None
    status: str
    reason: str | None
    raw_region: str | None


def route_region(
    raw_region: str | None,
    region_channels: Mapping[str, str],
) -> RoutingResult:
    if raw_region is None:
        return _unknown(raw_region)

    region = raw_region.strip()
    if not region:
        return _unknown(raw_region)

    channel = region_channels.get(region)
    if channel is None:
        return _unknown(raw_region)

    return RoutingResult(
        success=True,
        channel=channel,
        status="routed",
        reason=None,
        raw_region=raw_region,
    )


def _unknown(raw_region: str | None) -> RoutingResult:
    return RoutingResult(
        success=False,
        channel=None,
        status="failed",
        reason=UNKNOWN_REGION,
        raw_region=raw_region,
    )
