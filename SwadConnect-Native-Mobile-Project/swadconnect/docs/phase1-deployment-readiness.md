# SwadConnect — Phase 1 deployment-readiness closeout

**Baseline:** Phase 6 Mobile Project (all four React/Capacitor apps, FastAPI, PostgreSQL, optional Redis/PostGIS). This is an additive source update; no real database, Git repository, live gateway or cloud configuration has been changed. Production infrastructure is a separate milestone.

## 1. Implemented changes

| Area | Implementation |
|---|---|
| Customer home | Bounded 12-restaurant server pages; maximum eight available menu previews per restaurant. Separate bounded discovery for meals under ₹199 and protein selections. Existing restaurant detail and cart still obtain the full selected menu. Home filters (diet, eggs, pure veg, ratings, time, offers, protein, cravings), alternate sorting and location apply server-side before pagination. |
| Account | Bounded favourite restaurant/dish pages. Server computes order and savings totals instead of returning complete order history to the account page. Favourite identifiers, addresses and active ordering context remain available for existing UI actions. |
| Discovery | Stable composite keyset cursors, literal search retained, opt-in word matching via GIN text-search indexes. Bounded projections omit review text, read only available preview dishes and active offers. Exact distances are calculated after a conservative indexed coordinate candidate filter. The dedicated proximity catalogue API continues using optional PostGIS GiST. |
| Ratings | Exact restaurant rating count and sum maintained by transactional triggers after a one-time backfill; no full-history rating aggregate on each public card request. Order restaurant reassignment for rated orders is intentionally rejected. |
| Delivery boundaries | Admin can configure a simple surveyed latitude/longitude polygon per city/locality. Checkout, orders and discovery enforce configured boundaries in addition to radius and disabled-zone checks. Endpoints validate and reject invalid polygons. Unmapped locations within a polygon-enabled locality are rejected; no boundary means prior radius rules remain. |
| Maps | An authenticated customer may request actual driving distance and duration for their own saved address and selected kitchen. Google Maps is optional; no fabricated road distance when unavailable. Road ETA excludes kitchen/pickup preparation; it does not alter fees or delivery eligibility. |
| Reconciliation | Existing durable maintenance worker reads up to five aged payment intents per maintenance pass and persists evidence. No automatic capture, refund, order creation or status mutation. Admin payments exposes the observations and current intent state. Uncertain order creation, multiple captures, mismatches and uncertain refunds remain explicit manual review items. |
| Operations | Admin System shows notification outbox pending/sending/failed counts and last successful maintenance. Public GET /ready checks migration 12; optional mandatory PostGIS, Redis and worker health. Existing health/status endpoints preserved. |
| Mobile | Existing native shells retained. Rebuild Android/iOS packages from the new source after staging API URL is configured; old APKs remain unchanged. |

## 2. New and extended APIs

All except the readiness probe use existing authenticated role enforcement.

| Method | Path | Purpose |
|---|---|---|
| GET | /ready | 200 ready; 503 missing required dependency |
| GET | /api/v1/customer/discovery/page | New preview, keywords, min protein/price, restaurant filters and sorting query options |
| GET | /api/v1/customer/favourites/page | Owned keyset favourite page; kind=restaurants or dishes; location and optional limit/cursor |
| GET | /api/v1/customer/view?bounded_catalogue=true | Focused home/account payload; old clients omit this flag and retain previous API contract |
| GET | /api/v1/customer/serviceability | Owned address, restaurant ID; road=true explicitly calls configured Routes API |
| GET/POST | /api/v1/admin/delivery-zones/{zone_id}/boundary | Read/save polygon or explicitly remove with points=null |
| GET | /api/v1/admin/reconciliation/page | Paginated read-only financial observations |
| GET | /api/v1/admin/background-jobs | Adds push-outbox counts and maintenance timestamp |

Polygon input: JSON object with `points` containing 3–100 coordinate objects (lat, lng), in walking perimeter order. A repeated closing vertex is optional. Do not use a self-crossing ring, duplicate successive points, collinear vertices or a region larger than three degrees in either dimension. No holes, multipolygons, antimeridian or arbitrarily chosen citywide polygons. Use verified delivery-operational boundaries; a boundary is not a substitute for road accessibility, restaurant permissions, or exact customer location.

## 3. Upgrade on Windows (existing development database)

1. Back up the existing PostgreSQL database using pgAdmin Backup (custom format) or pg_dump. Verify restore on an expendable database first. Retain existing backend/.env, handover key and Phase 6 field encryption key privately. Do not upload them to Git.
2. Stop all FastAPI and worker processes for a planned maintenance window. Migration 012 creates indexes and backfills ratings; it acquires table locks. Test the migration and rollback plan against a staging restore before production. For large datasets, measure time and WAL/disk impact; use a separately reviewed online index/backfill rollout if needed.
3. Extract the new ZIP to a fresh directory. Do not overwrite the old project or database.
4. From the new project backend folder, copy the previous backend/.env into the new backend folder using Explorer or PowerShell. Use the same PostgreSQL connection and persistent keys only for the corresponding database. Configure explicit origins, RBAC/MFA, encryption, separate provider test credentials, and connection pool settings as described in docs/phase6-security-scalability.md.

```powershell
cd C:\path\to\swadconnect\backend
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
```

PostgreSQL must be running. If using PostGIS, a privileged database administrator installs the extension in the correct database before enabling SWAD_POSTGIS_ENABLED=true. Do not recreate or drop your existing database.

Start the worker in a **second PowerShell terminal** from backend. Explicitly load .env by using Python dotenv CLI with the existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -c "from dotenv import load_dotenv; load_dotenv('.env'); from app.connected.task_worker import main; main()"
```

If push is configured, install requirements-integrations.txt and start the existing push worker in a third terminal:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-integrations.txt
.\.venv\Scripts\python.exe -m app.connected.push_worker
```

Start frontend from the project root (new terminal):

```powershell
npm ci
npm run dev
```

Admin http://localhost:5181 ; partner 5182 ; rider 5183 ; customer 5184 ; API documentation http://127.0.0.1:8000/docs ; ready http://127.0.0.1:8000/ready. Do not expose the local development server or API docs publicly.

For mobile follow PHASE6-MOBILE-QUICK-START.md and docs/mobile-apps.md using this new source and a newly built package. Development emulator URL and signed production release URL are not interchangeable.

## 4. Verify with pgAdmin

Connect to the intended database and execute as authorized project role (do not expose secrets).

```sql
SELECT version, applied_at FROM swad_schema_migrations ORDER BY version;
SELECT extname, extversion FROM pg_extension WHERE extname='postgis';
SELECT count(*) FROM delivery_zone_boundaries;
SELECT outcome, count(*) FROM payment_reconciliation_observations GROUP BY outcome;
SELECT status, count(*) FROM background_jobs GROUP BY status;
SELECT max(finished_at) FROM background_jobs WHERE kind='maintenance' AND status='done';
SELECT status, count(*) FROM push_queue GROUP BY status;
SELECT count(*) AS mismatched_ratings FROM (
  SELECT COALESCE(a.restaurant_id,s.restaurant_id) FROM
  (SELECT o.restaurant_id,count(*) n,sum(r.food) total FROM ratings r JOIN orders o ON o.id=r.order_id GROUP BY o.restaurant_id) a
  FULL JOIN restaurant_rating_summary s USING(restaurant_id)
  WHERE coalesce(a.n,0)<>coalesce(s.rating_count,0) OR coalesce(a.total,0)<>coalesce(s.food_sum,0)
) q;
```

Expected: migration 12 present, PostGIS installed if required, zero mismatched ratings, healthy worker timestamps after a maintenance pass. Counts may be zero on a fresh database.

## 5. Staging acceptance gates before production

* Require PostGIS, Redis and worker where deployed: SWAD_PHASE1_REQUIRE_POSTGIS=true, SWAD_PHASE1_REQUIRE_REDIS=true, SWAD_PHASE1_REQUIRE_WORKER=true. /ready fails closed on selected failed checks. Allow worker startup grace; one healthy maintenance job within three minutes is evidence, not a full monitoring system. Use separate liveness and readiness probes.
* Restore and rehearse backup/migration; verify counts and application workflows in the restored database. Do not blindly reverse migration 012; roll back via approved tested backup/forward-fix plan. Old clients remain compatible but still use wider catalogue responses unless upgraded.
* Provision actual Maps/Razorpay/Twilio/Firebase credentials, billing, webhook signing and real test/sandbox transactions. Provider mocks are not evidence of live payments, road ETA or actual push delivery. No automated capture/refund reconciliation is introduced: financial uncertainty remains manual by design.
* Validate each polygon against surveyed delivery areas; test edges, cross-locality, unavailable location and radius. Never mark a city serviceable purely from a hard-coded map centre.
* On production-like hardware, run the existing scripts/performance/phase6_load.py plus a representative discovery workload, concurrent ordering/stock/rider/checkout simulations, 24+ hour soak, stress, failover, cache loss and database restore. Define load in concurrent users, request mix, peak RPS and orders/minute, not registered-account count alone. Measure P95/P99, errors, connection saturation, CPU, query plans, index growth, disk, queue lag and recovery.
* Phase 6 includes a replica fallback mechanism for immutable public media, partition lab and query review. Provision and test actual read replicas, PgBouncer and primary failover in staging as appropriate; do not route authoritative authentication/order/payment writes to replicas. Live partition migration, large-scale rollups for every reporting module and financial settlement automation require measured need, approved finance semantics and dedicated migration rehearsal.
* Retention/archive policy, full production finance ledger and provider settlement verification, real signed mobile releases, independent penetration test, accessibility/device UAT, cloud networking, CI/CD, alerts, backups/DR, incident runbooks and business/regulatory approvals remain launch gates. A local test pass does **not** certify capacity for 20 million users.

After a large synthetic catalogue import, run PostgreSQL `ANALYZE restaurants; ANALYZE dishes; ANALYZE dish_inventory;` in staging (the database owner should tune autovacuum/analyze for ongoing imports). Discovery uses bounded lateral menu selection and exact ranking after coarse geographic filtering; these measures prevent the full dish join from ballooning. A small reproducible local read-only probe is included at scripts/performance/phase1_catalogue_probe.py; set SWAD_LOAD_TOKEN to an authenticated synthetic customer token in the current terminal only, then from the project root use:
```powershell
.\backend\.venv\Scripts\python.exe scripts/performance/phase1_catalogue_probe.py --city Hyderabad --area Madhapur --lat 17.44 --lng 78.39 --users 3 --repeat 2 --output phase1-probe.json
```
Do not use real customer tokens or a public launch environment for this test. These default test coordinates are synthetic staging location parameters, not a real customer's GPS history.

## 6. Design decisions and remaining code-level limits

* Legacy /view clients still have their old city-catalogue behavior. Upgrade clients before high-scale rollout; subsequently remove the legacy route or make it bounded under a separately communicated version change.
* Suggestions use available preview menus and the existing preference rules, not a trained recommendation model. The separate budget/protein collections query the serviceable catalogue globally; base menu price and published protein are not guarantees of the customized checkout amount or nutrition. The account still sends favourite IDs for heart-button state and stored addresses. Restaurant detail is intentionally full menu, and some existing operational/export/legacy routes retain their prior behavior.
* Keyset pages are deterministic for an unchanged filter and dataset, not a cross-request snapshot during concurrent changes. Search word mode matches terms, literal mode remains for partial strings. The new local latitude filter is conservative; exact Haversine distance still determines browsing order; PostGIS remains available in the dedicated catalogue proximity API.
* Payment observations are bounded to five per maintenance; a genuine high-volume backlog requires dedicated reconciliation workers, measured scheduling, provider quotas and operator alerts. Refund submission uncertainty, gateway settlement vs bank ledgers and payouts are never guessed or auto-resubmitted. Push delivery is at-least-once, not exactly-once; failed delivery counts are visible but provider delivery confirmation requires live provider evidence.
* This update does not replace the prior mobile package signing keys or build new APKs. Existing APKs continue using compatibility routes until rebuilt.
