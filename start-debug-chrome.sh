#!/usr/bin/env bash
# Start a debug Chrome from a COPY of your logged-in profile with a CDP port.
# Chrome 136+ forbids remote-debugging on the *default* profile, and we don't
# want to disturb your main browser, so we run a second instance on a copy.
set -euo pipefail

SRC="${CHROME_PROFILE_SRC:-$HOME/.config/google-chrome}"
DST="${CHROME_DEBUG_PROFILE:-$HOME/chrome-debug-profile}"
PORT="${CDP_PORT:-9222}"
URL="${1:-${FEISHU_PLUGIN_URL:-}}"
CHROME_BIN="${CHROME_BIN:-$(command -v google-chrome || echo /opt/google/chrome/chrome)}"

echo ">> syncing profile copy: $SRC -> $DST"
rsync -a \
  --exclude 'Default/Cache' --exclude 'Default/Code Cache' --exclude '*/GPUCache' \
  --exclude 'Default/Service Worker/CacheStorage' --exclude 'Crashpad' \
  --exclude 'SingletonLock' --exclude 'SingletonSocket' --exclude 'SingletonCookie' \
  "$SRC/" "$DST/"

echo ">> launching debug Chrome on port $PORT"
"$CHROME_BIN" --user-data-dir="$DST" --remote-debugging-port="$PORT" \
  --no-first-run --no-default-browser-check ${DISPLAY:+--ozone-platform=x11} \
  ${URL:+"$URL"} >/tmp/debug-chrome.log 2>&1 &

for i in $(seq 1 20); do
  sleep 1
  if curl -s "http://127.0.0.1:$PORT/json/version" >/dev/null 2>&1; then
    echo ">> CDP up at http://127.0.0.1:$PORT"; exit 0
  fi
done
echo "!! CDP did not come up; check /tmp/debug-chrome.log" >&2; exit 1
