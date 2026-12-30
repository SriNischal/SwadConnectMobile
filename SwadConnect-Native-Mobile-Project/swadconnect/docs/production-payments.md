# SwadConnect — Production payment integration
Updated 30 December 2026. Builds on the cumulative Phase 3 Completion project. This guide supersedes the payment portions of the older connected-integration and Phase 1 read-only reconciliation guides.

## Scope and activation status

Code and database changes implement Razorpay Standard Checkout, mode-aware intent/receipt handling, backend verification and capture-only order creation, safe retry/recovery, durable webhook ingestion, status reconciliation, admin-approved full refunds, and an HTTPS system-browser checkout handoff for Android/iOS. No real payment, refund, account activation, provider configuration, production deployment, or bank payout has been performed in this project update. Merchant account activation and successful staging/real-device/payment provider tests are release gates.

- Payment methods (UPI, cards, supported net banking, etc.) are selected in the provider checkout, not collected by SwadConnect. Availability depends on merchant account settings and the customer's device.
- Pay on delivery continues to use the original order path. Scheduled and group order payment remain COD only.
- No wallet, saved card tokens, partial refunds, split settlements, or automated restaurant/rider payouts have been introduced. These require separate requirements and verified provider capabilities.
- Test transactions must be separated from real orders, accounting records and production databases.

## 1. Install and migrate locally (Windows PowerShell)

Extract the new ZIP into a fresh directory. From the inner `swadconnect` folder, reuse your own working PostgreSQL (take a backup first). Do not overwrite your existing `.env`, handover key, encryption key or database. Copy the working backend .env into the new backend directory securely and check the path of any file-based keys. If you use an existing local database, keep its original URL and keys. Do not seed demo restaurants into a real database.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# Retain existing .env and add the payment variables below.
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Migration 016 applies on normal local API startup. In the cloud run the existing controlled migrator before releasing API/worker replicas. Verify in pgAdmin while connected to the correct database/schema:

```sql
SELECT version, applied_at
FROM swad_schema_migrations
ORDER BY version DESC;

SELECT id, status, provider_mode, amount, order_id, refund_status
FROM payment_intents
ORDER BY created_at DESC LIMIT 25;

SELECT provider_mode, status, COUNT(*)
FROM payment_webhook_inbox
GROUP BY provider_mode, status;
```

Amounts are stored as integer paise. Do not modify payment status or order identifiers manually in pgAdmin. Existing migrated intents are marked `legacy`. They may only use test-mode credentials; they are never automatically reclassified as live. Any historical real payments require a separately audited provider/account migration plan, not a blanket SQL update.

In another PowerShell tab from backend/:

```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
```

Leave background worker running. Existing Redis, notification worker and other services remain configured as before. In another tab from the project root:

```powershell
npm.cmd ci
npm.cmd run dev
```

Open the customer app at the displayed Vite port (normally http://localhost:5184), admin at 5181, partner 5182, rider 5183; if ports differ use the terminal output. Existing sign-in credentials still apply.

## 2. Configure Razorpay in TEST mode first

1. Sign into your own Razorpay dashboard and create test API credentials for your merchant account. Do not paste API key secrets or webhook secrets into chat or Git. The dashboard labels/options may vary by account.
2. Add the following to backend/.env, retaining the rest of the file. Use a separate randomly generated webhook secret, not the API key secret.
   ```dotenv
   SWAD_PAYMENT_MODE=test
   SWAD_ALLOW_LIVE_PAYMENTS=false
   RAZORPAY_KEY_ID=rzp_test_REPLACE_WITH_YOUR_KEY_ID
   RAZORPAY_KEY_SECRET=REPLACE_WITH_YOUR_TEST_SECRET
   RAZORPAY_WEBHOOK_SECRET=REPLACE_WITH_YOUR_SEPARATE_TEST_WEBHOOK_SECRET
   # Set only when a trusted HTTPS API origin exists for native browser checkout:
   # SWAD_PAYMENT_PUBLIC_ORIGIN=https://api-staging.your-domain.example
   ```
3. Configure automatic capture according to Razorpay's current payment capture documentation. The backend does not send explicit capture requests or fulfill authorised-only payments.
4. Restart API and worker so both read the same config. Visit http://127.0.0.1:8000/api/v1/integrations/status. Expect `payments:true`, `paymentMode:"test"` if the mode/key format and all three distinct credentials are present. `mobilePayments` is true only if an HTTPS public origin is configured. This endpoint checks configuration, not credentials. In admin Payment monitoring use **Check provider credentials**; that performs a read-only authenticated Orders API probe.
5. With a public **staging HTTPS** API origin, register webhook URL `https://YOUR-STAGING-API-HOST/api/v1/payments/webhook`. Use the matching test webhook secret, enable events `payment.authorized`, `payment.failed`, `payment.captured`, `order.paid`, `refund.created`, `refund.processed`, `refund.failed` where available. Do not enter localhost as a real webhook destination. No existing secrets should be copied into a public tunnel or a test system without approval.
6. Use Razorpay's published test payment instruments. Do not enter real card/bank credentials in test mode. Test network loss, retry, cancellation, full refund and worker restart. Check admin webhook queue and customer payment history.

## 3. Native mobile apps

The customer uses a system-browser checkout for configured HTTPS environments rather than relying on UPI app launches inside the existing Capacitor WebView. Native plugin opens a constrained HTTPS route. A random 30-minute ticket is stored only as a SHA-256 digest in PostgreSQL and travels only in the URL fragment, which the browser clears on load. The ticket is scoped to one intent and never carries an app bearer token or address. Browser exchanges it for the gateway's public key, server-validated amount and order ID only. Checkout verification is performed on the server. After paying return manually to the app, select **Check payment status**; lost callbacks are recovered by signed webhooks and worker polling.

For a connected QA Android emulator (local backend, test WebView checkout; live disabled):

```powershell
npm.cmd run mobile:android -- customer emulator
```

For the secure browser handoff on staging, configure `SWAD_PAYMENT_PUBLIC_ORIGIN` to your actual public HTTPS API origin, no path, credentials or query. Ensure API access from mobile browsers and the existing Capacitor CORS origins. Build:
```powershell
npm.cmd run mobile:android -- customer https https://YOUR-STAGING-API-HOST/api/v1
```

For iOS prepare on macOS with Xcode:
```bash
npm run mobile:prepare -- customer ios https https://YOUR-STAGING-API-HOST/api/v1
npm run mobile:open -- customer ios
```

Use actual Android and iOS devices with supported Razorpay test flows. Test UPI app launch/return and netbanking redirects, accessibility, app termination, and weak network. App builds targeting local HTTP are debug-only; production must use trusted HTTPS and approved release signing. A local WebView test cannot validate live UPI device behavior.

## 4. Payment state and operational recovery

| State | Meaning / action |
|---|---|
| creating / creation_review | A gateway creation response is uncertain. Never blindly create a second order. Locate provider order by receipt (internal intent ID) in dashboard; admin Link verified order queries provider and checks receipt, amount and currency. A signed capture event may also recover the missing link. |
| pending | No verified capture yet. Retry status, not a new charge. An authorised payment prevents reopening checkout. A failed attempt does not terminally fail the order. |
| completed | Exactly one local food order has been committed with verified capture. Partner and rider receive existing order updates; rider COD collection is zero. |
| captured_review | Funds captured but cart/address/stock/price changed or account unavailable. Review and refund if necessary; no fabricated order. |
| refund_required | Order cancelled/rejected after capture; admin reviews full refund. |
| refund_submitting / refund_pending / refund_review | Never resubmit an ambiguous refund. Gateway query and signed events recover its actual state. |
| refunded | Provider confirms the matched full refund was processed. |

Payment intents use server-priced paise and unique idempotency keys; repeated exact pending checkouts may alias to one payment/order. PostgreSQL unique constraints/serializable transactions protect fulfillment under concurrency. Changed cart data must be re-quoted. No replay can create a second order for the same intent. This is not a global prohibition on distinct customer orders. The payment history is bounded to latest 100; admin monitor has keyset pagination and reference search.

Provider order creation and refund submission occur outside DB transactions, with persisted intent states. Refund submission requires admin authorization, cancellation/rejection or captured-without-order, a provider capture check and no prior refund. Stable provider refund receipt and X-Refund-Idempotency value supplement local guards. The recovery worker never sends provider write requests. Partial/external conflicting refunds, multiple captures, legacy live intents and ambiguous records still require human review; investigate before further money movement. Keep evidence and reconcile the merchant dashboard/bank settlement rather than editing data.

Webhook endpoint validates raw HMAC using a separate secret. Signed payloads are deduplicated by raw-body hash and normalized references are persisted before returning 200; no bank/card/contact/raw webhook payload stored. Leased worker verifies provider records, retries boundedly with backoff, and eventually exposes dead events. Duplicate or delayed messages do not reverse completed refunds or duplicate fulfillment. Admin can view counts/latest 50 dead events and requeue current-mode verification after resolving source issue; it is a GET-only provider recovery, not a resend of money. An independent due-intent check recovers missing callbacks and refunds. Phase 1 observations are still read-only; the separate new worker performs verified local state transitions.

Worker telemetry emits DeadPaymentEvents, PendingPaymentEvents and OldestPaymentEventMs. Existing CloudFormation template includes two new alarms (dead or delayed events). Deploy those changes and route alerts to operations; they are not live until provisioned. Inspect stale pending intent reports, provider webhook delivery logs, payment worker state, and external reconciliation daily during pilot. A paid order with a mismatch or a dead event needs operator follow-up.

## 5. Live go/no-go checklist

Perform account activation with Razorpay, approved business/KYC/bank details, production merchant policy and enabled methods. Prepare HTTPS domain, secrets management, new production database (no test orders), production deployment, worker health checks, backups/restore, restricted admin access/MFA, alerting, PCI/security assessment, appropriate policy/compliance review and completed real-device UAT. Confirm automated capture and verified webhooks.

Only on an approved production deployment:
```dotenv
SWAD_ENVIRONMENT=production
SWAD_PAYMENT_MODE=live
SWAD_ALLOW_LIVE_PAYMENTS=true
RAZORPAY_KEY_ID=rzp_live_REPLACE_WITH_YOUR_KEY_ID
RAZORPAY_KEY_SECRET=REPLACE_WITH_YOUR_LIVE_SECRET
RAZORPAY_WEBHOOK_SECRET=REPLACE_WITH_YOUR_SEPARATE_LIVE_WEBHOOK_SECRET
SWAD_PAYMENT_PUBLIC_ORIGIN=https://YOUR-REAL-API-HOST
```

The app rejects live keys in local/staging or without explicit opt-in. Live intent creation also requires the new client checkout-channel marker, and Capacitor origins must use the native-browser channel. Retire older APKs before production. Test keys are not enabled on production. Store these variables in the existing cloud secret configuration (do not commit them). Configure same-mode webhook URL and secret in live dashboard and both worker/API processes. Use separate accounts/environments where possible and retain old secrets/records for controlled key rotation and retry windows. Do not perform real paid transactions or refunds without authorized test/operations approval. An authorized small-value pilot payment/refund and merchant/bank reconciliation is necessary before public rollout. Set SWAD_PAYMENT_MODE=off to disable new online collections; this also pauses payment worker provider recovery, so keep provider dashboard reconciliation staffed. For an incident involving pending real transactions, disable frontend sales and coordinate webhook/worker recovery rather than leaving money unresolved.

## 6. API routes added/extended

All listed routes are under /api/v1. Customer/admin routes enforce existing bearer authorization and role checks.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | /customer/payments/intents | Server-priced intent, safe retry |
| GET | /customer/payments/{payment_id} | Customer-owned current state |
| POST | /customer/payments/{payment_id}/verify | HMAC + authenticated capture |
| POST | /customer/payments/{payment_id}/reconcile | Read provider status; apply verified local outcome |
| POST | /customer/payments/{payment_id}/mobile-session | Issue short-lived browser checkout ticket |
| GET | /payments/mobile-checkout | Mobile browser page |
| POST | /payments/mobile-config | Ticket-authenticated public checkout settings |
| POST | /payments/mobile-verify | Ticket + signature + provider verification |
| POST | /payments/webhook | HMAC-signed durable inbox |
| POST | /admin/payments/{payment_id}/attach-order | Recover uncertain gateway order link |
| POST | /admin/payments/{payment_id}/reconcile | Verify provider status |
| POST | /admin/payments/{payment_id}/refund | Authorized full refund only |
| GET | /admin/payments/provider-check | Read-only gateway credential probe |
| GET | /admin/payments/inbox/status | Bounded per-mode counts |
| GET | /admin/payments/inbox/dead | Latest 50 dead event records |
| POST | /admin/payments/inbox/{event_id}/retry | Requeue authenticated reference verification |

## 7. Test plan

Use a disposable PostgreSQL test database and the project test environment. The backend tests use simulated provider responses; never use actual live secrets for automated tests.
```powershell
$env:SWAD_TEST_DATABASE_URL="postgresql://TEST_USER:TEST_PASSWORD@127.0.0.1:5432/swad_test"
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q tests/test_payment_production.py tests/test_integrations.py
```

Before go-live: test actual provider checkout success/decline/abandon/late capture, stale price and stock, duplicate charge controls, webhook delay/replay/bad signature, restart while processing, authz, full refund and dashboard reconciliation; for mobile test real browser and UPI app return; for operations test partner sees online order, rider collects no cash and admin monitors accurate payment status. Load test webhook throughput, provider quotas and worker backlog against planned traffic. Test disaster recovery of both DB and provider reconciliation. This release is not a certification for 20 million users.

Official provider references:
- https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps/
- https://razorpay.com/docs/webhooks/
- https://razorpay.com/docs/webhooks/orders/
- https://razorpay.com/docs/payments/payment-methods/upi/upi-intent/
- https://razorpay.com/docs/api/refunds/
