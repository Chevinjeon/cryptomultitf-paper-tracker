"""Backtest worker launched by server.py, one run per process (twsq keeps
global state). Runs offline from cached Binance bars via the SynQubi
project's twsq_offline_binance helper. Must run with cwd ~/MyTWSQ.

Arg: one JSON string {strategy, start, end (YYYYMMDD), fee, name, out}.
Writes the result JSON to `out`. Buy-and-hold is priced on the SAME bars as
the strategy's equity curve (avoids the daily-vs-4h start-price mismatch
found on 2026-12-20).
"""

import json
import shutil
import sys
from pathlib import Path

PROJECT = Path.home() / "Desktop/Projects/SynQubi/autonomous-quantum-discovery-lab/agents/ai-hedge-fund"
sys.path.insert(0, str(PROJECT))

import src.tools.twsq_offline_binance  # noqa: E402,F401  (before any twsq object)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from twsq.data.binance_prices import BinancePrices  # noqa: E402

from src.strategies.crypto_multi_tf import CryptoMultiTF  # noqa: E402
from src.strategies.crypto_trend_blend import CryptoTrendBlend  # noqa: E402
from src.strategies import crypto_multi_tf_adaptive as adaptive  # noqa: E402

SYMBOLS = ["BTC/USD", "ETH/USD"]
BUDGET = 1000.0
SLIP = 0.0005
CORE_FRAC = 0.70


def main():
    a = json.loads(sys.argv[1])
    fee, start, end = a["fee"], a["start"], a["end"]
    prices = BinancePrices()
    alphas_dir = Path.cwd() / "alphas"
    made = []

    def run(cls, freq, name, budget):
        made.append(alphas_dir / name)
        res = cls.run_backtest(start_ts=start, end_ts=end, freq=freq, name=name, taker_fee=fee,
                               maker_fee=fee, slip=SLIP, symbols=SYMBOLS, budget=budget)
        return budget + res.pos_pnl["port_val"], (0 if res.orders is None else len(res.orders))

    def closes(sym, freq, index):
        c = prices.get_bars(sym, freq=freq, start_ts=start, end_ts=index[-1])["close"]
        return c.reindex(index, method="ffill").bfill()

    try:
        if a["strategy"] == "cmtf":
            eq, orders = run(CryptoMultiTF, "4h", a["name"], BUDGET)
            freq, bars_per_year = "4h", 6 * 365
        elif a["strategy"] == "adaptive":
            # Self-tuning CryptoMultiTF (pre-registered 2026-12-21; failed its test).
            # Runs on the verified fast replica, not twsq, so no output folder.
            s, e = (pd.Timestamp(x).strftime("%Y-%m-%d") for x in (start, end))
            eq, trades, choices = adaptive.run_adaptive(s, e, fee=fee, slip=SLIP)
            orders, freq, bars_per_year = len(trades), "4h", 6 * 365
        elif a["strategy"] == "trendblend":
            eq, orders = run(CryptoTrendBlend, "1d", a["name"], BUDGET)
            freq, bars_per_year = "1d", 365
        else:
            sleeve, orders = run(CryptoMultiTF, "4h", a["name"], (1 - CORE_FRAC) * BUDGET)
            core = sum(CORE_FRAC * BUDGET / 2 * (1 - fee - SLIP) / closes(s, "4h", sleeve.index).iloc[0]
                       * closes(s, "4h", sleeve.index) for s in SYMBOLS)
            eq, orders, freq, bars_per_year = core + sleeve, orders + 2, "4h", 6 * 365

        bh = sum(BUDGET / 2 * (1 - fee) / closes(s, freq, eq.index).iloc[0] * closes(s, freq, eq.index)
                 for s in SYMBOLS)

        def dd(x):
            return float(((x - x.cummax()) / x.cummax()).min() * 100)

        r = eq.pct_change().dropna()
        sharpe = float(r.mean() / r.std() * np.sqrt(bars_per_year)) if len(r) > 1 and r.std() > 0 else None
        step = max(1, len(eq) // 400)
        idx = list(range(0, len(eq), step))
        if idx[-1] != len(eq) - 1:
            idx.append(len(eq) - 1)
        result = {
            "return_pct": round(float(eq.iloc[-1] / BUDGET - 1) * 100, 2),
            "bh_pct": round(float(bh.iloc[-1] / BUDGET - 1) * 100, 2),
            "max_dd": round(dd(eq), 2), "bh_max_dd": round(dd(bh), 2),
            "sharpe": None if sharpe is None else round(sharpe, 2),
            "orders": int(orders),
            "series": [{"t": eq.index[i].isoformat(), "strat": round(float(eq.iloc[i]), 2),
                        "bh": round(float(bh.iloc[i]), 2)} for i in idx],
        }
        if a["strategy"] == "adaptive":
            result["choices"] = choices
        result["excess_pts"] = round(result["return_pct"] - result["bh_pct"], 2)
        Path(a["out"]).write_text(json.dumps(result))
    finally:
        for d in made:  # dashboard runs leave no output folders behind
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    main()
