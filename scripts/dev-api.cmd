@echo off
rem Starts the Verity API (with an embedded background worker) on http://127.0.0.1:8000
cd /d "%~dp0..\backend"
set LOG_JSON=false
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
