# SwadConnect — Phase 3 Android QA quick start

Eight freshly compiled Android debug APKs (four apps in two connection variants) are based on the cumulative `SwadConnect-Phase-3-Completion-Project.zip`, including Phase 2 and all earlier source work. The partner app includes new promotion performance; the rider app includes location consent and timed automatic offers; the admin app includes automatic dispatch policies, offer history and support routing. The customer app uses the same UI and the updated Phase 3 backend's privacy safeguards.

## 1. Select the correct APK bundle

| Variant | Where to use | API endpoint |
|---|---|---|
| Emulator | Standard Android Studio emulator on the developer PC | http://10.0.2.2:8000/api/v1 |
| USB | Physical Android phone with USB debugging and adb reverse | http://127.0.0.1:8000/api/v1 |

Both bundles include the four apps and share the same package IDs: com.swadconnect.customer, com.swadconnect.partner, com.swadconnect.rider, and com.swadconnect.admin. Install one variant per role on a given device. These are connected Capacitor QA apps and are not standalone offline apps. They need the backend; no Vite server is required for installed APKs. Android minimum SDK 23, target SDK 35, debug local HTTP only. No production release signing or Play Store distribution.

## 2. Start the matching Phase 3 backend

Extract the Phase 3 Completion Project into a new folder, preserving your existing working PostgreSQL database. Back up before applying migrations 014 and 015. Copy your private backend/.env, retain the persistent handover and field-encryption keys used for the existing database, and ensure PostgreSQL and configured Redis/PostGIS services are running.

In PowerShell in the new project's backend folder:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
```

Local startup auto-applies pending additive migrations when SWAD_RUN_MIGRATIONS=true (default). In staging/production follow the Phase 2 controlled migrator flow and preserve the restricted runtime role. See docs/phase3-completion.md in the project.

Check http://127.0.0.1:8000/health and http://127.0.0.1:8000/ready on the PC. Ensure SWAD_CORS_ORIGINS in your backend/.env explicitly includes your Android WebView origin **http://localhost** while maintaining existing authorized origins. For local development, use a list like:

```dotenv
SWAD_CORS_ORIGINS=http://localhost:5181,http://localhost:5182,http://localhost:5183,http://localhost:5184,http://127.0.0.1:5181,http://127.0.0.1:5182,http://127.0.0.1:5183,http://127.0.0.1:5184,http://localhost,https://localhost,capacitor://localhost
```

Do not use a wildcard. Restart the backend after changing configuration. Do not disclose your database password, token, OTP, or other private keys.

In a separate PowerShell window in backend, start the existing background worker. It is required for automatic dispatch and maintenance:

```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
```

The API and worker must use the same database, Redis, and persistent server keys. The backend loads its .env from the backend directory; do not overwrite working secrets with examples.

## 3. Install the APKs

With Android Studio installed, PowerShell:

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb devices
```

If multiple devices are listed specify one with adb -s SERIAL. Open the extracted bundle's folder in PowerShell.

### Standard emulator

Start your Android Studio virtual device. Run:

```powershell
& $adb install -r .\SwadConnect-customer-emulator-debug.apk
& $adb install -r .\SwadConnect-partner-emulator-debug.apk
& $adb install -r .\SwadConnect-rider-emulator-debug.apk
& $adb install -r .\SwadConnect-admin-emulator-debug.apk
```

The emulator connects to your PC through 10.0.2.2. If a physical phone uses this variant, that address generally will not reach your PC.

### Physical Android device via USB

Connect a trusted test phone, enable USB debugging, approve the PC authorization, and set up the reverse connection:

```powershell
& $adb reverse tcp:8000 tcp:8000
& $adb reverse --list
& $adb install -r .\SwadConnect-customer-usb-debug.apk
& $adb install -r .\SwadConnect-partner-usb-debug.apk
& $adb install -r .\SwadConnect-rider-usb-debug.apk
& $adb install -r .\SwadConnect-admin-usb-debug.apk
```

Repeat adb reverse after disconnecting/reconnecting if needed. If INSTALL_FAILED_UPDATE_INCOMPATIBLE appears, the installed app is signed by a different certificate. The bundle README states the verified comparison with the previous Phase 1 build. Do not uninstall until you have backed up needed local app data and accept losing it; uninstalling the local app does not remove server-side database records. If using a matching signature, install -r preserves the app's local data.

## 4. Test the new Phase 3 screens

1. **Admin:** Platform tools → Dispatch. Choose a city and confirm an enabled dispatch policy. Ensure the worker is running. Admin → Support now includes queue and response status filters and Route action.
2. **Restaurant partner:** Offers → Offer performance. Test a real merchant offer and order, with the new attributed performance report.
3. **Rider:** Sign in as verified rider, go online, open Home → Nearby delivery offers if enabled for the city, and explicitly choose Share my location. Use a test GPS position near a mapped restaurant. Observe an automatic offer, accept it, and verify the usual pickup and delivery steps. Matching uses a single consented fresh position and straight-line distance; no background collection is added.
4. **Customer:** Existing sign-in, browse, checkout and tracking. The exact customer delivery address is not revealed to a rider before accepting the delivery.

Auto dispatch starts disabled for each city until the admin enables it and real fresh eligible rider location is present. Working existing manual assignment remains available.

## 5. Rebuild yourself (optional)

From the inner swadconnect folder with Node, JDK, Android SDK 35 and Android Studio:

```powershell
npm.cmd ci
npm.cmd run mobile:android -- all emulator
npm.cmd run mobile:android -- all usb
```

Outputs under mobile-output/emulator and mobile-output/usb. A public production release requires a trusted HTTPS backend, stable authorized release signing, device and provider testing. Do not ship the local-debug HTTP configuration. iOS source is separate and requires macOS/Xcode and Apple signing.
