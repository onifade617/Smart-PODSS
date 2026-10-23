# Smart PODSS: Smart Port Operations Decision Support System

A Django prototype that implements the TBPM report *Smart Port Operations Decision Support System* (v1.1, 22 Oct 2026). It turns authorized operational data into explainable decision support for **congestion and truck-turnaround management**, and every operational change needs a human to approve it.

**Scope:** operations only. There is no banking, payment, financing, duty/fee, credit or other monetary feature. PODSS never makes customs or agency release decisions.

## Quick start

```bash
python -m venv .venv && .venv\Scripts\activate      # Windows (use source .venv/bin/activate elsewhere)
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo          # labelled SYNTHETIC data + demo users
python manage.py runserver
```

Open http://127.0.0.1:8000 and sign in. All demo users share the password `podss-demo-2026`:

| User | Role | Can |
|---|---|---|
| `planner` | Operations Planner | run forecasts; accept / edit / reject recommendations; upload terminal status; view audit |
| `dispatcher` | Truck Dispatcher | view; upload truck appointments and gate events |
| `agent` | Shipping Agent | view; upload vessel and cargo data |
| `liaison` | Agency Liaison | view; upload cargo clearance status |
| `dataadmin` | Data Administrator | upload any dataset; run forecasts; view audit |
| `viewer` | Viewer (cargo owner / consignee) | read-only |
| `admin` | superuser | Django admin at `/admin/` |

### Getting an account

New users click **Request access** on the sign-in page. They give their details and the role they need, and the account stays **inactive with no role** until a Data Administrator approves it under **Access requests**. The approver can grant a smaller role than the one requested. Only a superuser can grant Data Administrator, so no one can raise their own approval power. Every request and decision is written to the audit trail. A plain-language guide to the roles is in [docs/PODSS_User_Roles_Guide.pdf](docs/PODSS_User_Roles_Guide.pdf); rebuild it with `python docs/make_roles_guide.py docs/PODSS_User_Roles_Guide.pdf` (needs `reportlab`).

Synthetic data is anchored to the moment you seed it. Re-run `seed_demo` to refresh the scenario. Without it, the data correctly starts showing as stale.

## How the report maps to the app

| Report section | Implementation |
|---|---|
| §3 TBPM actors and exchanges | Models `Vessel` (shipping agent), `Cargo` (cargo owner + agency clearance), `TerminalStatus` (terminal operator), `TruckAppointment` (truck operator); roles in `operations/roles.py` |
| §6 TO-BE step 1: collect authorized data | CSV ingestion (`/ingest/`, `services/ingestion.py`): validated, all-or-nothing, partial-column updates, per-role permissions; `DataSource` records owner, lawful purpose, refresh interval and authorization |
| §6 step 2: validate, flag missing/stale/conflicting | `services/quality.py`, `/data-quality/` |
| §6 step 3: shared operations view | Dashboard: gate queue, yard, equipment, cargo readiness/clearance, vessels, freshness indicators |
| §6 step 4: forecast congestion | `services/forecasting.py`: a **transparent rule-based risk score** (no ML is claimed). Expected arrivals = scheduled × show-up rate (+ current queue); capacity = open lanes × throughput × hours × equipment availability. Every input is stored on the forecast |
| §6 step 5–6: feasible actions, ranked with rationale | `services/recommendations.py`: re-time trucks whose cargo isn't collectable; shift ready, normal-priority bookings to adjacent windows down to the target utilisation; escalate leftover capacity gaps. Each one carries its rationale, assumptions, trade-offs and confidence |
| §6 step 7: operator accepts / edits / reject with reason | Recommendation page; a reason is mandatory; changes are re-validated before they're applied; everything is audited |
| §6 step 8 / §10 KPIs | `/kpis/`: turnaround and queue wait (median/p90), cargo evacuation time, recommendation adoption, forecast quality (MAE, precision/recall for congestion events), data freshness/completeness, with a baseline-vs-pilot split |
| §8 governance | Role-based access, append-only `AuditLog` (read-only in admin), data-source retention days, synthetic-data banner |
| §11 phase 5: controlled pilot in shadow mode | `PODSS_SHADOW_MODE=1` logs decisions without changing appointments |

## Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `PODSS_WINDOW_HOURS` / `PODSS_HORIZON_HOURS` | 4 / 24 | Forecast window size and horizon |
| `PODSS_TARGET_UTILISATION` | 0.85 | Level the recommender aims to bring peak windows down to |
| `PODSS_SHADOW_MODE` | off | Log decisions without applying them |
| `PODSS_PILOT_START` | unset | `YYYY-MM-DD`, splits KPIs into baseline vs pilot |
| `PODSS_STALE_FACTOR` | 1.5 | A record is stale after this × its source's refresh interval |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | | Use PostgreSQL instead of SQLite (install `psycopg`) |
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS` | dev values | Set these properly before any deployment |

## Loading real data

Download a template from **Upload data**, fill it from an authorized extract and upload it. Datasets: `terminal_status`, `vessels`, `cargo`, `appointments`. Rows are matched on `vessel_ref` / `container_id` / `reference` and only the columns you include are written. For example, an agency liaison can upload just `terminal_code,container_id,clearance`. Then run **Refresh forecast**, or `python manage.py shell -c "from operations.services.forecasting import run_forecast; from operations.models import Terminal; run_forecast(Terminal.objects.get(code='...'))"` from a scheduler.

## Tests

```bash
python manage.py test operations
```

## Limitations (as the report requires)

- The risk score is a rule-based baseline, not a trained model. Evaluate ML only once enough representative history exists.
- Demo figures are synthetic and are **not** achieved results. Set targets only after measuring a real baseline.
- The actor sequence and hand-offs are a working hypothesis. Validate them with the pilot port's stakeholders.
