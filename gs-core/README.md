# gs_core v0.2 - nine analysts, forecaster, live dashboard (Rust) + MQL5 bridge

Replaces the Python MT5 package (the source of the startup hangs) with a thin
MQL5 EA that streams data over a local TCP socket to a Rust core.

    MT5 terminal --[GsBridge.mq5]--TCP 127.0.0.1:9009--> gs_core (Rust)
                                                          |- 9 timeframes: M1 M3 M5 M15 M30 H1 H2 H4 D1
                                                          |- built once from official M1, aligned to server midnight like MT5
                                                          |- live parity check vs MT5's own closed bars (OFF messages)

## Status - read this first
* The candle ALGORITHM is verified: `reference/verify_on_real_ticks.py` (a
  line-for-line Python twin of `src/engine.rs`) matches an independent
  oracle on all 9 timeframes over 1.34M real ticks / 14,149 M1 bars.
* The Rust core is verified on this machine: `cargo test --release`
  32/32 (26 engine + 6 replay-parser tests), and `replay` on 331,385
  real MT5 ticks ingests every tick in BOTH CSV formats
  (`symbol,time,bid,...` and the box's `time,bid,...`) with bar counts
  matching the oracle on all 9 timeframes. The MQL5 EA has NOT been
  compiled yet — compile it once in MetaEditor on the box (step 4)
  and paste any error text.
* `replay` also takes `--bars-out <path>`: writes every closed bar
  as CSV (`tf,epoch,open,high,low,close,tick_vol,spread`) for parity
  checks against the Python engine (see `tests/test_gs_core_parity.py`).
  A file that yields 0 usable ticks prints a loud WARNING, never
  silently.

## Run it (Windows, on the EC2 box)
1. Install Rust: https://rustup.rs (accept the MSVC build tools prompt).
2. `cd gs-core` then `cargo test`  -> every test should pass.
3. Offline smoke test on your real ticks:
   `cargo run --release -- replay C:\Users\Administrator\goldenswing\data\mt5_ticks_20261208.csv`
   (several CSVs in date order are fine). It prints the closed-bar count for all nine timeframes.
4. Live: copy `mql5\GsBridge.mq5` to `<MT5 data folder>\MQL5\Experts\`, compile in MetaEditor (F7).
   In MT5: Tools > Options > Expert Advisors > allow `127.0.0.1`.
5. `cargo run --release -- serve`, then attach GsBridge to the XAUUSD(m) chart.
   After "HISTEND" you get the status table. Healthy = `parity bad 0` after a few bars close.

## Wire protocol (one line per message, '|' separated, server-time epoch seconds)
    HELLO|symbol|digits|server_offset_sec     TICK|time_msc|bid|ask|vol
    M1|t|o|h|l|c|tickvol|spread               HIST|tf|t|o|h|l|c|tickvol|spread   HISTEND
    CLK|server_time                           OFF|tf|t|o|h|l|c|tickvol|spread

## Known limits (deliberate, for step 1)
* Bars are aggregated in SERVER time (exactly MT5's definition). UTC conversion
  uses the offset from HELLO; history across a broker DST change is the one
  place that needs a rule table later (step 2, needed for session logic).
* If the EA stalls for several minutes, M1 gaps are repaired by the OFF
  bars and by the full resync on reconnect.
* One bridge connection at a time. No order execution yet (step 4).


## v0.2 additions (step 2) - everything is live, nothing is shadowed
* `analyst.rs` - one analyst PER timeframe (M1 M3 M5 M15 M30 H1 H2 H4 D1). Each reads only its own bars and
  produces a chart state: trend (swing structure), BOS/CHoCH, equal-high/low liquidity pools, open fair-value
  gaps, volatility regime (squeeze/normal/expansion), momentum, bias. They run in parallel, event-driven
  (a timeframe is re-analysed only when its own bar closes).
* `forecast.rs` - analog forecaster. Finds past H1 moments whose state resembles now and reads what price did
  next, rescaled to today's ATR. Output = real numbers: high/low of the next 4/12/24h (typical and 1-in-10),
  odds of touching each liquidity level, odds of a big move either way. Every forecast is graded against what
  price actually did (live scorecard on the dashboard - it displays, it never blocks anything).
* `http.rs` + `dashboard.html` - nine live charts side by side + forecast + scorecard at http://127.0.0.1:8080
  (open it in the browser on the EC2 desktop). Dashed lines = liquidity, shaded = fair-value gaps.

### What the 2-year walk-forward test says (reference/eval_forecast.py, OANDA XAUUSD H1, no look-ahead)
| question | result |
|---|---|
| Are the ranges calibrated? (how far price can run in 12h) | Yes: stated 10/25/50/75/90% bands covered 9-11 / 23-29 / 48-54 / 74-76 / 89-90% |
| Can it tell WHEN a big move is coming (either side)? | Somewhat: AUC 0.62; top-10% risk days had ~37% hit-rate vs 23% base (4+ ATR in 12h) |
| Can it predict DIRECTION? | Barely: when it said 64% up, price went up 55%. Treat direction as ~coin-flip + structure |
| "+95 pts in 12h" (about 8 ATR at ATR 12)? | Happened in ~0.8-1.0% of 12h windows. The engine reports the odds; it will not call that as a base case |
Direction therefore has to come from the analysts' structure and, next, from the cross-timeframe relation layer.
The forecaster is built so those signals can be added as features and the scorecard shows if they help.

## Run (v0.2)
    cargo test
    cargo run --release -- replay C:\...\data\mt5_ticks_20261208.csv --h1 C:\...\data\OANDA_XAU_USD_H1_20241001_20261012.csv --http 127.0.0.1:8080
    cargo run --release -- serve            # live: bridge on :9009, dashboard on :8080
`cargo test` includes golden tests that compare the Rust features/forecast to the Python reference to 1e-6.
