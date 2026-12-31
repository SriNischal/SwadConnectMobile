# Automated restaurant and rider payouts / advanced reconciliation

Release: 31 December 2026. Builds on migration 021 (growth) and existing migration 020 (finance).
This release implements a test-only workflow. **No live transfer is possible from this module.**
The test provider and simulated data must always use a disposable QA database, not the production database.

## Architecture

- The existing finance ledger contains immutable order snapshots, approved refund liability, COD deposits and incentives. Each payable source is reserved exactly once.
- Eligibility still requires an approved restaurant or verified rider, live/test capture matching the environment or a verified COD receipt fully allocated to the delivered order, a 48-hour delivery hold, and refund allocation where applicable.
- The payout module uses five additive tables: beneficiary binding, schedule, attempts, attempt events and statement entries (the original finance ledger remains separate). All amounts are integer paise. Batch creation reserves every payable line in one serializable transaction.
- A beneficiary must be bound to the exact payee and mode. RazorpayX test GET fund-account verifies the account is active and bank-account type; an administrator independently verifies ownership against bank/KYC evidence and attests with an evidence reference. Full bank numbers and account names are not persisted by the payout module. Only last four digits, provider fund ID, evidence reference and audit details remain. One binding per payee/mode; verified for 30 days. Disable to pause future attempts. Account replacement is intentionally blocked until a separately audited change workflow is built.
- Schedule frequency is a rolling 1/7/30-day interval (not a calendar-month rule). Configure minimum/maximum in rupees. Review-only mode creates a draft; sandbox auto-submit mode is explicitly authorised by the administrator and creates/approves/queues a batch only if eligible. Limits block the entire batch rather than arbitrarily splitting amounts; open batches are skipped. The next date is calculated from the run time; missed intervals are coalesced.
- Worker claims one due payout every 10 seconds, bounded schedule scan of five due records; row locks, unique attempt key, fenced leases and serializable transactions. External I/O takes place after commit. A fresh eligibility check is done at claim, and a fund-account lookup immediately precedes a new create. A state change after an external request is sent can only be resolved by reconciliation; an already verified completed transfer is recorded rather than lost.
- Provider create uses a persisted UUID idempotency header, an immutable amount/recipient/reference and fingerprint of configured test debit account and key ID. At most three create requests per attempt, same key only, within 12 hours of the first attempt's creation; transient error backoff. Known IDs are fetched rather than recreated. Ambiguous/invalid evidence enters review. Maximum five attempts for a batch, each explicit retry only after confirmed terminal failure or blocked-before-send. Unknown outcomes keep reservations.
- Provider status and receipt are verified independently (identity, fund account, amount, INR, merchant reference, entity, known ID, UTR, fee and tax shape). A processed status without UTR remains pending. Signed webhook only wakes a matching known provider ID for a fresh GET; old/duplicate webhooks cannot book a payment. Periodic polls recover missed webhooks, including processing and completed test payouts. Manual recovery requires a provider ID and independently matching receipt; it never creates a payout.
- Batch remains approved until verified provider completion closes original ledger atomically; external manual marking/cancellation cannot bypass a pending attempt. A verified final failure keeps the batch reserved for explicit retry or controlled cancellation. If a later reversal affects a paid batch, historical records remain intact, a red exception and notifications appear, and new automated payouts for that payee are blocked. No automatic debit/reissue or manual override.
- Independent statement evidence uses a separate immutable importer with reference uniqueness and exact comparison of UTR, provider ID, principal, provider fees and tax. Imported evidence never moves funds or closes a batch. Reports include matched, missing statement, unmatched statement, mismatch, awaiting provider and needs review. All report totals cover the chosen period (max 31 days), and keyset pages export separately. Exact duplicate imports are no-ops; conflicts roll back atomically. Fees/tax are platform-side evidence, not extra deductions from the already-approved beneficiary amount.
- All changes are verified test states, not proof of cash movement. QA configuration is isolated and cannot use live Razorpay keys or production mode.

## Windows local setup

1. Back up existing PostgreSQL, source code and private .env/handover/encryption keys. Extract the cumulative project to a new directory. Create a dedicated QA database; use sample users/data rather than real customer or bank data. Copy the existing private .env only after replacing the DB URL to point to the QA database. Keep real secrets outside Git.
2. Backend (PowerShell from swadconnect/backend):

    py -3 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env

   Migration 022 runs automatically if local SWAD_RUN_MIGRATIONS is true. Controlled deployments run the project's migration job first. Never drop/recreate existing production tables to upgrade.
3. Set these nonsecret environment settings in the QA backend .env (restart both processes):

    SWAD_ENVIRONMENT=local
    SWAD_PAYOUT_MODE=simulator

4. Open a second PowerShell window in backend and run:

    .\.venv\Scripts\python.exe -m app.connected.task_worker

   db.py reads backend/.env for API and worker. Keep both running. Check http://127.0.0.1:8000/health and /docs.
5. From root:

    npm.cmd ci
    npm.cmd run dev

   Admin http://localhost:5181, partner 5182, rider 5183, customer 5184.
6. In Admin finance, select Automated payouts → Beneficiaries; select an eligible payee. For simulator, use a unique fake ID such as fa_SIM1001 and a synthetic evidence reference. Confirm ownership for the test record. The simulator returns a deterministic processed receipt with fake UTR, amount and zero fees/tax; it never uses the network.
7. In Payout batches preview, reserve and approve a positive eligible amount. Queue test payout; the worker closes the batch. Or configure a schedule, which first becomes due after the chosen rolling interval. Review attempts and event history. Partner and rider statements display status and next processing window.
8. For reconciliation use the CSV template. The six fields below are required; unquoted comma-separated values, maximum 100 rows, integer paise, ISO 8601 timestamp with timezone. Example only - replace every value with exact test evidence:

    provider_id,utr,amount_paise,fee_paise,tax_paise,statement_at
    pout_TEST123,TESTBANK123,2500,5,2,2026-12-31T12:00:00+05:30

   For simulator use the receipt ID and UTR shown in Admin attempt details. Obtain an actual independent statement export for RazorpayX Test; copy principal, fee and tax separately. A normalized CSV pasted into the UI is imported transactionally. Use the date filters; exported report is the current bounded page.

## RazorpayX test provider (optional)

RazorpayX onboarding, separate test credentials, test funding account and allowlisted server IP are needed. Use official docs:
- https://razorpay.com/docs/api/x/payouts
- https://razorpay.com/docs/api/x/fund-accounts
- https://razorpay.com/docs/api/x/payouts/fetch-with-id
- https://razorpay.com/docs/x/dashboard/test-mode

In RazorpayX test mode create a Contact and saved Bank Account Fund Account, verify ownership/evidence, obtain its fa_ ID. The integration does a read of that saved active fund account; it does **not** automatically create contacts, run penny-drop verification or collect bank numbers. Contact creation/validation remains a provider dashboard procedure.

Configure in private backend/.env:
- SWAD_PAYOUT_MODE=razorpay_test
- RAZORPAYX_KEY_ID (rzp_test_ prefix only)
- RAZORPAYX_KEY_SECRET
- RAZORPAYX_ACCOUNT_NUMBER (test debit account number)
- RAZORPAYX_WEBHOOK_SECRET (distinct from API secret)

For webhook use HTTPS /api/v1/payouts/webhook accessible to the provider with payout events (queued, initiated, processed, failed, reversed as available); sign with the configured test webhook secret. It is safe to test without a publicly accessible hook using polling. Test dashboard may require manually moving a payout through states. Keep the worker running. Never use live keys, bank accounts, live funds or public HTTP. No real provider calls were made during the delivered tests.

## API routes (all under /api/v1)

Admin authenticated:
- GET /admin/payouts/config
- POST, GET /admin/payouts/beneficiaries
- POST /admin/payouts/beneficiaries/{id}/active
- POST /admin/payouts/beneficiaries/{id}/schedule
- POST /admin/payouts/batches/{batch_id}/submit
- GET /admin/payouts/attempts (mode/state/batch/filter and cursor)
- GET /admin/payouts/attempts/{id}
- POST /admin/payouts/attempts/{id}/recover
- POST /admin/payouts/statements/import
- GET /admin/payouts/reconciliation (mode/from_at/to_at/cursor)

Partner/Rider authenticated: GET /partner/finance/{restaurant_id}/payout-settings and /rider/finance/payout-settings. Existing finance batch views include redacted status. Customers have no payout endpoint access.
Signed provider only: POST /payouts/webhook. No caller-provided value directly marks a payout paid.

## Production gates and remaining items

Production automation is intentionally not activated. Before allowing live money transfers: separate production provider account onboarding and contract approval; live payout mode with independent dual approvals and strict limits; provider bank validation/name matching and account-change workflow; automated bank statement ingest/API matching and reconciliation exception resolution, including reversals/corrections; applicable tax/commission policy and accountant signoff; authorization and fraud/velocity checks; account balances and daily exposure controls; provider sandbox certification, live canary with authorised real funds, disaster/replay drills and monitoring. No automatic reissue after a reversed paid transfer. A worker/provider outage is not proof a transfer failed. Do not reset attempt tables, change idempotency keys or release reservations manually. Investigate via merchant reference in test dashboard. Restore original provider configuration where necessary.
