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

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from analysis import ACCOUNTS, analyze, next_scheduled

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
GH_REPO = "Chevinjeon/cryptomultitf-paper-tracker"
CONFIG_PATH = HERE / "local_config.json"
HISTORY_PATH = HERE / "backtest_history.json"
WORKER = HERE / "backtest_worker.py"
TWSQ_HOME = Path.home() / "MyTWSQ"

CACHE_START, CACHE_END = date(2017, 8, 17), date(2026, 8, 12)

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
