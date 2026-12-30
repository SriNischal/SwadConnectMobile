SWADCONNECT -- ANDROID EMULATOR DEBUG BUILDS (30 Dec 2026)
These four APKs use http://10.0.2.2:8000/api/v1, the Android Studio emulator host alias.
Start the updated FastAPI backend on your PC with the existing PostgreSQL database and .env.
Append http://localhost,https://localhost,capacitor://localhost to your existing SWAD_CORS_ORIGINS in backend/.env.
Install in Android Studio emulator, using PowerShell from the extracted APK directory:
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb devices
& $adb install -r .\SwadConnect-customer-emulator-debug.apk
& $adb install -r .\SwadConnect-partner-emulator-debug.apk
& $adb install -r .\SwadConnect-rider-emulator-debug.apk
& $adb install -r .\SwadConnect-admin-emulator-debug.apk
If a debug signing conflict occurs, use your matching original signing key or uninstall the old TEST app only if you accept losing its local data. Backend DB records are unchanged.
These are development test builds, not production release builds. Do not upload real KYC IDs over local HTTP. FCM native registration requires each app's matching Firebase google-services.json and a rebuild; this bundle includes the no-credential stub. Google Maps visualization needs the restricted browser key. Actual provider activation and physical-device testing are separate.
See docs/otp-push-maps-kyc-activation.md in the source project for setup.
