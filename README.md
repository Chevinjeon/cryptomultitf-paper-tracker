# CryptoMultiTF paper tracker

Simulated forward test of CryptoMultiTF v2 (daily EMA(50) trend bias with 3-day
persistence, 4h EMA(12)/EMA(26) gate, 10% stop-loss) on BTC/USD and ETH/USD.
Paper money only: reads Kraken's public OHLC data with no API keys and never
places an order.

- Runs daily at 00:10 UTC via GitHub Actions (`.github/workflows/paper-track.yml`);
  can also be run by hand from the Actions tab ("Run workflow").
- Simulated account state: `paper_state/crypto_multi_tf_state.json`
- One row per symbol per run: `paper_state/crypto_multi_tf_log.csv`
- Two independent $1,000 paper accounts, both started 2026-12-21:
  - CryptoMultiTF v2: `paper_state/crypto_multi_tf_state.json`, `paper_state/crypto_multi_tf_log.csv`
  - CryptoTrendBlend v1 (monthly AQR-style trend blend): `paper_state/trend_blend/`
- An earlier CryptoMultiTF run (2026-07-25 to 2026-08-13, Binance data) is archived locally, not here.

Source of truth for the script: `scripts/paper_track_crypto_multi_tf.py` in the
SynQubi ai-hedge-fund project.

## Alerts
Push notifications via ntfy.sh to the topic stored in the `NTFY_TOPIC` repo secret:
one alert per run that buys, sells or hits the stop-loss, plus a weekly summary on
Sundays (UTC). If the secret is missing or ntfy is down, the run still completes.

## Dashboard (runs on your Mac)
`dashboard/run.sh` starts it at http://127.0.0.1:8765 and opens the browser. It
pulls the latest paper state from GitHub and shows go-live readiness, both
accounts against buy-and-hold (after 0.80% fees), recent trades and runs.
Buttons: sync now, run today's update (blocked if today's already ran), send a
test phone alert, and run a backtest on cached prices (needs the SynQubi
ai-hedge-fund project and ~/MyTWSQ on this Mac). `dashboard/local_config.json`
(not committed) holds the alert topic.
