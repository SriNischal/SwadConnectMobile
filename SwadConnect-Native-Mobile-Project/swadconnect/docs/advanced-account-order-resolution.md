# SwadConnect — Advanced customer accounts and order/refund resolution

## Scope and source basis

This is a cumulative update of the Advanced Mobile Reliability source, not a separate backend. It keeps the four apps, shared PostgreSQL backend, native Capacitor projects, Redis/PostGIS, existing order/payment flows, OTP/reset routes, tracking, maps, KYC and deployment configuration. No real credentials, provider transactions, APKs, local databases, or build caches are added.

### Customer account features

- Sign up with name and verified mobile number; email/password are optional as a pair. Existing users and email/password sign-in are preserved. Mobile-only users sign in by OTP, not an artificial email. For current-password-protected account operations, use OTP Forgot password once to set a security password.
- Guest access: read-only paginated public restaurant discovery by city/name/cuisine; only approved, accepting restaurants not on a day off. Menu examples are bounded and open status is shown. Guest access does not reveal private account, address or seller contact data. Actual address serviceability, checkout, favourites and account history still require authentication.
- Rotating customer refresh credentials, opt-in via `X-Swad-Session: rotate-v1`, 12-hour access expiry and 7-day absolute session-family lifetime. The backend stores credential hashes, not raw tokens. Renewal replaces access and refresh credentials in the same session, rebinds push registrations and detects reuse of a consumed refresh credential to revoke that device family. The client serializes renewal and reconnects realtime after rotation. It does not automatically retry business mutations. Refresh credentials are held in memory, not persisted to localStorage or insecure Preferences; closing/restarting the application can require sign-in again after the access token expires. Existing sessions and the other three roles retain legacy compatibility.
- Existing device/security activity, new-device/repeated-failure alerts, password reset, per-device revocation, account export and authorized profile privacy workflows are retained.
- Order push opt-out is respected; essential authenticated in-app order/security messages stay visible. The admin's in-app marketing campaign only reaches customers who explicitly opt in; SMS/email campaigns do not send automatically. The existing notification preference screen and new account controls share the same stored keys.
- Privacy readiness checks include active orders, scheduled/group orders, outstanding payment/refund review, unresolved item cases and other open support tickets. Actual deactivation remains admin reviewed with original authorization controls. Historical transaction/support records can be retained; this is not universal legal erasure.

### Order and refund features

- Existing immediate cancellation before kitchen acceptance remains intact. After acceptance/ready and before confirmed collection, customers can request a reviewed cancellation. Admin approval requires an affirmative no-pickup verification and server-side recheck. An accepted or ready order is not automatically put back into stock. Existing full online refund review is triggered for a cancelled captured order. Cancellation is not guaranteed.
- Delivered order item claims: missing, incorrect, damaged and food quality. Request within 48 hours (configurable later; chosen as a conservative product default here). The server uses the stored line and affected quantity, not a client-supplied amount, and limits claims to original quantity. Requests have per-customer idempotency keys; reuse with different details is rejected. Claims are linked to support tickets. The amount cap is allocated net food value, excluding delivery, tax, packaging, tips and donations, and rounded down in integer paise.
- Admin reviews cancellation or item cases, rejects, resolves without refund, or approves a bounded partial refund of a verified captured online payment. Approval reserves money but never calls a provider. Unsubmitted approvals can be withdrawn with a reason and are recorded in the timeline. An already submitted approval cannot be withdrawn/resubmitted via this interface.
- Explicit second action is required to submit an approved partial refund. Server serializes on payment, checks provider mode, exact captured order/payment, currency, amount, earlier refunds and cumulative amount. Only the approved partial amount is sent. Unknown, failed or pending outcomes are never retried as money movements, and unresolved submissions block another submission for that payment. Read-only provider reconciliation and verified webhook/background worker processing update the status. Refund IDs, receipt and amount are checked. A provider-processed result is not proof a customer's bank account has been credited. Full refund and partial refund mechanisms are kept separate.
- Customer order support history shows request, review, submission, pending/review/failed/processed and withdrawal events. Refund totals are visible on order summaries and admin payment review. The original order total is retained. Customer case details are visible to the authenticated owner and admin only.
- Existing contactless instructions remain; handover code verification remains required. Existing order and payment idempotency protection stays enabled.
- Policy and operational limitations: delivery-based claims are eligible for strictly partial online refunds, not total combined refunds on delivered orders. COD reimbursements, merchant/rider liability allocation, accounting/settlement adjustments and unreconciled provider failures need separate finance/support workflow. No automatic re-send after a timeout. The existing full-refund flow handles eligible cancelled/rejected orders. Scheduled/group orders retain their existing COD-only checkout (card/UPI reservation, escrow/split payment and host-online checkout require a separate design and testing). No real payment, bank payout, OTP, notification or external provider is enabled by this source alone.

## API additions (prefix /api/v1)

| Method | Path | Permission |
|---|---|---|
| POST | /auth/customer-session/refresh | Valid refresh token, one-use |
| POST | /auth/customer-session/revoke | Customer session-family credential |
| GET | /public/catalogue | Public read-only, bounded |
| GET | /customer/account/preferences | Customer |
| POST | /customer/account/preferences | Customer |
| GET | /customer/account/privacy-status | Customer |
| POST | /customer/operations/orders/{order_id}/cases | Owning customer |
| GET | /customer/operations/cases | Owning customer, cursor |
| GET | /customer/operations/cases/{case_id} | Owning customer |
| GET | /admin/order-resolution/cases | Admin, cursor and filters |
| POST | /admin/order-resolution/cases/{case_id}/review | Admin |
| POST | /admin/order-resolution/cases/{case_id}/refund/submit | Admin, explicit confirmation |
| POST | /admin/order-resolution/cases/{case_id}/refund/reconcile | Admin, provider evidence only |
| POST | /admin/order-resolution/cases/{case_id}/refund/withdraw | Admin, before provider submission only |

Existing /auth/customer-registration/start and /verify now permit a verified phone-only account. Existing /auth/me, order details, admin payment list, security sessions and privacy endpoints receive additive fields/guards. See OpenAPI at http://127.0.0.1:8000/docs.

## Database changes

Migration `backend/app/connected/migrations/019_customer_account_and_order_cases.sql` adds users.phone_only, sessions.refresh_until, customer_refresh_tokens, customer_order_cases, customer_partial_refunds and customer_order_case_events, with ownership/foreign keys, unique request references, conditional indexes and recovery indexes. It preserves old accounts, orders, and payments. Refresh rows cascade when their session is revoked. Do not manually edit refund or order status in SQL; use the API/admin review.

## Upgrade your existing Windows project (do not reset PostgreSQL)

1. Back up the existing PostgreSQL database, backend/.env, and the existing handover secret/key file. Stop the API/worker/apps.
2. Extract the new cumulative ZIP to a fresh folder. From the old project, copy your private backend/.env and handover key (if using the default local file, backend/data/swadconnect.handover.key) securely to the corresponding new path. Keep the same PostgreSQL connection and Redis configuration. Do not copy a venv, node_modules, or any secrets into Git. Keep secret values private; don't make a new DB or rerun the SQLite importer.
3. From the inner swadconnect folder, in PowerShell:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# If needed for configured providers:
.\.venv\Scripts\python.exe -m pip install -r requirements-integrations.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Local database startup migrates the existing schema; check migration 19 using `SELECT version, applied_at FROM swad_schema_migrations WHERE version=19;` on the correct database/schema, using an authorized database role. A deployed split-role environment uses the controlled existing migrator (`python -m app.connected.deployment migrate` with migrator credentials) before starting runtime replicas; see the deployment guide. For new provider setup, keep SWAD_PAYMENT_MODE=test and configure test-only provider credentials based on docs/production-payments.md. Do not enable live payments simply because tests pass.

4. In another PowerShell terminal, from backend:

```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
```

Use the same .env/Redis settings and existing push worker if configured. The worker performs payment evidence reconciliation (not repeated refund submission).

5. From the inner project root in a third terminal:

```powershell
npm.cmd ci
npm.cmd run dev
```

Admin http://localhost:5181 • Partner http://localhost:5182 • Rider http://localhost:5183 • Customer http://localhost:5184.
Existing user/admin login accounts should remain. Guest browsing can be used from customer sign-in. Customer > Account > More services > Account security and order detail > Order support & refund requests. Admin > Platform tools > Customer order & refund requests. Use payment test-mode data when testing partial refunds.

6. For mobile, all four native project source directories remain included. Rebuild/re-sync the native projects using the existing docs/mobile-apps.md and PHASE6-MOBILE-QUICK-START.md with the correct emulator/USB API URL. Old APKs do not contain this update. Use the same signing key to upgrade a previously installed package.

## Testing

Run backend tests against an isolated disposable PostgreSQL test database, optionally PostGIS and Redis (never production):

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
# Configure SWAD_TEST_DATABASE_URL, SWAD_TEST_REDIS_URL and SWAD_TEST_POSTGIS for test services.
.\.venv\Scripts\python.exe -m pytest -q tests/test_advanced_customer.py
.\.venv\Scripts\python.exe -m pytest -q
```

Frontend: `npm run typecheck` and `npm run build` at repository root. Live provider and real-device tests are separate release gates. See the implementation report for executed evidence.
