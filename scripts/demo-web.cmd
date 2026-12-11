@echo off
rem Serves the production build of the web app on http://localhost:3000 (run "npm run build" in frontend first).
cd /d "%~dp0..\frontend"
if not exist ".next\standalone\server.js" (
  echo Build the web app first: cd frontend ^&^& npm run build
  exit /b 1
)
xcopy /e /i /y /q ".next\static" ".next\standalone\.next\static" >nul
xcopy /e /i /y /q "public" ".next\standalone\public" >nul
set PORT=3000
set HOSTNAME=127.0.0.1
node .next\standalone\server.js
