@echo off
rem Starts the Verity web app on http://localhost:3000 (proxies /api/v1 to the API)
cd /d "%~dp0..\frontend"
npm run dev
