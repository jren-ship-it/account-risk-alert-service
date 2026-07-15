from app.routing import UNKNOWN_REGION, route_region


REGION_CHANNELS = {
    "AMER": "amer-risk-alerts",
    "EMEA": "emea-risk-alerts",
}


def test_known_region_routes_to_channel():
    result = route_region("AMER", REGION_CHANNELS)

    assert result.success is True
    assert result.channel == "amer-risk-alerts"
    assert result.status == "routed"
    assert result.reason is None


def test_missing_region_is_unknown_region():
    result = route_region(None, REGION_CHANNELS)

    assert result.success is False
    assert result.channel is None
    assert result.reason == UNKNOWN_REGION


def test_null_region_is_unknown_region():
    result = route_region(None, REGION_CHANNELS)

    assert result.status == "failed"
    assert result.reason == UNKNOWN_REGION


def test_blank_region_is_unknown_region():
    result = route_region("   ", REGION_CHANNELS)

    assert result.success is False
    assert result.reason == UNKNOWN_REGION
    assert result.raw_region == "   "


def test_unrecognized_region_is_unknown_region():
    result = route_region("LATAM", REGION_CHANNELS)

    assert result.success is False
    assert result.reason == UNKNOWN_REGION
    assert result.channel is None
