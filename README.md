# Risk Alert Service

Monthly Account Risk Alerts is a synchronous FastAPI batch service. Given
monthly account status data in Parquet, it finds eligible
`At Risk` accounts for a target month, calculates how long each account has been
continuously at risk, routes alerts to region-specific Slack channels, and
persists run and delivery results in SQLite for replay safety.

## Architecture

The code is split by responsibility:

- `app/storage.py`: resolves `file://`, `gs://`, and `s3://` URIs using PyArrow
  filesystems. It also exposes an `open_uri` style helper.
- `app/parquet_access.py`: performs filtered PyArrow dataset scans, selected
  column reads, filtered alert-history reads, and duplicate row resolution.
- `app/risk.py`: pure business logic for alert eligibility, continuous
  `At Risk` duration, risk start month, and Slack message formatting.
- `app/routing.py`: maps configured regions to Slack channels. There is no
  default or fallback channel.
- `app/slack.py`: sends JSON webhook payloads to Slack or the mock Slack server,
  with retry behavior for `429` and `5xx` only.
- `app/support.py`: structured logging stub for aggregated unknown-region
  support notifications.
- `app/db.py` and `app/repository.py`: SQLAlchemy models and persistence helpers
  for `runs` and `alert_outcomes`.
- `app/service.py`: synchronous run orchestration.
- `app/main.py`: FastAPI endpoints.

```mermaid
flowchart LR
    API[FastAPI endpoints] --> Service[RunService]
    Service --> Storage[URI storage resolver]
    Service --> Parquet[PyArrow filtered scans]
    Parquet --> Risk[Risk business logic]
    Risk --> Routing[Region routing]
    Routing --> Slack[Slack delivery]
    Routing --> Support[Support notification stub]
    Service --> DB[(SQLite)]
```

## Processing Sequence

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

## Local Setup

Use Python 3.11.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

After activation, `python` should resolve to the virtual environment. In shells
where it does not, use `.venv/bin/python` explicitly.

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

## Configuration

Configuration is environment-variable based.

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

The default `$50k` ARR threshold is a reasonable default that suppresses alerts
for relatively small accounts while keeping the threshold configurable.

There is no default Slack channel. Missing, null, blank, or unrecognized regions
are recorded as failed outcomes with reason `unknown_region`.

Example region config:

```bash
export REGION_CHANNEL_MAP='{"regions":{"AMER":"amer-risk-alerts","EMEA":"emea-risk-alerts","APAC":"apac-risk-alerts"}}'
```

The app reads process environment variables directly and does not automatically
load `.env` files. To use the checked-in template locally:

```bash
cp .env.example .env
set -a
source .env
set +a
```

## Running Locally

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

Example `file://` source URI:

```bash
python -c 'from pathlib import Path; print(Path("data/sample/monthly_account_status.parquet").resolve().as_uri())'
```

## API Examples

Health:

```bash
curl http://localhost:8000/health
```

Preview, which computes alerts without sending Slack or creating canonical
alert outcomes:

```bash
curl -X POST http://localhost:8000/preview \
  -H 'Content-Type: application/json' \
  -d '{
    "source_uri": "file:///absolute/path/data/sample/monthly_account_status.parquet",
    "month": "2026-01-01",
    "dry_run": false
  }'
```

Example response:

```json
{
  "month": "2026-01-01",
  "alerts": [
    {
      "account_id": "synthetic-acct-1001",
      "account_name": "Synthetic Northstar Account",
      "account_region": "AMER",
      "month": "2026-01-01",
      "arr": 125000,
      "renewal_date": "2026-07-01",
      "account_owner": "owner.northstar@example.test",
      "duration_months": 3,
      "risk_start_month": "2025-11-01",
      "message": "🚩 At Risk: Synthetic Northstar Account (synthetic-acct-1001)\nRegion: AMER\nAt Risk for: 3 months (since 2025-11-01)\nARR: 125000\nRenewal date: 2026-07-01\nOwner: owner.northstar@example.test\nDetails URL: https://app.yourcompany.com/accounts/synthetic-acct-1001",
      "routing": {
        "success": true,
        "channel": "amer-risk-alerts",
        "status": "routed",
        "reason": null,
        "raw_region": "AMER"
      }
    }
  ],
  "routing_failures": [
    {
      "account_id": "synthetic-acct-1004",
      "account_name": "Synthetic Delta Vale Account",
      "account_region": "LATAM",
      "month": "2026-01-01",
      "arr": 88000,
      "renewal_date": null,
      "account_owner": "owner.deltavale@example.test",
      "duration_months": 2,
      "risk_start_month": "2025-12-01",
      "message": "🚩 At Risk: Synthetic Delta Vale Account (synthetic-acct-1004)\nRegion: LATAM\nAt Risk for: 2 months (since 2025-12-01)\nARR: 88000\nRenewal date: Unknown\nOwner: owner.deltavale@example.test\nDetails URL: https://app.yourcompany.com/accounts/synthetic-acct-1004",
      "routing": {
        "success": false,
        "channel": null,
        "status": "failed",
        "reason": "unknown_region",
        "raw_region": "LATAM"
      }
    }
  ],
  "counts": {
    "rows_scanned": 12,
    "duplicate_rows": 2,
    "eligible_alerts": 4,
    "routing_failures": 2
  }
}
```

Run synchronously:

```bash
curl -X POST http://localhost:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{
    "source_uri": "file:///absolute/path/data/sample/monthly_account_status.parquet",
    "month": "2026-01-01",
    "dry_run": false
  }'
```

Example response:

```json
{
  "run_id": "9b61b7e6-62f7-4c6b-a6db-6ecf8e74fbc5"
}
```

Fetch run results:

```bash
curl http://localhost:8000/runs/{run_id}
```

Example response:

```json
{
  "run_id": "9b61b7e6-62f7-4c6b-a6db-6ecf8e74fbc5",
  "status": "succeeded",
  "source_uri": "file:///absolute/path/data/sample/monthly_account_status.parquet",
  "month": "2026-01-01",
  "dry_run": false,
  "started_at": "2026-07-01T14:05:31.123456",
  "completed_at": "2026-07-01T14:05:32.234567",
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

## Cloud Storage

`file://`, `gs://`, and `s3://` are resolved through PyArrow filesystem objects.

For `gs://`, authentication uses Google Application Default Credentials:

- Locally, set `GOOGLE_APPLICATION_CREDENTIALS=/path/to/service-account.json`
  or run with user ADC from `gcloud auth application-default login`.
- In Cloud Run or GKE, use Workload Identity or the platform service account.
- Do not embed credentials in the image or source URI.

For `s3://`, PyArrow's S3 filesystem uses normal AWS credential resolution,
including environment variables, shared config files, instance profiles, and IAM
roles.

## Parquet Access And Scale Awareness

The service uses PyArrow dataset filters instead of loading the full Parquet file
into pandas. It performs:

- a target-month scan filtered by `month == target_month`,
- selected-column reads for fields needed by downstream logic,
- a prior-history scan filtered to eligible-alert `account_id` values and
  `month < target_month`,
- record-batch iteration before converting only filtered rows to Python records.

Predicate pushdown is requested through PyArrow filters, but physical row-group
skipping depends on the Parquet file's statistics and layout. The `rows_scanned`
count reports filtered rows returned by the target scan plus the filtered rows
returned by the prior-history scan.

## Deduplication vs Replay Safety

Row deduplication and replay safety are separate concerns:

- Row deduplication happens while processing Parquet records. Rows are grouped by
  `(account_id, month)`, the latest `updated_at` wins, null `updated_at` is older
  than any real timestamp, and exact timestamp ties keep the first row seen.
- Replay safety is persisted in SQLite. The `alert_outcomes` table has a unique
  constraint on `(account_id, month, alert_type)`. If a successful `sent` outcome
  already exists, a later run counts that account as `skipped_replay` and does
  not send Slack again.

Failed Slack outcomes may be retried on a later run. Preview and dry-run results
do not create canonical sent outcomes and therefore do not suppress later real
runs.

Concurrency limitation: the unique constraint prevents duplicate canonical
outcome rows, and sequential replays are safe. The current check-then-send flow
assumes one active worker or run at a time; production concurrent workers would
use Postgres and atomically claim or reserve an alert before sending Slack.

## Risk Duration

Eligible alerts require exact `status == "At Risk"` and `arr >= ARR_THRESHOLD`.
Duration starts with the target month and walks backward one calendar month at a
time for the same account. The streak stops when a previous month is missing or
when the status is not exactly `At Risk`. A `Healthy` month resets the streak.

Example:

```text
2025-10 At Risk
2025-11 At Risk
2025-12 Healthy
2026-01 At Risk
```

For January 2026, `duration_months` is `1` and `risk_start_month` is
`2026-01-01`.

## Unknown Regions

Unknown-region eligible alerts are not sent to Slack. The service persists a failed
outcome with reason `unknown_region` for real runs and sends one aggregated
support notification per run containing all unknown-region accounts.

The support notifier is currently a structured logging stub. In production, this
would be replaced with SES, SendGrid, or another email provider.

## Run Counts

- `rows_scanned`: filtered rows returned by the target-month scan plus filtered
  rows returned by the prior-history scan.
- `duplicate_rows`: extra duplicate rows removed across both scans.
- `eligible_alerts`: eligible alerts with exact `At Risk` status and ARR at or above
  the threshold.
- `alerts_sent`: successful Slack deliveries in this run.
- `skipped_replay`: eligible alerts skipped because a prior canonical sent outcome
  already exists.
- `failed_deliveries`: unknown-region failures plus Slack delivery failures.

Runs can have failed deliveries and still finish with status `succeeded`. Status
`failed` is reserved for fatal run-level failures such as unreadable input,
invalid schema, or unexpected processing errors.

## Why POST /runs Is Synchronous

`POST /runs` blocks until processing is complete. The service keeps orchestration
synchronous and returns the `run_id` only after finalization.

In production, the endpoint would likely enqueue a request, immediately return a
`run_id`, and let a background worker process the batch while `GET /runs/{run_id}`
reports progress and results.

## Persistence

SQLite is appropriate for this single-node service because it is simple,
portable, and enough to enforce uniqueness constraints and replay safety.
SQLite is not ideal for multi-instance API deployments, concurrent workers,
large operational histories, or high write volume. Postgres would replace it
when the service needs shared durable state, stronger concurrency behavior,
migrations, and operational observability.

## Docker

Build the image:

```bash
docker build -t risk-alert-service .
```

Run the API:

```bash
docker run --rm -p 8000:8000 \
  -e DATABASE_URL=sqlite:////tmp/risk_alerts.db \
  -e SLACK_WEBHOOK_BASE_URL=http://host.docker.internal:9000/slack/webhook \
  risk-alert-service
```

Mount local Parquet data if using a `file://` URI inside the container:

```bash
docker run --rm -p 8000:8000 \
  -v "$PWD/data/sample:/data/sample:ro" \
  -e DATABASE_URL=sqlite:////tmp/risk_alerts.db \
  risk-alert-service
```

The in-container URI would then look like:

```text
file:///data/sample/monthly_account_status.parquet
```

## Production Evolution

Reasonable production next steps:

- Postgres for shared durable state and concurrent workers.
- Background jobs for long-running batches with immediate `run_id` response.
- Structured logging, metrics, tracing, and alerting.
- Per-customer configuration for routing, thresholds, and storage locations.
- Secret management through cloud secret stores or workload identity.

These are documented as future production hardening steps.
