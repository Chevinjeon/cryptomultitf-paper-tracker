"""Build the read-only GitHub Pages version of the dashboard into _site/.

Writes status.json (same analytics as the local server, via analysis.py) and
copies the page. The page switches to read-only mode when it isn't served
from localhost: no backtests, no test alert, and "run today's update" links
to the workflow on GitHub instead of calling it.

Usage (from the repo root): python dashboard/build_site.py
Recent workflow runs are included when the gh CLI is available and logged in
(in Actions: GH_TOKEN set from GITHUB_TOKEN).
"""

import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from analysis import ACCOUNTS, REPO, analyze, analyze_stock, next_scheduled  # noqa: E402

GH_REPO = "Chevinjeon/cryptomultitf-paper-tracker"
OUT = REPO / "_site"


def runs():
    try:
        p = subprocess.run(["gh", "run", "list", "--repo", GH_REPO, "--workflow", "paper-track.yml",
                            "--limit", "12", "--json", "databaseId,status,conclusion,createdAt,event,url"],
                           capture_output=True, text=True, timeout=60)
        if p.returncode == 0:
            return json.loads(p.stdout), None
        return None, p.stderr.strip()
    except Exception as e:  # gh missing etc.: the page shows a note instead
        return None, str(e)


def main():
    run_list, err = runs()
    status = {
        "accounts": [analyze(k) for k in ACCOUNTS],
        "stock": analyze_stock(),  # None unless the private stock repo is checked out
        "runs": run_list, "runs_error": err,
        "sync_ok": True, "sync_msg": "",
        "next_run": next_scheduled(),
        "alerts_configured": False,
        "repo_url": f"https://github.com/{GH_REPO}",
        "workflow_url": f"https://github.com/{GH_REPO}/actions/workflows/paper-track.yml",
        "now": datetime.now(timezone.utc).isoformat(),
        "static": True,
    }
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(HERE / "static", OUT / "static")
    shutil.copy(HERE / "static" / "index.html", OUT / "index.html")
    (OUT / "status.json").write_text(json.dumps(status))
    (OUT / ".nojekyll").write_text("")
    print(f"Built {OUT} ({len(status['accounts'])} accounts, runs: {'ok' if run_list is not None else err})")


if __name__ == "__main__":
    main()
