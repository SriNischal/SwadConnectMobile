# Phase 3 Android QA — USB

Four freshly compiled connected Android debug APKs for physical Android QA phone over adb reverse.

**API:** http://127.0.0.1:8000/api/v1

Latest project: SwadConnect-Phase-3-Completion-Project.zip; requires database migrations 014 and 015 and running task worker for dispatch. Previous security, customer, partner, rider and admin operations and Phase 2 work retained.

The customer frontend is intentionally unchanged in the Phase 3 increment; backend protection of pre-acceptance delivery details is new. The partner, rider and admin apps include the new Phase 3 screens.

All apps retain the original package IDs, minSdk 23, targetSdk 35, versionName 1.0/versionCode 1. The APKs were newly built from the verified Phase 3 source (not renamed old files).

Signing certificate matches the previous Phase 1 APKs for all four roles. Use adb install -r to update a matching installed QA build; another certificate cannot update in-place.

No actual Android device/emulator installation, native permission verification, production release signing, Google Play deployment or iOS signing was performed. Local debug HTTP is only for development/QA and must not be distributed publicly.

USB APK web bundles extracted and connected to an isolated real Phase 3 backend + worker: 4/4 targeted browser role flows passed. This is not an Android device installation. See APK-BROWSER-SMOKE.json.

See the included quick-start for backend startup, installation and verification. Source project is separate.
