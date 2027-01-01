#!/bin/bash
# Double-click this file in Finder to start Shay's Time.
cd "$(dirname "$0")" || exit 1

# Updates: a folder made with "git clone" fetches the newest version on every start.
# Anything that goes wrong here (no internet, no git) just skips the update.
# A new version is on trial until it answers: data/update-trial holds "<before> <new> <starts>".
# One that did not come up in three starts is replaced by the version before it, and is not
# fetched again (data/update-bad) until there is a newer one.
TRIAL=data/update-trial
BAD=data/update-bad
if [ -d .git ] && xcode-select -p >/dev/null 2>&1; then
  export GIT_TERMINAL_PROMPT=0
  OLD=""; NEW=""; STARTS=0
  [ -f "$TRIAL" ] && read -r OLD NEW STARTS < "$TRIAL"
  if [ -n "$NEW" ] && [ "$(git rev-parse HEAD 2>/dev/null)" = "$NEW" ] && [ "${STARTS:-0}" -ge 3 ]; then
    echo "The new version did not start. Going back to the one before."
    git reset -q --keep "$OLD" && echo "$NEW" > "$BAD"
    rm -f "$TRIAL"
    SHAYSTIME_UPDATED=1 exec bash ./start.command
  fi
  if [ -z "$SHAYSTIME_UPDATED" ]; then
    BEFORE=$(git rev-parse HEAD 2>/dev/null)
    git fetch -q >/dev/null 2>&1
    if [ "$(git rev-parse '@{u}' 2>/dev/null)" != "$(cat "$BAD" 2>/dev/null)" ] && git merge --ff-only -q '@{u}' >/dev/null 2>&1 \
      && [ "$(git rev-parse HEAD 2>/dev/null)" != "$BEFORE" ]; then
      echo "Updated Shay's Time to the newest version."
      [ -d data ] && echo "${OLD:-$BEFORE} $(git rev-parse HEAD) 0" > "$TRIAL"
      # Start again with the new version of this file.
      SHAYSTIME_UPDATED=1 exec bash ./start.command
    fi
  fi
  [ -f "$TRIAL" ] && echo "$OLD $NEW $((${STARTS:-0} + 1))" > "$TRIAL"
fi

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
# Optional: makes Telegram downloads faster. Shay's Time works without it if it can't be installed here.
.venv/bin/pip install -q "cryptg>=0.5" >/dev/null 2>&1 || true
# Optional: ffmpeg, to play AVI and MKV files on the iPhone. Without it they open in another player.
.venv/bin/pip install -q "imageio-ffmpeg>=0.5" >/dev/null 2>&1 || true
# Optional: notifications to the phone about new episodes.
.venv/bin/pip install -q "pywebpush>=1.14" >/dev/null 2>&1 || true

PORT=$(grep -E '^PORT=' .env | cut -d= -f2 | tr -d '[:space:]')
PORT=${PORT:-8080}
IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)

# Tailscale (optional): a private network between your own devices, for watching away from home.
TS=$(command -v tailscale 2>/dev/null || echo /Applications/Tailscale.app/Contents/MacOS/Tailscale)
TS_IP=""; TS_NAME=""
if [ -x "$TS" ]; then
  TS_IP=$("$TS" ip -4 2>/dev/null | head -n 1)
  TS_NAME=$("$TS" status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null)
fi

echo
echo "Shay's Time is starting."
echo "  On this Mac:              http://localhost:$PORT"
[ -n "$IP" ] && echo "  On a phone or TV at home: http://$IP:$PORT"
if [ -n "$TS_IP" ]; then
  echo "  Anywhere (Tailscale):     http://${TS_NAME:-$TS_IP}:$PORT"
  [ -n "$TS_NAME" ] && echo "                            or http://$TS_IP:$PORT"
elif [ -x "$TS" ]; then
  echo "  Tailscale is installed but not connected: open it from the menu bar and log in."
fi
echo "Keep this window open while watching. Close it to stop Shay's Time."
echo

# Open the browser once the server answers (the first run logs in to Telegram first).
# In the background (background.command) nobody is at the screen, so no browser.
[ -z "$SHAYSTIME_BACKGROUND" ] && (for _ in $(seq 1 600); do curl -s -o /dev/null "http://localhost:$PORT/" && break; sleep 1; done; open "http://localhost:$PORT") &
# A version on trial: once it answers, and still does a little later, it stays. One that hangs is
# started again (which counts as another start).
[ -f "$TRIAL" ] && (
  for _ in $(seq 1 "${SHAYSTIME_TRIAL:-120}"); do
    sleep 2
    if curl -s -f -m 5 -o /dev/null "http://localhost:$PORT/"; then
      sleep 20
      curl -s -f -m 5 -o /dev/null "http://localhost:$PORT/" && rm -f "$TRIAL" "$BAD" && exit
    fi
  done
  [ -n "$SHAYSTIME_BACKGROUND" ] && launchctl kickstart -k "gui/$(id -u)/com.shaystime.server"
) &
# caffeinate keeps the Mac awake while Shay's Time runs.
exec caffeinate -i .venv/bin/uvicorn server.app:app --host 0.0.0.0 --port "$PORT"
