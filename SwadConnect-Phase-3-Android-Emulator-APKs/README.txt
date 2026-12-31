SwadConnect Advanced Support local QA build (emulator). API: http://10.0.2.2:8000/api/v1
Existing PostgreSQL backend and worker required. Preserve private encryption key.
For USB use adb reverse tcp:8000 tcp:8000. Install using adb install -r <apk-file>.
Not runtime-tested on Android; debug signed, not production release.
