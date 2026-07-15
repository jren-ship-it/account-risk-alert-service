from datetime import date, datetime

import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from app.parquet_access import (
    resolve_latest_rows,
    scan_alert_history,
    scan_target_month,
)


def test_target_month_filtering_and_raw_filtered_row_count(tmp_path):
    parquet_path = _write_parquet(
        tmp_path,
        [
            _row("acct-1", date(2026, 1, 1), "At Risk"),
            _row("acct-2", date(2026, 1, 1), "Healthy"),
            _row("acct-3", date(2025, 12, 1), "At Risk"),
        ],
    )

    result = scan_target_month(parquet_path.as_uri(), date(2026, 1, 1))

    assert result.rows_scanned == 2
    assert {row["account_id"] for row in result.rows} == {"acct-1", "acct-2"}


def test_alert_account_history_filtering(tmp_path):
    parquet_path = _write_parquet(
        tmp_path,
        [
            _row("acct-1", date(2025, 11, 1), "At Risk"),
            _row("acct-1", date(2025, 12, 1), "At Risk"),
            _row("acct-1", date(2026, 1, 1), "At Risk"),
            _row("acct-2", date(2025, 12, 1), "At Risk"),
        ],
    )

    result = scan_alert_history(
        parquet_path.as_uri(),
        account_ids=["acct-1"],
        target_month=date(2026, 1, 1),
    )

    assert result.rows_scanned == 2
    assert [row["month"] for row in result.rows] == [
        date(2025, 11, 1),
        date(2025, 12, 1),
    ]
    assert {row["account_id"] for row in result.rows} == {"acct-1"}


def test_selected_columns_ignore_extra_and_fill_missing_optional_owner(tmp_path):
    parquet_path = _write_parquet(
        tmp_path,
        [_row("acct-1", date(2026, 1, 1), "At Risk", extra_field="ignored")],
        include_owner=False,
    )

    result = scan_target_month(parquet_path.as_uri(), date(2026, 1, 1))

    assert result.rows == [
        {
            "account_id": "acct-1",
            "account_name": "Account acct-1",
            "account_region": "AMER",
            "month": date(2026, 1, 1),
            "status": "At Risk",
            "renewal_date": date(2026, 6, 1),
            "arr": 100000,
            "updated_at": datetime(2026, 1, 2, 12, 0, 0),
            "account_owner": None,
        }
    ]


def test_missing_required_columns(tmp_path):
    table = pa.Table.from_pylist(
        [
            {
                "account_id": "acct-1",
                "month": date(2026, 1, 1),
            }
        ]
    )
    parquet_path = tmp_path / "missing_columns.parquet"
    pq.write_table(table, parquet_path)

    with pytest.raises(ValueError, match="Missing required Parquet columns"):
        scan_target_month(parquet_path.as_uri(), date(2026, 1, 1))


def test_latest_updated_at_duplicate_resolution_and_count():
    older = _row(
        "acct-1",
        date(2026, 1, 1),
        "Healthy",
        updated_at=datetime(2026, 1, 2, 12, 0, 0),
    )
    newer = _row(
        "acct-1",
        date(2026, 1, 1),
        "At Risk",
        updated_at=datetime(2026, 1, 3, 12, 0, 0),
    )
    other = _row("acct-2", date(2026, 1, 1), "At Risk")

    rows, duplicates_removed = resolve_latest_rows([older, newer, other])

    assert duplicates_removed == 1
    assert _by_account(rows)["acct-1"]["status"] == "At Risk"
    assert _by_account(rows)["acct-2"]["status"] == "At Risk"


def test_duplicate_resolution_ties_keep_first_row():
    timestamp = datetime(2026, 1, 2, 12, 0, 0)
    first = _row("acct-1", date(2026, 1, 1), "Healthy", updated_at=timestamp)
    second = _row("acct-1", date(2026, 1, 1), "At Risk", updated_at=timestamp)

    rows, duplicates_removed = resolve_latest_rows([first, second])

    assert duplicates_removed == 1
    assert rows == [first]


def test_duplicate_resolution_null_updated_at_is_older_than_timestamp():
    null_timestamp = _row("acct-1", date(2026, 1, 1), "Healthy", updated_at=None)
    timestamped = _row(
        "acct-1",
        date(2026, 1, 1),
        "At Risk",
        updated_at=datetime(2026, 1, 2, 12, 0, 0),
    )

    rows, duplicates_removed = resolve_latest_rows([null_timestamp, timestamped])

    assert duplicates_removed == 1
    assert rows == [timestamped]


def test_duplicate_resolution_all_null_updated_at_keeps_first_row():
    first = _row("acct-1", date(2026, 1, 1), "Healthy", updated_at=None)
    second = _row("acct-1", date(2026, 1, 1), "At Risk", updated_at=None)

    rows, duplicates_removed = resolve_latest_rows([first, second])

    assert duplicates_removed == 1
    assert rows == [first]


def _write_parquet(tmp_path, rows, include_owner=True):
    normalized = []
    for row in rows:
        record = dict(row)
        if not include_owner:
            record.pop("account_owner", None)
        normalized.append(record)

    table = pa.Table.from_pylist(normalized)
    parquet_path = tmp_path / "monthly_account_status.parquet"
    pq.write_table(table, parquet_path)
    return parquet_path


def _row(
    account_id,
    month,
    status,
    updated_at=datetime(2026, 1, 2, 12, 0, 0),
    extra_field=None,
):
    row = {
        "account_id": account_id,
        "account_name": f"Account {account_id}",
        "account_region": "AMER",
        "month": month,
        "status": status,
        "renewal_date": date(2026, 6, 1),
        "account_owner": "owner@example.test",
        "arr": 100000,
        "updated_at": updated_at,
    }
    if extra_field is not None:
        row["extra_field"] = extra_field
    return row


def _by_account(rows):
    return {row["account_id"]: row for row in rows}
