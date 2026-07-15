import json
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import AlertOutcome, Run


ALERT_TYPE_MONTHLY_RISK = "monthly_risk"


def utc_now() -> datetime:
    return datetime.utcnow()


def create_run(
    session: Session,
    run_id: str,
    source_uri: str,
    month: date,
    dry_run: bool,
) -> Run:
    run = Run(
        run_id=run_id,
        source_uri=source_uri,
        month=month,
        dry_run=dry_run,
        status="in_progress",
        started_at=utc_now(),
        rows_scanned=0,
        duplicate_rows=0,
        eligible_alerts=0,
        alerts_sent=0,
        skipped_replay=0,
        failed_deliveries=0,
    )
    session.add(run)
    session.commit()
    return run


def finalize_run(
    session: Session,
    run_id: str,
    status: str,
    counts: dict[str, int],
    sample_alerts: list[dict[str, Any]],
    sample_errors: list[dict[str, Any]],
    error: str | None = None,
) -> None:
    run = get_run(session, run_id)
    if run is None:
        return

    run.status = status
    run.completed_at = utc_now()
    run.rows_scanned = counts.get("rows_scanned", 0)
    run.duplicate_rows = counts.get("duplicate_rows", 0)
    run.eligible_alerts = counts.get("eligible_alerts", 0)
    run.alerts_sent = counts.get("alerts_sent", 0)
    run.skipped_replay = counts.get("skipped_replay", 0)
    run.failed_deliveries = counts.get("failed_deliveries", 0)
    run.sample_alerts = json.dumps(sample_alerts, default=str)
    run.sample_errors = json.dumps(sample_errors, default=str)
    run.error = error
    session.commit()


def get_run(session: Session, run_id: str) -> Run | None:
    return session.get(Run, run_id)


def find_alert_outcome(
    session: Session,
    account_id: str,
    month: date,
    alert_type: str = ALERT_TYPE_MONTHLY_RISK,
) -> AlertOutcome | None:
    stmt = select(AlertOutcome).where(
        AlertOutcome.account_id == account_id,
        AlertOutcome.month == month,
        AlertOutcome.alert_type == alert_type,
    )
    return session.execute(stmt).scalar_one_or_none()


def save_alert_outcome(
    session: Session,
    *,
    run_id: str,
    account_id: str,
    account_name: str,
    month: date,
    account_region: str | None,
    channel: str | None,
    status: str,
    reason: str | None,
    duration_months: int,
    risk_start_month: date,
    arr: int,
    renewal_date: date | None,
    account_owner: str | None,
    sent_at: datetime | None,
    error: str | None,
    alert_type: str = ALERT_TYPE_MONTHLY_RISK,
) -> AlertOutcome:
    now = utc_now()
    outcome = find_alert_outcome(session, account_id, month, alert_type)
    if outcome is None:
        outcome = AlertOutcome(
            run_id=run_id,
            account_id=account_id,
            account_name=account_name,
            month=month,
            alert_type=alert_type,
            created_at=now,
            updated_at=now,
        )
        session.add(outcome)

    outcome.run_id = run_id
    outcome.account_name = account_name
    outcome.account_region = account_region
    outcome.channel = channel
    outcome.status = status
    outcome.reason = reason
    outcome.duration_months = duration_months
    outcome.risk_start_month = risk_start_month
    outcome.arr = arr
    outcome.renewal_date = renewal_date
    outcome.account_owner = account_owner
    outcome.sent_at = sent_at
    outcome.error = error
    outcome.updated_at = now
    session.commit()
    return outcome


def run_to_dict(run: Run) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "status": run.status,
        "source_uri": run.source_uri,
        "month": run.month.isoformat(),
        "dry_run": run.dry_run,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "counts": {
            "rows_scanned": run.rows_scanned,
            "duplicate_rows": run.duplicate_rows,
            "eligible_alerts": run.eligible_alerts,
            "alerts_sent": run.alerts_sent,
            "skipped_replay": run.skipped_replay,
            "failed_deliveries": run.failed_deliveries,
        },
        "sample_alerts": json.loads(run.sample_alerts or "[]"),
        "sample_errors": json.loads(run.sample_errors or "[]"),
        "error": run.error,
    }
