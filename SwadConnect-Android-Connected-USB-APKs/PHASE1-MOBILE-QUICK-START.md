# SwadConnect — Phase 1 Android QA quick start

These are new debug APKs compiled from SwadConnect-Phase-1-Deployment-Readiness-Project.zip, including the Phase 1 customer catalogue, favourites, location-boundary, operational and admin evidence updates. The four apps are Capacitor Android shells with the updated React frontend and a shared FastAPI/PostgreSQL backend. They are not standalone demo/offline apps. The backend must be running.

## Choose one variant per app

| Variant | Intended environment | Backend API |
|---|---|---|
| Emulator | Standard Android Studio emulator on the development PC | http://10.0.2.2:8000/api/v1 |
| USB | Real Android phone with USB debugging and adb reverse | http://127.0.0.1:8000/api/v1 |

Both variants share com.swadconnect.customer, com.swadconnect.partner, com.swadconnect.rider and com.swadconnect.admin package IDs. Install only one transport variant of each role on a device. The APKs are debug-only, API level 23 minimum and target 35. Do NOT distribute them publicly or upload them to Google Play. They contain no server credentials and rely on your existing role-specific accounts.

## Step 1 — Run the updated Phase 1 backend

Use the matching Phase 1 project, not the older Phase 6 backend. Make a PostgreSQL backup before migration 012. Copy the existing private backend/.env and preserve the persistent field-encryption and handover keys; do not generate replacements for an existing database. Follow docs/phase1-deployment-readiness.md.

In PowerShell in the project's backend directory, with PostgreSQL (and Redis/PostGIS if configured) running:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
```

Check http://127.0.0.1:8000/health and http://127.0.0.1:8000/ready from the PC. In backend/.env ensure your existing SWAD_CORS_ORIGINS explicitly includes http://localhost for the Android WebView. Preserve other authorized origins. For example in local QA:

```dotenv
SWAD_CORS_ORIGINS=http://localhost:5181,http://localhost:5182,http://localhost:5183,http://localhost:5184,http://127.0.0.1:5181,http://127.0.0.1:5182,http://127.0.0.1:5183,http://127.0.0.1:5184,http://localhost,https://localhost,capacitor://localhost
```

Do not use a wildcard. Restart the API after .env edits. For payment-observation and maintenance functionality, launch the worker in another PowerShell terminal in backend:

```powershell
.\.venv\Scripts\python.exe -c "from dotenv import load_dotenv; load_dotenv('.env'); from app.connected.task_worker import main; main()"
```

No Vite web server is needed for the installed APKs.

## Step 2 — Install the four APKs

Use Android Studio Platform-Tools on Windows.

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb devices
```

If adb is already on PATH, the adb command can also be used directly. If multiple devices are connected, choose the intended serial explicitly using adb -s SERIAL.

**Android Studio emulator:** Start your emulator in Device Manager. Extract the emulator bundle. In the extracted folder run:

```powershell
& $adb install -r .\SwadConnect-customer-emulator-debug.apk
& $adb install -r .\SwadConnect-partner-emulator-debug.apk
& $adb install -r .\SwadConnect-rider-emulator-debug.apk
& $adb install -r .\SwadConnect-admin-emulator-debug.apk
```

**Physical Android phone:** Connect via USB with USB debugging enabled on your own trusted QA device. Approve the PC's authorization. Extract the USB bundle. Run:

```powershell
& $adb reverse tcp:8000 tcp:8000
& $adb reverse --list
& $adb install -r .\SwadConnect-customer-usb-debug.apk
& $adb install -r .\SwadConnect-partner-usb-debug.apk
& $adb install -r .\SwadConnect-rider-usb-debug.apk
& $adb install -r .\SwadConnect-admin-usb-debug.apk
```

Repeat the reverse command when reconnecting USB if needed. Emulator host alias 10.0.2.2 does not work as a normal phone address. If Android reports INSTALL_FAILED_UPDATE_INCOMPATIBLE, the installed build has a different signature; see the bundle README for the verified signing-certificate comparison. Do not uninstall until you have backed up any needed local app data and accept losing that data. Uninstalling does not delete the server database.

## Step 3 — Test

Sign in with your existing customer, partner, rider and admin accounts. Verify restaurant availability, home discovery pages, favourites, server filters, road/serviceability rules, restaurant/partner order operations, rider order completion, admin delivery-zone and payment evidence pages. Google Maps, Razorpay/Twilio/Firebase need valid test-provider configurations. Financial observations are read-only and not automatic captures or refunds. Test native permissions, Android Back, keyboard, offline/network recovery, push and live tracking on actual devices before releasing.

## Build from source yourself

From the inner swadconnect folder, with Node, JDK, Android Studio and Android SDK 35 installed/configured:

```powershell
npm.cmd ci
npm.cmd run mobile:android -- all emulator
npm.cmd run mobile:android -- all usb
```

Outputs: mobile-output/emulator or mobile-output/usb. See PHASE6-MOBILE-QUICK-START.md in the source for additional Android setup. iOS source requires macOS/Xcode, Apple signing and separate build/testing. No signed IPA is included. Production Android requires a trusted HTTPS backend, release signing and independent native device validation.
