"""Local dashboard for the paper-trading accounts.

Reads the paper state that GitHub Actions commits to this repo (pulled with
git), shows go-live readiness against the DRAFT criteria in the SynQubi
CRYPTO_LIVE_TRADING_READINESS.md, and drives a few actions:
  - sync now (git pull)
  - run today's paper update on GitHub (only if today's run hasn't succeeded)
  - send a test phone alert (ntfy)
  - run a backtest locally (offline twsq + cached Binance bars)

Run with dashboard/run.sh, then open http://127.0.0.1:8765
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
GH_REPO = "Chevinjeon/cryptomultitf-paper-tracker"
CONFIG_PATH = HERE / "local_config.json"
HISTORY_PATH = HERE / "backtest_history.json"
WORKER = HERE / "backtest_worker.py"
TWSQ_HOME = Path.home() / "MyTWSQ"

FEE = 0.008               # per side, the rate Kraken charged on every live fill
BUDGET = 1000.0
MIN_DAYS = 182            # criteria 1: at least 6 months
MIN_ROUND_TRIPS = 6       # criteria 1: at least 6 completed round trips
MAX_DD_LIMIT = -25.0      # criteria 4
CACHE_START, CACHE_END = date(2017, 8, 17), date(2026, 8, 12)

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

app = FastAPI(title="Paper trading dashboard")
_last_pull = 0.0
_jobs: dict = {}
_job_lock = threading.Lock()


def sh(cmd, timeout=60):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def git_pull(force=False):
    global _last_pull
    if not force and time.time() - _last_pull < 300:
        return True, "recent"
    code, out = sh(["git", "-C", str(REPO), "pull", "--ff-only", "-q"])
    if code == 0:
        _last_pull = time.time()
    return code == 0, out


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
        bh = sum((BUDGET / len(symbols)) * (1 - FEE) * g.loc[s, "price"] / first[s] for s in symbols)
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
        {"id": "time", "label": "Six months of daily runs",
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
    now = datetime.now(timezone.utc)
    nxt = now.replace(hour=0, minute=10, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return nxt.isoformat()


def gh_runs():
    code, out = sh(["gh", "run", "list", "--repo", GH_REPO, "--limit", "12", "--json",
                    "databaseId,status,conclusion,createdAt,event,url"], timeout=30)
    if code != 0:
        return None, out
    return json.loads(out), None


# ---------- API ----------

@app.get("/api/status")
def status():
    pulled, msg = git_pull()
    runs, err = gh_runs()
    return {
        "accounts": [analyze(k) for k in ACCOUNTS],
        "runs": runs, "runs_error": err,
        "sync_ok": pulled, "sync_msg": "" if pulled else msg,
        "next_run": next_scheduled(),
        "alerts_configured": bool(load_config().get("ntfy_topic")),
        "repo_url": f"https://github.com/{GH_REPO}",
        "now": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/sync")
def sync():
    ok, msg = git_pull(force=True)
    if not ok:
        raise HTTPException(502, f"Couldn't pull from GitHub: {msg}")
    return {"ok": True}


@app.post("/api/run-paper")
def run_paper():
    runs, err = gh_runs()
    if runs is None:
        raise HTTPException(502, f"Couldn't read GitHub runs: {err}")
    today = datetime.now(timezone.utc).date().isoformat()
    for r in runs:
        if r["createdAt"][:10] == today and r["status"] != "completed":
            raise HTTPException(409, "Today's update is already running. Refresh in a minute.")
        if r["createdAt"][:10] == today and r["conclusion"] == "success":
            raise HTTPException(409, "Today's update already ran. A second run in one day would "
                                     "count twice toward the 3-day trend confirmation, so it's blocked.")
    code, out = sh(["gh", "workflow", "run", "paper-track.yml", "--repo", GH_REPO], timeout=30)
    if code != 0:
        raise HTTPException(502, f"GitHub refused the run: {out}")
    return {"ok": True}


def load_config():
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        return {}


@app.post("/api/test-alert")
def test_alert():
    topic = load_config().get("ntfy_topic")
    if not topic:
        raise HTTPException(400, f"No alert topic set. Add ntfy_topic to {CONFIG_PATH.name}.")
    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}", data=b"Test alert from your dashboard. Alerts are working.",
        headers={"Title": "Paper trading dashboard", "Tags": "white_check_mark"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        raise HTTPException(502, f"ntfy didn't accept the alert: {e}")
    return {"ok": True}


class BacktestReq(BaseModel):
    strategy: str
    start: date
    end: date
    fee_pct: float = 0.80


def _history():
    try:
        return json.loads(HISTORY_PATH.read_text())
    except Exception:
        return []


def _run_job(job_id, req: BacktestReq):
    out = Path(tempfile.gettempdir()) / f"dash_bt_{job_id}.json"
    args = json.dumps({"strategy": req.strategy, "start": req.start.strftime("%Y%m%d"),
                       "end": req.end.strftime("%Y%m%d"), "fee": req.fee_pct / 100,
                       "name": f"DASH_{req.strategy}_{job_id[:8]}", "out": str(out)})
    try:
        p = subprocess.run([sys.executable, str(WORKER), args], cwd=str(TWSQ_HOME),
                           capture_output=True, text=True, timeout=900)
        if p.returncode != 0 or not out.exists():
            tail = (p.stderr or p.stdout).strip().splitlines()[-3:]
            raise RuntimeError(" ".join(tail) or "worker failed")
        result = json.loads(out.read_text())
        result.update({"id": job_id, "strategy": req.strategy, "start": req.start.isoformat(),
                       "end": req.end.isoformat(), "fee_pct": req.fee_pct,
                       "ran_at": datetime.now().isoformat(timespec="seconds")})
        _jobs[job_id] = {"state": "done", "result": result}
        hist = _history()
        hist.insert(0, {k: v for k, v in result.items() if k != "series"})
        HISTORY_PATH.write_text(json.dumps(hist[:25], indent=1))
    except Exception as e:
        _jobs[job_id] = {"state": "error", "error": str(e)}
    finally:
        out.unlink(missing_ok=True)
        _job_lock.release()


@app.post("/api/backtest")
def start_backtest(req: BacktestReq):
    if req.strategy not in ("cmtf", "trendblend", "coresat"):
        raise HTTPException(400, "Pick one of the three strategies.")
    if not (CACHE_START <= req.start < req.end <= CACHE_END):
        raise HTTPException(400, f"Dates must fall between {CACHE_START:%b %-d, %Y} and "
                                 f"{CACHE_END:%b %-d, %Y} (the price data on this Mac), start before end.")
    if req.strategy == "trendblend" and (req.end - req.start).days < 60:
        raise HTTPException(400, "The trend blend rebalances monthly; pick at least 60 days.")
    if not (0 <= req.fee_pct <= 2):
        raise HTTPException(400, "Fee must be between 0% and 2% per trade.")
    if not _job_lock.acquire(blocking=False):
        raise HTTPException(409, "A backtest is already running. Wait for it to finish.")
    job_id = uuid.uuid4().hex
    _jobs[job_id] = {"state": "running", "started": time.time()}
    threading.Thread(target=_run_job, args=(job_id, req), daemon=True).start()
    return {"id": job_id}


@app.get("/api/backtest/{job_id}")
def backtest_status(job_id: str):
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown backtest.")
    return job


@app.get("/api/backtests")
def backtest_history():
    return _history()


app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(HERE / "static" / "index.html")
