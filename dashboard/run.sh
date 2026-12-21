#!/bin/bash
# Start the paper-trading dashboard at http://127.0.0.1:8765 (Ctrl+C to stop).
# If it's already running, just opens it in the browser.
# Uses the SynQubi ai-hedge-fund Python environment, which has twsq for backtests.
cd "$(dirname "$0")"
URL="http://127.0.0.1:8765"
if curl -s -o /dev/null --max-time 2 "$URL/api/backtests"; then
  echo "The dashboard is already running. Opening $URL"
  open "$URL"
  exit 0
fi
if lsof -nP -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port 8765 is taken by another program, not the dashboard:"
  lsof -nP -iTCP:8765 -sTCP:LISTEN
  exit 1
fi
PY="$HOME/Library/Caches/pypoetry/virtualenvs/ai-hedge-fund-za2JL6EV-py3.11/bin/python"
( sleep 2 && open "$URL" ) &
exec "$PY" -m uvicorn server:app --host 127.0.0.1 --port 8765
