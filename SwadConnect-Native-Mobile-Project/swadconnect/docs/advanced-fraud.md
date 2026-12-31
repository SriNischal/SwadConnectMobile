# Advanced fraud detection and prevention

## Start and migrate
Back up the existing PostgreSQL database with the approved backup procedure. Use the cumulative project and retain your local backend/.env and persistent handover key; never copy production secrets into source archives. On normal startup the existing schema migration runner applies additive migration 023_fraud_monitoring.sql. Check `GET /ready` and `SELECT version FROM swad_schema_migrations ORDER BY version DESC;`. For a production-scale table, rehearse index locks and migration duration in staging first. Do not run destructive rollback or delete historical financial records. The new migration creates six tables and indexes; it does not rewrite existing orders or financial balances.

```powershell
cd swadconnect\backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
# Separate terminal:
.\.venv\Scripts\python.exe -m app.connected.task_worker
```
Use the existing PostgreSQL, Redis, PostGIS and provider settings. The worker reads .env via existing DB loader; supply process environment for other integrations as previously documented. `SWAD_FRAUD_MONITORING=false` suppresses new automatic observations (not manual/report workflows or existing holds). It is true by default, not required to be set.

## Operations

1. Open Admin → Fraud detection. Review recent counts and filter the investigation queue by status, category and database ID. Scores prioritize human review, not statistical probabilities or proof.
2. Inspect recent redacted evidence, any reporter concern, and timeline. Validate against independent business records; record a meaningful note. A report's subject is the reporter, not the accused. Open a separate manual investigation for a specifically identified subject rather than restricting a reporter.
3. Move an investigation to investigating, cleared or confirmed. Stale versions receive 409. New nonduplicate signals may reopen an investigation; old decisions are retained in the timeline.
4. Only a confirmed manual/rule investigation permits a compatible scope hold (1–72 hours). In staging/production, a different administrator must authorize a hold. No auto-ban or automatic hold imposed by risk score. Document verified evidence and proportional reason. Review/hold notes are admin-only; owner receives generic action restriction notification.
5. Active holds apply before new COD checkout and new online payment intents, schedule creation, coupon/reward use and referral linking, rating, new rider admission/assignment, new payout approval/queue/provider submission, or discretionary partial refund submission depending on scope. Existing orders and safety-critical operations remain available. Idempotent checkout replay, captured payment reconciliation, cancellation and mandatory full refund processes, already submitted payouts/reconciliation and recorded verified receipts aren't blocked. A hold cannot recall a provider request already in flight.
6. Release after review or let expiry become effective automatically. Maintenance records expiry and purges old registration digests. Expiry is checked transactionally during enforcement even without worker.
7. Customer, partner and rider Safety centre offers a generic restriction view with expiry and optional restaurant identity, report submission with optional owned order, and paginated own report history. Report status is not a risk finding. Internal evidence/score/notes stay admin-only. For immediate safety, delivery support, or mandatory refunds use existing Help & support functions.

## Rule coverage and defaults
Signals are review-only, server-derived and deduplicated per subject, rule, UTC day and source reference, except individual report/manual investigations. Evidence does not carry raw coordinates, shared peer IP, credentials, handover codes, bank/card info, receipts or provider payloads. User-entered notes may contain sensitive information; operators must not request it and should follow a documented retention/access policy.

| Rule | Trigger (conservative initial threshold, calibrate in staging) |
|---|---|
| Registration cluster | At least 5 registrations in UTC day from same direct peer; keyed digest expires after approximately 2 days; shared NAT/proxy can be legitimate |
| Sign-in failures | 5 known-account failed password/MFA events in 15 min |
| Unusual sign-in, refresh reuse | Existing trusted security event |
| Checkout velocity, large COD | 5 orders in 30 minutes; COD total at least ₹5,000 |
| Customer cancellations, restaurant rejections | 4 customer-initiated cancellations in 24h; 5 recently created restaurant orders rejected in 24h |
| Payment velocity, provider exception | 5 new payment intents in 15 min; creation/capture review |
| Promotion velocity, referral cluster | 4 active campaign/reward orders in 24h; 5 linked invitees in 24h |
| Refund/claim velocity | 3 order resolution cases in 7 days |
| Review cluster | 4 delivered-order ratings by same customer for one restaurant in 7 days |
| Handover failures | Existing five-failure code lockout triggered |
| GPS inconsistency | Consented sample, reliable reported accuracy, both time intervals, implausible movement; no coordinates stored in fraud evidence |
| COD receipt reuse | Normalized exact duplicate reference, including historical receipt; not proof of duplicate cash |
| Payout batch velocity, large batch | 4 batches in 24h; batch of ₹25,000 or higher |
| Payout exception | Existing provider reconciliation or terminal exception |
| Manual investigation, user report | Authorized admin/manual workflow or authenticated user report |

## API endpoints
All paths below use /api/v1. Admin routes require an authenticated admin (existing production MFA protections). Customer, partner and rider routes require matching role and scope. Cursor and limit parameters are bounded. All mutations use existing PostgreSQL transactional and request throttling patterns.

- GET /admin/fraud/dashboard?days=7 (or 30)
- GET /admin/fraud/cases?status=open&category=order&limit=20; optional subject_type, subject_id, cursor, status, category
- GET /admin/fraud/cases/{id}
- POST /admin/fraud/cases (subject_type, subject_id, note, request_key)
- POST /admin/fraud/cases/{id}/review (decision, expected_version, note)
- POST /admin/fraud/cases/{id}/holds (scope, hours, expected_version, reason, confirmation="TEMPORARY SAFETY HOLD")
- GET /admin/fraud/holds?active=true&limit=20
- POST /admin/fraud/holds/{id}/release (expected_version, reason)
- GET /{customer|partner|rider}/fraud/status
- GET /{customer|partner|rider}/fraud/reports?limit=20
- POST /{customer|partner|rider}/fraud/reports (category, order_id optional, message, request_key)

## Production follow-up
Run targeted adversarial and concurrency testing, table-size and query latency measurements, retention/anonymization and legal review, operator training/appeal process, incident escalation and alerting. Monitor false positives, false negatives, review turnaround and hold expiry. Consider provider fraud/chargeback signals, device attestation, network/identity correlation and ML only with privacy protections and labeled validation. Not a production-approved fraud model or proof of capacity at 20M users. RazorpayX payout functionality remains test-only. Do not deploy to production solely because tests pass.

Design guidance: OWASP Logging Cheat Sheet (https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html), OWASP Business Logic Security Cheat Sheet (https://cheatsheetseries.owasp.org/cheatsheets/Business_Logic_Security_Cheat_Sheet.html).
