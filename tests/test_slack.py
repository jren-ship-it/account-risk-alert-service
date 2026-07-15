from dataclasses import dataclass, field

from app.slack import SlackClient


@dataclass
class FakeResponse:
    status_code: int
    text: str = ""
    headers: dict[str, str] = field(default_factory=dict)


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, json, timeout):
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_base_url_mode_posts_to_channel_url():
    transport = FakeTransport([FakeResponse(200)])
    client = _client(webhook_base_url="http://localhost/slack/webhook", transport=transport)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is True
    assert transport.calls[0]["url"] == "http://localhost/slack/webhook/amer-risk-alerts"
    assert transport.calls[0]["json"] == {"text": "hello"}
    assert transport.calls[0]["timeout"] == 2.0


def test_direct_webhook_url_mode_posts_to_configured_url():
    transport = FakeTransport([FakeResponse(200)])
    client = _client(
        webhook_base_url=None,
        webhook_url="https://hooks.slack.test/direct",
        transport=transport,
    )

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is True
    assert transport.calls[0]["url"] == "https://hooks.slack.test/direct"


def test_base_url_takes_precedence_when_both_are_configured():
    transport = FakeTransport([FakeResponse(200)])
    client = _client(
        webhook_base_url="http://localhost/base",
        webhook_url="https://hooks.slack.test/direct",
        transport=transport,
    )

    client.send("amer-risk-alerts", "hello")

    assert transport.calls[0]["url"] == "http://localhost/base/amer-risk-alerts"


def test_successful_slack_send_result():
    transport = FakeTransport([FakeResponse(200)])
    client = _client(transport=transport)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is True
    assert result.status == "sent"
    assert result.reason is None
    assert result.channel == "amer-risk-alerts"
    assert result.attempt_count == 1
    assert result.http_status == 200
    assert result.error_message is None


def test_http_429_with_retry_after_is_retried():
    transport = FakeTransport(
        [FakeResponse(429, "rate limited", {"Retry-After": "3"}), FakeResponse(200)]
    )
    sleeps = []
    client = _client(transport=transport, sleeper=sleeps.append)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is True
    assert result.attempt_count == 2
    assert sleeps == [3.0]


def test_http_429_without_retry_after_uses_exponential_backoff():
    transport = FakeTransport([FakeResponse(429, "rate limited"), FakeResponse(200)])
    sleeps = []
    client = _client(transport=transport, sleeper=sleeps.append, backoff_seconds=0.5)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is True
    assert result.attempt_count == 2
    assert sleeps == [0.5]


def test_http_500_exponential_retry():
    transport = FakeTransport([FakeResponse(500, "oops"), FakeResponse(500, "oops"), FakeResponse(200)])
    sleeps = []
    client = _client(transport=transport, sleeper=sleeps.append, backoff_seconds=0.5)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is True
    assert result.attempt_count == 3
    assert sleeps == [0.5, 1.0]


def test_http_400_does_not_retry():
    transport = FakeTransport([FakeResponse(400, "bad request"), FakeResponse(200)])
    sleeps = []
    client = _client(transport=transport, sleeper=sleeps.append)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is False
    assert result.attempt_count == 1
    assert result.http_status == 400
    assert result.error_message == "bad request"
    assert sleeps == []
    assert len(transport.calls) == 1


def test_retry_exhaustion_returns_failure():
    transport = FakeTransport(
        [FakeResponse(500, "nope"), FakeResponse(500, "still nope"), FakeResponse(500, "done")]
    )
    sleeps = []
    client = _client(transport=transport, sleeper=sleeps.append, max_retries=2)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is False
    assert result.reason == "slack_delivery_failed"
    assert result.attempt_count == 3
    assert result.http_status == 500
    assert result.error_message == "done"
    assert len(sleeps) == 2


def test_timeout_or_transport_exception_is_retried_and_reported():
    transport = FakeTransport([TimeoutError("timed out"), TimeoutError("still timed out")])
    sleeps = []
    client = _client(transport=transport, sleeper=sleeps.append, max_retries=1)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is False
    assert result.attempt_count == 2
    assert result.http_status is None
    assert result.error_message == "still timed out"
    assert sleeps == [0.5]


def test_correct_attempt_count_after_eventual_success():
    transport = FakeTransport([FakeResponse(500), FakeResponse(429), FakeResponse(200)])
    client = _client(transport=transport, max_retries=3)

    result = client.send("amer-risk-alerts", "hello")

    assert result.attempt_count == 3


def test_missing_webhook_config_does_not_call_transport():
    transport = FakeTransport([FakeResponse(200)])
    client = _client(webhook_base_url=None, webhook_url=None, transport=transport)

    result = client.send("amer-risk-alerts", "hello")

    assert result.success is False
    assert result.reason == "missing_webhook_config"
    assert result.attempt_count == 0
    assert transport.calls == []


def test_retry_delay_caps_exponential_backoff_and_adds_jitter():
    transport = FakeTransport([FakeResponse(500), FakeResponse(200)])
    sleeps = []
    client = _client(
        transport=transport,
        sleeper=sleeps.append,
        backoff_seconds=10.0,
        max_backoff_seconds=4.0,
        jitter=lambda delay: 0.25,
    )

    client.send("amer-risk-alerts", "hello")

    assert sleeps == [4.25]


def test_retry_after_exceeding_maximum_delay_is_not_shortened():
    transport = FakeTransport(
        [FakeResponse(429, "rate limited", {"Retry-After": "30"}), FakeResponse(200)]
    )
    sleeps = []
    client = _client(
        transport=transport,
        sleeper=sleeps.append,
        max_backoff_seconds=5.0,
    )

    client.send("amer-risk-alerts", "hello")

    assert sleeps == [30.0]


def test_jitter_cannot_reduce_sleep_below_retry_after():
    transport = FakeTransport(
        [FakeResponse(429, "rate limited", {"Retry-After": "30"}), FakeResponse(200)]
    )
    sleeps = []
    client = _client(
        transport=transport,
        sleeper=sleeps.append,
        max_backoff_seconds=5.0,
        jitter=lambda delay: -10.0,
    )

    client.send("amer-risk-alerts", "hello")

    assert sleeps == [30.0]


def _client(
    webhook_base_url="http://localhost/slack/webhook",
    webhook_url=None,
    transport=None,
    sleeper=None,
    jitter=None,
    timeout_seconds=2.0,
    max_retries=2,
    backoff_seconds=0.5,
    max_backoff_seconds=5.0,
):
    return SlackClient(
        webhook_base_url=webhook_base_url,
        webhook_url=webhook_url,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        backoff_seconds=backoff_seconds,
        max_backoff_seconds=max_backoff_seconds,
        transport=transport or FakeTransport([FakeResponse(200)]),
        sleeper=sleeper or (lambda delay: None),
        jitter=jitter or (lambda delay: 0.0),
    )
