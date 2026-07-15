from datetime import date

import pytest
from pydantic import ValidationError

from app.schemas import RunRequest


def test_run_request_accepts_first_day_of_month():
    req = RunRequest(
        source_uri="file:///tmp/monthly_account_status.parquet",
        month="2026-01-01",
    )

    assert req.month == date(2026, 1, 1)
    assert req.dry_run is False


def test_run_request_rejects_non_first_day_of_month():
    with pytest.raises(ValidationError, match="first day of a month"):
        RunRequest(
            source_uri="file:///tmp/monthly_account_status.parquet",
            month="2026-01-02",
        )
