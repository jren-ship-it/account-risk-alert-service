import importlib
from dataclasses import dataclass
from datetime import date, datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.db import configure_database
from app.service import RunService
from app.slack import SlackDeliveryResult


@dataclass
class FakeSlack:
    results: list[SlackDeliveryResult]

    def __post_init__(self):
        self.calls = []

    def send(self, channel, text):
        self.calls.append({"channel": channel, "text": text})
        if self.results:
            return self.results.pop(0)
        return _delivery(True, channel)


class FakeSupportNotifier:
    def __init__(self):
        self.calls = []

    def notify_unknown_regions(self, run_id, accounts):
        self.calls.append({"run_id": run_id, "accounts": list(accounts)})


def test_preview_computes_alerts_without_slack(monkeypatch, tmp_path):
    client, slack, _support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, _mixed_rows()).as_uri()

    response = client.post(
        "/preview",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["counts"]["eligible_alerts"] == 3
    assert len(body["alerts"]) == 2
    assert len(body["routing_failures"]) == 1
    assert slack.calls == []


def test_preview_does_not_suppress_later_real_run(monkeypatch, tmp_path):
    client, slack, _support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, _single_routable_row()).as_uri()

    preview_response = client.post(
        "/preview",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )
    run_response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    assert preview_response.status_code == 200
    assert run_response.status_code == 200
    assert len(slack.calls) == 1


def test_successful_first_run(monkeypatch, tmp_path):
    client, slack, support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, _mixed_rows()).as_uri()

    response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    assert response.status_code == 200
    run = client.get(f"/runs/{response.json()['run_id']}").json()
    assert run["status"] == "succeeded"
    assert run["counts"] == {
        "rows_scanned": 10,
        "duplicate_rows": 2,
        "eligible_alerts": 3,
        "alerts_sent": 2,
        "skipped_replay": 0,
        "failed_deliveries": 1,
    }
    assert [call["channel"] for call in slack.calls] == [
        "amer-risk-alerts",
        "emea-risk-alerts",
    ]
    assert len(support.calls) == 1
    assert len(support.calls[0]["accounts"]) == 1


def test_second_identical_run_produces_skipped_replay(monkeypatch, tmp_path):
    client, slack, _support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, _single_routable_row()).as_uri()

    first = client.post("/runs", json={"source_uri": parquet_uri, "month": "2026-01-01"})
    second = client.post("/runs", json={"source_uri": parquet_uri, "month": "2026-01-01"})

    assert first.status_code == 200
    assert second.status_code == 200
    second_run = client.get(f"/runs/{second.json()['run_id']}").json()
    assert second_run["counts"]["alerts_sent"] == 0
    assert second_run["counts"]["skipped_replay"] == 1
    assert len(slack.calls) == 1


def test_sent_outcome_is_not_overwritten_by_later_unknown_region(monkeypatch, tmp_path):
    client, slack, support = _client(monkeypatch, tmp_path)
    first_uri = _write_parquet(tmp_path, _single_routable_row(), "first.parquet").as_uri()
    second_uri = _write_parquet(
        tmp_path,
        [_row("acct-1", region=None)],
        "second.parquet",
    ).as_uri()

    first = client.post("/runs", json={"source_uri": first_uri, "month": "2026-01-01"})
    second = client.post("/runs", json={"source_uri": second_uri, "month": "2026-01-01"})

    assert first.status_code == 200
    assert second.status_code == 200
    second_run = client.get(f"/runs/{second.json()['run_id']}").json()
    assert second_run["counts"]["skipped_replay"] == 1
    assert second_run["counts"]["failed_deliveries"] == 0
    assert len(slack.calls) == 1
    assert support.calls == []


def test_failed_slack_send_is_retried_on_later_run(monkeypatch, tmp_path):
    slack = FakeSlack(
        [
            _delivery(False, "amer-risk-alerts", error="boom"),
            _delivery(True, "amer-risk-alerts"),
        ]
    )
    client, slack, _support = _client(monkeypatch, tmp_path, slack=slack)
    parquet_uri = _write_parquet(tmp_path, _single_routable_row()).as_uri()

    first = client.post("/runs", json={"source_uri": parquet_uri, "month": "2026-01-01"})
    second = client.post("/runs", json={"source_uri": parquet_uri, "month": "2026-01-01"})

    first_run = client.get(f"/runs/{first.json()['run_id']}").json()
    second_run = client.get(f"/runs/{second.json()['run_id']}").json()
    assert first_run["counts"]["failed_deliveries"] == 1
    assert second_run["counts"]["alerts_sent"] == 1
    assert len(slack.calls) == 2


def test_unknown_region_produces_failed_outcome(monkeypatch, tmp_path):
    client, slack, support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, [_row("acct-1", region="LATAM")]).as_uri()

    response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    run = client.get(f"/runs/{response.json()['run_id']}").json()
    assert run["counts"]["failed_deliveries"] == 1
    assert run["sample_errors"][0]["reason"] == "unknown_region"
    assert slack.calls == []
    assert len(support.calls) == 1


def test_support_notifier_called_once_with_all_unknown_regions(monkeypatch, tmp_path):
    client, _slack, support = _client(monkeypatch, tmp_path)
    rows = [_row("acct-1", region=None), _row("acct-2", region=""), _row("acct-3", region="NOPE")]
    parquet_uri = _write_parquet(tmp_path, rows).as_uri()

    response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    assert response.status_code == 200
    assert len(support.calls) == 1
    assert [account.account_id for account in support.calls[0]["accounts"]] == [
        "acct-1",
        "acct-2",
        "acct-3",
    ]


def test_dry_run_unknown_regions_do_not_call_support_notifier(monkeypatch, tmp_path):
    client, slack, support = _client(monkeypatch, tmp_path)
    rows = [_row("acct-1", region=None), _row("acct-2", region="NOPE")]
    parquet_uri = _write_parquet(tmp_path, rows).as_uri()

    response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01", "dry_run": True},
    )

    assert response.status_code == 200
    run = client.get(f"/runs/{response.json()['run_id']}").json()
    assert run["counts"]["failed_deliveries"] == 2
    assert [error["reason"] for error in run["sample_errors"]] == [
        "unknown_region",
        "unknown_region",
    ]
    assert slack.calls == []
    assert support.calls == []


def test_one_account_failure_does_not_stop_later_accounts(monkeypatch, tmp_path):
    slack = FakeSlack(
        [
            _delivery(False, "amer-risk-alerts", error="boom"),
            _delivery(True, "emea-risk-alerts"),
        ]
    )
    client, slack, _support = _client(monkeypatch, tmp_path, slack=slack)
    rows = [_row("acct-1", region="AMER"), _row("acct-2", region="EMEA")]
    parquet_uri = _write_parquet(tmp_path, rows).as_uri()

    response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    run = client.get(f"/runs/{response.json()['run_id']}").json()
    assert run["counts"]["alerts_sent"] == 1
    assert run["counts"]["failed_deliveries"] == 1
    assert len(slack.calls) == 2


def test_dry_run_does_not_suppress_later_real_run(monkeypatch, tmp_path):
    client, slack, _support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, _single_routable_row()).as_uri()

    dry_run = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01", "dry_run": True},
    )
    real_run = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    assert dry_run.status_code == 200
    assert real_run.status_code == 200
    assert len(slack.calls) == 1
    dry_run_body = client.get(f"/runs/{dry_run.json()['run_id']}").json()
    assert dry_run_body["counts"]["alerts_sent"] == 0
    assert dry_run_body["sample_alerts"][0]["status"] == "dry_run"


def test_get_runs_returns_persisted_results(monkeypatch, tmp_path):
    client, _slack, _support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, _single_routable_row()).as_uri()

    response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )
    run_id = response.json()["run_id"]
    result = client.get(f"/runs/{run_id}")

    assert result.status_code == 200
    assert result.json()["run_id"] == run_id
    assert result.json()["status"] == "succeeded"
    assert result.json()["completed_at"] is not None


def test_missing_run_returns_404(monkeypatch, tmp_path):
    client, _slack, _support = _client(monkeypatch, tmp_path)

    response = client.get("/runs/missing")

    assert response.status_code == 404


def test_invalid_month_returns_validation_error(monkeypatch, tmp_path):
    client, _slack, _support = _client(monkeypatch, tmp_path)

    response = client.post(
        "/runs",
        json={"source_uri": "file:///tmp/nope.parquet", "month": "2026-01-02"},
    )

    assert response.status_code == 422


def test_fatal_source_error_persists_failed_run(monkeypatch, tmp_path):
    client, _slack, _support = _client(monkeypatch, tmp_path)

    response = client.post(
        "/runs",
        json={"source_uri": "file:///tmp/does-not-exist.parquet", "month": "2026-01-01"},
    )

    assert response.status_code == 500
    run_id = response.json()["detail"]["run_id"]
    run = client.get(f"/runs/{run_id}").json()
    assert run["status"] == "failed"
    assert run["error"] == "Run failed during processing"


def test_run_counts_are_correct(monkeypatch, tmp_path):
    client, _slack, _support = _client(monkeypatch, tmp_path)
    parquet_uri = _write_parquet(tmp_path, _mixed_rows()).as_uri()

    response = client.post(
        "/runs",
        json={"source_uri": parquet_uri, "month": "2026-01-01"},
    )

    counts = client.get(f"/runs/{response.json()['run_id']}").json()["counts"]
    assert counts["rows_scanned"] == 10
    assert counts["duplicate_rows"] == 2
    assert counts["eligible_alerts"] == 3
    assert counts["alerts_sent"] == 2
    assert counts["skipped_replay"] == 0
    assert counts["failed_deliveries"] == 1


def _client(monkeypatch, tmp_path, slack=None):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'risk_alerts.db'}")

    import app.main as main

    main = importlib.reload(main)
    settings = load_settings()
    _engine, session_factory = configure_database(settings)
    support = FakeSupportNotifier()
    slack = slack or FakeSlack([])
    main.app.state.run_service = RunService(
        settings,
        session_factory,
        slack_client=slack,
        support_notifier=support,
        run_id_factory=_run_id_factory(),
    )
    return TestClient(main.app), slack, support


def _run_id_factory():
    counter = {"value": 0}

    def next_id():
        counter["value"] += 1
        return f"run-{counter['value']}"

    return next_id


def _delivery(success, channel, error=None):
    return SlackDeliveryResult(
        success=success,
        status="sent" if success else "failed",
        reason=None if success else "slack_delivery_failed",
        channel=channel,
        attempt_count=1,
        http_status=200 if success else 500,
        error_message=error,
    )


def _write_parquet(tmp_path, rows, filename="monthly_account_status.parquet"):
    path = tmp_path / filename
    pq.write_table(pa.Table.from_pylist(rows), path)
    return path


def _single_routable_row():
    return [_row("acct-1", region="AMER")]


def _mixed_rows():
    return [
        _row("acct-1", region="AMER"),
        _row("acct-2", region="EMEA", status="Healthy", updated_at=datetime(2026, 1, 2, 1)),
        _row("acct-2", region="EMEA", updated_at=datetime(2026, 1, 3, 1)),
        _row("acct-3", region="AMER", status="Healthy"),
        _row("acct-4", region="AMER", arr=40000),
        _row("acct-5", region=None, arr=80000),
        _row("acct-1", month=date(2025, 12, 1), region="AMER"),
        _row("acct-2", month=date(2025, 12, 1), region="EMEA", status="Healthy"),
        _row("acct-5", month=date(2025, 12, 1), region=None, updated_at=datetime(2025, 12, 2, 1)),
        _row("acct-5", month=date(2025, 12, 1), region=None, updated_at=datetime(2025, 12, 3, 1)),
    ]


def _row(
    account_id,
    month=date(2026, 1, 1),
    status="At Risk",
    arr=100000,
    region="AMER",
    updated_at=datetime(2026, 1, 2, 12),
):
    return {
        "account_id": account_id,
        "account_name": f"Account {account_id}",
        "account_region": region,
        "month": month,
        "status": status,
        "renewal_date": date(2026, 7, 1),
        "account_owner": f"{account_id}@example.test",
        "arr": arr,
        "updated_at": updated_at,
    }
