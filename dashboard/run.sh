#!/bin/bash
# Start the paper-trading dashboard at http://127.0.0.1:8765 (Ctrl+C to stop).
# Uses the SynQubi ai-hedge-fund Python environment, which has twsq for backtests.
cd "$(dirname "$0")"
PY="$HOME/Library/Caches/pypoetry/virtualenvs/ai-hedge-fund-za2JL6EV-py3.11/bin/python"
( sleep 2 && open "http://127.0.0.1:8765" ) &
exec "$PY" -m uvicorn server:app --host 127.0.0.1 --port 8765
