# Phase 3 — remaining core connected workflows (29 December 2026)

This cumulative release starts from the Phase 2 production-infrastructure project
(not the original Phase 3 ZIP). It preserves all four React/Capacitor applications,
FastAPI, PostgreSQL, Redis, optional PostGIS, the Phase 1 readiness controls,
Phase 4 operational flows, Phase 6 security controls, and Phase 2 cloud templates.
It adds three connected operational features without external-provider dependencies.
It is a local/staging-ready source delivery, not a public production launch.

## 1. Upgrade safely

1. Keep the existing working PostgreSQL database, persistent handover key, field
   encryption key, and backend environment configuration. Take a verified backup.
   Do not copy a sample database or run the optional seed on existing data.
2. Extract the new ZIP into a separate directory. Copy your private
   `backend/.env` from the previous working project. Preserve the original
   handover key file or its configured secret; otherwise existing delivery codes
   can no longer be generated correctly. Preserve the original field-encryption
   key for stored verification documents and MFA. Keep these files out of Git.
3. From the new `swadconnect` directory in PowerShell:

```powershell
npm ci
cd backend
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --env-file .env
```

4. In a separate PowerShell window opened at `swadconnect/backend`, run the
   existing background worker with exactly the same database, Redis, keys and
   optional provider configuration. If the keys are configured in `.env`, the
   backend's existing config loader reads it. Check that it is using the intended
   database before starting it.

```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
```

   If the process has a different current directory or its service is configured
   via the OS environment, pass that same configuration explicitly. For
   production use the existing Phase 2 worker container/service rather than a
   PowerShell window. Run API and worker on the same release.

5. In another terminal at `swadconnect`:

```powershell
npm run dev
```

   Admin http://localhost:5181, partner http://localhost:5182, rider
   http://localhost:5183, customer http://localhost:5184. API docs are available
   at http://127.0.0.1:8000/docs in local development.

### Database migrations

Migrations **014_phase3_dispatch.sql** and **015_phase3_support.sql** are
additive and create operational tables/indexes/functions. No existing order,
payment, account, or document is deleted. Local startup applies them when
`SWAD_RUN_MIGRATIONS=true` (default). For staging/production apply them using
the Phase 2 controlled migrator (`python -m app.connected.deployment migrate`)
under the schema-owner role, then use the existing restricted runtime role.
Do not grant the application superuser access. On an already large database,
measure index creation lock/duration in staging and schedule migration
appropriately. Back up and use a controlled rollback plan; do not drop new tables
once they contain dispatch or support records.

## 2. Automatic rider matching

**Admin → Platform tools → Dispatch.** Create/edit a city policy and explicitly
confirm it. Policies are disabled until an administrator enables them. Initial
form values are radius 5 km, offer 120 seconds, three automatic attempts and
₹2,000 cash exposure; these are configurable example pilot settings, not
universal business decisions. Cash limit includes the rider's stored cash in
hand and the current COD order; zero excludes COD automatic offers but permits
eligible online-paid orders. Automatic matching only applies within the chosen
city, and the radius is a straight-line distance to the restaurant's stored
order coordinate, not a road distance or ETA.

**Rider → Home → Nearby delivery offers.** Go online after verification. Tap
Share my location to share a single current position for at most five minutes;
refresh it when moving. No background location collection is started by this
feature. Use Stop sharing to delete the current point. Going offline, accepting
a delivery, identity change, and suspension clear the point as applicable.
An outstanding offer remains a separate accept/decline decision. Device
permission, secure browser context (localhost/HTTPS) or native GPS plugin,
and location accuracy of 250 m or better are required. No location permission
is required to use the existing manual request flow.

**Worker → order offer → rider acceptance.** The worker runs a bounded automatic
dispatch tick approximately every 15 seconds when operational, in addition to
its existing durable maintenance/reconciliation work. At most 20 due orders
are considered per tick and up to 100 expiring/disabled-policy offers cleared.
No-candidate orders are rechecked after a 60-second backoff. The database
selects verified, online, unblocked riders in the same normalized city with
a fresh consented position and no active delivery, rejects out-of-radius and
over-limit COD candidates, ranks by great-circle distance and breaks ties by
online-since then ID. A PostgreSQL advisory transaction lock coordinates worker
replicas; serializable writes and the existing unique active-rider index
prevent conflicting reservations. Real workload must still be benchmarked.

A selected rider receives an in-app offer with a finite server-side expiry.
The order retains its accepted/ready status and the existing `req` assignment
stage until the rider accepts. No customer name or exact delivery address is
revealed to a rider until acceptance; tracking details are also protected.
There is no auto-accept on the rider's behalf. Expired, declined and superseded
offers cannot be accepted via an outdated automatic request. The next eligible
rider can be offered the order until the configured cap. No eligible rider,
no position, no mapped restaurant, disabled policy, or exhausted attempts
leave the order available through existing manual operations.

Admin still has the existing manual assignment and reassign controls. A manual
assignment supersedes pending auto offers; cancellation closes an outstanding
offer. Disabling a city stops new offers and makes the old offer unavailable
for acceptance immediately; worker releases pending reservations on its next
tick. Previously accepted deliveries are not changed. History distinguishes
offered, accepted, declined, expired, superseded, and closed. All successful
acceptances use the existing pickup, restaurant confirmation, delivery code,
COD ledger, notifications and release-review logic. Push delivery requires
existing configured provider/device registration.

A manual claim may still happen before a worker finds a candidate. This is
intentional to preserve the functioning delivery marketplace. The automatic
offer policy limits *automatic* COD assignment, not existing manual policy.
Worker delays/outage can delay release of already-expired reservations: the
server rejects expired accept attempts and an admin can intervene using the
existing manual assignment. A position expires for matching after five minutes;
if the worker is offline, its physically stored row can remain until cleanup.
This is not continuous navigation, batching/multi-stop delivery, traffic-aware
routing, GPS anti-spoofing or a demand forecast.

## 3. Merchant promotion performance

**Partner → Offers → Offer performance.** Select 7, 30 or 90 days. The server
identifies the owned restaurant. At order creation, it stores the chosen
merchant offer ID and title, using the same largest eligible percentage
discount as before (smallest offer ID for a tie). This does not change prices,
coupon eligibility, charges, restaurant commission or settlement calculations.
The immutable snapshot allows reporting after an offer has been paused or
deleted. Historical merchant discounts without an offer ID are aggregated into
an explicitly unattributed bucket. Platform coupons are not attributed as
merchant offers. New orders only are attributed to a named offer.

Report shows actual order counts by delivered/active/cancelled-or-rejected,
delivered merchant discount and delivered food subtotal less that discount.
No fictional impressions, clicks, ROI, incremental sales or tax accounting.
Those totals exclude fees, GST, settlement and payouts. The response limits to
100 offer groups; the UI shows a warning if more groups exist. Data changes are
refreshed manually or by changing the period/restaurant. No new payment provider.

## 4. Admin support triage

**Admin → Support.** The existing ticket system now classifies known subjects
into operations, finance, customer support, onboarding, privacy and non-urgent
safety review. Historical and new tickets receive defaults when read.
Default internal first-reply targets from submission are operations 30 min,
finance 240 min, customer support 120 min, onboarding/privacy 1,440 min,
and non-urgent safety review 15 min. These chosen pilot targets are internal
follow-up goals, not promised SLA, staffing or emergency response.

Filter by queue or waiting/overdue/responded status. An admin can choose Route
on an open ticket, set the queue and target minutes (5–10,080), enter an internal
note and confirm. Server stores the override, actor and latest note and writes
an audit event with the selected queue and target. Targets remain measured
from original ticket creation. Existing reply and resolve actions are unchanged.
A stored reply is reported as responded; it does not prove the customer saw
the reply or provide a historical first-response timestamp. Existing resolved
tickets remain resolved. No auto-refunds, account blocks, delivery completion,
chatbot actions, or emergency dispatch. Existing release/privacy safeguards and
manual review continue to apply. All support operations remain admin-only.

## 5. API changes (/api/v1)

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | /admin/dispatch/policies | Admin | List up to 500 city policies |
| POST | /admin/dispatch/policies | Admin | Confirmed policy upsert |
| GET | /admin/dispatch/offers | Admin | Cursor-paged offer audit history |
| GET | /rider/dispatch/availability | Rider | Own current eligibility and location expiry; no actual coordinates returned |
| POST | /rider/dispatch/availability | Rider | Consented current position, bounded accuracy |
| POST | /rider/dispatch/stop | Rider | Delete user's opt-in position |
| GET | /partner/promotions/performance | Partner | Owned outlet, period week/month/quarter |
| POST | /admin/support/{ticket_id}/route | Admin | Confirmed human queue and target override |
| GET | /admin/tickets/page | Admin | Existing endpoint, optional queue and sla filters; adds triage fields |

Existing `/rider/actions/accept`, `/rider/actions/reject`, admin assign/cancel,
rider location, tracking, customer order, and offer creation APIs remain
compatible; some response fields are additive and pre-acceptance address
exposure is tightened by design. Existing bearer authentication and role
checks remain authoritative. No new environment variable or dependency is
required for these three features.

## 6. SQL inspection (read-only)

Use pgAdmin Query Tool on the intended database/schema with an authorized
read role. In a Phase 2 cloud schema use the correct search path.

```sql
SELECT version, applied_at FROM swad_schema_migrations ORDER BY version;
SELECT city, enabled, radius_km, offer_seconds, max_offers, cash_limit/100.0 AS cash_limit_rupees
FROM dispatch_policies ORDER BY city;
SELECT status, count(*) FROM dispatch_offers GROUP BY status;
SELECT order_id, rider_id, status, expires_at, resolved_at
FROM dispatch_offers ORDER BY id DESC LIMIT 25;
SELECT count(*) AS live_auto_offers
FROM dispatch_offers WHERE status='offered';
SELECT queue, count(*) FROM support_triage GROUP BY queue;
SELECT count(*) AS attributed_orders FROM orders
WHERE payload::jsonb->'merchantOffer' IS NOT NULL;
```

Do not query or export rider coordinates, customer addresses, passwords, keys,
handover codes or private identity documents just to verify dispatch. Do not
modify order stages, payment status or assignments directly in SQL.

## 7. Remaining production/advanced requirements

The original Phase 3 pilot's scheduled/group orders (COD), non-cash rewards,
stock counts, catalogue sharing, location-aware search/filtering and COD
reconciliation remain implemented. Later releases already added polygon
serviceability, PostGIS support, paginated discovery, rule-based recommendations,
restaurant encrypted document review, manual rider verification, controlled
full refund/settlement records, provider observations, security, CI/CD and
cloud templates. See prior reports for their limits.

Still required before calling the entire advanced roadmap complete:
- Production route optimization, traffic ETA and optionally multi-order batching;
  map credentials, budget and real-device validation.
- Secure rider KYC document lifecycle with approved data minimization and a
  verification provider; currently offline human rider review. Independent
  partner employee invitations, granular admin and employee RBAC, revocation,
  isolation and authorization testing.
- External provider live/test-account reconciliation and independently verified
  settlement/payout automation, partial refund/split payment rules, regulated
  stored-value wallet or paid membership (only after approved business/provider
  requirements). The current full refund workflow and bookkeeping are retained.
- Abuse/fraud investigation case management, referral/coupon abuse rules and
  rider incentive policies reviewed against actual operational data. No
  automated accusation or punishment. Dedicated search engine, full
  personalized ML recommendations/forecasting only if scale and product needs
  justify it, with instrumentation and privacy.
- Campaign scheduling/targeting, promotion impression/conversion analytics,
  paid ads/billing and dynamic pricing policy. Existing merchant offer
  attribution and order performance are now connected.
- Staffed support escalation/SLA operations, chat/masked calls, real emergency
  workflow and notification reliability review. Existing manual triage is now
  connected, not a substitute for trained staff.
- Real payments/map/OTP/push credentials and live-provider safety verification,
  native rebuilds, physical-device tests, accessibility and load/performance
  tests. Phase 2 cloud infrastructure still must be actually provisioned,
  configured, and exercised with disaster recovery and incident response.

No claim of 20 million user capacity is made. Production acceptance depends on
a defined peak concurrency/order throughput/location event workload, provider
contracts, payment/verification rules, a security review, successful staging
rehearsal, measured service limits and operational readiness.

## 8. Mobile source

The Android and iOS Capacitor projects are carried forward for all four apps.
Admin, rider and partner UIs changed; the customer UI is unchanged apart from
server-side protection of pre-acceptance rider details. Existing installed
Phase 1 APKs do not contain the new screens. Rebuild using the current mobile
workflow after configuring the backend URL, persistent signing key and native
toolchains. See `PHASE6-MOBILE-QUICK-START.md` plus the latest Phase 1 and Phase 2
guides. This source release does not include newly generated APKs or signed iOS
binaries.


## 9. Verification evidence and implementation report

**Result:** Core local connected workflows implemented and verified; public
production release remains gated. All verification used isolated synthetic
accounts and databases, not your live project database. The cumulative source
keeps Phase 2 infrastructure and all earlier work.

| Validation | Result |
|---|---|
| Previous 126 regression tests | All passed in final full run |
| Final full-suite execution | 132 passed, 1 test-harness failure of 133 |
| Corrected Phase 3 completion integration suite | 7 passed of 7 |
| Distinct regression tests verified | 133/133 across the full run and corrected targeted rerun |
| TypeScript checking | All 4 apps passed |
| Production Vite builds | All 4 apps passed |
| Controlled PostgreSQL migrator and restricted runtime privileges | Passed |
| Redis / PostGIS | Real local instances used; PostgreSQL 17.12, PostGIS 3.5.2 |
| Connected browser validation | All 4 tested role flows passed on retest |
| Responsive widths | 320, 390, 768 and 1440 px |
| Real installed native app, live provider, cloud, high-load testing | Not performed |

The first full regression (prior to adding support triage) passed 132/132.
The final full suite included the support test and produced 132 passes and
one fixture failure: the test helper used its HTTP-status parameter to pass
a query-string value. The server returned HTTP 200 and the correct finance
ticket results. Only the test was changed, moving the query parameter into
the URL. The corrected seven-test Phase 3 suite passed all tests. Therefore
all 133 distinct tests were verified across these runs; the entire suite was
not rerun a third time after the test-only correction. One test-client
deprecation warning is unrelated to these features.

### New backend cases

1. Role and policy authorization, explicit consent, location accuracy,
   disabled-by-default behaviour and manual request fallback.
2. Nearest eligible rider selection, stale coordinate and cash-limit exclusion,
   decline by unrelated rider, customer-address privacy, accept and full existing
   delivery-code completion.
3. Server-side offer expiry, next-rider retry, rejection, retry cap and manual
   assignment fallback.
4. Manual override, city disable and pending offer closure on cancellation.
5. Concurrent worker execution with no duplicate active rider assignment.
6. Real eligible offer attribution, tie-breaking, actual delivered totals,
   historical deleted offer, and restaurant ownership.
7. Support queue classification, overdue filter, confirmed admin routing,
   preservation of open/resolved state and role checks.

### Browser verification

Chromium was launched against the built apps with a real local FastAPI service,
the isolated PostgreSQL/PostGIS database and Redis, using a restricted runtime
role and a separate worker process. Browser viewport checks covered 320/390/768/
1440 px. The tested pages showed no document-level horizontal overflow or
JavaScript page errors.

- Admin: saved a city dispatch policy, filtered finance/overdue tickets, opened
  the routing modal and saved a reassignment. Initial browser test used an
  exact implicit-label selector that did not locate the modal select; a
  modal-scoped combobox selector corrected the test. Retest passed.
- Partner: opened Offers, saw a real attributed order, changed the reporting
  period and checked responsive layout.
- Rider: granted synthetic foreground location permission, shared a point,
  received a real worker-generated automatic request, accepted, and confirmed
  the exact delivery address was hidden before acceptance and visible after.
- Customer: authenticated and checked the real restaurant catalogue home at
  the four widths.

These are targeted connected smoke tests, not a comprehensive pass over every
historical screen, every device, browser, assistive technology, or every
possible negative path. The full backend regression covers prior APIs. The QA
evidence and full modified/new file manifest are included under
`docs/phase3-completion-evidence/`.

### Decisions made

Automatic matching is city-scoped and disabled until explicitly enabled; the
initial UI policy settings and support targets are proposed pilot defaults.
A five-minute single-location consent model avoids adding background location
collection. Manual acceptance remains mandatory and manual assignment remains
available. The worker uses straight-line distance, not paid navigation routing.
Promotion reports use actual order snapshots rather than invented analytics;
support uses human queues rather than a chatbot or automated financial action.
Authentication, payment ledger, handover-code flow and backend schema ownership
rules are preserved. No external secrets, user accounts, or production data
were touched. No new third-party application dependency or new APK was added.

## 10. Source manifest

- Baseline source files: 825
- Modified existing files: 18
- New files: 13 (including documentation and evidence)
- Total source files in cumulative ZIP: 838

### Modified existing files

- README.md
- apps/admin/src/index.css
- apps/admin/src/pages/AdminOperations.tsx
- apps/admin/src/pages/PlatformTools.tsx
- apps/admin/src/pages/Support.tsx
- apps/admin/src/types.ts
- apps/partner/src/pages/Offers.tsx
- apps/rider/src/components/DeliveryCard.tsx
- apps/rider/src/pages/Home.tsx
- apps/rider/src/types.ts
- backend/app/connected/actions.py
- backend/app/connected/domain.py
- backend/app/connected/rider_ops.py
- backend/app/connected/task_worker.py
- backend/app/connected/tracking.py
- backend/app/connected/views.py
- backend/app/main.py
- docs/phase3-business-workflows.md

### New files

- apps/admin/src/components/AutomaticDispatch.tsx
- apps/partner/src/components/PromotionPerformance.tsx
- apps/rider/src/components/DispatchAvailability.tsx
- backend/app/connected/dispatch.py
- backend/app/connected/migrations/014_phase3_dispatch.sql
- backend/app/connected/migrations/015_phase3_support.sql
- backend/app/connected/promotion_analytics.py
- backend/app/connected/support_triage.py
- backend/tests/test_phase3_completion.py
- docs/phase3-completion-evidence/file-manifest.json
- docs/phase3-completion-evidence/validation.json
- docs/phase3-completion-implementation-report.md
- docs/phase3-completion.md
