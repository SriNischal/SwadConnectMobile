SwadConnect Enterprise Access — Android emulator debug APKs
Four role-specific apps. Source: SwadConnect-Enterprise-Access-Project.zip
Backend API base: http://10.0.2.2:8000/api/v1
Run the updated backend using your test database, existing .env and migration 025.
Start your Android Studio emulator; the Android emulator maps 10.0.2.2 to the PC.
Use adb install -r filename.apk. These QA packages share app IDs across modes.
If signature differs from an older installed QA package, uninstall that package only after noting local app data will be deleted. Server-side data remains in PostgreSQL.
Same validated native shell + freshly compiled React UI; debug signature/zip alignment verified. No Android runtime/device install tested in this environment. Not public release builds; local HTTP only.
