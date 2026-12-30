#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SWAD_DATABASE_URL:?Disposable browser test DSN required}"
export SWAD_BROWSER_FIXTURE_PASSWORD="$(python -c 'import secrets; print(secrets.token_urlsafe(24))')"
export SWAD_POSTGIS_ENABLED=true
export SWAD_CORS_ORIGINS=http://localhost:5181,http://localhost:5182,http://localhost:5183,http://localhost:5184
export SWAD_ADMIN_MFA_REQUIRED=false
export PYTHONPATH="$PWD/backend:${PYTHONPATH:-}"
python - <<'PY'
from psycopg.conninfo import conninfo_to_dict
import os
from app.connected.seed import seed
assert conninfo_to_dict(os.environ["SWAD_DATABASE_URL"])["dbname"].endswith("_browser"), "Only a disposable browser database allowed"
seed(os.environ["SWAD_BROWSER_FIXTURE_PASSWORD"])
PY
mkdir -p ops/out
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log >ops/out/browser-api.log 2>&1 &
pids=($!)
trap 'kill "${pids[@]}" 2>/dev/null || true' EXIT
for role in admin partner rider customer; do
  case "$role" in admin) port=5181;; partner) port=5182;; rider) port=5183;; customer) port=5184;; esac
  (cd "apps/$role" && exec ../../node_modules/.bin/vite preview --host 127.0.0.1 --port "$port" --strictPort) >"ops/out/browser-$role.log" 2>&1 &
  pids+=($!)
done
python - <<'PY'
import time,urllib.request
for url in ["http://127.0.0.1:8000/ready",*[f"http://127.0.0.1:{p}/" for p in range(5181,5185)]]:
    for _ in range(60):
        try:
            urllib.request.urlopen(url,timeout=2).close(); break
        except Exception:time.sleep(1)
    else:raise RuntimeError("Test server did not start")
PY
python ops/ci_browser.py
