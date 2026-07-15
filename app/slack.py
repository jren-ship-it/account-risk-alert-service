import random
import time
from dataclasses import dataclass
from typing import Callable, Mapping, Protocol

import requests


class ResponseLike(Protocol):
    status_code: int
    headers: Mapping[str, str]
    text: str


Transport = Callable[..., ResponseLike]
Sleeper = Callable[[float], None]
Jitter = Callable[[float], float]


@dataclass(frozen=True)
class SlackDeliveryResult:
    success: bool
    status: str
    reason: str | None
    channel: str | None
    attempt_count: int
    http_status: int | None
    error_message: str | None


@dataclass(frozen=True)
class SlackClient:
    webhook_base_url: str | None
    webhook_url: str | None
    timeout_seconds: float
    max_retries: int
    backoff_seconds: float
    max_backoff_seconds: float
    transport: Transport = requests.post
    sleeper: Sleeper = time.sleep
    jitter: Jitter = lambda delay: random.uniform(0, delay * 0.1)

    def send(
        self,
        channel: str | None,
        text: str,
    ) -> SlackDeliveryResult:
        url = self._webhook_url(channel)
        if url is None:
            return SlackDeliveryResult(
                success=False,
                status="failed",
                reason="missing_webhook_config",
                channel=channel,
                attempt_count=0,
                http_status=None,
                error_message="Slack webhook URL is not configured",
            )

        attempt = 0
        last_status: int | None = None
        last_error: str | None = None
        max_attempts = self.max_retries + 1

        while attempt < max_attempts:
            attempt += 1
            try:
                response = self.transport(
                    url,
                    json={"text": text},
                    timeout=self.timeout_seconds,
                )
            except Exception as exc:
                last_error = str(exc)
                if attempt >= max_attempts:
                    break
                self._sleep_before_retry(attempt, None)
                continue

            last_status = response.status_code
            if 200 <= response.status_code < 300:
                return SlackDeliveryResult(
                    success=True,
                    status="sent",
                    reason=None,
                    channel=channel,
                    attempt_count=attempt,
                    http_status=response.status_code,
                    error_message=None,
                )

            if not _should_retry(response.status_code) or attempt >= max_attempts:
                last_error = response.text
                break

            self._sleep_before_retry(attempt, response)

        return SlackDeliveryResult(
            success=False,
            status="failed",
            reason="slack_delivery_failed",
            channel=channel,
            attempt_count=attempt,
            http_status=last_status,
            error_message=last_error,
        )

    def _webhook_url(self, channel: str | None) -> str | None:
        if self.webhook_base_url:
            if channel is None:
                return None
            return f"{self.webhook_base_url.rstrip('/')}/{channel}"
        return self.webhook_url

    def _sleep_before_retry(
        self,
        attempt: int,
        response: ResponseLike | None,
    ) -> None:
        delay = self._retry_delay(attempt, response)
        self.sleeper(max(delay, delay + self.jitter(delay)))

    def _retry_delay(
        self,
        attempt: int,
        response: ResponseLike | None,
    ) -> float:
        retry_after = _retry_after_seconds(response)
        if retry_after is not None:
            return retry_after

        exponential_delay = self.backoff_seconds * (2 ** (attempt - 1))
        return min(exponential_delay, self.max_backoff_seconds)


def _should_retry(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500


def _retry_after_seconds(response: ResponseLike | None) -> float | None:
    if response is None or response.status_code != 429:
        return None

    raw_value = response.headers.get("Retry-After")
    if raw_value is None:
        return None

    try:
        return max(0.0, float(raw_value))
    except ValueError:
        return None
