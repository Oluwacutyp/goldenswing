# gs_core v0.3 - nine analysts, forecaster, three live desks, dashboard (Rust) + MQL5 bridge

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
  42/42 (36 engine + 6 replay-parser tests), and `replay` on 331,385
  real MT5 ticks ingests every tick in BOTH CSV formats
  (`symbol,time,bid,...` and the box's `time,bid,...`) with bar counts
  matching the oracle on all 9 timeframes. The v0.3 compile error
  (E0004: six trader `Msg` variants uncovered in `Engine::apply`)
  was fixed with an explicit ignore arm — no wildcard. The MQL5 EA
  has NOT been compiled yet — compile it once in MetaEditor on the
  box (step 4) and paste any error text.
* `replay` also takes `--bars-out <path>`: writes every closed bar
  as CSV (`tf,epoch,open,high,low,close,tick_vol,spread`) for parity
  checks against the Python engine (see `tests/test_gs_core_parity.py`).
  A file that yields 0 usable ticks prints a loud WARNING, never
  silently.
* The D1+H4 anchor claim reproduces here
  (`reference/relations_research.py` on the OANDA H1 file): lower-TF
  reversals against H4 bias lost -0.40 ATR/trade (train, n=175,
  t=-2.0) and -0.45 ATR/trade (test, n=168, t=-2.2). No other
  hypothesis showed a reliable edge — the entry rules are DESIGN,
  NOT proven edge; the per-desk live R on the dashboard is the judge.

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


## v0.3 additions (step 3) - live trading on the demo account
* `relations.rs` - the cross-timeframe layer. The only hard rule it enforces is the one the 2-year test supports
  (reference/relations_research.py): the D1+H4 anchor decides which SIDE may be traded. Lower-timeframe reversal
  signals traded against the H4 bias lost ~0.4 ATR per trade in both halves of the data (t ~ -2).
  Nothing else (pullbacks, sweeps, squeezes, range fades) showed a reliable directional edge, so none of it is
  presented as one.
* `desks.rs` - three independent desks, each on its own clock, each with its own stop logic and ONE position slot:
  swing (trigger H2 close; D1/H4/H2), intraday (trigger M15 close; H1/M30/M15), scalp (trigger M5 close; M5/M3/M1,
  07-17 UTC). All obey the anchor. Targets = nearest liquidity pool beyond 1.5R, capped to what the forecaster says
  is reachable. The ENTRY RULES ARE DESIGN, NOT PROVEN EDGE: the per-desk live R on the dashboard is the judge.
* `trader.rs` - sends ORDER / MODIFY / CLOSE to the EA, tracks fills and closes, break-even at +1R, time stop,
  close on anchor flip (swing/intraday), 3-bar cooldown after a loss, per-desk R stats,
  daily-rotated journal in `gs_journal\` (one small file per day).
* `risk.rs` - risk per trade (default 0.5% of equity, EA converts to lots), daily loss stop (default 3%), max 3 open.
  Flags: `--risk 0.5  --daily-loss 3  --no-trade` (run everything without sending orders).
* `GsBridge.mq5` v0.2 executes the orders (CTrade), reports ACCT/FILL/REJECT/POS/CLOSED. It REQUIRES A HEDGING
  account (otherwise three desks would merge into one position) and refuses to trade on a netting account.
  If the minimum lot would risk > 2.5x the intended risk (tiny demo balance), the order is rejected, not forced.

Run: `cargo run --release -- serve` (bridge :9009, dashboard :8080), attach the EA, Algo Trading ON.
