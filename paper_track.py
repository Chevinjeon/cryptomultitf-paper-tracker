"""Zero-risk forward paper-tracking for CryptoMultiTF v2 (with stop-loss).

Mirrors src/strategies/crypto_multi_tf.py's rebalance() as it actually runs
in the backtests and the live bot, once per completed 4h bar:
  1. stop-loss first: if holding and price <= entry x 0.90, sell and skip the
     rest for that symbol this run (same `continue` as the strategy)
  2. daily trend: price vs EMA(50) over the last 63 COMPLETED daily bars,
     with the persistence counter advanced on every run. Because the
     strategy is called every 4h, its "3-day persistence" is really 3
     consecutive 4h checks, i.e. a flip about 8 hours after the trend turns
     (verified 2026-12-20 in the backtest engine; see the readiness log)
  3. 4h momentum: EMA(12) vs EMA(26) over the last 36 COMPLETED 4h bars
  4. trade only when the combined state (trend AND momentum) changes, to
     $500 per symbol at the current price
Lookback lengths match the strategy (daily_n_bars = 50 + 3 + 10, fast_n_bars
= 26 + 10), so EMA warm-up matches the backtests too.

History: 2026-07-25 Mac launchd job on Binance data (archived locally);
2026-12-21 moved to GitHub Actions on Kraken data, once a day; 2026-12-21
switched to one step per completed 4h bar with the logic above and
restarted fresh, so the paper account matches the strategy that was
backtested. Checked trade by trade against the twsq engine: 159 of 159
trades identical over 2019H1, 2021-03..08 and 2022-04..09 (zero fees).

SAFETY PROPERTY: the ccxt client is constructed with no API key or secret
and this script calls only fetch_ohlcv. It imports nothing from twsq or the
live-trading code, so there is no code path here that can place a real
trade, regardless of account funding state.

Usage: PAPER_STATE_DIR=paper_state python paper_track.py
"""

import json
import os
import urllib.request
from datetime import datetime, timedelta

import ccxt
import pandas as pd

STATE_DIR = os.path.expanduser(os.environ.get("PAPER_STATE_DIR", "~/MyTWSQ/paper_tracking"))
STATE_PATH = os.path.join(STATE_DIR, "crypto_multi_tf_state.json")
LOG_PATH = os.path.join(STATE_DIR, "crypto_multi_tf_log.csv")

SYMBOLS = ["BTC/USD", "ETH/USD"]
DAILY_EMA_WINDOW = 50
DAILY_PERSISTENCE = 3          # counted per run (per 4h bar), as in the strategy
FAST_EMA_SHORT = 12
FAST_EMA_LONG = 26
DAILY_N_BARS = DAILY_EMA_WINDOW + DAILY_PERSISTENCE + 10   # 63, as in the strategy
FAST_N_BARS = FAST_EMA_LONG + 10                           # 36, as in the strategy
BUDGET = 1000.0
STOP_LOSS_PCT = 0.10
PERIOD = {"1d": timedelta(days=1), "4h": timedelta(hours=4)}
MAX_CATCH_UP = 18              # bars (3 days); older gaps are skipped with a warning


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
        "last_bar_close": None,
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


def fetch(exchange, symbol, timeframe):
    """Kraken public OHLCV closes, indexed by bar open time (UTC)."""
    rows = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=720)
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    return df.set_index(pd.to_datetime(df["ts"], unit="ms"))["close"]


def step(state, symbol, daily_close, fast_close, price, alerts):
    """One strategy step for one symbol. daily_close / fast_close are the
    COMPLETED bars (already cut to the strategy's lookback). Mutates state,
    appends alert strings, returns (fast_bullish, stop_triggered)."""
    base = symbol.split("/")[0]
    current_qty = state["qty"].get(symbol, 0.0)
    entry = state["entry_price"].get(base)
    fast_bullish = None
    triggered = False

    # 1. stop-loss, checked before anything else; skips the signal update
    if current_qty > 0 and entry and price <= entry * (1 - STOP_LOSS_PCT):
        state["cash"] += current_qty * price
        state["qty"][symbol] = 0.0
        state["gated_state"][symbol] = False
        state["entry_price"].pop(base, None)
        state["stop_loss_triggers"] = state.get("stop_loss_triggers", 0) + 1
        triggered = True
        alerts.append(f"STOP-LOSS {symbol}: sold {current_qty:.6f} at ${price:,.2f} (entry ${entry:,.2f})")
    elif len(daily_close) >= DAILY_EMA_WINDOW + 1 and len(fast_close) >= FAST_EMA_LONG + 1:
        # 2. daily trend with per-run persistence
        daily_ema = daily_close.ewm(span=DAILY_EMA_WINDOW, adjust=False).mean().iloc[-1]
        above = bool(daily_close.iloc[-1] > daily_ema)
        db = state["daily_bias"].get(symbol)
        streak = state["daily_pending_streak"].get(symbol, 0)
        if db is None:
            db = above
        elif above == db:
            streak = 0
        else:
            streak += 1
            if streak >= DAILY_PERSISTENCE:
                db, streak = above, 0
        state["daily_bias"][symbol] = db
        state["daily_pending_streak"][symbol] = streak

        # 3. 4h momentum
        ema_s = fast_close.ewm(span=FAST_EMA_SHORT, adjust=False).mean().iloc[-1]
        ema_l = fast_close.ewm(span=FAST_EMA_LONG, adjust=False).mean().iloc[-1]
        fast_bullish = bool(ema_s > ema_l)

        # 4. trade only on a change of the combined state
        new_state = bool(db) and fast_bullish
        if new_state != state["gated_state"].get(symbol):
            state["gated_state"][symbol] = new_state
            target_qty = (BUDGET / len(SYMBOLS)) / price if new_state else 0.0
            state["cash"] -= (target_qty - current_qty) * price
            state["qty"][symbol] = target_qty
            if new_state:
                state["entry_price"][base] = price
                alerts.append(f"BUY {symbol}: {target_qty:.6f} at ${price:,.2f} (${target_qty * price:,.2f})")
            else:
                state["entry_price"].pop(base, None)
                if current_qty > 0:
                    alerts.append(f"SELL {symbol}: {current_qty:.6f} at ${price:,.2f} (trend gate closed)")

    return fast_bullish, triggered


def lastn(completed, n, timeframe, now, mode="live"):
    """twsq's get_lastn_bars (data/base_prices.py): bars that opened in the
    last n periods of TIME, not the last n rows, so a gap in the data shortens
    the window. mode="live" floors `now` to the period first, as twsq does when
    trading live (what real money would run); mode="backtest" does not, as in
    twsq's backtests. They differ by at most one bar at the old end of the
    window. The paper account uses "live"; the replay check uses "backtest"."""
    p = PERIOD[timeframe]
    anchor = pd.Timestamp(now).floor(p) if mode == "live" else pd.Timestamp(now)
    return completed[(completed.index >= anchor - n * p) & (completed.index <= anchor - p)]


def main():
    state = load_state()
    exchange = ccxt.kraken({"enableRateLimit": True})  # public endpoints only, no credentials
    now = datetime.utcnow()
    h4 = PERIOD["4h"]

    daily = {s: fetch(exchange, s, "1d") for s in SYMBOLS}
    fast = {s: fetch(exchange, s, "4h") for s in SYMBOLS}

    # One strategy step per completed 4h bar, at the moment that bar closed,
    # exactly as the engine calls rebalance(). Runs that start late catch up
    # on every bar they missed, in order; a second run within the same bar
    # does nothing, so no bar is ever counted twice.
    latest = pd.Timestamp(now).floor(h4)
    last_done = state.get("last_bar_close")
    if last_done is None:
        due = [latest]
    else:
        due = list(pd.date_range(pd.Timestamp(last_done) + h4, latest, freq=h4))
        if len(due) > MAX_CATCH_UP:
            print(f"  WARNING: {len(due)} bars missed; processing only the last {MAX_CATCH_UP}")
            due = due[-MAX_CATCH_UP:]
    # Kraken can take a moment to publish a bar that just closed: leave it for the next run.
    if due and due[-1] == latest and any(fast[s].index[-1] < latest - h4 for s in SYMBOLS):
        print(f"  Kraken hasn't published the 4h bar closing at {latest} yet; it will be processed next run")
        due = due[:-1]
    if not due:
        print(f"[{now.isoformat()}] CryptoMultiTF paper: nothing new to process (last bar: {last_done})")
        return

    alerts, rows = [], []
    for t in due:
        prices, pending = {}, []
        for symbol in SYMBOLS:
            d = lastn(daily[symbol], DAILY_N_BARS, "1d", t)
            f = lastn(fast[symbol], FAST_N_BARS, "4h", t)
            price = float(f.iloc[-1])  # the engine's get_current_price: last completed 4h close
            prices[symbol] = price
            fast_bullish, triggered = step(state, symbol, d, f, price, alerts)
            pending.append((symbol, price, state["daily_bias"].get(symbol), fast_bullish,
                            state["gated_state"].get(symbol), state["qty"][symbol], triggered))
        equity = state["cash"] + sum(state["qty"][s] * prices[s] for s in SYMBOLS)
        rows += [f"{t.isoformat()},{s},{p:.2f},{db},{fb},{gs},{q:.6f},{equity:.2f},{int(tr)}"
                 for (s, p, db, fb, gs, q, tr) in pending]
        state["last_bar_close"] = t.isoformat()

    append_log_rows(rows)
    save_state(state)

    print(f"[{now.isoformat()}] CryptoMultiTF paper: processed {len(due)} bar(s) through {due[-1]}; "
          f"equity ${equity:,.2f} (started at ${BUDGET:,.2f})")
    print(f"  Cash: ${state['cash']:,.2f}  Stop-loss triggers to date: {state['stop_loss_triggers']}")
    for (s, p, db, fb, gs, q, tr) in pending:
        print(f"  {s}: price={p:.2f} qty={q:.6f} daily_bias={db} streak={state['daily_pending_streak'][s]} "
              f"fast_bullish={fb} gated_state={gs}")

    # Push alerts (after state is saved, so a notification failure can never lose state).
    footer = f"Equity ${equity:,.2f} ({(equity / BUDGET - 1) * 100:+.2f}%)"
    if alerts:
        notify("CryptoMultiTF paper trade", "\n".join(alerts + [footer]), tags="chart_with_upwards_trend")
    if any(t.weekday() == 6 and t.hour == 0 for t in due):  # Sunday's first bar
        holdings = ", ".join(
            f"{s.split('/')[0]} {state['qty'][s]:.6f}" for s in SYMBOLS if state["qty"].get(s, 0.0) > 0
        ) or "all cash"
        notify("CryptoMultiTF weekly",
               f"{footer}\nHolding: {holdings}\nStop-losses to date: {state['stop_loss_triggers']}",
               tags="calendar")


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
