SwadConnect Advanced Fraud — Android debug QA builds (emulator).
Four apps: customer, partner, rider, admin.
API base: http://10.0.2.2:8000/api/v1.
Start updated backend with migration 023. For USB use adb reverse tcp:8000 tcp:8000.
Keep existing CORS origins and include http://localhost for Capacitor.
Use adb install -r with the APK filename. Signer matches previous Automated Payouts debug builds; if installed app differs, Android may reject update. Back up app data before any uninstall.
Latest web assets compiled from the source release; unchanged native shell, verified debug signature, no Firebase credentials.
No physical device/emulator runtime test in this build environment. Not store release builds.
