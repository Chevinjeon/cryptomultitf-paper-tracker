"""Paper-account analytics shared by the local dashboard (server.py) and the
hosted GitHub Pages build (build_site.py), so both show identical numbers.
Needs only pandas."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
FEE = 0.008               # per side, the rate Kraken charged on every live fill
BUDGET = 1000.0
MIN_DAYS = 182            # criteria 1: at least 6 months
MIN_ROUND_TRIPS = 6       # criteria 1: at least 6 completed round trips
MAX_DD_LIMIT = -25.0      # criteria 4

ACCOUNTS = {
    "cmtf": {
        "name": "CryptoMultiTF",
        "blurb": "Daily trend filter gating a 4-hour momentum signal, with a 10% stop-loss.",
        "log": REPO / "paper_state" / "crypto_multi_tf_log.csv",
    },
    "trendblend": {
        "name": "Trend blend",
        "blurb": "1-, 3- and 12-month trend votes, sized by volatility, rebalanced monthly.",
        "log": REPO / "paper_state" / "trend_blend" / "log.csv",
    },
}


# ---------- paper account analytics ----------

def analyze(key):
    acc = ACCOUNTS[key]
    if not acc["log"].exists():
        return {"key": key, "name": acc["name"], "blurb": acc["blurb"], "empty": True}
    df = pd.read_csv(acc["log"], parse_dates=["timestamp"])
    symbols = list(dict.fromkeys(df["symbol"]))

    # trades = qty changes between consecutive runs, per symbol
    trades, prev = [], {}
    for _, r in df.iterrows():
        q0 = prev.get(r.symbol, 0.0)
        if abs(r.qty - q0) > 1e-9:
            trades.append({
                "time": r.timestamp.isoformat(), "symbol": r.symbol,
                "side": "buy" if r.qty > q0 else "sell",
                "qty": abs(r.qty - q0), "price": float(r.price),
                "notional": abs(r.qty - q0) * float(r.price),
                "exit": r.qty <= 1e-9,
                "stop": bool(r.get("stop_loss_triggered", 0) == 1),
            })
        prev[r.symbol] = r.qty

    runs = df.groupby("timestamp")
    first = df[df.timestamp == df.timestamp.min()].set_index("symbol")["price"]
    series, cum_notional, peak, max_dd = [], 0.0, None, 0.0
    trade_times = pd.to_datetime([t["time"] for t in trades]) if trades else pd.DatetimeIndex([])
    for ts, g in runs:
        g = g.set_index("symbol")
        cum_notional = sum(t["notional"] for t, tt in zip(trades, trade_times) if tt <= ts)
        paper = float(g["total_equity"].iloc[0])
        after_fees = paper - FEE * cum_notional
        bh = float(sum((BUDGET / len(symbols)) * (1 - FEE) * g.loc[s, "price"] / first[s] for s in symbols))
        peak = after_fees if peak is None else max(peak, after_fees)
        max_dd = min(max_dd, (after_fees / peak - 1) * 100)
        series.append({"t": ts.isoformat(), "paper": round(paper, 2),
                       "after_fees": round(after_fees, 2), "bh": round(bh, 2)})

    last_ts = df.timestamp.max()
    last = df[df.timestamp == last_ts].set_index("symbol")
    holdings = [{"symbol": s, "qty": float(last.loc[s, "qty"]), "price": float(last.loc[s, "price"]),
                 "value": float(last.loc[s, "qty"] * last.loc[s, "price"])} for s in symbols]
    if key == "cmtf":
        signals = [{"symbol": s,
                    "invested": bool(last.loc[s, "gated_state"] == True),  # noqa: E712
                    "text": describe_cmtf(last.loc[s])} for s in symbols]
    else:
        signals = [{"symbol": s, "invested": float(last.loc[s, "qty"]) > 0,
                    "text": describe_tb(last.loc[s])} for s in symbols]

    start = df.timestamp.min()
    s_last = series[-1]
    round_trips = sum(1 for t in trades if t["exit"])
    ret_fees = (s_last["after_fees"] / BUDGET - 1) * 100
    ret_bh = (s_last["bh"] / BUDGET - 1) * 100
    days = (last_ts - start).days
    review_date = (start + timedelta(days=MIN_DAYS)).date()
    criteria = [
        {"id": "time", "label": "Six months of tracking",
         "ok": days >= MIN_DAYS, "progress": min(1, days / MIN_DAYS),
         "detail": f"{days} of {MIN_DAYS} days; earliest review {review_date:%b %-d, %Y}"},
        {"id": "trades", "label": "At least 6 completed round trips",
         "ok": round_trips >= MIN_ROUND_TRIPS, "progress": min(1, round_trips / MIN_ROUND_TRIPS),
         "detail": f"{round_trips} of {MIN_ROUND_TRIPS} so far"},
        {"id": "profit", "label": "Profitable after 0.80% fees",
         "ok": ret_fees > 0 and days >= MIN_DAYS, "progress": None,
         "detail": f"{ret_fees:+.2f}% after fees"},
        {"id": "beat", "label": "Ahead of BTC+ETH buy-and-hold",
         "ok": ret_fees > ret_bh and days >= MIN_DAYS, "progress": None,
         "detail": f"{ret_fees - ret_bh:+.2f} pts vs buy-and-hold ({ret_bh:+.2f}%)"},
        {"id": "dd", "label": "Worst drop no deeper than -25%",
         "ok": max_dd >= MAX_DD_LIMIT and days >= MIN_DAYS, "progress": None,
         "detail": f"worst so far {max_dd:.2f}%"},
        {"id": "ops", "label": "Live bot's crash loop fixed",
         "ok": False, "progress": None, "manual": True,
         "detail": "Manual: the Aug 2-3 restart loop is not fixed yet"},
    ]
    return {
        "key": key, "name": acc["name"], "blurb": acc["blurb"], "empty": False,
        "started": start.isoformat(), "last_run": last_ts.isoformat(), "days": days,
        "review_date": review_date.isoformat(),
        "equity_paper": s_last["paper"], "equity_after_fees": s_last["after_fees"],
        "return_after_fees": round(ret_fees, 2), "return_bh": round(ret_bh, 2),
        "max_dd": round(max_dd, 2), "round_trips": round_trips,
        "holdings": holdings, "signals": signals, "trades": trades[::-1][:50],
        "series": series, "criteria": criteria,
        "ready": all(c["ok"] for c in criteria),
    }


def describe_cmtf(r):
    trend = "above" if r.daily_bias == True else "below"  # noqa: E712
    mom = "rising" if r.fast_bullish == True else "falling"  # noqa: E712
    if r.gated_state == True:  # noqa: E712
        return f"Holding: daily trend is up and 4-hour momentum is {mom}."
    return f"In cash: price is {trend} its 50-day average and 4-hour momentum is {mom}. Buys only when both point up."


def describe_tb(r):
    votes = round(float(r.signal) * 3)
    return (f"{votes} of 3 trend votes up (30, 91, 365 days). "
            + ("Holding a position sized to volatility." if r.qty > 0
               else "In cash until at least one vote turns up at a month start."))


def next_scheduled():
    """Next scheduled GitHub run: 10 minutes after each 4h bar closes (UTC)."""
    now = datetime.now(timezone.utc)
    nxt = now.replace(hour=now.hour - now.hour % 4, minute=10, second=0, microsecond=0)
    while nxt <= now:
        nxt += timedelta(hours=4)
    return nxt.isoformat()




# ---------- stock paper account (private repo Chevinjeon/stock-paper-tracker) ----------

STOCK_DIR = Path(os.environ.get("STOCK_STATE_DIR", Path.home() / "stock-paper-tracker" / "state"))
STOCK_ANALYSTS = [("warren_buffett_agent", "Buffett"), ("peter_lynch_agent", "Lynch"),
                  ("technical_analyst_agent", "Technical")]


def analyze_stock():
    """Alpaca paper account of the AI-analyst + QUBO stock system, measured
    from its first snapshot (2026-12-21) against SPY over the same dates.
    None when the private repo's state isn't available here."""
    eq_path, runs_path = STOCK_DIR / "equity.csv", STOCK_DIR / "runs.csv"
    if not eq_path.exists():
        return None
    eq = pd.read_csv(eq_path, parse_dates=["time"])
    eq = eq.dropna(subset=["equity"])
    start, last = eq.iloc[0], eq.iloc[-1]
    spy_ok = pd.notna(start["spy"]) and pd.notna(last["spy"])
    series = [{"t": r.time.isoformat(), "equity": round(float(r.equity), 2),
               "spy": round(float(start.equity * r.spy / start.spy), 2) if spy_ok and pd.notna(r.spy) else None}
              for r in eq.itertuples()]
    ret = (last.equity / start.equity - 1) * 100
    spy_ret = (last.spy / start.spy - 1) * 100 if spy_ok else None
    peak = eq["equity"].cummax()
    max_dd = float(((eq["equity"] - peak) / peak).min() * 100)
    holdings = [{"symbol": h.split(":")[0], "qty": float(h.split(":")[1])}
                for h in str(last.get("holdings") or "").split() if ":" in h]

    runs = []
    if runs_path.exists():
        rd = pd.read_csv(runs_path, dtype=str).fillna("")
        runs = rd[rd["mode"] == "paper"].tail(15).iloc[::-1].to_dict("records")

    latest = None
    sig_files = sorted((STOCK_DIR / "signals").glob("*.json")) if (STOCK_DIR / "signals").exists() else []
    if sig_files:
        import json as _json
        d = _json.loads(sig_files[-1].read_text())
        sigs, dec = d.get("signals") or {}, d.get("decisions") or {}
        rows = []
        for t in sorted(dec):
            row = {"ticker": t, "action": dec[t].get("action"), "quantity": dec[t].get("quantity", 0)}
            for key, label in STOCK_ANALYSTS:
                s = (sigs.get(key) or {}).get(t) or {}
                row[label] = s.get("signal")
            rows.append(row)
        latest = {"date": d.get("date"), "model": d.get("model"), "rows": rows,
                  "dry": not any(r.get("date") == d.get("date") and r.get("mode") == "paper" for r in runs)}

    return {"start": start.time.isoformat(), "last": last.time.isoformat(),
            "start_equity": float(start.equity), "equity": float(last.equity), "cash": float(last.cash),
            "return_pct": round(ret, 2), "spy_pct": None if spy_ret is None else round(spy_ret, 2),
            "excess_pts": None if spy_ret is None else round(ret - spy_ret, 2),
            "max_dd": round(max_dd, 2), "holdings": holdings, "series": series,
            "runs": runs, "latest": latest, "snapshots": len(eq)}
