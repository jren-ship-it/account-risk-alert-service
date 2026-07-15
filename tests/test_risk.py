from datetime import date

from app.risk import RiskAlert, format_slack_alert, select_risk_alerts


def test_eligible_at_risk_account_is_selected():
    risk_alerts = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk", arr=50000)],
        [],
        arr_threshold=50000,
    )

    assert len(risk_alerts) == 1
    assert risk_alerts[0].account_id == "acct-1"


def test_healthy_account_is_excluded():
    risk_alerts = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "Healthy", arr=100000)],
        [],
        arr_threshold=50000,
    )

    assert risk_alerts == []


def test_account_below_arr_threshold_is_excluded():
    risk_alerts = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk", arr=49999)],
        [],
        arr_threshold=50000,
    )

    assert risk_alerts == []


def test_arr_equal_to_threshold_is_included():
    risk_alerts = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk", arr=50000)],
        [],
        arr_threshold=50000,
    )

    assert len(risk_alerts) == 1


def test_null_arr_is_treated_as_zero():
    included = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk", arr=None)],
        [],
        arr_threshold=0,
    )
    excluded = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk", arr=None)],
        [],
        arr_threshold=1,
    )

    assert included[0].arr == 0
    assert excluded == []


def test_one_month_duration_when_no_prior_history():
    risk_alert = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk")],
        [],
        arr_threshold=50000,
    )[0]

    assert risk_alert.duration_months == 1
    assert risk_alert.risk_start_month == date(2026, 1, 1)


def test_multiple_consecutive_months_duration_and_risk_start_month():
    risk_alert = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk")],
        [
            _row("acct-1", date(2025, 12, 1), "At Risk"),
            _row("acct-1", date(2025, 11, 1), "At Risk"),
        ],
        arr_threshold=50000,
    )[0]

    assert risk_alert.duration_months == 3
    assert risk_alert.risk_start_month == date(2025, 11, 1)


def test_healthy_status_resets_streak():
    risk_alert = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk")],
        [
            _row("acct-1", date(2025, 12, 1), "Healthy"),
            _row("acct-1", date(2025, 11, 1), "At Risk"),
            _row("acct-1", date(2025, 10, 1), "At Risk"),
        ],
        arr_threshold=50000,
    )[0]

    assert risk_alert.duration_months == 1
    assert risk_alert.risk_start_month == date(2026, 1, 1)


def test_spec_reset_case_for_january_after_healthy_december():
    risk_alert = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk")],
        [
            _row("acct-1", date(2025, 12, 1), "Healthy"),
            _row("acct-1", date(2025, 11, 1), "At Risk"),
            _row("acct-1", date(2025, 10, 1), "At Risk"),
        ],
        arr_threshold=50000,
    )[0]

    assert risk_alert.duration_months == 1
    assert risk_alert.risk_start_month == date(2026, 1, 1)


def test_missing_month_resets_streak():
    risk_alert = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk")],
        [_row("acct-1", date(2025, 11, 1), "At Risk")],
        arr_threshold=50000,
    )[0]

    assert risk_alert.duration_months == 1
    assert risk_alert.risk_start_month == date(2026, 1, 1)


def test_history_for_another_account_is_ignored():
    risk_alert = select_risk_alerts(
        [_row("acct-1", date(2026, 1, 1), "At Risk")],
        [
            _row("acct-2", date(2025, 12, 1), "At Risk"),
            _row("acct-2", date(2025, 11, 1), "At Risk"),
        ],
        arr_threshold=50000,
    )[0]

    assert risk_alert.duration_months == 1
    assert risk_alert.risk_start_month == date(2026, 1, 1)


def test_message_uses_unknown_for_missing_renewal_date():
    message = format_slack_alert(
        _risk_alert(renewal_date=None),
        details_base_url="https://app.example.test/accounts",
    )

    assert "Renewal date: Unknown" in message


def test_message_includes_optional_owner_when_present():
    message = format_slack_alert(
        _risk_alert(account_owner="owner@example.test"),
        details_base_url="https://app.example.test/accounts",
    )

    assert "Owner: owner@example.test" in message


def test_message_omits_owner_when_missing():
    message = format_slack_alert(
        _risk_alert(account_owner=None),
        details_base_url="https://app.example.test/accounts",
    )

    assert "Owner:" not in message


def test_message_uses_singular_month_text():
    message = format_slack_alert(
        _risk_alert(duration_months=1),
        details_base_url="https://app.example.test/accounts",
    )

    assert "At Risk for: 1 month (since 2026-01-01)" in message


def test_message_uses_plural_month_text():
    message = format_slack_alert(
        _risk_alert(duration_months=2, risk_start_month=date(2025, 12, 1)),
        details_base_url="https://app.example.test/accounts",
    )

    assert "At Risk for: 2 months (since 2025-12-01)" in message


def test_message_uses_configurable_details_url():
    message = format_slack_alert(
        _risk_alert(account_id="acct-42"),
        details_base_url="https://customer.example.test/customer/accounts/",
    )

    assert "Details URL: https://customer.example.test/customer/accounts/acct-42" in message


def _row(
    account_id,
    month,
    status,
    arr=100000,
    renewal_date=date(2026, 6, 1),
    account_owner="owner@example.test",
):
    return {
        "account_id": account_id,
        "account_name": f"Account {account_id}",
        "account_region": "AMER",
        "month": month,
        "status": status,
        "renewal_date": renewal_date,
        "account_owner": account_owner,
        "arr": arr,
    }


def _risk_alert(
    account_id="acct-1",
    renewal_date=date(2026, 6, 1),
    account_owner="owner@example.test",
    duration_months=1,
    risk_start_month=date(2026, 1, 1),
):
    return RiskAlert(
        account_id=account_id,
        account_name=f"Account {account_id}",
        account_region="AMER",
        month=date(2026, 1, 1),
        arr=100000,
        renewal_date=renewal_date,
        account_owner=account_owner,
        duration_months=duration_months,
        risk_start_month=risk_start_month,
    )
