# Advanced promotions, coupons, loyalty and referrals — migration 021

This cumulative release starts from Advanced Finance (migration 020); it does not replace its settlement, refund, authentication, tracking or catalogue logic.

## Campaigns

- Admin **Platform tools → Offers & campaigns** creates platform-funded coupons. Restaurant partner **Offers → Restaurant coupon campaigns** creates restaurant-funded coupons for the selected owned restaurant. Only restaurant owners may create restaurant-funded codes. Admin can view and pause any campaign.
- Configure percentage/fixed food discounts, or platform-only free delivery; start/end dates in IST, new/returning/all customers, saved-address city and optional locality, minimum food subtotal, total and per-account redemptions, per-order maximum saving, and total campaign budget. Terms are immutable after creation; pause and issue a different code to change terms.
- A coupon and point redemption cannot be stacked; automatic merchant discounts apply only when neither is selected. The existing free-delivery threshold remains independent. Free-delivery coupon requires an actual delivery-fee saving within its cap.
- Discover matching coupons against the actual saved address and server-priced cart; validate again when quoting and placing. Orders and redemption rows are committed in the same serializable PostgreSQL transaction; conflicting writes return retryable 409. Cancelled/rejected orders release campaign capacity. Active/delivered orders, including partial refunds, consume it. Existing hardcoded SWAD50/FEAST60 and legacy coupons keep original pricing; historical redemptions may not have attributed discount data.
- Merchant-funded discounts reduce the immutable merchant food settlement; platform-funded coupons and loyalty discounts do not. Historical merchant automatic-offer analytics remain separate from advanced coupon performance. Campaign analytics count committed, delivered, cancelled and attributed discounts; no invented impressions, uplift or ROI.

## Reward program

- Admin **Platform tools → Loyalty and referrals** configures delivery/referral points, new-award expiry days, eligible referral food subtotal and lifetime invitation limit, minimum/maximum redemption points, point conversion in paise, cart minimum and food-discount percentage cap.
- Redemption is deliberately **disabled by default**. Existing positive pilot awards are preserved, existing awards without expiry keep their original terms, new awards default to 180 days. Defaults are 10 delivery points, 25 per referral participant, ₹1 per redeemable point, 10–100 points per immediate order, ₹199 minimum food subtotal, maximum 20% food discount. Review commercial terms before enabling. Point value is the current policy, not a cash entitlement.
- Customer **Account → More services → Reward points & referrals** shows available points, referral code, recent awards, expiration, reversals and spends. Verified mobile numbers are required for redemption and, while redemption is enabled, new referral linking and qualification. A referral must be linked before any first order; no self-referral, cyclic referral chains or repeated linking. Qualified awards occur on the first eligible completed delivery, not signup or payment creation. Blocked inviters cannot qualify. Account/referral caps are not a complete multi-account or device-fraud engine.
- Customer checkout accepts explicit points instead of another offer, verifies policy, balance, expiry and cart limits server-side, then allocates FIFO by earliest expiry; order and allocation commit atomically. Immediate COD and verified online capture support points. Scheduled bookings and shared group cart cannot redeem points. Online quote/intent does not reserve funds or points: if eligibility changes before capture, the captured payment goes through the existing review/refund workflow, rather than silently changing the order.
- Cancellation/rejection restores original allocations (original expiry still applies) and reverses awards. A confirmed partial refund conservatively reverses all points earned on that order, including referral awards, but does not restore redeemed points. Full refund/cancel restores redeemed points. Already-spent reversed awards reduce future available balance until offset; never create a negative spendable balance, wallet cash, bank transfer or automatic money refund. Duplicate provider events and repeated cancellation do not duplicate adjustments. Prior historical refunds are not retroactively reprocessed.
- Admin reward activity window (7/30/90 days) reports actual awards, reversed awards, qualified invitees, links, spends, restored points and discounted amount for rows created in the selected window, with current states.

## API routes (all under /api/v1; authenticated role checks)

| Verb | Route | Purpose |
| --- | --- | --- |
| GET / POST | /admin/growth/campaigns | List with cursor / create platform coupon |
| GET / POST | /partner/growth/campaigns | List own scoped coupons / create restaurant coupon |
| POST | /admin/growth/campaigns/{code}/status | Pause or enable |
| POST | /partner/growth/campaigns/{code}/status | Pause or enable an owned coupon |
| POST | /customer/growth/coupons | Discover cart and delivery-location matching coupons |
| GET / POST | /admin/growth/reward-policy | Inspect / update reward policy |
| GET | /admin/growth/reward-performance | Actual aggregate activity |
| GET | /customer/rewards | Existing endpoint, expanded balance/terms/history |
| POST | /customer/cart/quote, /customer/orders, /customer/payments/intents | Existing checkout; optional integer reward_points field, coupon validation and server price |

The list returns {items,next}; pass next as after for following page. New campaign fields use rupees (cap/budget/minimum). Reward policy fields named *_paise use integer paise. Use OpenAPI at http://127.0.0.1:8000/docs. Existing APIs and clients remain compatible for normal orders without points.

## Database changes

Migration 021 extends platform_coupons (scope, locality, cap, budget and per-customer limit) and coupon_redemptions (actual cost), adds expiration/reversal fields to reward_ledger, three tables growth_reward_policy, growth_reward_spends and growth_reward_allocations, plus scoped/usage/activity lookup indexes. Existing records remain; no reset or seed required. For production use the controlled migrator and separate application role, back up first, and do not roll a new schema back by deleting rows.

## Windows upgrade

1. Back up the existing PostgreSQL database and handover/field-encryption keys. Extract cumulative archive to a new folder, retaining existing private backend/.env (PostgreSQL, Redis, current provider configuration). Never commit keys, secrets or real user data.
2. From inner swadconnect/backend run:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
   ```
   Local development applies migration 021 automatically unless SWAD_RUN_MIGRATIONS=false. Check /health and /ready. In a separate terminal start the existing worker if needed: .\.venv\Scripts\python.exe -m app.connected.task_worker.
3. From inner project root: npm.cmd ci; npm.cmd run dev. Admin 5181, partner 5182, rider 5183, customer 5184. Sign in with your existing role credentials.
4. In a disposable test database create a small campaign, quote and place a test order, check promo attribution and campaign usage. Configure reward policy; first use a verified test mobile account, earn delivery points, then test redemption and cancellation. Keep production redemption disabled until commercial, provider, tax, abuse and end-to-end verification is approved.
5. Android source remains in apps/{role}/android; iOS source remains in apps/{role}/ios. Rebuild using npm run mobile:android -- all emulator or npm run mobile:android -- all usb with the SDK/JDK setup in docs/mobile-apps.md. Local QA APKs are not production releases.

## Limits / next steps

This is a controlled growth implementation, not a production fraud, wallet or advertising platform. No funded points wallet, cash withdrawal, ad billing, promotion notifications, dynamic segmentation engine, coupon stacking, automated fraud scoring or actual bank payout is introduced. Existing platform standard coupon creation API is retained for backward compatibility; prefer the budgeted campaign UI for new codes. Provider verification, real mobile and load testing, production security auditing, rollout and business approval remain required. Aggregate reads and per-campaign serializable enforcement should be load tested on representative campaigns before launch.
