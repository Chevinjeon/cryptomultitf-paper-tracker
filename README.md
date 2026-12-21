# CryptoMultiTF paper tracker

Simulated forward test of CryptoMultiTF v2 (daily EMA(50) trend bias with 3-day
persistence, 4h EMA(12)/EMA(26) gate, 10% stop-loss) on BTC/USD and ETH/USD.
Paper money only: reads Kraken's public OHLC data with no API keys and never
places an order.

- Runs daily at 00:10 UTC via GitHub Actions (`.github/workflows/paper-track.yml`);
  can also be run by hand from the Actions tab ("Run workflow").
- Simulated account state: `paper_state/crypto_multi_tf_state.json`
- One row per symbol per run: `paper_state/crypto_multi_tf_log.csv`
- Fresh $1,000 account started 2026-12-21. An earlier run (2026-07-25 to
  2026-08-13, Binance data) is archived locally, not here.

Source of truth for the script: `scripts/paper_track_crypto_multi_tf.py` in the
SynQubi ai-hedge-fund project.
