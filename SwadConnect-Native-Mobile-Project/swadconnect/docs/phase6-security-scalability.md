# Phase 6 — Security and scalability implementation

**Scope:** Customer, restaurant partner, rider, admin, shared frontend and existing FastAPI/PostgreSQL architecture. Baseline: OTP and password recovery release. No service credentials, live customer data, or signing keys are bundled. Do not replace your existing database or delete any previous project.

## 1. Scope and acceptance checklist

| Workstream | Implementation in this release | Remaining gate |
| --- | --- | --- |
| Authentication / MFA | Admin password + time-based authenticator, encrypted manual enrollment, short pending window, atomic replay check; denies legacy and SMS-only sessions for protected admins. | Enroll all admins, enforce policy; independently verify recovery procedure. |
| Device / session management | Random public session UUID, coarse platform label, expiry, current session, individual / all-other revocation with password; all four apps. | Validate native app secure-screen/store behavior and lost-device procedures; labels are not hardware fingerprints. |
| Suspicious login | Per-account and IP admission; failed login/MFA events; successful login after repeated failures or different active device category raises in-app alert and event. | Tune thresholds and alert routing; risk engine / SIEM and investigations require operational setup. |
| RBAC / security audit | Existing server-enforced customer, partner, rider, admin and object ownership preserved; admin-only security events, paginated; no raw secrets. | Formal independent RBAC review, granular admin permissions and maker-checker controls remain separate production/operations work. |
| Request protection | Body limits even for streamed requests, bounded auth attempts, input error redaction, role gates, explicit CORS, no-store and security headers, optional HSTS / disable API docs. | Configure reverse proxy limits, TLS, CSP for actual domains and CDN, trusted proxy configuration, upstream DDoS controls. |
| Secure uploads | Existing image validation and re-encoding; private restaurant documents encrypted with AES-GCM and bound to document identity; audited authorized admin reads; legacy conversion CLI. | Configure persistent key and migrate all existing documents; external malware scanner if storing non-image attachments. |
| Encryption | App-level encryption for admin MFA secret and private documents. Existing scrypt password hashes and hashed session tokens retained. | Database/disks/backups encryption + TLS, KMS/secret vault, key recovery and rotation rehearsal; not all historical PII encrypted at app level. |
| Payment integrity | Existing provider signatures, verified capture and idempotency maintained; signed-body webhook replay ledger; monotonic refunded state; duplicate captures tested with provider mock. | Real Razorpay test-mode callback and provider reconciliation; no production payment or certification performed. |
| Logs / audit | Request IDs, route templates, status, duration and security events; bounded cleanup. | Enable log collection, retention approval, protected centralized audit retention and incident alerts; do not log query strings or authorization headers. |
| Privacy / deletion | Customer own-profile export and authenticated request; admin review, password + confirmation, active-order/schedule/group/payment/support conflict checks, revocation and limited mutable profile erasure. | Historical financial, order and support evidence retained; legal retention, anonymization of historical data/backups, complete data portability, deletion SLA and privacy policy review. Not a legal compliance certification. |
| Security test | Real PostgreSQL integration tests, negative auth/object tests and ZAP/dependency audit checklist. | External vulnerability feeds, authenticated DAST, penetration test, remediation and re-test before public release. |
| Indexes / SQL | Session, security, payment and OTP cleanup indexes; existing paginated keyset queries; PostGIS qualified extension repair; EXPLAIN review SQL. | Repeat plans on representative data, monitor locks/bloat/slow queries; create large-table indexes concurrently in production maintenance. |
| Partitioning | Safe synthetic range-partition proof and measured migration design. | No live order table rewrite. Use measured growth/retention criteria and migrate approved append-only tables only after staging rehearsal. |
| Pooling | Configurable minimum/maximum connections, bounded wait, optional per-transaction statement/lock timeouts, PgBouncer transaction-pooling compatibility (disable prepared statements), separate direct LISTEN URL. | Provision and measure PgBouncer, size total replicas/workers, test failover. |
| Read replicas | Optional read-only physical replica path for immutable catalogue image reads; primary fallback on lag/failure/miss; primary authoritative for checkout and authorization. | Provision actual replica, test lag and failover; expand to other reads only when correctness and query volume justify it. |
| Redis | Bounded connection pool and TTL jitter; distributed request and auth limits; shared WebSocket admission leases. | Production private TLS/ACL Redis with noeviction for coordination, memory limits, monitoring and HA; enforce shared auth limits. |
| Background processing | Existing durable PostgreSQL leased queue; bounded security cleanup, expired pending MFA cleanup, bounded push cleanup and guarded retry. | Independently run housekeeping and push workers; verify queue age, restart, duplicate delivery, provider failures and worker saturation. |
| WebSockets | Per-process and Redis shared global/per-user limits, expiring renewable leases, revalidation; existing Postgres LISTEN/NOTIFY + HTTP fallback. | Multi-replica and reconnect-storm tests, proxy WSS/timeout configuration. |
| Public images / CDN | Immutable catalogue image endpoint with ETag conditional read; optional HTTPS public media origin; private documents excluded. | Provision object storage/CDN or API-origin CDN, cache key/version policy and purge controls. No external object storage created here. |
| Frontend performance | Lazy route code splitting on all four apps; loading fallback, shared account-security screen; previous routes/business logic maintained. | Real low-end device, slow network, cold/warm start and app store builds. |
| Load / stress / spike / soak | Parameterized read-only HTTP load harness with status, rate and p50/p95/p99 metrics; short local profiles verified separately. | Realistic write/checkout/dispatch/location/payment and concurrent WebSocket mix with seeded test data; sustained and failover testing. A short endurance profile is not a soak test. |
| 20 million users | Capacity design and staged benchmarks below. | Actual sizing, monitoring, SLO agreement and production certification; registered users are not concurrent sessions. |

## 2. Upgrade on Windows (keep your working database)

1. Back up PostgreSQL (pgAdmin Backup with restore rehearsal); back up the existing backend `.env` and the persistent handover key. Preserve the old project folder. Extract the Phase 6 ZIP into a new folder.
2. In the new `swadconnect\backend` directory, copy your existing `.env` and the handover key or keep the same absolute key file location. Do not copy an old Python virtual environment; paths can break. Use a test DB first.
3. Run in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
notepad .env
```

Keep your working `SWAD_DATABASE_URL`; use the existing provider test settings if configured. Generate a persistent private key once using:

```powershell
.\.venv\Scripts\python.exe -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Place the output in **backend/.env** as `SWAD_FIELD_ENCRYPTION_KEY=...`. Never send or commit the value. Protect a recoverable backup in a secret vault. Every API and worker that decrypts must use the same key. Do not regenerate it at restart. Loss of this key prevents decryption. Do not rotate by merely replacing the value; a dual-key migration and backup restore test is required.

4. For the initial local → staging upgrade use explicit flags below. These are file contents, **not PowerShell statements**:

```dotenv
SWAD_ADMIN_MFA_REQUIRED=false
SWAD_REQUIRE_DOCUMENT_ENCRYPTION=false
SWAD_REQUIRE_SHARED_AUTH_LIMITS=false
SWAD_WS_REQUIRE_REDIS=false
SWAD_POSTGIS_ENABLED=false
SWAD_HSTS_ENABLED=false
SWAD_DISABLE_API_DOCS=false
```

Keep PostGIS true only if installed and already working. Start backend:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

The additive migrations 011 and, when enabled, 101 run automatically. Verify `http://127.0.0.1:8000/health` and `/docs` while local docs are enabled. Check privileges if your previous user is not the schema/table owner. Apply migrations once on an approved staging DB; inspect table size and lock impact for production. Do not rerun SQLite migration on an existing migrated database.

5. Project root, another terminal:

```powershell
npm ci
npm run typecheck
npm run build
npm run dev
```

Apps: admin :5181, partner :5182, rider :5183, customer :5184. Use your existing frontend env files; review the four `.env.example` files for the optional `VITE_PUBLIC_MEDIA_BASE`. Never place server secrets in VITE variables.

6. Open each connected app and sign in. Select **Account security**, see active sessions, revoke other sessions after password confirmation and review activity. The customer can export their own profile. The admin can review the security event queue and privacy requests. Existing OTP sign-in/recovery stays available where appropriate. No Twilio subscription is needed for TOTP.
7. Android: follow docs/mobile-apps.md; rebuild from this source so the new web bundle is included. For your Windows USB/emulator setup use the existing `npm run mobile:android` arguments described in that guide; use ADB reverse/10.0.2.2 as appropriate and a reachable local backend. Existing APKs do not contain this release. No new APK or iOS binary was produced.

## 3. Configure administrator MFA and encryption

- With MFA policy still false, sign in as each admin, open Account security → Set up authenticator → enter current password. Add the manual setup key to a time-based authenticator (6 digits, SHA-1, 30s); enter a valid code. Enrollment signs all devices out. Sign in again using password and a **new** code when the next step is available. A code already accepted for enrollment/login cannot be reused. Keep clocks synchronized; never paste the key into tickets. SMS OTP alone cannot bypass the enrolled admin factor.
- Enrollment can also be completed offline with the same database and key, especially before enforcing MFA:
```powershell
.\.venv\Scripts\python.exe -m app.connected.phase6_cli enroll-admin-mfa --email YOUR_ADMIN_EMAIL
```
- Recover a lost factor only with independent identity verification, backend operator access, approval and maintenance isolation. Enforce admin MFA first, then run `python -m app.connected.phase6_cli reset-admin-mfa --email YOUR_ADMIN_EMAIL`, provide current password and confirmation, and immediately enroll a new factor with the offline command. Current sessions are revoked. No self-service MFA reset or bypass. Do not turn policy off to recover an admin. Preserve audit trail.
- Migrate legacy private document JPEGs after a secure backup:
```powershell
.\.venv\Scripts\python.exe -m app.connected.phase6_cli encrypt-documents
```
The command requires explicit confirmation, processes bounded batches and is restartable. Check admin private image viewing and restore before enforcing `SWAD_REQUIRE_DOCUMENT_ENCRYPTION=true`. Old backups still contain legacy plaintext and need protection.
- Enable `SWAD_ADMIN_MFA_REQUIRED=true` only after admin enrollment succeeds. Enable shared protections with a healthy, private Redis; require HTTPS and configure `SWAD_HSTS_ENABLED=true` only on HTTPS deployments. Disable API docs in production and restrict origins to the actual four frontends. Keep access log query strings disabled or redacted; do not record request body, auth headers, provider secrets or setup responses.
- Production must use separate synthetic staging and production stores; managed secrets, least-privilege runtime DB role separate from migrations, trusted proxy IP handling (not arbitrary forwarded headers) and authenticated Redis with no eviction of rate/lease keys. The included Docker Compose is a **local development** stack, not a secure internet-facing deployment.

## 4. Operational/scaling configuration

### Database and pooling
Application uses bounded primary pools, configurable via `SWAD_DB_POOL_MIN` and `SWAD_DB_POOL_MAX`. All SQL transactions preserve existing serializable writes, not rewritten financial logic. Conflict 409 can require safe idempotent retry; timeout/overload yields 503. Candidate staging values: pool min 1, max 10, statement timeout 10,000ms, lock timeout 3,000ms (configure after measurement). Keep PostgreSQL as the source of truth.

Example capacity envelope (illustration only): 8 API processes × 10 connections, 2 workers × 5, 8 realtime LISTEN connections, 20 admin/migration/reserved connections = 118 potential primary connections, before other consumers. Separate replica pools add their own budget. Set budgets below measured managed database limits, account for all rolling-deployment replicas and leave headroom. Throughput is not guaranteed by increasing pool size.

Use transaction-mode PgBouncer for application traffic if installed and tested; `SWAD_DATABASE_URL` can point to it, `SWAD_PGBOUNCER_TRANSACTION_MODE=true` disables prepared statements; `SWAD_DB_LISTEN_URL` must be direct PostgreSQL (LISTEN requires a session). Prefer applying migrations in a controlled deployment job using the direct DSN. Verify transaction isolation, connection limits, failover and migration locking. No PgBouncer service was provisioned.

Replica URL `SWAD_PUBLIC_READ_REPLICA_URL` should be an authorized physical streaming read replica with read-only credentials; replay lag checked per checkout, max default 5 seconds. Only immutable public images use it. On missing/lag/failure, reads fall back to primary. No authenticated order/payment/session/private document routing to replicas. Test replica failover and primary saturation before launch.

### Partitioning and database plans
Run scripts/db/phase6_query_review.sql with pgAdmin Query Tool or psql on a representative **staging** database (read-only). Run phase6_partition_lab.sql on an expendable staging database: creates synthetic range partitions, runs EXPLAIN ANALYZE and rolls back. Real data remains untouched. If table volume/retention warrants partitioning, target append-only audit/event tables first; do not partition live orders blindly, because existing foreign keys, global unique constraints and payment idempotency depend on their current identity. Plan time-based partitions, adjusted primary keys, bounded migration batches, backfill/reconciliation, read switch, dual-write if needed, retention drop and rollback. Benchmark before approval. Security events use a bounded 90-day cleanup job; operational/legal retention policy still must be approved.

### Redis, workers and real-time
Use `SWAD_REDIS_URL` with one consistent `SWAD_CACHE_NAMESPACE` and identical primary DSN across replicas; differing DSNs deliberately isolate keys. Auth limits and socket leases require Redis when the corresponding flags are enabled. Catalogue cache remains optional and expires quickly; don't use cache for checkout correctness. Configure noeviction or an approved isolated coordination service and monitor memory. Redis WebSocket leases expire in 90 seconds and refresh; local and global limits apply. WSS and a direct PostgreSQL LISTEN connection are needed behind the proxy. HTTP fallback is available. No WebSocket token in URL.
Run backend workers in separate terminals:
```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
.\.venv\Scripts\python.exe -m app.connected.push_worker
```
The durable queue lives in PostgreSQL. Monitor dead/overdue jobs, worker lag, retries and lease recovery. Firebase still needs valid test credentials for real push; don't send private order details in push notifications.

### CDN and route bundles
Use an HTTPS CDN with origin mapped only to `/api/v1/catalogue-images/` and `/api/v1/food/`. Configure each frontend `VITE_PUBLIC_MEDIA_BASE=https://YOUR_MEDIA_HOST/api/v1` (API media base), rebuild. Public immutable uploads support ETag and cache; private KYC/docs, authenticated JSON, account/order data must never use CDN public cache. No cloud CDN was created. Current project keeps image blobs in PostgreSQL and optional replica reads; move to object storage later only with a controlled migration and integrity reconciliation.
Routes load as smaller JavaScript chunks, not app redesign; check cold start and fallback on slow mobile networks.

## 5. Testing and capacity

### Backend automation
Use an expendable PostgreSQL database (not the live one); PostgreSQL test harness creates/drops randomized schemas. Optional Redis and PostGIS tests require actual services.
```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
$env:SWAD_TEST_DATABASE_URL = "postgresql://YOUR_QA_USER:YOUR_QA_PASSWORD@127.0.0.1:5432/YOUR_QA_DATABASE"
$env:SWAD_TEST_REDIS_URL = "redis://127.0.0.1:6379/0"
$env:SWAD_TEST_POSTGIS = "1"
.\.venv\Scripts\python.exe -m pytest -q
```
Install PostGIS in the QA DB first using a suitable privileged database owner. Test environment must differ from production. Test business flows, RBAC and object authorization, revoked sessions, MFA replay, provider mock capture/refund, uploads, webhooks, privacy and real-time limits.

### Read-only load driver
In root, use the backend venv Python. Create a synthetic customer in staging, sign in with Swagger or your QA script; set the temporary synthetic bearer only in your local PowerShell environment (`$env:SWAD_LOAD_TOKEN = "SYNTHETIC_TOKEN"`). Never save it to a report. Default is health-only if no token; require customer to include catalogue and order history reads.
```powershell
.\backend\.venv\Scripts\python.exe scripts/performance/phase6_load.py --profile smoke --require-customer
.\backend\.venv\Scripts\python.exe scripts/performance/phase6_load.py --profile load --require-customer --output load.json
.\backend\.venv\Scripts\python.exe scripts/performance/phase6_load.py --profile stress --require-customer --output stress.json
.\backend\.venv\Scripts\python.exe scripts/performance/phase6_load.py --profile spike --require-customer --output spike.json
.\backend\.venv\Scripts\python.exe scripts/performance/phase6_load.py --profile endurance --require-customer --output endurance.json
Remove-Item Env:SWAD_LOAD_TOKEN
```
Use --short for a 3-second bounded local check of each stage. The default full endurance profile runs one hour; use a synthetic staging token with adequate expiry. Actual API admission limits may return 429; keep them realistic and separate test identities for a capacity lab. The driver is deliberately limited (1 request/sec/VU default, at most 5, <=30 users per supplied stage); use distributed k6/JMeter to measure larger workloads after staging is approved. Never run a stress test against live customers or providers. Default gate is <=1% errors and <=1000ms p95; tune as agreed.

### 20 million user planning (not certification)
Define daily active users, city distribution, orders/day, peak minutes, active delivery count, location cadence, browsing requests and retries. An illustrative scenario: 2M daily active users × 20 browse calls/day = 40M reads/day (~463 average RPS); if peak is 5x average, ~2,315 peak RPS just for browse. 100k active riders posting every 15s adds ~6,667 location requests/sec. These are **assumptions**, not observed demand. Measure actual p95/p99, error rates, database locks/IO/CPU, cache hit/evictions, pool wait, queue age, WebSocket reconnect/saturation, payment correctness, provider limits, cost/transaction; separately run mixed browse+checkout+dispatch+tracking, burst, 1–24h soak, process restart, failover, delayed gateways and recovery using synthetic data. Benchmark at stepped capacities against an agreed workload/SLO, stop on resource/error thresholds, and expand city by city. No claim that PostgreSQL or this release supports 20M concurrent users. Infrastructure, monitoring, disaster recovery and CI/CD release approvals are the next phase.

For independent security checks, see scripts/security/README.md. Respect provider test-mode credentials, not real customer PII.
