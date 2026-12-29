# Phase 1 Android QA — EMULATOR

Four freshly compiled and verified connected Android debug APKs for Android Studio emulator over its host alias.

**API:** http://10.0.2.2:8000/api/v1

All apps retain the original package IDs, Android minSdk 23, targetSdk 35, versionName 1.0/versionCode 1. The APKs are newly compiled from the Phase 1 project, not renamed Phase 6 binaries.

Signing certificate matches the previous Phase 6 APKs for all four roles. Use adb install -r to update an existing matching test build; another certificate cannot update in-place.

No real Android device/emulator installation, production release signing, Play Store release or iOS signing was performed. Use only for development/QA; local debug HTTP must not be published.

Packaged web bundles were not yet smoke-tested in this variant. APK integrity, signature, permissions, API endpoint, assets and Phase 1 code markers were checked.

See the included quick-start for backend startup, installation and verification steps. Source project is separate; backend migration 012 is necessary.
