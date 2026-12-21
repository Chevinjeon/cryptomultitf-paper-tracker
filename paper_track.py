"""Zero-risk forward paper-tracking for CryptoMultiTF v2 (with stop-loss).

Simulates the exact CryptoMultiTF v2 signal logic (daily EMA(50) trend bias
with 3-day persistence, 4h EMA(12)/EMA(26) state, combined gate, 10%
stop-loss) against live public market data, but NEVER places a real order -
only reads Kraken's public OHLC data via an unauthenticated ccxt client and
tracks a simulated position/equity in a local state file.

Data source switched Binance -> Kraken on 2026-12-20: Binance's API began
returning HTTP 451 (restricted location). Kraken is also the venue the live
bot trades on. The run that started 2026-07-25 on Binance data is archived in
~/MyTWSQ/paper_tracking/archive_through_2026-08-13/.

SAFETY PROPERTY: the ccxt client is constructed with no API key or secret
and this script calls only fetch_ohlcv. It imports nothing from twsq or the
live-trading code, so there is no code path here that can place a real
trade, regardless of account funding state.

Meant to be run once per day (manually, or via a scheduled job) to build a
genuine forward-tested track record over real elapsed time, since no
further fresh historical data is available to backtest CryptoMultiTF
against (see CRYPTO_LIVE_TRADING_READINESS.md). Each run:
  1. Loads persisted state from ~/MyTWSQ/paper_tracking/ (creates fresh
     state on first run)
  2. Computes today's daily bias (with persistence) and current 4h state
  3. Updates the simulated position only on a stop-loss or a state change
  4. Appends one row per symbol to the running CSV log

Usage: poetry run python scripts/paper_track_crypto_multi_tf.py
"""

import json
import os
import urllib.request
from datetime import datetime, timedelta

import ccxt
import pandas as pd

# Override with PAPER_STATE_DIR (e.g. on the VPS); defaults to the original location.
STATE_DIR = os.path.expanduser(os.environ.get("PAPER_STATE_DIR", "~/MyTWSQ/paper_tracking"))
STATE_PATH = os.path.join(STATE_DIR, "crypto_multi_tf_state.json")
LOG_PATH = os.path.join(STATE_DIR, "crypto_multi_tf_log.csv")

SYMBOLS = ["BTC/USD", "ETH/USD"]
DAILY_EMA_WINDOW = 50
DAILY_PERSISTENCE_DAYS = 3
FAST_EMA_SHORT = 12
FAST_EMA_LONG = 26
BUDGET = 1000.0
STOP_LOSS_PCT = 0.10


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as f:
            return json.load(f)
    return {
        "daily_bias": {s: None for s in SYMBOLS},
        "daily_pending_streak": {s: 0 for s in SYMBOLS},
        "gated_state": {s: None for s in SYMBOLS},
        "entry_price": {},
        "qty": {s: 0.0 for s in SYMBOLS},
        "cash": BUDGET,
        "stop_loss_triggers": 0,
        "started_at": datetime.utcnow().isoformat(),
    }


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE_PATH, "w") as f:
        json.dump(state, f, indent=2)


def append_log_rows(rows):
    os.makedirs(STATE_DIR, exist_ok=True)
    is_new = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a") as f:
        if is_new:
            f.write("timestamp,symbol,price,daily_bias,fast_bullish,gated_state,qty,total_equity,stop_loss_triggered\n")
        for row in rows:
            f.write(row + "\n")


def get_bars(exchange, symbol, timeframe, lookback_days, now):
    """Public Kraken OHLCV (no API key). Kraken returns at most the latest
    720 bars per call, which covers both lookbacks used here; bars are then
    trimmed to the same windows the Binance version used (400d / 30d)."""
    rows = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=720)
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["ts"] = pd.to_datetime(df["ts"], unit="ms")
    df = df[df["ts"] >= now - timedelta(days=lookback_days)].set_index("ts")
    if len(df) < 2:
        raise RuntimeError(f"Kraken returned too few {timeframe} bars for {symbol}: {len(df)}")
    return df


def main():
    state = load_state()
    exchange = ccxt.kraken({"enableRateLimit": True})  # public endpoints only, no credentials
    now = datetime.utcnow()

    position_values = {}
    pending_rows = []
    alerts = []

    for symbol in SYMBOLS:
        base = symbol.split("/")[0]
        daily_bars = get_bars(exchange, symbol, "1d", 400, now)
        fast_bars = get_bars(exchange, symbol, "4h", 30, now)

        daily_close = daily_bars["close"]
        daily_ema = daily_close.ewm(span=DAILY_EMA_WINDOW, adjust=False).mean().iloc[-1]
        daily_price = daily_close.iloc[-1]
        above_daily_ema = bool(daily_price > daily_ema)

        fast_close = fast_bars["close"]
        ema_short = fast_close.ewm(span=FAST_EMA_SHORT, adjust=False).mean().iloc[-1]
        ema_long = fast_close.ewm(span=FAST_EMA_LONG, adjust=False).mean().iloc[-1]
        fast_bullish = bool(ema_short > ema_long)
        current_price = float(fast_close.iloc[-1])

        # daily bias, with 3-day persistence - same logic as crypto_multi_tf.py
        db = state["daily_bias"].get(symbol)
        streak = state["daily_pending_streak"].get(symbol, 0)
        if db is None:
            db = above_daily_ema
        elif above_daily_ema == db:
            streak = 0
        else:
            streak += 1
            if streak >= DAILY_PERSISTENCE_DAYS:
                db = above_daily_ema
                streak = 0
        state["daily_bias"][symbol] = db
        state["daily_pending_streak"][symbol] = streak

        current_qty = state["qty"].get(symbol, 0.0)
        entry = state["entry_price"].get(base)
        stopped_out = (
            STOP_LOSS_PCT is not None
            and current_qty > 0
            and entry
            and current_price <= entry * (1 - STOP_LOSS_PCT)
        )

        gated_state = state["gated_state"].get(symbol)
        triggered = False

        if stopped_out:
            state["cash"] += current_qty * current_price
            state["qty"][symbol] = 0.0
            state["gated_state"][symbol] = False
            state["entry_price"].pop(base, None)
            state["stop_loss_triggers"] = state.get("stop_loss_triggers", 0) + 1
            gated_state = False
            triggered = True
        else:
            new_gated_state = db and fast_bullish
            if new_gated_state != gated_state:
                weight_per_symbol = 1.0 / len(SYMBOLS)
                target_dollars = weight_per_symbol * BUDGET if new_gated_state else 0.0
                target_qty = target_dollars / current_price if current_price else 0.0

                delta_qty = target_qty - current_qty
                state["cash"] -= delta_qty * current_price
                state["qty"][symbol] = target_qty
                if new_gated_state:
                    state["entry_price"][base] = current_price
                else:
                    state["entry_price"].pop(base, None)
                state["gated_state"][symbol] = new_gated_state
                gated_state = new_gated_state

        new_qty = state["qty"].get(symbol, 0.0)
        if triggered:
            alerts.append(f"STOP-LOSS {symbol}: sold {current_qty:.6f} at ${current_price:,.2f} (entry ${entry:,.2f})")
        elif new_qty > current_qty:
            alerts.append(f"BUY {symbol}: {new_qty:.6f} at ${current_price:,.2f} (${new_qty * current_price:,.2f})")
        elif new_qty < current_qty:
            alerts.append(f"SELL {symbol}: {current_qty:.6f} at ${current_price:,.2f} (trend gate closed)")

        position_values[symbol] = new_qty * current_price
        pending_rows.append((now, symbol, current_price, db, fast_bullish, gated_state, state["qty"][symbol], triggered))

    total_equity = state["cash"] + sum(position_values.values())

    log_rows = [
        f"{ts.isoformat()},{symbol},{price:.2f},{db},{fb},{gs},{qty:.6f},{total_equity:.2f},{'1' if triggered else '0'}"
        for (ts, symbol, price, db, fb, gs, qty, triggered) in pending_rows
    ]
    append_log_rows(log_rows)
    save_state(state)

    print(f"[{now.isoformat()}] Paper-tracking updated. Simulated equity: ${total_equity:,.2f} (started at ${BUDGET:,.2f})")
    print(f"  Cash: ${state['cash']:,.2f}  Stop-loss triggers to date: {state['stop_loss_triggers']}")
    for symbol in SYMBOLS:
        print(f"  {symbol}: qty={state['qty'][symbol]:.6f}  daily_bias={state['daily_bias'][symbol]}  gated_state={state['gated_state'][symbol]}")

    # Push alerts (after state is saved, so a notification failure can never lose state).
    ret = (total_equity / BUDGET - 1) * 100
    footer = f"Equity ${total_equity:,.2f} ({ret:+.2f}%)"
    if alerts:
        notify("CryptoMultiTF paper trade", "\n".join(alerts + [footer]), tags="chart_with_upwards_trend")
    if now.weekday() == 6:  # Sunday UTC
        holdings = ", ".join(
            f"{s.split('/')[0]} {state['qty'][s]:.6f}" for s in SYMBOLS if state["qty"].get(s, 0.0) > 0
        ) or "all cash"
        notify(
            "CryptoMultiTF weekly",
            f"{footer}\nHolding: {holdings}\nStop-losses to date: {state['stop_loss_triggers']}",
            tags="calendar",
        )


def notify(title, message, tags=""):
    """POST to ntfy.sh if NTFY_TOPIC is set. Never raises."""
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return
    try:
        req = urllib.request.Request(
            f"https://ntfy.sh/{topic}",
            data=message.encode(),
            headers={"Title": title, "Tags": tags},
        )
        urllib.request.urlopen(req, timeout=15).read()
        print(f"  ntfy sent: {title}")
    except Exception as e:  # alerting must not fail the run
        print(f"  WARNING: ntfy send failed: {e}")


if __name__ == "__main__":
    main()
