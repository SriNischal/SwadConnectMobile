# SwadConnect — provider integrations and identity review activation

**30 December 2026 | Cumulative release after production payment integration**

This release upgrades the existing four React web apps and their Capacitor Android/iOS source projects, the FastAPI backend and PostgreSQL database. All payment, order, settlement, support, dispatch and existing Phase 1–6 code remains. New schema migration: **017_provider_kyc_tracking.sql**. It is additive and is applied by the normal controlled migration workflow. Use an expendable staging database first. Do not run the old SQLite import again or replace your working PostgreSQL database.

## 1. Start locally on Windows

Extract the new ZIP to a new folder. From the `swadconnect` directory:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-integrations.txt
```

Securely copy your **existing working backend/.env** and persistent handover/encryption keys into the new environment, preserving PostgreSQL DSN, Redis and payment settings. If no .env exists, copy .env.example and edit it (do not overwrite a working file). All following examples are file content, not PowerShell statements. Substitute your own provider values; don't share them in screenshots/chat or commit them.

```dotenv
# Keep your existing successful PostgreSQL, payment, Redis and handover settings.
TWILIO_ACCOUNT_SID=AC_REPLACE_WITH_REAL_ACCOUNT_SID
TWILIO_AUTH_TOKEN=REPLACE_WITH_REAL_AUTH_TOKEN
TWILIO_VERIFY_SERVICE_SID=VA_REPLACE_WITH_REAL_VERIFY_SERVICE_SID

GOOGLE_MAPS_SERVER_KEY=REPLACE_WITH_RESTRICTED_SERVER_KEY

FIREBASE_PROJECT_ID=REPLACE_WITH_PROJECT_ID
GOOGLE_APPLICATION_CREDENTIALS=C:/private/firebase-service-account.json
FIREBASE_WEB_API_KEY=REPLACE_WITH_FIREBASE_PUBLIC_API_KEY
FIREBASE_AUTH_DOMAIN=REPLACE_WITH_AUTH_DOMAIN
FIREBASE_MESSAGING_SENDER_ID=REPLACE_WITH_SENDER_ID
FIREBASE_WEB_APP_ID=REPLACE_WITH_WEB_APP_ID
FIREBASE_VAPID_PUBLIC_KEY=REPLACE_WITH_VAPID_PUBLIC_KEY

# Preserve your existing field encryption key. Never regenerate on each run.
SWAD_FIELD_ENCRYPTION_KEY=REPLACE_WITH_PERSISTENT_32_BYTE_BASE64URL_KEY
SWAD_REQUIRE_DOCUMENT_ENCRYPTION=true
SWAD_REQUIRE_ONLINE_KYC=true
SWAD_TRACKING_REQUIRE_SESSION=true
```

Do **not** enable strict KYC on a working live marketplace until the existing restaurant/rider records are safely reviewed and operations have a transition plan. For a local demo, the last two strict flags may remain false; the updated UI still uses tracking sessions and rider document review when encryption is configured. Production always requires the GPS sharing session.

Only create a new field key if this deployment never had one. The following prints a random key; store privately and back up securely:

```powershell
.\.venv\Scripts\python.exe -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Before enabling encrypted-only restaurant documents, use the existing migration command on a backed-up staging copy when applicable:

```powershell
.\.venv\Scripts\python.exe -m app.connected.phase6_cli encrypt-documents
```

Check the environment/key is loaded before running that command (never replace the existing field key). Start FastAPI and the workers in three separate terminals from backend, with your .env available:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
.\.venv\Scripts\python.exe -m app.connected.task_worker
.\.venv\Scripts\python.exe -m app.connected.push_worker
```

The push worker is optional until Firebase is configured. The existing Docker compose supports an optional `push` profile; put the service account file outside the project, set `SWAD_FIREBASE_CREDENTIALS_FILE` in root .env to its absolute path and use the profile only after the database and credentials are ready. Production cloud tasks already have a separate push worker; configure their secrets and scaling using the existing infrastructure release process. Do not expose localhost HTTP on the Internet.

In another terminal, from the project root:

```powershell
npm.cmd ci
npm.cmd run dev
```

URLs: admin http://localhost:5181, partner http://localhost:5182, rider http://localhost:5183, customer http://localhost:5184; API docs http://127.0.0.1:8000/docs. Use the roles and ports in each application's Vite configuration. Check `/api/v1/integrations/status` and Admin → Platform Tools → Integration settings.

## 2. Twilio Verify

1. Create/enable your Twilio account and a Verify service. Copy the Account SID (AC followed by 32 hex characters), Auth Token and Verify Service SID (VA followed by 32 hex characters). The Verify service must belong to that account.
2. Configure allowed destinations, SMS and applicable account/region requirements. Live SMS may incur charges and requires provider eligibility; never bypass the provider's restrictions.
3. Open Admin → Platform Tools → Integration settings → **Check Verify service and push queue**. The check fetches the Verify service resource, confirms its account ownership and sends no SMS. 'Configured' only means syntax/presence; 'reachable' means the supplied service resource was retrieved. It does not prove SMS delivery.
4. Sign in using existing password, open Account security, verify your mobile number (current password required), sign out, test mobile sign-in and password recovery. Try the wrong code, expired code, repeated code, changed password and second role. Test customer verified-mobile signup separately.
5. For admin accounts protected by authenticator MFA, SMS cannot replace the authenticator. SMS recovery does not remove MFA. Public recovery responses remain generic to avoid account enumeration.

API changes: existing OTP endpoints are preserved; invalid service configuration now produces a clear 503; password hash binding prevents a challenge created under a previous password from completing. OTP codes are not stored. Settings/diagnostics report configuration without exposing credentials. Twilio docs: https://www.twilio.com/docs/verify/api/service

## 3. Firebase Cloud Messaging

Create one Firebase project and register each application separately using the IDs below. The web inbox continues to work without push. For web, register the web app, copy public configuration and web push VAPID key, enable FCM HTTP v1 and provide an authorized server credential via ADC. Deploy the UI and API through the same **HTTPS origin** for web service worker registration. Browser notification permission is required. The local Vite API proxy can be used to test on localhost in supported browsers.

| App | Package / bundle identifier |
|---|---|
| Customer | com.swadconnect.customer |
| Restaurant partner | com.swadconnect.partner |
| Rider | com.swadconnect.rider |
| Admin | com.swadconnect.admin |

**Android:** download the individual google-services.json for each Android registration. Put it in `apps/<app>/android/app/google-services.json` (local only, ignored by Git). The Gradle build includes Firebase Messaging and the native bridge when that file exists; otherwise it builds the credential-free stub and reports that native push is unavailable. Ensure Android 13+ notification permission and use a Google Play-enabled test device or emulator with Play services. Do a fresh connected APK build:

```powershell
npm.cmd run mobile:android -- all emulator
# For an HTTPS staging endpoint:
npm.cmd run mobile:android -- all https https://YOUR_STAGE_DOMAIN/api/v1
```

**iOS:** on macOS, register each app/bundle with Firebase, add matching GoogleService-Info.plist to its Xcode app target, add FirebaseCore and FirebaseMessaging products using Swift Package Manager (https://github.com/firebase/firebase-ios-sdk), enable Push Notifications capability in Xcode, configure the Apple APNs authentication key in Firebase, and sign with an eligible provisioning profile. The Swift source is conditional on Firebase modules. Test on a physical iPhone and archive using Xcode; no iOS signed build was produced here. Do not commit the Firebase service-account JSON, private APNs key, signing keystore or password.

**Both mobile and web:** sign in → Notifications → Enable push; accept OS permission. Trigger an order or verification event from a different connected role. Verify the system notification is generic, and opening the app's inbox shows the authorized details. Test disable, logout, another account, token refresh/resume and invalid token. Native refresh re-registers only an opted-in session. Backend registration accepts web/android/ios, removes only the calling session's registration, and worker retires permanently invalid registrations with an ownership fence. Queue is at-least-once; duplicates can occur, not guaranteed exactly once. A foreground in-app inbox works independently. A generic notification can still be in flight at logout. Live sending depends on provider credentials, supported device and running worker.

References: https://firebase.google.com/docs/android/setup ; https://firebase.google.com/docs/cloud-messaging/ios/client ; https://firebase.google.com/docs/cloud-messaging/manage-tokens

## 4. Google Maps and delivery tracking

Create a Google Cloud project and restrict separate keys. Enable Maps JavaScript API, Places API (New), Geocoding API and Routes API as applicable, plus billing. Restrict the server key to backend APIs/egress IPs and never embed it in the mobile/web bundle. The separate browser key is public by design, restricted to the authorized application origins and browser APIs. Configure each relevant app's .env.local:

```dotenv
VITE_GOOGLE_MAPS_API_KEY=REPLACE_WITH_BROWSER_RESTRICTED_KEY
```

For mobile WebView maps, test allowed origins with a dedicated restricted key or approved deployment approach. Do not leave unrestricted keys. The REST Places path provides a server-key alternative for customer autocomplete/address selection where a browser key is absent. Google Maps tiles still need browser map setup. Google Maps attribution is displayed beside provider suggestions; the normal Google widget supplies its own branding. Do not bulk-download locations or cache Places responses; verify provider terms for retained user-selected addresses and add required attribution/privacy notices before launch.

- Customer location picker: one address search field (live Google widget or server-backed field with a sample fallback), selected address details, GPS reverse lookup, manual address entry.
- Partner profile: locate kitchen via geocoding or GPS; review the pin and save it.
- Backend: stored restaurant/customer coordinates and delivery-zone/radius checks still control serviceability, not just city or suggested address. India-wide search does not imply SwadConnect serves every city.
- Rider: accept a delivery and **Share live location** on the active order screen. GPS permission is required. The backend issues a new opaque session, validates current assigned rider/stage, checks timestamp/freshness and accuracy, rejects old session writes, and removes the location after stop/cancellation/delivery/reassignment.
- Customer: open the matching order → Live delivery tracking. Google route estimates target the kitchen before pickup and the delivery address after pickup, with no fake GPS. The map and latest actual position update via existing scoped WebSockets and polling fallback. Route requests require a fresh reasonably accurate sample; coarse GPS can be displayed without ETA. This is a road-travel estimate, not a guaranteed delivery time.
- Foreground tracking only. App leaving the foreground stops sharing; if the network is lost or app is killed, stale GPS becomes invisible after 2 minutes. Background GPS continuity, native background service, battery optimization, field accuracy and actual ETA quality need separate device testing and review before public deployment. Do not claim historical location tracking.

References: https://developers.google.com/maps/documentation/places/web-service/place-autocomplete ; https://developers.google.com/maps/documentation/places/web-service/policies ; https://developers.google.com/maps/documentation/routes

## 5. Restaurant and rider verification

### Important scope

This is **secure document-based, authorized human review**, not automated identity, government, bank, licence-database, sanctions, biometric or eKYC verification. No external KYC vendor was named or authorized. Do not upload Aadhaar cards, bank details, PINs or unnecessary personal data. Test with synthetic/redacted documents until the business has reviewed its data collection notice, lawful purposes, retention, deletion and review procedure with qualified advisers. Before processing real IDs, establish approved proof types, expiry/recheck policy, appeal/escalation, least-privilege reviewer accounts, incident response, encrypted backup/key rotation and data-subject request handling. Official registry/authentication checks require an authorized process or contracted provider; no scraping is used.

### Restaurant partner

1. Save complete profile, FSSAI licence reference and location.
2. Business tools → Verification documents. Under strict KYC, submit current redacted FSSAI and business registration images (JPEG/PNG, ≤3 MB input, consent).
3. Admin → Restaurants or review queue → Business documents. Review current version and compare applicable authoritative registration records (FSSAI FoSCoS FBO Search: https://foscos.fssai.gov.in/). Add non-sensitive review note, approve/reject each.
4. After both documents are approved in strict mode, approve the restaurant and allow the partner to turn on order acceptance. Replacing required evidence sets the outlet to pending and disables acceptance. Existing orders are not automatically canceled.
5. Existing plaintext images require encryption migration first. Image access is authenticated, audit logged, no-store and version checked.

### Rider

1. Save name, city, vehicle and applicable registration details.
2. Profile → Verification options. Upload necessary redacted photo ID (not Aadhaar); for motorized vehicle, driving licence, registration and insurance. Cycle/walking profiles require identity evidence under the current application policy.
3. Each upload is MIME/dimension/size checked and re-encoded to strip metadata, AES-GCM encrypted using a persistent field key and document-specific associated data. No public image link. View and review are admin-only and audited. Replacement produces a new version, invalidates pending eligibility, pauses online status and rejects replacements during active assignments.
4. Request verification after all applicable current documents are uploaded. Admin → Riders / Review queue → Rider verification, open each current document, record review, and approve/reject the final request. Rejected evidence can be replaced and resubmitted. A material identity/city/vehicle change requires renewed review. Suspensions are lifted only separately by admin. Strict mode blocks legacy approval and online/assignment eligibility if the current approved review is missing.
5. Do not enable strict mode in production until grandfathered accounts are examined and stale legacy active flags are cleared by operations using approved procedures; checkout and new rider acceptance/assignment are guarded, but the public catalogue may still show pre-existing legacy outlets until an operational re-verification is completed. Existing deliveries remain finishable.

## 6. Read-only PostgreSQL smoke checks

Do not display private images, phone numbers, access tokens, password hashes or coordinates in exported QA reports. Run on a test DB with a role that has the appropriate read grants:

```sql
SELECT version, applied_at FROM swad_schema_migrations ORDER BY version DESC LIMIT 5;
SELECT platform, COUNT(*) FROM push_devices GROUP BY platform;
SELECT status, COUNT(*) FROM push_queue GROUP BY status;
SELECT active, COUNT(*) FROM rider_tracking_sessions GROUP BY active;
SELECT kind, status, COUNT(*) FROM rider_verification_documents GROUP BY kind,status;
SELECT review_mode, status, COUNT(*) FROM rider_verification_requests GROUP BY review_mode,status;
SELECT kind,status,COUNT(*) FROM restaurant_verification_documents GROUP BY kind,status;
```

Do not modify review, payment or tracking flags manually to bypass APIs. Use authorized workflows.

## 7. Verification checklist before launch

- Real provider sandbox/staging SMS and code-check delivery, password recovery and admin MFA guard.
- Web, Android and iOS notifications on real devices; app foreground/background, OS permission denial, logout, token expiry, invalid device and worker restart.
- Restricted-key live Places/Geocoding/Routes calls, route polyline, actual location in field, background limitation, reassign/stop/close/privacy scenarios, low/poor accuracy.
- Manual KYC authorized source checks, policy review, expiry/re-review and erasure/retention processes, accessibility and secure production storage and role/audit sign-off.
- Load and security testing with realistic event volumes and provider quotas. No test here establishes 20 million-user capacity.
