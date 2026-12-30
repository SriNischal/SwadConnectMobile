# SwadConnect — OTP, push, Google Maps, tracking and KYC implementation report

**Date:** 30 December 2026  
**Base:** SwadConnect-Production-Payment-Project.zip (previous cumulative version)  
**Release:** SwadConnect-Integrated-OTP-Maps-KYC-Project.zip

## Executive summary

The three requested workstreams have been implemented across the existing backend, database, shared UI, four web applications and Android/iOS source. This is a configured-provider-ready development/staging release, not a production launch or an assertion of live identity verification.

| Workstream | Development outcome | External activation remaining |
|---|---|---|
| OTP and password recovery | Existing login, enrollment, customer registration and reset hardened; provider configuration diagnostics and credential-change challenge binding | Real Twilio Verify service, account/token, regional eligibility, paid/live SMS delivery tests |
| Notifications | Shared authenticated inbox; Firebase web registration, optional Android/iOS native bridges, token lifecycle, queue retry and invalid-token removal | Firebase service account, web config/VAPID, per-app Android JSON or iOS plist/APNs, live push worker, actual device tests |
| Google Maps | Existing browser Maps widget plus server Places autocomplete/details, geocoding/reverse lookup; single address search; partner kitchen pin | Restricted separate server/browser keys, API enablement, billing/quotas, provider/device smoke tests |
| Live delivery tracking | Active assignment scoped GPS sharing session, consent, stale/out-of-order fencing, stop/reassign/close cleanup, route and ETA leg changes | Physical-device field tests, accuracy and route QA; background location service not implemented |
| Restaurant verification | Existing versioned evidence flow strengthened with encrypted strict review requirement, consent, current business document/approval gate | Operator review of required evidence, authorized registry checks, expiry/retention and re-review policy |
| Rider verification | Secure encrypted evidence upload, manual review, individual decisions, final eligibility request, resubmission, online/dispatch guards | Authorized real ID and registration checking process or contracted KYC provider, retention and operational/legal sign-off |

No live provider credentials, government API credentials, private documents or real customer data were supplied or embedded. Provider test responses were simulated. Government database/biometric/bank verification and native background GPS are explicitly not asserted. The source retains the earlier payment release and all previous application functionality.

## Architecture and functionality

### OTP

- Validate AC/VA SID shapes and presence together. Configuration states distinguish absent from malformed setup.
- Require a valid configuration for existing start/verify/registration routes; public unknown-account responses stay generic to prevent account enumeration.
- Bind a login/enrollment/recovery challenge to the account password hash at creation, rejecting the finishing step if the credential has changed in the meantime.
- Keep existing rate limits, provider-approved verification checks, one-time consumption, expiry, MFA restrictions, session revocation on password reset and verified mobile registration.
- Admin integration check authenticates the admin and fetches the Verify Service object against the configured account; no SMS is sent by this diagnostic.

### Push

- New registration platform field stores web/android/ios. Session ownership prevents another session from removing its token.
- Native-capable shared UI requests notification permission and FCM registration through the platform bridge. Refresh runs on resumed native app only for an active, opted-in session, with ownership checks. Disable and existing logout remove the server registration.
- Android Gradle conditionally enables Firebase Messaging when a matching google-services.json exists; without it, the credential-free build reports unavailable native push.
- Conditional Swift bridge registers APNs and FCM when Firebase products and configuration are present. User needs Apple signing, APNs capability and Firebase setup to compile/test that branch.
- Existing PostgreSQL outbox remains durable and bounded. The worker retires permanently invalid tokens without removing registrations transferred to another session, and retries transient failures. Push payloads are generic and private details remain in the authenticated inbox. Delivery is at-least-once, not exactly-once.
- Admin diagnostic shows queue counts, not a real FCM delivery health guarantee. Optional Docker push worker and server credential mount are included; local backend image avoids copying local secrets and databases.

### Maps and tracking

- New authorized server Google Maps proxy uses restricted server key, role checks, rate limits, India-only selection, minimal response fields and transient search session tokens.
- Existing Google Places widget remains when browser key is supplied. Server fallback integrates with the existing single input; sample/local/manual address entry stays available when provider unavailable.
- Rider start endpoint issues random session identity and expiry; subsequent sample is checked for assignment, stage, session, device timestamp and ordering. Stopped or superseded writers are fenced. Freshness is bounded to 120 seconds and the server rejects ETA when GPS accuracy is poor.
- Active sharing ends with app background, explicit stop, order closure/reassignment. A database trigger clears the location on assignment/terminal-state change. Maintenance clears expired location data and old closed session rows. Existing scoped WebSockets and polling fallback remain.
- Map uses real coordinates only; route/ETA target switches from restaurant to customer after pickup. No guaranteed delivery time or continuous background GPS.

### Identity and business verification

- Current version, identity digest, scope and reviewer status are enforced. PNG/JPEG content is bounded, validated and re-encoded, stripping metadata. Rider images always use AES-GCM with persistent encryption key and document-specific AAD. Strict restaurant mode requires encrypted current FSSAI and business-registration images.
- User submits redacted evidence with consent; no Aadhaar, bank data or unnecessary personal evidence should be uploaded. Admin-only authenticated, audited versioned evidence viewing; no-store response. Admin approves/rejects individual documents, then the eligibility request. Notes must avoid sensitive identifiers.
- Under strict mode, restaurant approval/acceptance and checkout require current approved encrypted business evidence. Required replacement pauses restaurant acceptance without canceling active orders.
- Rider identity, DL, RC and insurance are the chosen application requirements for motorized vehicles; cycle/walking use identity evidence. Upload/replacement invalidates pending reviews/eligibility, pauses online status, and does not interrupt an active delivery (replacement is blocked). Approved current final verification is required for strict online/accept/manual assignment. Dispatch also filters for approved document-review requests. Suspensions are not automatically lifted.
- Strict mode is opt-in to maintain compatibility with the user's existing local DB; enable only after staging migration and operational re-verification. Legacy public catalogue/online flags may need re-verification/cleanup before launch. Do not use the old offline admin action as proof of government ID checks. FSSAI FoSCoS manual link supplied. Document expiry automation, approved identity provider, retention/deletion policy and real review SOP are launch work, not invented provider successes.

## New and enhanced APIs

| Method and route (prefix /api/v1) | Purpose |
|---|---|
| GET /integrations/status | Provider configuration states and supported paths |
| POST /admin/integrations/check | Admin Verify service probe and push queue counters |
| POST /auth/otp/start, /auth/otp/verify | Stronger existing verified-mobile login/reset/enrollment |
| POST /auth/customer-registration/start, /auth/customer-registration/verify | Validated existing mobile enrollment on registration |
| GET /notifications/devices/status | Current-session registration counts |
| POST /notifications/devices, /notifications/devices/remove | Platform-tagged registration and session-scoped removal |
| POST /maps/autocomplete, /maps/place | India Places selection with session token |
| POST /maps/geocode, /maps/reverse | Kitchen forward and customer/partner reverse geocoding |
| POST /rider/location/{order_id}/start, /rider/location, /rider/location/{order_id}/stop | Consent session and fenced GPS writes |
| GET /tracking/{order_id}, /tracking/{order_id}/route | Authorized current position and road ETA |
| GET, POST /rider/operations/documents | Current rider evidence metadata and encrypted upload |
| GET /admin/rider-operations/{rider_id}/documents | Admin evidence metadata |
| GET /admin/rider-operations/{rider_id}/documents/{kind}/image | Authenticated versioned evidence preview |
| POST /admin/rider-operations/{rider_id}/documents/{kind}/review | Individual review decision |
| GET, POST /rider/operations/verification; POST /admin/rider-operations/{rider_id}/verification/review | Document-ready request and final decision |
| Existing /partner/operations/{restaurant_id}/documents and admin review routes | Strict encrypted restaurant KYC enforcement |

Migration 017 creates rider_tracking_sessions, rider_verification_documents, tracking cleanup trigger and indexes; adds password-binding, push-platform, observed timestamp and rider-review-mode columns, preserving prior rows through defaults. Existing outstanding OTP challenges issued before the migration require a new code after the update.

## Test execution and observed evidence

| Verification | Result |
|---|---|
| Complete PostgreSQL 17.12 + PostGIS 3.5.2 + Redis backend regression | **154 passed**, 0 failed, 0 skipped (397.31 seconds) |
| Focused OTP, push, provider setup, tracking and KYC plus previous related regression | **28 passed**, 0 failed (120.89 seconds); overlaps full suite |
| Final maintenance and cloud configuration checks after final edits | **14 passed**, 0 failed (29.96 seconds); overlaps full suite |
| TypeScript / production web builds | All 4 apps successful |
| Connected Chromium smoke | Admin, partner, rider and customer passed; viewport widths 320, 390, 768 and 1440px; selected new screens, notification inbox, no document-level overflow and no page exceptions |
| Android | All 4 emulator debug APK builds successful, expected package names; debug signatures verified, no real Firebase configuration |
| Native provider-enabled builds, physical devices and iOS archive | Not verified; require matching provider configuration, device/Apple setup |
| Live Twilio/Firebase/Google/identity integrations | Not tested; fixtures/mock responses only |
| Large-scale load, penetration and disaster recovery | Not performed for this release; no 20-million-user performance claim |

A headless UI first attempt used 127.0.0.1 instead of localhost for Vite and was blocked by connection refusal. Corrected the local harness to use localhost and all four role smoke checks passed. The tests did not exercise every UI interaction or all possible layouts. The warning in pytest is the existing Starlette TestClient/httpx deprecation. No real payment, SMS, Google billable request, push send or identity check was performed. QA databases and keys are synthetic and excluded from deliverables.

Evidence is embedded under docs/provider-integration-evidence (JUnit XML and browser smoke summary). Re-run with a dedicated test database/Redis and existing test fixtures.

## User activation

See docs/otp-push-maps-kyc-activation.md for exact provider setup, Windows commands, environment sample, CORS/local emulator instructions, KYC workflows, read-only pgAdmin queries and launch gates. Preserve the working PostgreSQL DB and existing persistent encryption/handover keys, back up first, and migrate using the existing startup or controlled deployment procedure. Never share provider secrets or private evidence in chat or commit them.

The supplied Android APKs (separate archive) are intended only for Android Studio **emulator** local testing using http://10.0.2.2:8000/api/v1. They are not a production release and have no Firebase configuration. Run FastAPI on your machine; preserve/append native CORS origins. To activate actual mobile push, add each provider configuration file and rebuild. iOS source is included, but iOS archive/signing requires macOS/Xcode and APNs.

## Source file inventory

The prior ZIP is the base. 52 existing files modified and 25 new source/evidence files plus this report are included. Generated emulator configs, debug HTTP manifest changes, build directories, databases, node_modules, keystores and credentials are excluded from the project ZIP; original secure default project configuration is retained.

### Modified files
- `.gitignore`
- `README.md`
- `apps/admin/android/app/build.gradle`
- `apps/admin/android/app/src/main/AndroidManifest.xml`
- `apps/admin/android/app/src/main/java/com/swadconnect/admin/MainActivity.java`
- `apps/admin/ios/App/App/AppDelegate.swift`
- `apps/admin/ios/App/App/Base.lproj/Main.storyboard`
- `apps/admin/src/components/RestaurantDocumentReview.tsx`
- `apps/admin/src/components/RiderOperationalReview.tsx`
- `apps/admin/src/pages/AdminOperations.tsx`
- `apps/customer/android/app/build.gradle`
- `apps/customer/android/app/src/main/AndroidManifest.xml`
- `apps/customer/android/app/src/main/java/com/swadconnect/customer/MainActivity.java`
- `apps/customer/ios/App/App/AppDelegate.swift`
- `apps/customer/src/components/LocationModal.tsx`
- `apps/partner/android/app/build.gradle`
- `apps/partner/android/app/src/main/AndroidManifest.xml`
- `apps/partner/android/app/src/main/java/com/swadconnect/partner/MainActivity.java`
- `apps/partner/ios/App/App/AppDelegate.swift`
- `apps/partner/ios/App/App/Base.lproj/Main.storyboard`
- `apps/partner/src/pages/PartnerOperations.tsx`
- `apps/partner/src/pages/Profile.tsx`
- `apps/rider/android/app/build.gradle`
- `apps/rider/android/app/src/main/AndroidManifest.xml`
- `apps/rider/android/app/src/main/java/com/swadconnect/rider/MainActivity.java`
- `apps/rider/ios/App/App/AppDelegate.swift`
- `apps/rider/ios/App/App/Base.lproj/Main.storyboard`
- `apps/rider/src/pages/Profile.tsx`
- `apps/rider/src/pages/RiderOperations.tsx`
- `apps/rider/src/pages/RiderTools.tsx`
- `backend/.dockerignore`
- `backend/.env.example`
- `backend/Dockerfile`
- `backend/app/cloud_entry.py`
- `backend/app/connected/actions.py`
- `backend/app/connected/auth_extensions.py`
- `backend/app/connected/dispatch.py`
- `backend/app/connected/domain.py`
- `backend/app/connected/notifications.py`
- `backend/app/connected/partner_ops.py`
- `backend/app/connected/providers.py`
- `backend/app/connected/push_worker.py`
- `backend/app/connected/rider_ops.py`
- `backend/app/connected/task_worker.py`
- `backend/app/connected/tracking.py`
- `backend/app/main.py`
- `docker-compose.yml`
- `packages/shared/src/native.ts`
- `packages/ui/src/components/ConnectedGate.tsx`
- `packages/ui/src/components/IntegrationStatus.tsx`
- `packages/ui/src/components/LiveTracking.tsx`
- `packages/ui/src/components/NotificationPanel.tsx`

### Added files
- `apps/admin/android/app/src/fcm/java/com/swadconnect/admin/SwadMessagingService.java`
- `apps/admin/android/app/src/fcm/java/com/swadconnect/admin/SwadNativePushPlugin.java`
- `apps/admin/android/app/src/noFcm/java/com/swadconnect/admin/SwadMessagingService.java`
- `apps/admin/android/app/src/noFcm/java/com/swadconnect/admin/SwadNativePushPlugin.java`
- `apps/customer/android/app/src/fcm/java/com/swadconnect/customer/SwadMessagingService.java`
- `apps/customer/android/app/src/fcm/java/com/swadconnect/customer/SwadNativePushPlugin.java`
- `apps/customer/android/app/src/noFcm/java/com/swadconnect/customer/SwadMessagingService.java`
- `apps/customer/android/app/src/noFcm/java/com/swadconnect/customer/SwadNativePushPlugin.java`
- `apps/partner/android/app/src/fcm/java/com/swadconnect/partner/SwadMessagingService.java`
- `apps/partner/android/app/src/fcm/java/com/swadconnect/partner/SwadNativePushPlugin.java`
- `apps/partner/android/app/src/noFcm/java/com/swadconnect/partner/SwadMessagingService.java`
- `apps/partner/android/app/src/noFcm/java/com/swadconnect/partner/SwadNativePushPlugin.java`
- `apps/rider/android/app/src/fcm/java/com/swadconnect/rider/SwadMessagingService.java`
- `apps/rider/android/app/src/fcm/java/com/swadconnect/rider/SwadNativePushPlugin.java`
- `apps/rider/android/app/src/noFcm/java/com/swadconnect/rider/SwadMessagingService.java`
- `apps/rider/android/app/src/noFcm/java/com/swadconnect/rider/SwadNativePushPlugin.java`
- `backend/app/connected/kyc.py`
- `backend/app/connected/maps.py`
- `backend/app/connected/migrations/017_provider_kyc_tracking.sql`
- `backend/tests/test_provider_kyc_completion.py`
- `docs/otp-push-maps-kyc-activation.md`
- `docs/provider-integration-evidence/browser-smoke-results.json`
- `docs/provider-integration-evidence/focused-backend-junit.xml`
- `docs/provider-integration-evidence/full-backend-junit.xml`
- `docs/provider-integration-evidence/post-final-maintenance-junit.xml`

- `docs/provider-integration-implementation-report.md` — this report.

## Suggested Git commit

```text
feat: complete OTP diagnostics, FCM push, Google Maps and secure KYC tracking flows

- Harden verified-mobile challenges and provider diagnostics
- Add native push bridges, session-scoped registration and invalid-token cleanup
- Integrate Google Places and geocoding with consent-scoped live tracking
- Add encrypted rider evidence and stricter restaurant/rider approval gates
- Add migration 017, QA evidence and provider activation documentation
```

## Remaining release gates

1. Activate and validate real provider accounts, restricted keys, quotas and billing. Do not enable live SMS/payments until approved.
2. Activate Firebase push worker; build and test provider-enabled Android and iOS.
3. Complete authorized manual review or contract an appropriate KYC provider; validate legal/business proof requirements, expiry, retention, deletion and data protection before real identity collection.
4. Field-test delivery GPS, background requirements if needed, actual route accuracy and poor-connectivity behavior.
5. Perform public launch security/privacy, load, deployment/observability, DR restore, operational approval and staged rollout; 20 million users requires capacity testing.
