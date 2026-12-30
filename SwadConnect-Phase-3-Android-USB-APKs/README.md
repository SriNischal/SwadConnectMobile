# SwadConnect Advanced Growth – Android USB QA builds

Four connected debug applications: customer, restaurant partner, rider, admin. Backend must use the Advanced Growth cumulative project (migration 021). Includes Advanced Finance and earlier features.

Backend URL: http://127.0.0.1:8000/api/v1

The customer emulator APK was rebuilt with Gradle; the other seven APKs across both archives contain freshly compiled latest web assets in identical previously compiled native shells. Native inputs/dependency lock were compared to the earlier project (251 files identical); preserved native archive entries were byte-for-byte checked, then APKs were aligned and re-signed with the previous cached debug certificate. All package IDs, manifest, signatures, alignment and latest UI/API markers were checked. These are development builds, not store-ready or device-tested distributions.

## Run the backend
Back up PostgreSQL and preserve the existing private .env and handover/field-encryption keys. Extract the cumulative project and follow docs/advanced-growth.md. From backend on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

Confirm http://127.0.0.1:8000/health and /ready. Append http://localhost to the existing development CORS allowlist SWAD_CORS_ORIGINS, keeping existing web origins. No Vite server required for APKs.

## Install
Extract this archive; start Android Studio emulator (standard emulator) or connect your USB-debugging test device. Use the actual path to Android SDK platform-tools if different.

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb devices
& $adb reverse tcp:8000 tcp:8000
& $adb reverse --list
& $adb install -r ".\SwadConnect-customer-usb-debug.apk"
& $adb install -r ".\SwadConnect-partner-usb-debug.apk"
& $adb install -r ".\SwadConnect-rider-usb-debug.apk"
& $adb install -r ".\SwadConnect-admin-usb-debug.apk"
```

Use your existing role login. If Android reports INSTALL_FAILED_UPDATE_INCOMPATIBLE, the test device has a different signing key. Rebuild using matching key to preserve app data; only uninstall/reinstall if you accept loss of local app data (not PostgreSQL server data).

Configure OTP/provider test credentials and enable loyalty redemption only after reviewing policy via Admin → Platform tools → Loyalty and referrals. Native FCM credentials were not supplied; push on actual devices requires separate configuration and verification. Do not use these local HTTP debug APKs as production releases. Real-device install, browser acceptance, store release and production integration testing remain required.

APK-VERIFICATION.json contains individual package checks and source hash. SHA256SUMS.txt allows archive contents to be checked.
