import json

from app.support import SupportNotifier, UnknownRegionAccount


class FakeLogger:
    def __init__(self):
        self.messages = []

    def info(self, message):
        self.messages.append(message)


def test_support_notifier_receives_all_accounts_in_one_call():
    logger = FakeLogger()
    notifier = SupportNotifier("support@example.test", logger=logger)

    payload = notifier.notify_unknown_regions(
        "run-1",
        [
            UnknownRegionAccount("acct-1", "Acme", None),
            UnknownRegionAccount("acct-2", "Beta", "LATAM"),
        ],
    )

    assert len(payload["accounts"]) == 2
    assert len(logger.messages) == 1


def test_support_notifier_structured_log_contents():
    logger = FakeLogger()
    notifier = SupportNotifier("ops@example.test", logger=logger)

    notifier.notify_unknown_regions(
        "run-42",
        [
            UnknownRegionAccount("acct-1", "Acme", ""),
            UnknownRegionAccount("acct-2", "Beta", "UNKNOWN"),
        ],
    )

    logged = json.loads(logger.messages[0])
    assert logged == {
        "event": "unknown_region_accounts",
        "destination": "ops@example.test",
        "run_id": "run-42",
        "accounts": [
            {
                "account_id": "acct-1",
                "account_name": "Acme",
                "raw_region": "",
            },
            {
                "account_id": "acct-2",
                "account_name": "Beta",
                "raw_region": "UNKNOWN",
            },
        ],
    }
