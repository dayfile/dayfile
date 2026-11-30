#!/usr/bin/env bash
# Try dayfile's web view (with closing to-dos turned on) with sample events, then clean up. Nothing is installed outside a
# temporary directory and nothing is left running. Needs Python 3.11 or newer.
#
#   bash try-web-view.sh                       # installs "dayfile[web]" from PyPI
#   FROM=/path/to/checkout bash try-web-view.sh   # or any pip target, such as a git URL
#   WEB_HOST=0.0.0.0 bash try-web-view.sh         # reach the page from other machines (a tailnet, say)
set -euo pipefail
FROM="${FROM:-dayfile[web]}"
API="${API_PORT:-8000}" WEB="${WEB_PORT:-8001}" HOST="${WEB_HOST:-127.0.0.1}"
# Over plain http from another machine the browser drops the sign-in cookie, so allow it then.
case "$HOST" in 127.*|localhost|::1) ;; *) export DAYFILE_INSECURE_COOKIES=1 ;; esac
case "$FROM" in *"["*) ;; *) FROM="$FROM[web]" ;; esac   # a path or URL needs the extra too

T="$(mktemp -d)"
PIDS=()
cleanup() {
  for p in "${PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  rm -rf "$T"
  echo "cleaned up"
}
trap cleanup EXIT INT TERM

echo "installing $FROM into a temporary virtualenv..."
python3 -m venv "$T/venv"
"$T/venv/bin/pip" install -q --disable-pip-version-check "$FROM"
export PATH="$T/venv/bin:$PATH" DAYFILE_DB="$T/day.db"

READ_URL="$(dayfile token create --labels self | sed -n 2p)"
WRITE_TOKEN="$(dayfile token create --labels self --write-source web 2>/dev/null | grep -E '^[0-9a-f]+\.[A-Za-z0-9_-]+$' | head -1)"
[ -n "$WRITE_TOKEN" ] || { echo "could not make a write token" >&2; exit 1; }

uvicorn dayfile.app:app --port "$API" --log-level warning & PIDS+=($!)
DAYFILE_SINGLE_LOG=1 DAYFILE_API_URL="http://127.0.0.1:$API" DAYFILE_WRITE_TOKEN="$WRITE_TOKEN" \
  uvicorn dayfile.web:app --host "$HOST" --port "$WEB" --log-level warning & PIDS+=($!)
for _ in $(seq 40); do
  curl -sf "localhost:$API/healthz" >/dev/null && curl -sf "localhost:$WEB/healthz" >/dev/null && break
  sleep 0.5
done

dayfile add --db "$DAYFILE_DB" "hello from the web view" >/dev/null
dayfile add --db "$DAYFILE_DB" --todo "check the web view" >/dev/null
dayfile add --db "$DAYFILE_DB" --todo "close me: type a note and a tag, then press Close" >/dev/null

echo
SHOWN=localhost; [ "$HOST" = 127.0.0.1 ] || SHOWN="<this machine's tailnet name or address>"
echo "Open http://$SHOWN:$WEB and paste this into the sign-in box:"
echo
echo "  $READ_URL"
echo
echo "Each open to-do has a Close button (with an optional note and tags)."
echo "Add an event from another terminal and it shows up on the page:"
echo
echo "  $T/venv/bin/dayfile add --db $T/day.db \"your title\""
echo
echo "Ctrl-C stops everything and deletes it."
wait
