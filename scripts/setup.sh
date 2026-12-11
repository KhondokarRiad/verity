#!/usr/bin/env bash
# One-time setup on macOS / Linux. Prerequisites: Python 3.12, Node.js 22+, Tesseract
# (brew install tesseract | sudo apt-get install tesseract-ocr).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root/backend"
[ -d .venv ] || python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements-dev.txt
cd "$root/frontend"
npm ci
command -v tesseract >/dev/null || echo "WARNING: tesseract not found - scanned PDFs and images will fail until it is installed."
echo "Setup complete. Start everything with: ./scripts/dev.sh"
