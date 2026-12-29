# SwadConnect Phase 6 — Mobile QA quick start

This is the Phase 6 security-and-scalability source release, with four Capacitor Android/iOS projects and the original connected FastAPI/PostgreSQL backend. The mobile packages are debug QA builds, not app-store releases. These are hybrid Android/iOS apps using the same React frontends as the web applications. Backend connection is required, and each role has its own login and app ID. No database, real accounts, provider credentials, encryption keys or signing keystores are included.

## Choose the correct Android package

| App | Application ID |
| --- | --- |
| Customer | com.swadconnect.customer |
| Restaurant Partner | com.swadconnect.partner |
| Rider | com.swadconnect.rider |
| Admin | com.swadconnect.admin |

- **USB variant:** for a physical Android phone connected by USB to the development PC. API URL is http://127.0.0.1:8000/api/v1 through adb reverse.
- **Emulator variant:** for a standard Android Studio emulator. API URL is http://10.0.2.2:8000/api/v1 (Android Emulator host alias). 
- Both variants are connected builds, not sample-data previews. Install only one variant of each app per device; the app IDs are identical between variants. A deployed phone app requires a real trusted HTTPS API; do not publish these local HTTP debug APKs.
- No Vite server is needed for an installed APK. The compiled frontend is packaged in the APK.
- APKs are Android only. iOS project source is included; a macOS/Xcode build and appropriate Apple signing are necessary before using it on iPhone. No signed IPA is provided.

## 1. Start the matching backend on Windows

Extract the new source ZIP into a separate folder. Back up your working PostgreSQL database and keep the original project. Use a test copy of the database where possible. Copy the existing backend .env (do not copy an old virtual environment). Preserve SWAD_DATABASE_URL, handover key, and your already-generated Phase 6 SWAD_FIELD_ENCRYPTION_KEY. Do not regenerate either key; losing them may prevent previously encrypted data from being read. Review docs/phase6-security-scalability.md for setup and migration details.

In PowerShell inside swadconnect/backend:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

In backend/.env ensure the existing CORS allowlist includes http://localhost for local Android WebViews. For example, preserving the web app origins:

```dotenv
SWAD_CORS_ORIGINS=http://localhost:5181,http://localhost:5182,http://localhost:5183,http://localhost:5184,http://127.0.0.1:5181,http://127.0.0.1:5182,http://127.0.0.1:5183,http://127.0.0.1:5184,http://localhost,https://localhost,capacitor://localhost
```

Retain any other authorized origins. Do not use a wildcard. Start backend and check health:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/health in your PC browser. If using the existing Redis/PostGIS configuration, start those services first. For background task functionality start the worker in a second backend terminal:

```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
```

The existing Phase 6 migrations run on backend startup. Do not reimport SQLite or create a second production database just to use the mobile apps. Use the existing role-specific accounts. Admin MFA enrollment and enforcement follow the Phase 6 guide.

## 2. Install Android APKs

### Physical phone with USB

Use Android Studio's Platform-Tools, enable USB debugging on your own Android QA device and connect it to your computer. Approve only your own PC's debugging authorization. If adb is already on PATH, use adb directly; otherwise:

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb devices
& $adb reverse tcp:8000 tcp:8000
& $adb reverse --list
```

Run in the folder containing extracted USB APKs:

```powershell
& $adb install -r .\SwadConnect-customer-usb-debug.apk
& $adb install -r .\SwadConnect-partner-usb-debug.apk
& $adb install -r .\SwadConnect-rider-usb-debug.apk
& $adb install -r .\SwadConnect-admin-usb-debug.apk
```

If multiple devices are connected, use adb -s SERIAL for each intended device. Repeat reverse after reconnecting if needed.

### Android Studio emulator

Start an emulator in Device Manager. Do not use the USB-variant APKs unless you intentionally set up adb reverse. When the correct emulator is the only connected device, install the emulator variants:

```powershell
& $adb devices
& $adb install -r .\SwadConnect-customer-emulator-debug.apk
& $adb install -r .\SwadConnect-partner-emulator-debug.apk
& $adb install -r .\SwadConnect-rider-emulator-debug.apk
& $adb install -r .\SwadConnect-admin-emulator-debug.apk
```

10.0.2.2 is the emulator's alias for the host development PC; it is not the correct address for a normal phone. Keep the backend on the PC. If installation returns INSTALL_FAILED_UPDATE_INCOMPATIBLE, the old app signature differs. Back up anything needed from the old app, then uninstall the old QA app if you accept clearing its local data and retry. Uninstall is not DB deletion. If Android reports network error, check the PC health endpoint, matching build variant, exact CORS origin, USB reverse (for USB), backend port, and role login. 

## 3. Rebuild or open source in Android Studio

Install Node.js 20+, JDK 21, Android Studio, Android SDK Platform 35 and Build Tools 34/35. Set ANDROID_HOME and JAVA_HOME to the actual installation directories, and accept Android SDK licenses. In PowerShell from the inner swadconnect root:

```powershell
npm.cmd ci
npm.cmd run mobile:android -- all usb
npm.cmd run mobile:android -- all emulator
```

Outputs are under mobile-output/usb or mobile-output/emulator. To prepare and open an individual app:

```powershell
npm.cmd run mobile:prepare -- customer android usb
npm.cmd run mobile:open -- customer android
```

Repeat for partner, rider and admin. The source archive intentionally excludes generated dist, build caches, node_modules and signed APKs; the prepare/build script assembles and syncs the current web files into the native shell. Do not open an unsynced Android project expecting compiled WebView assets. Default checked-in native settings do not enable cleartext; the local build script sets debug-only HTTP and guards against release builds with local HTTP. For a remote QA endpoint use a real trusted HTTPS URL ending in /api/v1:

```powershell
npm.cmd run mobile:android -- all https https://YOUR_TEST_HOST/api/v1
```

For iOS, use a Mac with compatible Xcode and run npm ci followed by npm run mobile:prepare -- customer ios https https://YOUR_TEST_HOST/api/v1 and npm run mobile:open -- customer ios. Repeat per app and use Xcode signing. 

## 4. New Phase 6 mobile checks

- Sign in with each role; open Account security and review active sessions and recent events.
- Test logout, revoking older sessions, token expiration, incorrect sign-in rate limiting and admin authenticator MFA (after enrollment).
- Test customer profile export and account privacy flow only with synthetic accounts; do not test destructive flows on real customer accounts.
- Confirm customer, partner and rider screens and cross-app order status remain connected to the same backend.
- Check small-phone display, text zoom, Android Back button, keyboard, native foreground location permission, poor-network retry, WebSocket fallback, and phone reconnect.
- Third-party APIs still need your own valid provider test configuration; admin TOTP MFA does not require a Twilio subscription. Native push, background GPS, secure native credential storage, real provider/payment redirect testing, actual device and iOS testing, store signing/review and full production scale validation remain follow-up work.

See docs/phase6-implementation-report.md and docs/phase6-security-scalability.md for the prior Phase 6 backend/web evidence and feature scope. The mobile build verification report is separate; binary/asset inspection is not a real-device functional test.
