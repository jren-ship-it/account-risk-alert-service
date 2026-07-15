from dataclasses import dataclass
from datetime import date
from typing import Iterable


AT_RISK_STATUS = "At Risk"


@dataclass(frozen=True)
class RiskAlert:
    account_id: str
    account_name: str
    account_region: str | None
    month: date
    arr: int
    renewal_date: date | None
    account_owner: str | None
    duration_months: int
    risk_start_month: date


def select_risk_alerts(
    target_month_rows: Iterable[dict],
    history_rows: Iterable[dict],
    arr_threshold: int,
) -> list[RiskAlert]:
    history_index = _index_by_account_month(history_rows)
    risk_alerts: list[RiskAlert] = []

    for row in target_month_rows:
        if row["status"] != AT_RISK_STATUS:
            continue

        arr = row.get("arr") or 0
        if arr < arr_threshold:
            continue

        duration_months, risk_start_month = calculate_risk_duration(row, history_index)
        risk_alerts.append(
            RiskAlert(
                account_id=row["account_id"],
                account_name=row["account_name"],
                account_region=row.get("account_region"),
                month=row["month"],
                arr=arr,
                renewal_date=row.get("renewal_date"),
                account_owner=row.get("account_owner"),
                duration_months=duration_months,
                risk_start_month=risk_start_month,
            )
        )

    return risk_alerts


def calculate_risk_duration(
    target_row: dict,
    history_index: dict[tuple[str, date], dict],
) -> tuple[int, date]:
    duration_months = 1
    risk_start_month = target_row["month"]
    account_id = target_row["account_id"]
    current_month = _previous_month(target_row["month"])

    while True:
        row = history_index.get((account_id, current_month))
        if row is None or row["status"] != AT_RISK_STATUS:
            break

        duration_months += 1
        risk_start_month = current_month
        current_month = _previous_month(current_month)

    return duration_months, risk_start_month


def format_slack_alert(risk_alert: RiskAlert, details_base_url: str) -> str:
    month_word = "month" if risk_alert.duration_months == 1 else "months"
    renewal_date = (
        risk_alert.renewal_date.isoformat() if risk_alert.renewal_date else "Unknown"
    )
    lines = [
        f"🚩 At Risk: {risk_alert.account_name} ({risk_alert.account_id})",
        f"Region: {risk_alert.account_region or 'Unknown'}",
        (
            f"At Risk for: {risk_alert.duration_months} {month_word} "
            f"(since {risk_alert.risk_start_month.isoformat()})"
        ),
        f"ARR: {risk_alert.arr}",
        f"Renewal date: {renewal_date}",
    ]

    if risk_alert.account_owner:
        lines.append(f"Owner: {risk_alert.account_owner}")

    lines.append(
        f"Details URL: {details_base_url.rstrip('/')}/{risk_alert.account_id}"
    )
    return "\n".join(lines)


def _index_by_account_month(rows: Iterable[dict]) -> dict[tuple[str, date], dict]:
    return {(row["account_id"], row["month"]): row for row in rows}


def _previous_month(value: date) -> date:
    if value.month == 1:
        return date(value.year - 1, 12, 1)
    return date(value.year, value.month - 1, 1)
