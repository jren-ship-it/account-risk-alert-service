from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds

from app.storage import resolve_uri


REQUIRED_COLUMNS = {
    "account_id",
    "account_name",
    "account_region",
    "month",
    "status",
    "renewal_date",
    "arr",
    "updated_at",
}
OPTIONAL_COLUMNS = {"account_owner"}
SCAN_COLUMNS = [
    "account_id",
    "account_name",
    "account_region",
    "month",
    "status",
    "renewal_date",
    "account_owner",
    "arr",
    "updated_at",
]


@dataclass(frozen=True)
class ParquetScanResult:
    rows: list[dict]
    rows_scanned: int


def scan_target_month(source_uri: str, target_month: date) -> ParquetScanResult:
    dataset = _open_dataset(source_uri)
    columns = _selected_columns(dataset)
    filter_expr = ds.field("month") == _date_scalar(target_month)
    return _scan_rows(dataset, columns, filter_expr)


def scan_alert_history(
    source_uri: str,
    account_ids: Iterable[str],
    target_month: date,
) -> ParquetScanResult:
    account_ids = sorted(set(account_ids))
    if not account_ids:
        return ParquetScanResult(rows=[], rows_scanned=0)

    dataset = _open_dataset(source_uri)
    columns = _selected_columns(dataset)
    filter_expr = (
        ds.field("account_id").isin(account_ids)
        & (ds.field("month") < _date_scalar(target_month))
    )
    return _scan_rows(dataset, columns, filter_expr)


def resolve_latest_rows(rows: Iterable[dict]) -> tuple[list[dict], int]:
    latest_by_key: dict[tuple[str, date], dict] = {}
    total_rows = 0

    for row in rows:
        total_rows += 1
        key = (row["account_id"], row["month"])
        current = latest_by_key.get(key)
        if current is None or _is_newer(row.get("updated_at"), current.get("updated_at")):
            latest_by_key[key] = row

    return list(latest_by_key.values()), total_rows - len(latest_by_key)


def _open_dataset(source_uri: str) -> ds.Dataset:
    resolved = resolve_uri(source_uri)
    return ds.dataset(resolved.path, filesystem=resolved.filesystem, format="parquet")


def _selected_columns(dataset: ds.Dataset) -> list[str]:
    available = set(dataset.schema.names)
    missing = REQUIRED_COLUMNS - available
    if missing:
        names = ", ".join(sorted(missing))
        raise ValueError(f"Missing required Parquet columns: {names}")

    return [column for column in SCAN_COLUMNS if column in available]


def _scan_rows(
    dataset: ds.Dataset,
    columns: list[str],
    filter_expr: ds.Expression,
    batch_size: int = 1024,
) -> ParquetScanResult:
    rows: list[dict] = []
    rows_scanned = 0
    scanner = dataset.scanner(
        columns=columns,
        filter=filter_expr,
        batch_size=batch_size,
    )

    for batch in scanner.to_batches():
        rows_scanned += batch.num_rows
        if batch.num_rows:
            rows.extend(_batch_to_rows(batch, columns))

    return ParquetScanResult(rows=rows, rows_scanned=rows_scanned)


def _batch_to_rows(batch: pa.RecordBatch, columns: list[str]) -> list[dict]:
    rows = batch.to_pylist()
    if "account_owner" not in columns:
        for row in rows:
            row["account_owner"] = None
    return rows


def _date_scalar(value: date) -> pa.Scalar:
    return pa.scalar(value, type=pa.date32())


def _is_newer(risk_alert: datetime | None, current: datetime | None) -> bool:
    # Missing updated_at is treated as older than any real timestamp. Exact ties keep
    # the first row encountered so duplicate resolution is deterministic per scan.
    if risk_alert is None:
        return False
    if current is None:
        return True
    return pc.greater(pa.scalar(risk_alert), pa.scalar(current)).as_py()
