#!/bin/bash
# Double-click this file in Finder to start Teleflix.
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Install it from https://www.python.org/downloads/macos/ and run this again."
  read -r -p "Press Enter to close."
  exit 1
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created the .env file. Fill TELEGRAM_API_ID and TELEGRAM_API_HASH in it (see README), then run this again."
  open -e .env
  read -r -p "Press Enter to close."
  exit 0
fi

if [ ! -d .venv ]; then
  echo "First run: installing (about a minute)…"
  python3 -m venv .venv || exit 1
fi
.venv/bin/pip install -q --upgrade pip >/dev/null 2>&1
.venv/bin/pip install -q -r requirements.txt || { read -r -p "Install failed. Press Enter to close."; exit 1; }

PORT=$(grep -E '^PORT=' .env | cut -d= -f2 | tr -d '[:space:]')
PORT=${PORT:-8080}
IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)

echo
echo "Teleflix is starting."
echo "  On this Mac:              http://localhost:$PORT"
[ -n "$IP" ] && echo "  On a phone or TV at home: http://$IP:$PORT"
echo "Keep this window open while watching. Close it to stop Teleflix."
echo

(sleep 4 && open "http://localhost:$PORT") &
# caffeinate keeps the Mac awake while Teleflix runs.
exec caffeinate -i .venv/bin/uvicorn server.app:app --host 0.0.0.0 --port "$PORT"
