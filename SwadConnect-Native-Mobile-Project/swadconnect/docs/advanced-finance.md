# Advanced restaurant and rider earnings, settlement and payout management

## Release scope

This cumulative release extends Advanced Account and Order Resolution. It adds PostgreSQL migration **020**, the finance router and responsive connected UI screens for the administrator, restaurant partner and rider. The customer order/payment/refund experience, existing authentication and the four Android/iOS application source projects remain in place.

**This is accounts-payable accounting and external-transfer reconciliation, not automated bank transfers.** No endpoint receives bank-account details, PINs or credentials, initiates a transfer, or changes customer payment-provider balances. "Paid" means a SwadConnect administrator attested that an external transfer had completed and recorded its reference. Live bank status and beneficiary verification still need a licensed payout-provider integration and a controlled live-money pilot.

## Lifecycle

1. Deliver orders using the existing order flow. Amounts are from the immutable order snapshot, not today's commission settings or rate card.
2. Wait for the 48-hour delivery/claim window. For online orders, the intent must be completed with a gateway payment ID in the matching environment (test in local/staging, live in production); cancelled orders and legacy/unverified online records are excluded. COD orders require allocation of the exact collected order total to independently confirmed collection receipts. The restaurant must be approved and the rider verified, not blocked; the current configured document-review policy is checked.
3. Admin → Payouts → Refund liability: resolve pending claims through Order Resolution first. After a partial refund is processed, allocate it between merchant and platform. The merchant portion may be zero and cannot exceed the refund or remaining original restaurant net. Once allocated it is an immutable debit, carried forward even when the original order was already paid. Pending/ambiguous refund outcomes hold restaurant (not rider) earnings. This does not send another customer refund.
4. Admin → cash reconciliation: verify collection evidence and confirm a posted receipt. Then Admin → Payouts → COD allocation: select a delivered order and receipt belonging to the same rider; choose the amount. A receipt may be split across orders, or an order across receipts. One allocation per order/receipt pair; choose the amount carefully. Amounts cannot exceed either residual balance. Cash is not debited twice.
5. Admin → Payouts → Rider incentives: record earned credit with unique reference, amount and reason. Credits are separate from tips, base, distance and peak delivery pay.
6. Admin → Payouts → Payout batches: select payee, preview, create draft. Preview is bound to a fingerprint and cutoff; a changed preview requires refresh. Only one open batch per recipient, at most 200 entries and ₹10,00,000 per batch. Negative merchant carry-forward offsets future earnings; non-positive batches are not paid. If deductions consume the entire bounded batch, escalate for supervised reconciliation rather than bypassing the hold.
7. Review the batch and independently verify the payee and payment instructions before approving. In production, creator and approver must be two different admin accounts. Cancel an open batch only when no transfer was initiated. Cancelled batches remain visible and release their reservations.
8. Immediately before sending any funds outside SwadConnect, reopen the batch and verify the current approval, any new eligibility warning, exact amounts and verified recipient with the authorized finance team. If eligibility changed, cancel and recreate only if no money was sent. The app itself cannot tell if the bank transfer was initiated or completed.
9. After external confirmation, enter exact amount, completed transfer reference and verification confirmation. A duplicate reference or inconsistent total is rejected. If funds had already left the bank before a new eligibility change, explicitly attest the exception; the event is audited and any new refund debit carries forward. Do not use this exception to authorize payment.
10. Partners and riders can view paginated payout history, next eligible bounded amount, open and paid batch amounts, reference, component breakdown, and export a statement CSV. These are settlement records, not statutory tax invoices. The former per-order records remain read-only in the admin UI; their historical paid status is synchronized for base orders when a batch is reconciled.

## Money rules and state

Amounts are integer paise. Restaurant net = food gross less stored merchant-funded discount, commission and GST-on-commission as calculated by the existing settlement snapshot. The rider amount uses existing base/distance/peak/tip total; explicit incentive credits are added separately. Refund deductions only apply to the restaurant allocation; other platform portions are not charged to the rider. No tax, TDS or GST reconciliation rules are inferred beyond the existing contractual calculation.

Batch states: draft → approved → paid; draft/approved → cancelled with explicit no-transfer declaration. Unique source reservations prevent the same base order, refund deduction or incentive credit being allocated into two open/paid batches. Serializable writes, exact total checks and unique external transfer references prevent duplicate commits. The existing local-only legacy mark-paid API remains for backward compatibility with old test clients; in staging and production it is disabled. In all environments it refuses reserved/settled keys and orders with unresolved/refunded merchant liability. Use the reviewed batch workflow instead.

## APIs

All paths below begin `/api/v1`; use an appropriate bearer session. Lists are cursor-paginated. API docs at `http://127.0.0.1:8000/docs`.

| Method | Path | Role |
|---|---|---|
| GET | /admin/finance/payees | admin |
| GET | /admin/finance/preview | admin |
| GET, POST | /admin/finance/batches | admin |
| GET | /admin/finance/batches/{id} | admin |
| POST | /admin/finance/batches/{id}/review | admin |
| POST | /admin/finance/batches/{id}/record-transfer | admin |
| GET | /admin/finance/refunds | admin |
| POST | /admin/finance/refunds/{refund_id}/allocate | admin |
| GET | /admin/finance/cod-orders | admin |
| GET | /admin/finance/cod-deposits | admin |
| POST | /admin/finance/cod-allocations | admin |
| GET, POST | /admin/finance/incentives | admin |
| GET | /partner/finance/{restaurant_id}/summary | owner |
| GET | /partner/finance/{restaurant_id}/batches | owner |
| GET | /partner/finance/{restaurant_id}/batches/{id} | owner |
| GET | /rider/finance/summary | rider |
| GET | /rider/finance/batches | rider |
| GET | /rider/finance/batches/{id} | rider |
| GET | /rider/finance/incentives | rider |

Batch create fields: payee_type, payee_id, cutoff_at (from preview), expected_paise, fingerprint, request_key. Review: decision (approve/cancel), note, no_transfer_sent. Record transfer: amount_paise, transfer_reference, confirmation = VERIFIED EXTERNAL TRANSFER; transferred_despite_change (default false).
Refund: merchant_paise, note. COD: order_id, deposit_id, amount_paise. Incentive: rider_id, reference, amount_paise, note.

## PostgreSQL

Run only against a backed-up development/staging database first. Migration 020 is additive; it does not rewrite prior settlements. Apply through existing startup migration flow, or the existing release migration command (see deployment instructions). Verify:

```sql
SELECT version FROM swad_schema_migrations ORDER BY version DESC LIMIT 5;
SELECT id, payee_type, payee_id, environment, status, amount_paise, transfer_reference
FROM finance_batches ORDER BY id DESC LIMIT 20;

SELECT b.id, b.amount_paise, SUM(l.amount_paise) AS line_total
FROM finance_batches b JOIN finance_batch_lines l ON l.batch_id = b.id
GROUP BY b.id, b.amount_paise
HAVING b.amount_paise <> SUM(l.amount_paise);

SELECT order_id, SUM(amount_paise) AS allocated_paise
FROM finance_cod_allocations GROUP BY order_id;
```

The mismatch query should return zero rows. Do not manually change paid batches, reservations, receipt allocations or refund liabilities. Use separate databases for development, staging and production; never promote a test database/receipt into production. Online legacy payment records and direct historical cash collection records require separately supervised reconciliation; they are not silently marked eligible. Retain a database backup and the shared handover key from the prior project. Do not commit .env, credentials or test databases.

## Run on Windows (PowerShell)

Extract the complete project to a new folder. From its `swadconnect\backend` directory, keep the working PostgreSQL .env from the previous version (without sharing secrets).

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --env-file .env
```

In a second terminal from `swadconnect`:

```powershell
npm.cmd ci
npm.cmd run dev
```

Admin: http://localhost:5181/payouts ; partner: http://localhost:5182/payouts ; rider: http://localhost:5183/earnings ; customer: http://localhost:5184 . For mobile, use the existing scripts under PHASE6-MOBILE-QUICK-START.md to rebuild the Capacitor apps against the correct server. Old APKs do not automatically contain the new screens.

## Outstanding work before live payouts

- Provider beneficiary onboarding/bank account verification, encrypted tokenization, signed payout webhooks, idempotent transfer initiation and reversal/failed bank payout recovery.
- Granular least-privilege finance role and dual authorization at the provider/bank; production currently enforces separate creator/approver within the existing admin role, not granular finance permissions.
- Independent finance approval of refund liability and incentives, correction/reversal workflow, COD receipt correction, refund/dispute chargeback ledger, automated accounting reconciliation and statutory/tax reporting reviewed by qualified local professionals.
- Schedules, large-volume settlement runs and direct bank-statement imports; the current bounded batch workflow is deliberate, manual and cannot replace a general ledger.
- Live provider tests, production operational controls, security assessment and capacity/load testing. No claim of readiness for 20 million active or concurrent users.
