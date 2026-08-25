# FOD API and data service

The FastAPI application serves the production dashboard and the versioned API. All datetimes are stored in UTC and serialized as ISO 8601; dashboard day boundaries use `Asia/Shanghai`. Amounts are persisted as fixed-point `NUMERIC` values and returned as JSON numbers.

## API contract

- `GET /api/v1/dashboard/overview?period=day|week|month&project_group=&channel=` returns the four-step funnel, the four presentation metrics plus P0/recovery context, and previous-period comparisons.
- `GET /api/v1/dashboard/trend?period=day&days=14` returns aligned daily series for registration, payment and alerts. `day` uses the requested 7–90 day history, while `week` and `month` use daily points for the latest 7 and 30 local calendar days.
- `GET /api/v1/rankings?period=day&project_group=&channel=` returns project-group, content and channel rankings from the same filtered event set. `is_champion` is calculated from the current query, not stored styling.
- `GET /api/v1/alerts` supports `page`, `page_size`, `status`, `priority`, `alert_type`, `project_group` (claim responsibility), `source_project_group`, and `channel` filters.
- `GET /api/v1/alerts/{id}` includes the anonymous customer's event, claim and follow-up timeline.
- `POST /api/v1/alerts/{id}/claim` accepts `{project_group, project_code, expected_version}`.
- `PATCH /api/v1/alerts/{id}/result` accepts `{result, note?, next_followup_at?, expected_version}`. Results are `continue_followup`, `waiting_feedback`, `scheduled_callback`, `converted`, and `closed`.
- `GET /healthz` verifies the database connection.

Claim and result mutations execute an atomic conditional update on `version`. A stale or already-claimed request receives `409` with `{error: {code, message}}`. Successful changes increment `version`, append the customer timeline where applicable, and always write `audit_logs`.

## Local commands

From this directory:

```bash
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 4321
python -m app.worker
pytest
```

## Authentication bootstrap (single organization only)

This release is deliberately **single organization**: its existing business
tables have no tenant identifier and must not be used as multi-tenant storage.
After migrations and after configuring the OIDC BFF values, provision the first
authorized administrator from a controlled host:

```bash
python -m app.bootstrap_admin \
  --organization-slug fod \
  --organization-name "FOD" \
  --subject "issuer-assigned-subject" \
  --email admin@example.com \
  --display-name "First Admin"
```

The command uses the configured `OIDC_ISSUER_URL`, grants only `app_admin`, and
is idempotent only when every supplied identifier matches the existing record.
It refuses a second organization, identity conflicts, and pre-existing broader
roles. Do not pass ID tokens, OIDC client secrets, Fernet keys, or session
tokens on its command line.

The worker creates idempotent rule alerts from new event data and refreshes day/week/month metric snapshots. Dashboard overview, trend and rankings always calculate from current event and alert data; snapshots are not a user-visible read source and have no user-visible freshness SLA. Set `WORKER_RUN_ONCE=true` for an operational one-shot.

Before replacing transitional seed rows with production CSV data, preview and then explicitly purge only marked seed data:

```bash
python -m app.seed --status
python -m app.seed --purge-transitional --confirm
```

The purge retains project groups and all unmarked CSV data. Disable `SEED_ON_START` before the production import. A successful worker cycle atomically refreshes `WORKER_HEARTBEAT_FILE` (default `/tmp/fod-worker-heartbeat`); failed cycles leave the previous heartbeat untouched.

## CSV transition import

Templates live in `csv_templates/`. Validation never writes:

```bash
python -m app.import_csv --type customer-events --file csv_templates/customer_events.csv --mode validate
```

Use `--mode insert` to reject database duplicates, or `--mode upsert` for repeatable event-ID/dedupe-ID imports. Add `--errors errors.csv` for the row-numbered error report. The whole batch is rejected if any row is invalid, so partial imports cannot silently occur.
