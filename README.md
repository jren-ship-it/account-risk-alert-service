# Account Risk Alert Service

A FastAPI batch service that scans monthly account-health data, identifies high-value `At Risk` accounts, routes Slack alerts by region, and records outcomes for replay-safe operations.

## Problem

Enterprise teams often have important customer signals sitting in batch data: renewal dates, account health, ARR, ownership, and region. The operational ask sounds simple: "tell the right team when a valuable account is at risk." In practice, the system has to turn ambiguous business rules into repeatable behavior:

- read from local or cloud object storage,
- avoid alerting on stale duplicate rows,
- calculate how long an account has continuously been at risk,
- route only known regions to the correct Slack channel,
- avoid sending duplicate alerts on replay,
- preserve enough run history to debug failures.

This project models that translation from loose requirements into a small, production-shaped service.

## What The Service Does

For a requested month, the service:

1. Reads Parquet account status data from `file://`, `gs://`, or `s3://` URIs.
2. Uses PyArrow dataset filters to scan the target month and relevant prior history.
3. Deduplicates rows by `(account_id, month)`, keeping the latest `updated_at`.
4. Selects accounts with exact `status == "At Risk"` and `arr >= ARR_THRESHOLD`.
5. Computes continuous at-risk duration and risk start month.
6. Routes alerts to region-specific Slack channels.
7. Persists run and alert outcomes in SQLite for replay safety.
8. Aggregates unknown-region accounts into one support notification stub.

Synthetic CSV and Parquet fixtures live in `data/sample/`.

## Why This Matters For Enterprise Deployments

Forward-deployed systems usually sit between customer data, business policy, and operational workflows. This service demonstrates the kinds of engineering decisions that matter in that environment:

- strict behavior for incomplete or unknown routing data,
- idempotent alert outcomes for reruns and operator retries,
- explicit separation between preview, dry-run, failed delivery, and sent states,
- cloud URI support without embedding credentials in source paths,
- clear migration path from local SQLite and synchronous execution to shared persistence and background workers.

It is intentionally modest in scope, but shaped around the failure modes that show up when business automation touches customer-facing teams.

## Architecture

```mermaid
flowchart LR
    Client[Client or operator] --> API[FastAPI endpoints]
    API --> Service[RunService]
    Service --> Storage[URI storage resolver]
    Storage --> Parquet[PyArrow dataset scans]
    Parquet --> Risk[Risk business logic]
    Risk --> Routing[Region routing]
    Routing --> Slack[Slack delivery]
    Routing --> Support[Support notification stub]
    Service --> DB[(SQLite)]
```

```mermaid
sequenceDiagram
    participant Client
    participant API as FastAPI
    participant Service as RunService
    participant Parquet as PyArrow
    participant DB as SQLite
    participant Slack
    participant Support

    Client->>API: POST /runs
    API->>Service: create_run(request)
    Service->>DB: create run in_progress
    Service->>Parquet: scan target month
    Service->>Service: dedupe target rows
    Service->>Service: select eligible At Risk accounts
    Service->>Parquet: scan prior history for eligible account IDs
    Service->>Service: dedupe history and calculate duration
    loop each eligible alert
        Service->>DB: check prior sent outcome
        Service->>Service: route region
        alt unknown region
            Service->>DB: persist failed unknown_region
        else already sent
            Service->>Service: count skipped_replay
        else deliverable
            Service->>Slack: POST webhook JSON
            Service->>DB: persist sent or failed outcome
        end
    end
    Service->>Support: one aggregated unknown-region notification
    Service->>DB: finalize run
    Service-->>API: run_id
    API-->>Client: {"run_id": "..."}
```

## Key Engineering Decisions

- **FastAPI with synchronous orchestration:** `POST /runs` blocks until the batch completes. This keeps the local service easy to reason about while making the future background-worker boundary clear.
- **PyArrow over pandas for reads:** target and history scans use PyArrow dataset filters and selected columns. Predicate pushdown is requested, with actual row-group skipping dependent on Parquet statistics/layout.
- **Replay safety in SQLite:** `alert_outcomes` has a unique constraint on `(account_id, month, alert_type)`. A prior `sent` outcome causes later real runs to count `skipped_replay` and avoid another Slack send.
- **Deduplication before business logic:** duplicate account-month rows are resolved by latest `updated_at`; null timestamps are older than real timestamps, and exact ties keep the first row seen.
- **No fallback Slack channel:** missing, blank, null, or unrecognized regions fail with `unknown_region`. This avoids silently alerting the wrong team.
- **Retry policy is selective:** Slack delivery retries only `429` and `5xx`, with exponential backoff and `Retry-After` handling.
- **Synthetic sample data:** the checked-in CSV and Parquet contain synthetic account names, IDs, regions, ARR values, renewal dates, and `example.test` owner emails.

## One-Command Demo

Docker Compose starts the API, mock Slack server, mounted sample data, and a named SQLite volume without requiring secrets:

```bash
docker compose up --build
```

The API is exposed at `http://localhost:8000`; mock Slack is exposed at `http://localhost:9000`. In another terminal, check the API:

```bash
curl http://localhost:8000/health
```

Run a preview against the container-visible sample Parquet path:

```bash
curl -X POST http://localhost:8000/preview \
  -H 'Content-Type: application/json' \
  -d '{
    "source_uri": "file:///data/sample/monthly_account_status.parquet",
    "month": "2026-01-01",
    "dry_run": false
  }'
```

Send real demo alerts to mock Slack:

```bash
curl -X POST http://localhost:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{
    "source_uri": "file:///data/sample/monthly_account_status.parquet",
    "month": "2026-01-01",
    "dry_run": false
  }'
```

Inspect captured mock Slack requests:

```bash
curl "http://localhost:9000/logs?limit=20"
```

Shut the stack down:

```bash
docker compose down
```

To also remove the named SQLite volume used by the demo:

```bash
docker compose down -v
```

Demo limitations: processing is synchronous, SQLite is local to the Compose volume, and mock Slack is a local stand-in rather than an external Slack dependency.

## Quickstart

Use Python 3.11.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Start the mock Slack server:

```bash
export MOCK_SLACK_FAIL_RATE_429=0
export MOCK_SLACK_FAIL_RATE_500=0
export MOCK_SLACK_LOG_PATH=/tmp/mock_slack_requests.jsonl
uvicorn mock_slack.server:app --host 0.0.0.0 --port 9000
```

Start the API:

```bash
export ARR_THRESHOLD=50000
export SLACK_WEBHOOK_BASE_URL=http://localhost:9000/slack/webhook
export DATABASE_URL=sqlite:///./risk_alerts.db
uvicorn app.main:app --reload --port 8000
```

Build a local `file://` URI for the sample Parquet:

```bash
python -c 'from pathlib import Path; print(Path("data/sample/monthly_account_status.parquet").resolve().as_uri())'
```

## Example Workflow

Health check:

```bash
curl http://localhost:8000/health
```

Preview alerts without sending Slack or creating canonical alert outcomes:

```bash
curl -X POST http://localhost:8000/preview \
  -H 'Content-Type: application/json' \
  -d '{
    "source_uri": "file:///absolute/path/data/sample/monthly_account_status.parquet",
    "month": "2026-01-01",
    "dry_run": false
  }'
```

Run the batch synchronously:

```bash
curl -X POST http://localhost:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{
    "source_uri": "file:///absolute/path/data/sample/monthly_account_status.parquet",
    "month": "2026-01-01",
    "dry_run": false
  }'
```

Fetch results:

```bash
curl http://localhost:8000/runs/{run_id}
```

Representative run response:

```json
{
  "run_id": "9b61b7e6-62f7-4c6b-a6db-6ecf8e74fbc5",
  "status": "succeeded",
  "source_uri": "file:///absolute/path/data/sample/monthly_account_status.parquet",
  "month": "2026-01-01",
  "dry_run": false,
  "counts": {
    "rows_scanned": 12,
    "duplicate_rows": 2,
    "eligible_alerts": 4,
    "alerts_sent": 2,
    "skipped_replay": 0,
    "failed_deliveries": 2
  },
  "sample_alerts": [
    {
      "account_id": "synthetic-acct-1001",
      "account_name": "Synthetic Northstar Account",
      "month": "2026-01-01",
      "channel": "amer-risk-alerts",
      "status": "sent",
      "duration_months": 3,
      "risk_start_month": "2025-11-01"
    }
  ],
  "sample_errors": [
    {
      "account_id": "synthetic-acct-1004",
      "account_name": "Synthetic Delta Vale Account",
      "month": "2026-01-01",
      "status": "failed",
      "reason": "unknown_region",
      "raw_region": "LATAM"
    }
  ],
  "error": null
}
```

## Reliability And Failure Handling

- Runs can finish with status `succeeded` even when individual deliveries fail; `failed_deliveries` captures unknown regions and Slack send failures.
- Fatal run-level errors, such as unreadable input or invalid schema, mark the run `failed`.
- Failed Slack outcomes can be retried by a later run.
- Preview and dry-run flows do not create canonical sent outcomes, so they do not suppress later real runs.
- Unknown-region alerts are persisted as failed outcomes and summarized through `SupportNotifier`, currently implemented as a structured logging stub.

Risk duration is strict: duration starts at the target month and walks backward one calendar month at a time for the same account. Missing months or any status other than exact `At Risk` stop the streak.

## Scale And Production Considerations

The service is deliberately scoped as a portfolio implementation, not a complete production platform.

- **Storage:** `file://`, `gs://`, and `s3://` are resolved through PyArrow filesystems. GCS uses Google Application Default Credentials; S3 uses normal AWS credential resolution.
- **Parquet scale:** PyArrow filters avoid loading the full file into pandas, but physical skipping depends on the Parquet file's row groups and statistics.
- **Persistence:** SQLite is portable and enough for a single-node service with uniqueness constraints. Multi-instance deployments would move to Postgres.
- **Concurrency:** sequential replays are safe. Concurrent workers would need an atomic claim/reservation step before Slack delivery.
- **Execution model:** long-running production batches would typically run in a background worker and return a `run_id` immediately.
- **Operations:** production hardening would add migrations, structured logs, metrics, tracing, alerting, and secret management.

Docker Compose is the recommended local demo path. Docker is also available for single-container packaging:

```bash
docker build -t risk-alert-service .
```

```bash
docker run --rm -p 8000:8000 \
  -e DATABASE_URL=sqlite:////tmp/risk_alerts.db \
  -e SLACK_WEBHOOK_BASE_URL=http://host.docker.internal:9000/slack/webhook \
  risk-alert-service
```

Mount local sample data inside the container:

```bash
docker run --rm -p 8000:8000 \
  -v "$PWD/data/sample:/data/sample:ro" \
  -e DATABASE_URL=sqlite:////tmp/risk_alerts.db \
  risk-alert-service
```

In-container sample URI:

```text
file:///data/sample/monthly_account_status.parquet
```

## API Reference

`GET /health`

Returns service health.

`POST /preview`

Computes eligible alerts and routing failures without sending Slack messages or creating canonical alert outcomes.

`POST /runs`

Runs the full batch synchronously and returns a `run_id` after completion.

`GET /runs/{run_id}`

Returns persisted run status, counts, sample alerts, and sample errors.

Request body for `/preview` and `/runs`:

```json
{
  "source_uri": "file:///absolute/path/data/sample/monthly_account_status.parquet",
  "month": "2026-01-01",
  "dry_run": false
}
```

## Configuration

Configuration is environment-variable based. The app reads process environment variables directly and does not automatically load `.env` files.

| Variable | Default | Description |
| --- | --- | --- |
| `ARR_THRESHOLD` | `50000` | Minimum ARR for an `At Risk` account to alert. Null ARR is treated as zero. |
| `DETAILS_BASE_URL` | `https://app.yourcompany.com/accounts` | Base URL used in Slack details links. |
| `REGION_CHANNEL_MAP` | `{"regions":{"AMER":"amer-risk-alerts","EMEA":"emea-risk-alerts","APAC":"apac-risk-alerts"}}` | Region-to-channel map. Must use the nested `regions` shape. |
| `SLACK_WEBHOOK_BASE_URL` | unset | Base URL mode, used as `{SLACK_WEBHOOK_BASE_URL}/{channel}`. Takes precedence over `SLACK_WEBHOOK_URL`. |
| `SLACK_WEBHOOK_URL` | unset | Single webhook URL mode. |
| `DATABASE_URL` | `sqlite:///./risk_alerts.db` | SQLAlchemy database URL. SQLite is the default local persistence layer. |
| `SLACK_TIMEOUT_SECONDS` | `5.0` | Request timeout for Slack delivery. |
| `SLACK_MAX_RETRIES` | `3` | Number of retries after the first Slack attempt. |
| `SLACK_BACKOFF_SECONDS` | `0.5` | Initial exponential-backoff delay. |
| `SLACK_MAX_BACKOFF_SECONDS` | `10.0` | Maximum exponential-backoff delay. This does not shorten Slack `Retry-After`. |
| `SUPPORT_NOTIFICATION_DESTINATION` | `support@example.test` | Destination included in unknown-region support notifications. |

Example region config:

```bash
export REGION_CHANNEL_MAP='{"regions":{"AMER":"amer-risk-alerts","EMEA":"emea-risk-alerts","APAC":"apac-risk-alerts"}}'
```

To use the checked-in template locally:

```bash
cp .env.example .env
set -a
source .env
set +a
```

## Repository Structure

- `app/main.py`: FastAPI endpoints.
- `app/service.py`: synchronous run orchestration.
- `app/parquet_access.py`: filtered PyArrow reads and duplicate resolution.
- `app/risk.py`: eligibility, duration, and Slack message formatting.
- `app/routing.py`: region-to-channel routing.
- `app/slack.py`: Slack webhook delivery and retry behavior.
- `app/support.py`: unknown-region support notification stub.
- `app/db.py` and `app/repository.py`: SQLAlchemy models and persistence helpers.
- `app/storage.py`: `file://`, `gs://`, and `s3://` URI resolution.
- `mock_slack/`: local Slack webhook stand-in.
- `data/sample/`: synthetic CSV and Parquet sample datasets.
- `tests/`: unit and API tests.

## Testing

Run tests:

```bash
python -m pytest
# fallback:
.venv/bin/python -m pytest
```

Compile-check Python modules:

```bash
python -m compileall app mock_slack tests
# fallback:
.venv/bin/python -m compileall app mock_slack tests
```

Run Ruff checks:

```bash
ruff check app mock_slack tests
```

The tests cover configuration parsing, URI handling, Parquet access, risk logic, routing, Slack retry behavior, persistence, API flows, unknown-region aggregation, and replay behavior.

## CI

GitHub Actions runs a minimal CI workflow on pushes to `main` and pull requests targeting `main`. The workflow installs `requirements-dev.txt` with Python 3.11, runs Ruff checks, runs the test suite, compile-checks the Python modules, and validates that the Docker image builds.

## Future Improvements

- Move from SQLite to Postgres for shared durable state and stronger concurrency behavior.
- Add an atomic alert-claim step before Slack delivery for concurrent workers.
- Move long-running runs to a background job queue.
- Add database migrations.
- Replace the support logging stub with an email or ticketing integration.
- Add structured logging, metrics, tracing, and deployment-specific alerting.
- Add deployment automation in a later pass.
