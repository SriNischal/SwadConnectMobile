SwadConnect Phase 4 Rider debug APKs

Use emulator APK with Android Studio emulator: API http://10.0.2.2:8000/api/v1.
Use USB APK on a connected Android phone after adb reverse tcp:8000 tcp:8000.
Run updated backend with existing PostgreSQL .env and handover key; migration 009 applies automatically.
Install using adb install -r <APK filename>. Both builds share application ID com.swadconnect.rider.
Verified debug signature and bundled endpoint; actual device installation not tested.
See source docs/phase4-rider-operations.md and docs/mobile-apps.md.
