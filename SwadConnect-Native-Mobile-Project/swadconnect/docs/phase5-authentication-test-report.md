# SwadConnect — sign-in OTP and forgot password

## Executive summary

Implemented improvements to the existing verified-mobile authentication capability for the customer, restaurant partner, rider and admin applications. The project baseline is the consolidated Phase 4 Admin source ZIP used in the Phase 5 E2E report. The original archive and the user's PostgreSQL database were not modified; development and testing used an isolated source copy and disposable PostgreSQL instances.

The prior code already contained Twilio Verify endpoints and minimal authentication dialogs. This release completes and improves the shared UI and hardens existing challenge handling rather than duplicating those routes or introducing an incompatible account system.

## Implemented functionality

| Feature | Result |
| --- | --- |
| Email/password sign-in | Retained for all roles |
| Mobile enrollment | Current password plus authenticated account and SMS verification required |
| Sign-in with OTP | Previously verified mobile, role-scoped challenge and provider code |
| Forgot password | Enter verified mobile, SMS OTP, new password and matching confirmation |
| Resend | Countdown based on backend response; server enforces a 60-second cooldown |
| Code expiry | Five minutes from challenge creation; UI countdown and server enforcement |
| Incorrect codes | Safe errors, five-attempt maximum per challenge |
| Replay | Single challenge consumption, concurrent replay rejected |
| Password visibility | Accessible checkbox with masked passwords by default |
| Successful reset | Visible confirmation on sign-in screen; password scrypt hash updated, sessions/devices invalidated |
| Unknown phones | No SMS; generic public response, no explicit account existence disclosure |
| SMS provider errors | Generic public start response, safe check error messages |
| Admission control | Existing process-based throttling plus shared Redis limits when configured; database phone rate limit |
| Mobile | Shared responsive React source used by Capacitor apps; new APK rebuild needed |

No new database migration is needed. Existing verified_phones and otp_challenges tables, users, sessions and audit records are reused. No fixed OTP, development bypass or provider credential was added to the application.

## Test results

Executed against isolated PostgreSQL 17.12; provider calls simulated with synthetic values. Full regression enabled the previously available real Redis tests but deliberately left the known optional PostGIS migration issue disabled; no SMS, payment or other real provider action was sent.

| Check | Executed | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: | ---: |
| Targeted backend suite (new authentication + existing integrations/customer operations) | 20 | 20 | 0 | 0 |
| Full backend regression | 108 | 106 | 1 | 1 |
| Independent retest of failing existing rate-limit test | 1 | 1 | 0 | 0 |
| Connected browser checkpoints | 16 | 16 | 0 | 0 |
| TypeScript checks | 4 | 4 | 0 | 0 |
| Final Vite production builds | 4 | 4 | 0 | 0 |

The targeted backend suite is a subset of the full regression, not additive. Browser tests are connected checkpoints (four per role) with real frontend and backend/database; SMS provider is simulated. Viewports: admin 1440px, partner/rider 390px and customer 320px. The browser runs checked horizontal fit and uncaught JavaScript errors in the exercised flow; they are not full device testing.

### Browser checkpoint results

| Role | Password login + phone enrollment | Wrong code rejected + valid OTP login | Password confirmation + reset | Old password rejected + new password works |
| --- | --- | --- | --- | --- |
| Admin | PASS | PASS | PASS | PASS |
| Restaurant partner | PASS | PASS | PASS | PASS |
| Rider | PASS | PASS | PASS | PASS |
| Customer | PASS | PASS | PASS | PASS |

### Backend authentication tests added

- Parameterized full lifecycle for customer, restaurant partner, rider and admin, including non-authenticated enrollment rejection, incorrect current password, normalized mobile, masking, replay prevention, OTP sign-in, reset validation, prior-session revocation, old/new password, stored hash and audit.
- Unknown, wrong-role and blocked account handling: no provider call.
- Resend cooldown, previous challenge invalidation and hourly cap.
- Five failed attempts, expiry, single session from concurrent replay.
- Generic public provider failure and unconfigured provider handling.
- Safe provider verification-check expiry response.

### Observations and limitations

- The existing test_worker_retry_role_and_ip_limits failed once in the full suite (200 instead of expected 429); it passed on an isolated rerun. It relies on prior read requests in the same fixed-minute admission bucket, so a minute-boundary timing effect is a plausible cause, not a verified root-cause diagnosis. The existing rate-limit test and general admission implementation were not modified.
- Full regression skipped test_postgis_radius_and_index because optional PostGIS was disabled. The previously reported initialization defect is not resolved in this release.
- All four final builds succeeded. Customer chunk size warning remains (520.05 kB minified); no runtime performance claim follows.
- Starlette/httpx deprecation warning remains.
- Live Twilio SMS with your actual credentials, native Android/iOS runtime, physical-device keyboard/accessibility tests, multi-replica load and full security testing remain outstanding.
- Existing passwordless admin OTP is preserved for compatibility; stronger admin MFA and assisted account recovery are recommended before public launch. A verified mobile is currently unique across role accounts.
- Existing accounts without a verified phone cannot recover via SMS; there is no insecure fallback from a profile phone. Email OTP/recovery and assisted identity recovery are not included.

## Modified and added source files

| File | Change |
| --- | --- |
| backend/app/connected/auth_extensions.py | Shared OTP challenge timing, admission, response and provider failure handling |
| backend/app/connected/providers.py | Safe verification-check error mapping |
| backend/app/main.py | Exposes Retry-After through CORS for clients |
| backend/.env.example | Provider configuration reminder |
| packages/shared/src/api/connected.ts | Typed request errors with HTTP status and retry timing |
| packages/ui/src/components/PhoneVerification.tsx | OTP/reset/enroll forms and feedback |
| packages/ui/src/components/ConnectedGate.tsx | Successful reset/enrollment message and authentication state handling |
| packages/ui/src/styles/theme.css | Shared responsive authentication styles |
| backend/tests/test_auth_recovery.py | New API regression tests |
| docs/phase5-authentication.md | Configuration, test steps, API reference, mobile rebuild and limitations |
| README.md | Authentication guide link |

## Install and run

1. Extract the updated source into a new folder. Keep your existing working backend/.env, PostgreSQL URL, handover key and CORS list; do not re-import SQLite or overwrite your database. Back up before upgrading.
2. In backend/.env, configure your own Twilio Account SID, Auth Token, and Verify Service SID:

   ```dotenv
   TWILIO_ACCOUNT_SID=YOUR_ACCOUNT_SID
   TWILIO_AUTH_TOKEN=YOUR_AUTH_TOKEN
   TWILIO_VERIFY_SERVICE_SID=YOUR_VERIFY_SERVICE_SID
   ```

   These are file entries, not PowerShell commands. Do not share real credentials.

3. Start FastAPI from backend using your existing virtual environment:

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

   Confirm http://127.0.0.1:8000/health and http://127.0.0.1:8000/api/v1/integrations/status (otp=true means configuration exists, not confirmed SMS delivery).

4. In a separate terminal at project root:

   ```powershell
   npm.cmd ci
   $env:VITE_USE_MOCKS="false"
   npm.cmd run dev
   ```

   Admin 5181, partner 5182, rider 5183, customer 5184.

5. Sign in with the existing password, then go to **Account security** and enroll your mobile with the real SMS. Sign out and try OTP login or forgot password. Respect the resend cooldown between challenges.
6. Rebuild the connected mobile APKs with npm.cmd run mobile:android -- all usb (or all emulator), using your existing Android SDK configuration. Prior APKs are not updated automatically. For USB use adb reverse tcp:8000 tcp:8000.

Detailed provider setup and repeatable steps are included inside the project at docs/phase5-authentication.md.
