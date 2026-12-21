"""Zero-risk forward paper-tracking for CryptoTrendBlend v1.

Same frozen rules as src/strategies/crypto_trend_blend.py in the SynQubi
ai-hedge-fund project (pre-registered 2026-12-20): per symbol, average of
three long/flat votes (close above its close 30 / 91 / 365 days earlier),
scaled by min(1, 0.40 / 60-day realized vol), half the $1,000 budget per
symbol at full signal, rebalanced only when a new calendar month appears in
the latest COMPLETED daily bar (so on the 2nd of each month, as in the
backtest), skipping trades under $50. No stop-loss.

Reads Kraken public OHLC only (no API key); never places an order. Fees are
not modeled here; the dashboard applies 0.80% per side from the trade log.

Usage: PAPER_STATE_DIR=paper_state/trend_blend python paper_track_trend_blend.py
"""

import json
import os
from datetime import datetime

import ccxt
import numpy as np
import pandas as pd

from paper_track import notify

STATE_DIR = os.path.expanduser(os.environ.get("PAPER_STATE_DIR", "paper_state/trend_blend"))
STATE_PATH = os.path.join(STATE_DIR, "state.json")
LOG_PATH = os.path.join(STATE_DIR, "log.csv")

SYMBOLS = ["BTC/USD", "ETH/USD"]
BUDGET = 1000.0
LOOKBACKS_DAYS = (30, 91, 365)
VOL_WINDOW_DAYS = 60
TARGET_VOL = 0.40
DEADBAND_USD = 50.0


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as f:
            return json.load(f)
    return {
        "last_month": None,
        "qty": {s: 0.0 for s in SYMBOLS},
        "cash": BUDGET,
        "rebalances": 0,
        "started_at": datetime.utcnow().isoformat(),
    }


def main():
    state = load_state()
    ex = ccxt.kraken({"enableRateLimit": True})  # public endpoints only
    now = datetime.utcnow()

    data = {}
    for symbol in SYMBOLS:
        rows = ex.fetch_ohlcv(symbol, timeframe="1d", limit=720)
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
        df["ts"] = pd.to_datetime(df["ts"], unit="ms")
        df = df.set_index("ts")
        current_price = float(df["close"].iloc[-1])  # in-progress bar = latest price
        completed = df.iloc[:-1]["close"]
        data[symbol] = (current_price, completed)

    last_completed_day = data[SYMBOLS[0]][1].index[-1]
    month = f"{last_completed_day.year}-{last_completed_day.month:02d}"
    rebalance = month != state["last_month"]

    alerts, log_rows = [], []
    weight_cap = 1.0 / len(SYMBOLS)
    for symbol in SYMBOLS:
        price, close = data[symbol]
        if len(close) < max(LOOKBACKS_DAYS) + 1:
            signal, vol, scalar = 0.0, float("nan"), 0.0
        else:
            votes = [float(close.iloc[-1] > close.iloc[-1 - lb]) for lb in LOOKBACKS_DAYS]
            signal = sum(votes) / len(votes)
            vol = float(np.log(close).diff().dropna().tail(VOL_WINDOW_DAYS).std() * np.sqrt(365))
            scalar = min(1.0, TARGET_VOL / vol) if vol > 0 else 0.0
        target_usd = weight_cap * signal * scalar * BUDGET

        qty = state["qty"].get(symbol, 0.0)
        traded = False
        if rebalance and abs(target_usd - qty * price) >= DEADBAND_USD:
            new_qty = target_usd / price
            state["cash"] -= (new_qty - qty) * price
            side = "BUY" if new_qty > qty else "SELL"
            alerts.append(f"{side} {symbol}: {abs(new_qty - qty):.6f} at ${price:,.2f} (now ${target_usd:,.2f} held)")
            state["qty"][symbol] = qty = new_qty
            traded = True
        log_rows.append((symbol, price, signal, vol, target_usd, qty, traded))

    if rebalance:
        state["last_month"] = month
        state["rebalances"] += 1

    equity = state["cash"] + sum(state["qty"][s] * data[s][0] for s in SYMBOLS)

    os.makedirs(STATE_DIR, exist_ok=True)
    new_file = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a") as f:
        if new_file:
            f.write("timestamp,symbol,price,signal,vol,target_usd,qty,total_equity,rebalance_day,traded\n")
        for symbol, price, signal, vol, target_usd, qty, traded in log_rows:
            f.write(f"{now.isoformat()},{symbol},{price:.2f},{signal:.4f},{vol:.4f},{target_usd:.2f},"
                    f"{qty:.6f},{equity:.2f},{int(rebalance)},{int(traded)}\n")
    with open(STATE_PATH, "w") as f:
        json.dump(state, f, indent=2)

    print(f"[{now.isoformat()}] TrendBlend paper: equity ${equity:,.2f}, rebalance_day={rebalance} ({month})")
    for symbol, price, signal, vol, target_usd, qty, traded in log_rows:
        print(f"  {symbol}: signal={signal:.2f} vol={vol:.2f} target=${target_usd:,.2f} qty={qty:.6f} traded={traded}")

    footer = f"Equity ${equity:,.2f} ({(equity / BUDGET - 1) * 100:+.2f}%)"
    if alerts:
        notify("TrendBlend paper trade", "\n".join(alerts + [footer]), tags="chart_with_upwards_trend")
    if now.weekday() == 6:
        notify("TrendBlend weekly", f"{footer}\nRebalances so far: {state['rebalances']}", tags="calendar")


if __name__ == "__main__":
    main()
