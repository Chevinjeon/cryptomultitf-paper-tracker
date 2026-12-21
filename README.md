# CryptoMultiTF paper tracker

Simulated forward test of CryptoMultiTF v2 (daily EMA(50) trend bias with
persistence, 4h EMA(12)/EMA(26) gate, 10% stop-loss) on BTC/USD and ETH/USD,
stepped once per 4-hour bar exactly as the strategy runs in twsq.
Paper money only: reads Kraken's public OHLC data with no API keys and never
places an order.

- Runs every 4 hours, 10 minutes after each Kraken 4h bar closes, via GitHub
  Actions (`.github/workflows/paper-track.yml`). Each run processes every 4h bar
  it hasn't seen yet (up to 3 days back) and ignores bars it already processed,
  so late, skipped or extra manual runs ("Run workflow") never change the result.
- The trend blend runs on the first run of each UTC day.
- Simulated account state: `paper_state/crypto_multi_tf_state.json`
- One row per symbol per 4h bar: `paper_state/crypto_multi_tf_log.csv`
- Two independent $1,000 paper accounts, both started 2026-12-21 (CryptoMultiTF
  restarted the same day when it moved from daily to 4-hourly steps; the one
  daily run is in `paper_state/archive/cmtf_daily_2026-12-21/`):
  - CryptoMultiTF v2: `paper_state/crypto_multi_tf_state.json`, `paper_state/crypto_multi_tf_log.csv`
  - CryptoTrendBlend v1 (monthly AQR-style trend blend): `paper_state/trend_blend/`
- An earlier CryptoMultiTF run (2026-07-25 to 2026-08-13, Binance data) is archived locally, not here.

`paper_track.py` here is the source of truth. It was checked trade by trade
against the twsq backtest engine (159 of 159 trades identical over three
six-month windows, 2019, 2021 and 2022). The older daily copy at
`scripts/paper_track_crypto_multi_tf.py` in the SynQubi project is retired.

Note on "3-day persistence": the strategy advances its persistence counter once
per call, and it is called every 4h, so the daily trend flips after 3
consecutive 4h checks (about 8 hours), not 3 days. The tracker reproduces that
as is.

## Alerts
Push notifications via ntfy.sh to the topic stored in the `NTFY_TOPIC` repo secret:
one alert per run that buys, sells or hits the stop-loss, plus a weekly summary on
Sundays (UTC). If the secret is missing or ntfy is down, the run still completes.

## Dashboard (runs on your Mac)
`dashboard/run.sh` starts it at http://127.0.0.1:8765 and opens the browser. It
pulls the latest paper state from GitHub and shows go-live readiness, both
accounts against buy-and-hold (after 0.80% fees), recent trades and runs.
Buttons: sync now, run an update now (disabled while one is running), send a
test phone alert, and run a backtest on cached prices (needs the SynQubi
ai-hedge-fund project and ~/MyTWSQ on this Mac). `dashboard/local_config.json`
(not committed) holds the alert topic.
