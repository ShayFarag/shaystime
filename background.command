#!/bin/bash
# Runs Shay's Time in the background: no Terminal window, and it starts by itself when you log in.
#   bash background.command          turn on (and start now)
#   bash background.command restart  restart, which also installs the newest version
#   bash background.command off      turn off
cd "$(dirname "$0")" || exit 1
DIR=$(pwd)
LABEL=com.shaystime.server
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

PORT=$(grep -E '^PORT=' .env 2>/dev/null | cut -d= -f2 | tr -d '[:space:]')
PORT=${PORT:-8080}
IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)

case "$1" in
  off)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null
    rm -f "$PLIST"
    echo "Shay's Time no longer runs in the background. To start it in a window: bash start.command"
    exit 0
    ;;
  restart)
    if launchctl kickstart -k "$DOMAIN/$LABEL" 2>/dev/null; then
      echo "Restarting Shay's Time (with the newest version)…"
      sleep 4
    else
      echo "Shay's Time is not running in the background. Turn it on with: bash background.command"
      exit 1
    fi
    ;;
  *)
    if [ ! -f .env ] || [ ! -f data/shaystime.session ] || [ ! -d .venv ]; then
      echo "Run 'bash start.command' once first, to fill the .env file and log in to Telegram."
      exit 1
    fi
    if curl -s -o /dev/null "http://localhost:$PORT/" && ! launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
      echo "Shay's Time is already running in a Terminal window. Stop it there (Control + C), then run this again."
      exit 1
    fi
    mkdir -p "$HOME/Library/LaunchAgents"
    cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$DIR/start.command</string></array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>SHAYSTIME_BACKGROUND</key><string>1</string>
    <key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$DIR/data/background.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/background.log</string>
</dict>
</plist>
PLIST
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null
    launchctl bootstrap "$DOMAIN" "$PLIST" || { echo "macOS did not accept the background service."; exit 1; }
    echo "Starting Shay's Time in the background…"
    ;;
esac

for _ in $(seq 1 120); do
  if curl -s -o /dev/null "http://localhost:$PORT/"; then
    echo
    echo "Shay's Time is running in the background. You can close this window."
    echo "  On this Mac:            http://localhost:$PORT"
    [ -n "$IP" ] && echo "  On an iPhone at home:   http://$IP:$PORT"
    TS=$(command -v tailscale 2>/dev/null || echo /Applications/Tailscale.app/Contents/MacOS/Tailscale)
    if [ -x "$TS" ]; then
      TS_NAME=$("$TS" status --json 2>/dev/null | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null)
      TS_IP=$("$TS" ip -4 2>/dev/null | head -n 1)
      [ -n "${TS_NAME:-$TS_IP}" ] && echo "  Anywhere (Tailscale):   http://${TS_NAME:-$TS_IP}:$PORT"
      # The secure address lets the iPhone keep downloads and open the app with no connection.
      if [ -n "$TS_NAME" ]; then
        if "$TS" serve status 2>/dev/null | grep -q "https://$TS_NAME"; then
          echo "  Best on the iPhone (works anywhere, keeps downloads):  https://$TS_NAME"
        else
          echo "  For downloads on the iPhone, run this once:  \"$TS\" serve --bg $PORT"
        fi
      fi
    fi
    echo "It starts by itself whenever you log in to this Mac."
    exit 0
  fi
  sleep 1
done
echo "Shay's Time did not answer yet. What it wrote is in: $DIR/data/background.log"
exit 1
