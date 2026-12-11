# One-time setup on Windows: Python virtual environment + backend dependencies, frontend dependencies.
# Prerequisites: Python 3.12, Node.js 22+, Tesseract OCR (https://github.com/UB-Mannheim/tesseract/wiki).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\backend"
if (-not (Test-Path ".venv")) { py -3.12 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Pop-Location
Push-Location "$root\frontend"
npm ci
Pop-Location
if (-not (Get-Command tesseract -ErrorAction SilentlyContinue) -and -not (Test-Path "C:\Program Files\Tesseract-OCR\tesseract.exe")) {
  Write-Warning "Tesseract was not found: scanned PDFs and images will fail until it is installed (winget install UB-Mannheim.TesseractOCR)."
}
Write-Host "Setup complete. Start everything with: .\scripts\dev.ps1"
