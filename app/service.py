import logging
from dataclasses import asdict
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.parquet_access import (
    resolve_latest_rows,
    scan_alert_history,
    scan_target_month,
)
from app.repository import (
    ALERT_TYPE_MONTHLY_RISK,
    create_run,
    finalize_run,
    find_alert_outcome,
    get_run,
    run_to_dict,
    save_alert_outcome,
    utc_now,
)
from app.risk import RiskAlert, format_slack_alert, select_risk_alerts
from app.routing import UNKNOWN_REGION, RoutingResult, route_region
from app.slack import SlackClient, SlackDeliveryResult
from app.support import SupportNotifier, UnknownRegionAccount


SAMPLE_LIMIT = 10


class RunNotFoundError(Exception):
    pass


class RunFailedError(Exception):
    def __init__(self, run_id: str, message: str) -> None:
        self.run_id = run_id
        super().__init__(message)


class RunService:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker,
        slack_client: SlackClient | None = None,
        support_notifier: SupportNotifier | None = None,
        logger: logging.Logger | None = None,
        run_id_factory: Callable[[], str] | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.slack_client = slack_client or SlackClient(
            webhook_base_url=settings.slack_webhook_base_url,
            webhook_url=settings.slack_webhook_url,
            timeout_seconds=settings.slack_timeout_seconds,
            max_retries=settings.slack_max_retries,
            backoff_seconds=settings.slack_backoff_seconds,
            max_backoff_seconds=settings.slack_max_backoff_seconds,
        )
        self.support_notifier = support_notifier or SupportNotifier(
            settings.support_notification_destination
        )
        self.logger = logger or logging.getLogger(__name__)
        self.run_id_factory = run_id_factory or (lambda: str(uuid4()))

    def preview(self, source_uri: str, month) -> dict[str, Any]:
        computed = self._compute(source_uri, month)
        routed = [self._alert_preview(risk_alert) for risk_alert in computed["risk_alerts"]]
        routing_failures = [
            item for item in routed if item["routing"]["reason"] == UNKNOWN_REGION
        ]
        return {
            "month": month.isoformat(),
            "alerts": [item for item in routed if item["routing"]["success"]],
            "routing_failures": routing_failures,
            "counts": {
                "rows_scanned": computed["rows_scanned"],
                "duplicate_rows": computed["duplicate_rows"],
                "eligible_alerts": len(computed["risk_alerts"]),
                "routing_failures": len(routing_failures),
            },
        }

    def create_run(self, source_uri: str, month, dry_run: bool) -> str:
        run_id = self.run_id_factory()
        with self.session_factory() as session:
            create_run(session, run_id, source_uri, month, dry_run)

        counts = _empty_counts()
        sample_alerts: list[dict[str, Any]] = []
        sample_errors: list[dict[str, Any]] = []
        unknown_accounts: list[UnknownRegionAccount] = []

        try:
            computed = self._compute(source_uri, month)
            counts["rows_scanned"] = computed["rows_scanned"]
            counts["duplicate_rows"] = computed["duplicate_rows"]
            risk_alerts: list[RiskAlert] = computed["risk_alerts"]
            counts["eligible_alerts"] = len(risk_alerts)

            with self.session_factory() as session:
                for risk_alert in risk_alerts:
                    existing = find_alert_outcome(
                        session,
                        risk_alert.account_id,
                        risk_alert.month,
                        ALERT_TYPE_MONTHLY_RISK,
                    )
                    if existing is not None and existing.status == "sent":
                        counts["skipped_replay"] += 1
                        _append_sample(
                            sample_alerts,
                            _alert_sample(
                                risk_alert,
                                existing.channel,
                                "skipped_replay",
                            ),
                        )
                        continue

                    routing = route_region(
                        risk_alert.account_region,
                        self.settings.region_channels,
                    )
                    if not routing.success:
                        counts["failed_deliveries"] += 1
                        unknown_accounts.append(
                            UnknownRegionAccount(
                                account_id=risk_alert.account_id,
                                account_name=risk_alert.account_name,
                                raw_region=risk_alert.account_region,
                            )
                        )
                        _append_sample(sample_errors, _alert_error(risk_alert, routing))
                        if not dry_run:
                            self._persist_failure(
                                session,
                                run_id,
                                risk_alert,
                                routing,
                                UNKNOWN_REGION,
                            )
                        continue

                    if dry_run:
                        _append_sample(
                            sample_alerts,
                            _alert_sample(risk_alert, routing.channel, "dry_run"),
                        )
                        continue

                    message = format_slack_alert(
                        risk_alert,
                        self.settings.details_base_url,
                    )
                    delivery = self.slack_client.send(routing.channel, message)
                    if delivery.success:
                        counts["alerts_sent"] += 1
                        save_alert_outcome(
                            session,
                            **_outcome_kwargs(
                                run_id,
                                risk_alert,
                                routing.channel,
                                "sent",
                                None,
                                utc_now(),
                                None,
                            ),
                        )
                        _append_sample(
                            sample_alerts,
                            _alert_sample(risk_alert, routing.channel, "sent"),
                        )
                    else:
                        counts["failed_deliveries"] += 1
                        save_alert_outcome(
                            session,
                            **_outcome_kwargs(
                                run_id,
                                risk_alert,
                                routing.channel,
                                "failed",
                                delivery.reason,
                                None,
                                delivery.error_message,
                            ),
                        )
                        _append_sample(
                            sample_errors,
                            _delivery_error(risk_alert, routing.channel, delivery),
                        )

            if unknown_accounts and not dry_run:
                self.support_notifier.notify_unknown_regions(run_id, unknown_accounts)

            with self.session_factory() as session:
                finalize_run(
                    session,
                    run_id,
                    "succeeded",
                    counts,
                    sample_alerts,
                    sample_errors,
                )
            return run_id
        except Exception as exc:
            self.logger.exception("Fatal run failure for run_id=%s", run_id)
            with self.session_factory() as session:
                finalize_run(
                    session,
                    run_id,
                    "failed",
                    counts,
                    sample_alerts,
                    sample_errors,
                    error="Run failed during processing",
                )
            raise RunFailedError(run_id, "Run failed during processing") from exc

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self.session_factory() as session:
            run = get_run(session, run_id)
            if run is None:
                raise RunNotFoundError(run_id)
            return run_to_dict(run)

    def _compute(self, source_uri: str, month) -> dict[str, Any]:
        target_scan = scan_target_month(source_uri, month)
        target_rows, target_duplicates = resolve_latest_rows(target_scan.rows)
        eligible_ids = [
            row["account_id"]
            for row in target_rows
            if row["status"] == "At Risk" and (row.get("arr") or 0) >= self.settings.arr_threshold
        ]
        history_scan = scan_alert_history(source_uri, eligible_ids, month)
        history_rows, history_duplicates = resolve_latest_rows(history_scan.rows)
        risk_alerts = select_risk_alerts(
            target_rows,
            history_rows,
            self.settings.arr_threshold,
        )
        return {
            "rows_scanned": target_scan.rows_scanned + history_scan.rows_scanned,
            "duplicate_rows": target_duplicates + history_duplicates,
            "risk_alerts": risk_alerts,
        }

    def _alert_preview(self, risk_alert: RiskAlert) -> dict[str, Any]:
        routing = route_region(risk_alert.account_region, self.settings.region_channels)
        return {
            **asdict(risk_alert),
            "month": risk_alert.month.isoformat(),
            "renewal_date": risk_alert.renewal_date.isoformat()
            if risk_alert.renewal_date
            else None,
            "risk_start_month": risk_alert.risk_start_month.isoformat(),
            "message": format_slack_alert(risk_alert, self.settings.details_base_url),
            "routing": _routing_dict(routing),
        }

    def _persist_failure(
        self,
        session: Session,
        run_id: str,
        risk_alert: RiskAlert,
        routing: RoutingResult,
        reason: str,
    ) -> None:
        save_alert_outcome(
            session,
            **_outcome_kwargs(
                run_id,
                risk_alert,
                routing.channel,
                "failed",
                reason,
                None,
                reason,
            ),
        )


def _empty_counts() -> dict[str, int]:
    return {
        "rows_scanned": 0,
        "duplicate_rows": 0,
        "eligible_alerts": 0,
        "alerts_sent": 0,
        "skipped_replay": 0,
        "failed_deliveries": 0,
    }


def _outcome_kwargs(
    run_id: str,
    risk_alert: RiskAlert,
    channel: str | None,
    status: str,
    reason: str | None,
    sent_at,
    error: str | None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "account_id": risk_alert.account_id,
        "account_name": risk_alert.account_name,
        "month": risk_alert.month,
        "account_region": risk_alert.account_region,
        "channel": channel,
        "status": status,
        "reason": reason,
        "duration_months": risk_alert.duration_months,
        "risk_start_month": risk_alert.risk_start_month,
        "arr": risk_alert.arr,
        "renewal_date": risk_alert.renewal_date,
        "account_owner": risk_alert.account_owner,
        "sent_at": sent_at,
        "error": error,
    }


def _alert_sample(
    risk_alert: RiskAlert,
    channel: str | None,
    status: str,
) -> dict[str, Any]:
    return {
        "account_id": risk_alert.account_id,
        "account_name": risk_alert.account_name,
        "month": risk_alert.month.isoformat(),
        "channel": channel,
        "status": status,
        "duration_months": risk_alert.duration_months,
        "risk_start_month": risk_alert.risk_start_month.isoformat(),
    }


def _alert_error(
    risk_alert: RiskAlert,
    routing: RoutingResult,
) -> dict[str, Any]:
    return {
        "account_id": risk_alert.account_id,
        "account_name": risk_alert.account_name,
        "month": risk_alert.month.isoformat(),
        "status": "failed",
        "reason": routing.reason,
        "raw_region": routing.raw_region,
    }


def _delivery_error(
    risk_alert: RiskAlert,
    channel: str | None,
    delivery: SlackDeliveryResult,
) -> dict[str, Any]:
    return {
        "account_id": risk_alert.account_id,
        "account_name": risk_alert.account_name,
        "month": risk_alert.month.isoformat(),
        "channel": channel,
        "status": "failed",
        "reason": delivery.reason,
        "http_status": delivery.http_status,
        "error": delivery.error_message,
    }


def _routing_dict(routing: RoutingResult) -> dict[str, Any]:
    return {
        "success": routing.success,
        "channel": routing.channel,
        "status": routing.status,
        "reason": routing.reason,
        "raw_region": routing.raw_region,
    }


def _append_sample(samples: list[dict[str, Any]], sample: dict[str, Any]) -> None:
    if len(samples) < SAMPLE_LIMIT:
        samples.append(sample)
