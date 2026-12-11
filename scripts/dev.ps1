# Starts the API (with an embedded background worker) on :8000 and the web app on :3000.
# Open http://localhost:3000 and sign in as admin@verity.local / ChangeMe!2024.
$root = Split-Path -Parent $PSScriptRoot
$env:LOG_JSON = "false"
$api = Start-Process -PassThru -NoNewWindow -WorkingDirectory "$root\backend" `
  -FilePath "$root\backend\.venv\Scripts\python.exe" -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"
try {
  Push-Location "$root\frontend"
  npm run dev
} finally {
  Pop-Location
  if ($api -and -not $api.HasExited) { Stop-Process -Id $api.Id }
}
