# SwadConnect — Advanced Account and Order Resolution (Android USB build)

These four fresh connected Android debug APKs were compiled from the exact cumulative Advanced Account and Order Resolution source, SHA-256 `ac7cf5b2fc565e0bb89eb944bb1f3b6b1066fef91779d408522d2c133a68b559`.

- Customer: guest browsing, mobile-only registration, session refresh, notification preferences, order support, claim and refund history.
- Admin: cancellation and item-claim review, separately confirmed partial refund submission, reconciliation and timeline.
- Restaurant partner and rider: retained connected workflows, shared client updates, existing app identities and native adapters.
- Each APK contains the web assets. Vite does not need to run to use it.

**Backend base URL:** http://127.0.0.1:8000/api/v1.

**Signing:** All four debug certificates match the corresponding previous Phase 3 APKs. The package names and versions remain unchanged. `adb install -r` updates a matching signed APK; an app signed by another key cannot update in place. The debug keystore is not distributed. This is a local QA build, not production release signing.

## 1. Start the latest backend (Windows)

Use your cumulative **SwadConnect-Advanced-Account-and-Order-Resolution-Project.zip** from the previous delivery.
Back up your existing PostgreSQL database and handover key, copy your private backend/.env from the old project into the new project, and keep the same database and account credentials. No database reset or seed needed.

Append the local Android origin `http://localhost` to the existing SWAD_CORS_ORIGINS allowlist in backend/.env; preserve your existing web origins. Example development-only value:

```dotenv
SWAD_CORS_ORIGINS=http://localhost:5181,http://localhost:5182,http://localhost:5183,http://localhost:5184,http://127.0.0.1:5181,http://127.0.0.1:5182,http://127.0.0.1:5183,http://127.0.0.1:5184,http://localhost
```

From the inner swadconnect project directory, PowerShell:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify http://127.0.0.1:8000/health and http://127.0.0.1:8000/docs. The backend must be the latest version (migration 019). In another terminal from backend, start the background worker if needed:

```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
```

Provider test credentials, Redis and PostgreSQL remain configured on the backend. Do not put secrets in an APK.

## 2. Install the APKs

Extract this APK archive into a folder and open PowerShell there.

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb devices
```

Use the actual Platform-Tools path if Android Studio's SDK is in another location. If you have multiple devices connected, select the intended device with `& $adb -s DEVICE_SERIAL ...`.

Connect your own USB-debugging-enabled test phone and authorize your own PC. Forward the backend port before opening the apps:
```powershell
& $adb reverse tcp:8000 tcp:8000
& $adb reverse --list
```

Re-run this after reconnecting or rebooting the phone if required.

```powershell
& $adb install -r ".\SwadConnect-customer-usb-debug.apk"
& $adb install -r ".\SwadConnect-partner-usb-debug.apk"
& $adb install -r ".\SwadConnect-rider-usb-debug.apk"
& $adb install -r ".\SwadConnect-admin-usb-debug.apk"
```

Launch each app and sign in with the existing correct role account. The customer sign-in screen also offers Browse as guest.

If INSTALL_FAILED_UPDATE_INCOMPATIBLE appears, the currently installed app was signed by a different key. If retaining its local app data is important, rebuild with that key instead. Otherwise uninstall only the affected previous test app from the device, then install this APK (uninstalling deletes its local app data; the PostgreSQL database remains separate).

## 3. Verification and limitations

- Four APKs compiled successfully; signed using the previous Phase 3 cached QA certificate where matched.
- Package names, Android SDK 23 minimum / 35 target, manifest, local HTTP debug configuration, signing and 16 KB zip alignment, archive integrity, API addresses and source feature markers verified.
- The latest source previously passed 161 isolated backend tests and web builds. These APKs were inspected but not installed on a physical device or an Android emulator in this environment.
- Native Firebase push is not configured (no google-services.json supplied); QA builds include the no-FCM native adapter. Configure Firebase and rebuild the relevant APKs privately to test actual device push.
- Real provider OTP/payment and native delivery-tracking behavior require device/provider test credentials and separate end-to-end testing.
- These debug APKs use local HTTP transport solely for development. Do not publish publicly or use real customer data. Release must use a trusted HTTPS API, production signing and release validation.
- See APK-VERIFICATION.json and SHA256SUMS.txt for individual file checks.
