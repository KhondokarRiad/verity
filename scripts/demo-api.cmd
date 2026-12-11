@echo off
rem Starts an API instance with its own data folder (backend\data-demo) for demos and recordings.
rem Delete backend\data-demo to start again from an empty system.
cd /d "%~dp0..\backend"
set LOG_JSON=false
set DATA_DIR=%~dp0..\backend\data-demo
set WORKER_CONCURRENCY=2
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
