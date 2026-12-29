# Phase 6 Android QA — USB

Four verified, newly compiled connected debug APKs for physical Android QA phone over adb reverse.

API: http://127.0.0.1:8000/api/v1

All four use Android minSdk 23, targetSdk 35, versionName 1.0/versionCode 1 (previous app IDs retained).

They use the same new Android debug signing certificate, which differs from the previously delivered Phase 5 test certificate. Older test APKs may need uninstall first; back up any locally stored data you need. The server database remains untouched by APK uninstall.

No real device installation, Play Store release or iOS signing was performed. Debug HTTP is local-only; never publish these debug APKs. See included quick-start for backend, installation and verification steps.

APK ZIP integrity, signatures and packaged assets were verified; see APK-VERIFICATION.json for hashes and evidence.

