#!/usr/bin/env bash
# Starts the API (with an embedded background worker) on :8000 and the web app on :3000.
# Open http://localhost:3000 and sign in as admin@verity.local / ChangeMe!2024.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
(cd "$root/backend" && LOG_JSON=false .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000) &
api=$!
trap 'kill $api 2>/dev/null || true' EXIT
cd "$root/frontend" && npm run dev
