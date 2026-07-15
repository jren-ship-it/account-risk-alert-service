from datetime import date, datetime

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.db import AlertOutcome, create_db_engine, create_session_factory, init_database


def test_database_initialization_creates_required_tables(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'risk_alerts.db'}")

    init_database(engine)

    inspector = inspect(engine)
    assert set(inspector.get_table_names()) == {"alert_outcomes", "runs"}


def test_alert_outcome_uniqueness_constraint(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'risk_alerts.db'}")
    init_database(engine)
    SessionLocal = create_session_factory(engine)
    now = datetime.utcnow()

    first = AlertOutcome(
        run_id="run-1",
        account_id="acct-1",
        account_name="Acme",
        month=date(2026, 1, 1),
        alert_type="monthly_risk",
        account_region="AMER",
        channel="amer-risk-alerts",
        status="sent",
        created_at=now,
        updated_at=now,
    )
    duplicate = AlertOutcome(
        run_id="run-2",
        account_id="acct-1",
        account_name="Acme",
        month=date(2026, 1, 1),
        alert_type="monthly_risk",
        account_region="AMER",
        channel="amer-risk-alerts",
        status="sent",
        created_at=now,
        updated_at=now,
    )

    with SessionLocal() as session:
        session.add(first)
        session.commit()
        session.add(duplicate)

        with pytest.raises(IntegrityError):
            session.commit()
