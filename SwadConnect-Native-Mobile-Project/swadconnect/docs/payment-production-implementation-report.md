# SwadConnect production payment implementation report
**30 December 2026 | cumulative Phase 3 source update | migration 016**

## Outcome

Implemented the production-oriented Razorpay collection and verified full-refund workflow in the existing SwadConnect project. All four web apps and native source projects are preserved. This is a code and QA delivery, not a live merchant activation. No real gateway requests, payments, refunds, credentials, bank payouts, production deploys or public domain configuration were performed.

### Implementation

- Test/live/off modes, production-only live opt-in, separate API/webhook credentials and mode tagging for intents. Test mode cannot be used on production. Legacy payment records are not eligible for live requests. Previous app builds must upgrade before making live payments.
- Server-controlled order amount in INR paise, provider order receipt, signature validation, matching IDs and captured state; in live mode provider order must also be paid. Online food orders use existing order workflow; COD remains unchanged and prepaid orders must not collect cash.
- Exact pending checkout deduplication across tab/device and stable nonce aliases; PostgreSQL uniqueness and transactional fulfillment. A stale menu/stock/price after capture enters review instead of creating an invalid order.
- Raw signed webhook validation and durable normalized reference inbox; worker claims with fenced leases, bounded retry, dead-event review and authenticated read-only gateway verification. No raw bank/card webhook data retained. Late and duplicate events do not duplicate orders.
- Independent automatic reconciliation for due pending captures/refunds; gateway order recovery by matching verified receipt. Existing read-only evidence still available. Admin action checks prior refunds, capture and order eligibility before full refund; stable refund receipt and X-Refund-Idempotency header; uncertain submission reconciles without sending another refund request.
- Admin payment monitor: provider mode, details, credential probe, recovery/attach order, check status, webhook backlog and dead-event retry. Customer checkout shows test mode, pending recovery and payment history.
- Android/iOS customer secure browser handoff: HTTPS origin, 30-minute intent-scoped hashed ticket, browser fragment removed before gateway script, server verification. Native live checkout requires configured system-browser flow; local test WebView is not a live validation. Partner/rider use existing payment-tagged order flow.
- Cloud secret configuration allowlist and worker telemetry/dead-event & age CloudWatch alarms. Deployment of those resources remains pending.

## Verification

| Test | Result |
|---|---|
| Full backend regression on isolated PostgreSQL 17.12 + PostGIS 3.5.2 + Redis | 148 passed; 0 failures, errors or skipped |
| Final targeted regression after last production channel and worker/telemetry modifications | 26 passed (15 new payment cases plus existing integration and platform coverage) |
| Customer, restaurant partner, rider, admin web production builds | 4 of 4 passed |
| Hosted mobile-browser checkout offline provider simulation at 320, 390, 768, 1440 px | 4 of 4 passed |
| Customer Android emulator debug build (Capacitor native browser bridge) | Gradle assembled successfully; final customer web bundle built separately after checkout-channel guard update |
| Real Razorpay API and transaction test | NOT RUN |
| Actual Android device / UPI browser-return test | NOT RUN |
| iOS compilation, signing, actual device | NOT RUN; macOS/Xcode required |
| Cloud provisioning, load and failover test | NOT RUN |

The full suite includes 15 new payment cases and prior 133 backend cases. The final 26-test run is a subset, not additional distinct cases. The test environment used a simulated Razorpay adapter; no real financial transactions. A single pre-existing Starlette TestClient deprecation warning occurred. The new checkout page browser test used a simulated provider script and intercepted API calls; not a live payment provider or actual device. Native mobile bridge was compiled for Android, but installing/rebuilding current APKs is separate. Final source includes no generated Android APK or dependencies.

### New test coverage

Mode and key safeguards; checkout alias and COD conflict; wrong signatures/amount; cross-mode access; live paid-order gate and previous client upgrade; durable webhook replay and out-of-order handling; worker recovery without callback; uncertain order creation and verified receipt link; early webhook recovery; refund timeout with no repeated write; partial refund blocking; mobile ticket ownership/expiry/signature; concurrent verification; dead-event retry and role access; provider refund idempotency headers; admin credential probe.

## Remaining before public launch

1. Activate your Razorpay merchant account, configure separate test and live credentials, supported payment methods, automatic capture, HTTPS staging/production webhooks and public API origin; provider account is user-controlled.
2. Run the provider sandbox end-to-end with test instruments on web and physical Android/iOS devices. Verify actual Razorpay UPI and card support, cancellation, late capture, provider refund confirmation, live notifications, admin access and bank/merchant reconciliation.
3. Review production deployment, payment security, business/merchant compliance, access, alerts, quotas, disaster recovery and concurrency/load. Run authorized controlled pilot after the staging gate. Do not consider this evidence of capacity for 20 million users.
4. Partial refunds, cross-order allocations, reconciliation against bank settlements, automated partner/rider payouts, wallets, split payment and risk workflows remain separately scoped. Multiple captures, ambiguous/legacy records and externally conflicting/partial refunds require manual investigation. No automatic monetary write is sent by the recovery worker.
5. iOS source is present but requires Xcode and release validation. Native mobile code requires new builds before live mode. A public HTTPS origin is required, not localhost.

## How to run

See **docs/production-payments.md** in the ZIP for Windows PowerShell, pgAdmin verification SQL, Razorpay dashboard configuration, .env examples, API catalog, browser/Android/iOS steps, states and release gates. Preserve your existing database, keys and .env. Migration 016 applies automatically on local startup; use controlled migrator in cloud. Restart API and task worker with identical test configuration. Do not share secrets or enable live mode prematurely.

## Modified files

- `README.md`
- `apps/admin/src/pages/AdminOperations.tsx`
- `apps/customer/android/app/src/main/java/com/swadconnect/customer/MainActivity.java`
- `apps/customer/ios/App/App/AppDelegate.swift`
- `apps/customer/ios/App/App/Base.lproj/Main.storyboard`
- `apps/customer/src/pages/Checkout.tsx`
- `apps/customer/src/services/payment.service.ts`
- `backend/.env.example`
- `backend/README.md`
- `backend/app/cloud_entry.py`
- `backend/app/connected/admin_ops.py`
- `backend/app/connected/domain.py`
- `backend/app/connected/notifications.py`
- `backend/app/connected/payments.py`
- `backend/app/connected/providers.py`
- `backend/app/connected/reconciliation.py`
- `backend/app/connected/task_worker.py`
- `backend/app/connected/telemetry.py`
- `backend/tests/test_admin_ops.py`
- `backend/tests/test_integrations.py`
- `docs/connected-integrations.md`
- `infra/aws/generate.py`
- `infra/aws/platform.json`
- `packages/ui/src/components/IntegrationStatus.tsx`
- `packages/ui/src/components/PaymentLedger.tsx`

## New files

- `backend/app/connected/migrations/016_payment_production.sql`
- `backend/app/connected/payment_worker.py`
- `backend/app/connected/mobile_checkout.html`
- `backend/tests/test_payment_production.py`
- `apps/customer/android/app/src/main/java/com/swadconnect/customer/PaymentBrowserPlugin.java`
- `docs/production-payments.md`
- `scripts/payment_browser_smoke.py`

Evidence: local regression summary and offline browser results are included under docs/payment-implementation-evidence. Source archive includes the previous cumulative project, without local secrets or generated build output.
