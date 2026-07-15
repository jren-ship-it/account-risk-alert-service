import json
import logging
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class UnknownRegionAccount:
    account_id: str
    account_name: str
    raw_region: str | None


class SupportNotifier:
    """Structured logging stub; production can replace this with SES or SendGrid."""

    def __init__(
        self,
        destination: str,
        logger: logging.Logger | None = None,
    ) -> None:
        self.destination = destination
        self.logger = logger or logging.getLogger(__name__)

    def notify_unknown_regions(
        self,
        run_id: str,
        accounts: Iterable[UnknownRegionAccount],
    ) -> dict:
        payload = {
            "event": "unknown_region_accounts",
            "destination": self.destination,
            "run_id": run_id,
            "accounts": [
                {
                    "account_id": account.account_id,
                    "account_name": account.account_name,
                    "raw_region": account.raw_region,
                }
                for account in accounts
            ],
        }
        self.logger.info(json.dumps(payload, sort_keys=True))
        return payload
