# Sign-in OTP and password recovery

Scope: customer, restaurant partner, rider and admin connected web apps and their existing Capacitor source. The latest consolidated Phase 4 project is the baseline; this release does not replace or reset PostgreSQL, migrate from SQLite again, fix the previously reported optional PostGIS migration failure, or change order workflows.

## What's included

- Existing email/password sign-in remains available.
- Existing accounts can verify their own phone under **Account security** by entering their current password and confirming the SMS code.
- **Sign in with OTP** uses only the account's verified phone and the current application's role.
- **Forgot password?** uses the verified SMS challenge plus a new and confirmed password; success returns to sign-in with a clear message.
- Mobile-friendly single-column forms, numeric OTP keyboard, one-time-code autocomplete, visibility toggle for passwords, expiry countdown, resend control (60-second minimum), and change-number action.
- A reset revokes all account sessions, push-device associations and outstanding OTP challenges. Only the scrypt password hash is stored. No OTP is generated or returned by the application.
- Backend challenge expiration (5 minutes from start), 5 attempts per challenge, one-time consumption, 5 sends per phone/hour, IP admission limits, and optional shared Redis rate limits. Known provider failures are not disclosed through a different public start response. Auth routes still check role and account status.
- Twilio verifies the code. A valid, provider-issued SMS is required in connected mode. There is no fixed development OTP, no SMS bypass, and no provider secret in the frontend.
- Existing optional verified-phone customer registration remains available. Existing partner and rider registration and admin provisioning are unchanged.

## 1. Enable the provider

Create or use your own Twilio account and a **Verify** service with SMS enabled. Configure the service for your authorized test recipient(s), destination country and applicable provider/regulatory restrictions. Use the Account SID, Auth Token and Verify Service SID associated with the same account/service. Official reference: https://www.twilio.com/docs/verify/api

Keep your current working `backend/.env`, PostgreSQL connection, handover key and CORS configuration. Add/uncomment and fill only these lines in that file. They are configuration entries, **not PowerShell commands**:

```dotenv
TWILIO_ACCOUNT_SID=YOUR_ACCOUNT_SID
TWILIO_AUTH_TOKEN=YOUR_AUTH_TOKEN
TWILIO_VERIFY_SERVICE_SID=YOUR_VERIFY_SERVICE_SID
```

Do not include real credentials in source control, screenshots or chat. Restart FastAPI. The existing backend loads its `.env` automatically; an already-set environment variable takes priority over the file.

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/health then http://127.0.0.1:8000/api/v1/integrations/status. The latter should report `"otp":true` if the credential variables are present; that flag does not prove actual SMS delivery. Keep the existing database; the active schema already includes `verified_phones` and `otp_challenges`. No new migration or SQL data edit is needed.

In another PowerShell terminal at the project root (inner `swadconnect`, containing package.json):

```powershell
npm.cmd ci
$env:VITE_USE_MOCKS="false"
npm.cmd run dev
```

| App | Local URL |
|---|---|
| Admin | http://localhost:5181 |
| Partner | http://localhost:5182 |
| Rider | http://localhost:5183 |
| Customer | http://localhost:5184 |

## 2. Test the flows

1. Sign in using the existing email and password on the correct app.
2. Open **Account security**, enter your own mobile number (10-digit Indian mobile or international country code), and current password.
3. Request OTP. Enter the actual code received and select **Verify mobile**. Check the success message.
4. Sign out. Choose **Sign in with OTP**, enter that verified number and request OTP. Wait at least 60 seconds between requests to the same number, including enrollment.
5. Enter the SMS code and select **Verify & sign in**.
6. Sign out again. Select **Forgot password?** and request a code after the cooldown. Enter the new password twice and the SMS code. Select **Reset password**.
7. Confirm that the old password no longer works and the new password works. Old authenticated sessions lose access on their next protected request.

A phone number from a restaurant profile, rider profile or customer delivery address is not proof of account ownership. Do not manually insert those numbers into verified_phones. Existing unverified accounts cannot use OTP recovery; sign in via password and enroll first. If both password and verified number are unavailable, use a separately authenticated support / identity recovery process (not part of this release).

## 3. API reference

Base: `http://127.0.0.1:8000/api/v1`; Swagger at `http://127.0.0.1:8000/docs`.

| Method / path | Purpose |
|---|---|
| GET /integrations/status | Detect server-side provider configuration |
| GET /auth/phone | Verified phone state for the signed-in account (masked) |
| POST /auth/otp/start | Input role, phone, purpose (login/reset/enroll); enroll requires bearer token/current password |
| POST /auth/otp/verify | Input challenge_id and provider code; reset additionally requires new_password |
| POST /auth/login | Existing email/password role-specific login |
| POST /auth/logout | Existing session revocation |

Start response: challenge_id, expires_in, resend_after and message. Login returns existing access token/user response; enroll returns verified=true; reset returns reset=true, not an auth token. Unknown/wrong-role numbers don't send SMS and return the same public message. A 429 may include Retry-After. The code is not included in any API response; use the phone. Configuration missing returns 503. Provider check errors for invalid/expired verification return a safe message, while provider outages return an external-service error.

## 4. Build a new mobile debug APK

Existing APKs contain earlier frontend assets. Rebuild them from this source with Node.js, Android Studio/JDK and SDK setup as described in [mobile-apps.md](mobile-apps.md).

```powershell
npm.cmd run mobile:android -- all usb
```

For Android emulator (API host 10.0.2.2):

```powershell
npm.cmd run mobile:android -- all emulator
```

For USB-connected test devices, use the existing `adb reverse tcp:8000 tcp:8000` instructions. Only connected-mode builds support real OTP; preview builds are sample-data UI, not connected authentication. Production builds must use your deployed HTTPS API rather than local HTTP. Android/iOS runtime and live SMS acceptance are separate release gates.

## 5. Production considerations and known limitations

- Live Twilio delivery has not been tested with real credentials. Test provider acceptance before rollout, including delivery to Indian recipients, costs, throttling and failure modes.
- Do not balance provider costs and account security by adding a fixed test code to real app endpoints. Use isolated tests/mocks.
- Admin OTP-only sign-in is retained from the prior implementation for feature continuity. For production admin accounts adopt stronger MFA (e.g. password + phishing-resistant second factor), recovery approval, and access auditing. SMS alone is vulnerable to SIM swap and other account-recovery risks.
- Generic public responses reduce explicit account enumeration but do not guarantee timing-indistinguishability. Apply abuse monitoring, trusted-proxy configuration and shared Redis in production; use additional identity/risk controls before public launch.
- Email OTP/recovery, support-assisted identity recovery, recovery from a lost phone, and device-native testing are not implemented here.
- The same verified phone is unique across all four roles in the current DB schema; use separate verified recipient numbers for separate role accounts. Existing passwords and data remain intact.
