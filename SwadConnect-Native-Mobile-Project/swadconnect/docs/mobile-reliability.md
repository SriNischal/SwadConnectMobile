# Advanced mobile reliability — implementation and deployment
Date: 30 December 2026. Builds on the integrated OTP, Maps, Firebase push and KYC project.

## Scope
- Rider: explicit **Share in background**, while an active accepted delivery is assigned. Existing **Share while open** is retained for the web and as a mobile fallback. A persistent in-app indicator is available throughout the connected rider application, and Android provides a foreground-service notification with Stop sharing.
- Android: location foreground service, started from the visible rider UI following location and notification permission; no boot receiver, background-location permission, account bearer persistence or automatic restart. GPS/network fixes are processed natively, not by an inactive WebView.
- iOS: Core Location background mode, only during an explicit active sharing session, with an OS location indicator, HTTPS-only requests and no automatic resume after process termination. iOS source requires macOS/Xcode and real-device verification.
- Four apps: offline awareness, reconnect and resume-triggered refresh and WebSocket recovery; bounded request time; ambiguous POST failure reports that the result is unknown instead of replaying the request. Local sign-out does not wait for network completion.
- No new dependency or changes to payment, checkout, KYC, auth provider integrations, order workflows or database ownership.

## Backend: migration 018_native_tracking.sql
The normal authenticated rider requests POST /api/v1/rider/location/{order_id}/start with {"background":true}.
On success the server returns shareId, expiresAt and a tracking-only opaque credential. It stores only the digest of the credential and issuing login digest. The capability expires on the earlier of the issuing login expiry or 12 hours from sharing start.
Native service posts to /api/v1/tracking/native/sample with the capability as Authorization: Bearer and the JSON body order_id, share_id, lat, lng, accuracy, observed_at (unix milliseconds).
Only an active rider assignment and matching share are accepted. No customer/order/profile access is granted by the capability.
POST /api/v1/tracking/native/stop deactivates the session and removes latest coordinates. Foreground stop API remains compatible.
The existing order trigger deactivates tracking and removes location on cancellation, rejection, delivery or rider reassignment. Customer tracking additionally checks login expiry/revocation and rider blocked state. Replacement sessions invalidate previous credentials. Existing legacy records without a login digest keep the original migration-017 behavior. New sessions include the issuing login digest.
No extra location history table is added. Server exposes only a fresh latest position (maximum two minutes). Upload frequency is approximately 10–12 seconds when fresh location updates arrive, subject to OS/network behavior. Native samples older than 30 seconds are discarded locally. No historical GPS backlog is persisted or replayed. Failed requests use bounded backoff. When disconnected, revocation is best-effort; samples cease locally and the last server position expires naturally.
Do not log authorization headers or raw start responses. Use HTTPS in production. Android local emulator (10.0.2.2) or USB loopback HTTP is debug-only; iOS native tracking requires HTTPS.

## Windows local setup
1. Extract the project into a new folder. Back up existing PostgreSQL; keep your working backend/.env, production provider secrets and handover key securely outside the ZIP. Do not copy .env.example over the working file.
2. Run in PowerShell from the backend folder:
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --env-file .env
   ```
   If the venv is absent, create it with `python -m venv .venv` first. PostgreSQL/PostGIS and Redis must be running. Start the backend with the existing migration-capable database role in local development; production uses the established migration job before starting API replicas.
3. Verify http://127.0.0.1:8000/docs and query PostgreSQL:
   ```sql
   SELECT column_name FROM information_schema.columns
   WHERE table_name='rider_tracking_sessions'
   AND column_name IN ('native_digest','session_digest');
   ```
   Expect both column names. Never export capability digests or private coordinates.
4. In a second terminal from the project root: `npm ci`, then `npm run dev` for web, or `npm run mobile:android -- all emulator` for Android connected debug builds. Android Studio, JDK and SDK must be installed and configured. For a USB device: `npm run mobile:android -- all usb`, then `adb reverse tcp:8000 tcp:8000`.
5. Install using `adb install -r path/to/SwadConnect-rider-emulator-debug.apk`. If signing differs, use the same key or back up app state and uninstall the existing debug package before reinstalling (uninstall deletes local data).
6. Production builds: use `npm run mobile:prepare -- rider android https https://api.YOUR-DOMAIN/api/v1`, then your signed release process. For iOS, on macOS: `npm run mobile:prepare -- rider ios https https://api.YOUR-DOMAIN/api/v1`, open the Xcode project, configure signing, add Firebase/APNs if needed, and verify Background Modes / Location updates.

## Device acceptance checklist (not yet a physical-device pass)
- Sign into customer and rider, place/accept an actual test delivery, open rider location panel and tap Share in background, grant location and Android notification permissions.
- Customer uses Track order; verify new real/emulator GPS fixes, then lock screen and use Google Maps navigation. Verify timestamps continue with simulated movement; do not assume static GPS will produce new coordinates.
- Temporarily disconnect internet and restore; old fixes must disappear after two minutes; confirm no stored history is replayed and fresh updates return when connected.
- From rider notification or in-app bar, Stop sharing. Verify customer location is removed when online. Restart sharing, cancel/close/reassign order or revoke login; ensure native sharing shuts down on the next server rejection or expiry.
- Deny permission, disable GPS, disable notification channel, force stop or swipe away app, and verify graceful handling; restart requires explicit consent. OS suspension or force stop can prevent continuous updates; server expiry remains the safety net.
- Offline all four apps: show clear offline message, do not send new mutations; reconnect and verify fresh server state. Simulate a post-response timeout and confirm no silent resend; inspect actual outcome before manual retry.
- iOS: validate permission, lock-screen background movement, network recovery, force quit and user-visible location indicator on real hardware. Test Android 13+ and current Android target, low-memory, battery saver, OEM restrictions, app store disclosures.
- Use mocked/sandbox provider settings until production credentials are separately configured. Firebase notifications require real project configuration and signed test builds; Google Maps must be configured separately.

## Remaining scope
Crash reporting, version/update enforcement, deep links/universal links, app-store signing/submissions, physical-device battery/stress testing and at-scale infrastructure certification are not included. This implementation is not evidence of 20 million user capacity. Do not claim production sign-off until staging, physical-device, performance and provider acceptance are complete.
