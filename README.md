# GoldenSwing

One consolidated trading desk for XAUUSD. **MT5 is the source of
truth** — prices, bars, ticks, volumes, account, and positions all
come from the MT5 terminal. The registered playbooks (139,
below) keep their own identities and methodologies; one desk
evaluates every opportunity,
one judgment (fixed code — no LLM in the live decision path) decides,
and every evaluation, refusal, and fill is journaled with the
evidence that was weighed.

**Honest state (2026-12-12):** demo only. The engine refuses real
accounts unless explicitly allowed, demo authority is off by
default, and nothing here routes real money. The forecast is
**not live** (`live_allowed: False` — its gate fails on the current
ruler; see Forecast below). Live proof of the current main on the
owner's box is owed after pull + restart; code on main is not proof
it runs there. The MT5 order path (`mt5.py` / `mt5_isolated.py` /
`mt5_worker.py`) re-judges demo (exact `trade_mode` 0), halt and
friction immediately before `order_send`, rehearses opens with
`order_check`, and refuses encoded/authority dissent or pass/pwd
secret dress beside a send; an unknown send outcome is never
blind-retried.

## How it trades

- **Hierarchy (never democracy):** D1 bias → H4 agreement + H4 zone →
  H1 trigger (BOS / MSCH / CHoCH) → session entry clock (M15 in
  killzone, M30 elsewhere) → M5 entry leg. Playbooks with their own
  native clock (`qm_m5`, `qm_d1`, …) evaluate on that clock.
  Hierarchy is weighed as evidence, not run as a veto chain; hard
  stops are trade-existence facts only (location, friction,
  solvency, valid stop geometry). A failed limit is never converted
  to a market order.
- **Registry: 139 playbooks, all live on demo, no shadow tier.**
  sweep_reversal, fvg_midline, trendline_retest, fvg_limit, inversion,
  killzone_open, judas_swing, turtle_soup, v_reversal,
  retracement_trap, order_block, range_sweep_reclaim, range_qm,
  range_mean_reversion, range_compression_breakout, narrative,
  vol_expansion_escape, vol_failed_expansion, trend_impulse_pullback,
  trend_momentum_acceleration, auction_value_acceptance,
  auction_value_rejection, auction_lvn_traversal,
  mean_reversion_extension_fade, mean_reversion_failed_continuation,
  session_opening_breakout, session_opening_failure,
  session_drive_reversal, session_asia_sweep, qm_m5, qm_m15,
  qm_m15_daily, levels_h4_sup_buy, qm_d1, levels_qm, fvg_edge_m15,
  owner_shape, owner_ema_dir, breaker_seq, two_touch_seq,
  mm_displacement, kijun_bounce, double_top, sweep_reclaim_a,
  rectangle_dn_bias, diamond_dn, abcd_loose_bias, pennant_m5,
  triple_top_m5, bump_run_dn_m5, triangle_break_dn_m5, double_top_m15,
  abcd_strict_m15, triangle_break_dn_m15, bump_run_dn_m15,
  diamond_dn_m15, triangle_break_dn_h1, rectangle_dn_h4,
  trend_breakout_hold, trend_combined_choch, trend_ema_bounce_trail,
  ob_midpoint_m15, ob_midpoint_h1, breaker_midpoint_m15,
  breaker_midpoint_h1, fvg_midline_hier, killzone_hier,
  auction_rejection_hier, qm_m5_hier, qm_m15_hier, qm_m15_daily_hier,
  fvg_limit_h4, macd_hier_m1, cisd_ha_hier, cloud_hier_m1,
  cloud_ha_hier, fib_hier_m1, sweep_reversal_ha_hier,
  inversion_hier_m1, qm_m5_hier_m1, owner_shape_ha_hier, ifvg_hier_m1,
  bpr_hier_m1, rsi_div_counter_m1, stochrsi_hier_m1, rsi_cross_hier_m1,
  rsi_50_hier_m1, stoch_hier_m1, cci_hier_m1, vwap_hier_m1,
  poc_hier_m1, keltner_hier_m1, bb_squeeze_hier_m1, donchian_hier_m1,
  adx_ha_hier, supertrend_hier_m1, ema_cross_hier_m1, williams_hier_m1,
  aroon_hier_m1, sar_hier_m1, hull_ha_hier, roc_hier_m1, tsi_hier_m1,
  ao_hier_m1, macd_hist_hier_m1, bb_reversion_counter_m1,
  pivot_hier_m1, obv_ha_hier, bearish_engulfing_h1_hier_m1,
  tweezer_top_h1_hier, bearish_engulfing_m15_hier_m1,
  bearish_harami_m15_hier_m1, bullish_engulfing_m15_ha_hier,
  dark_cloud_m15_hier_m1, hanging_man_m15_hier_m1,
  marubozu_bearish_m15_hier_m1, shooting_star_m15_hier_m1,
  tweezer_top_m15_hier_m1, ha_three_black_crows_h1_ha_hier,
  ha_bearish_harami_m15_hier_m1, ha_hanging_man_m15_hier_m1,
  ha_inverted_hammer_m15_ha_hier, ha_three_black_crows_m15_hier_m1,
  ha_three_white_soldiers_m15_ha_hier, ha_tweezer_top_m15_hier_m1,
  rbs_ha_hier, left_shoulder_h4_m1, fresh_level_h4,
  left_shoulder_retest_counter_m1, qm_m5_hier_m5bos,
  ifvg_hier_m5bos, ha_bearish_harami_m15_hier_m5bos,
  cci_hier_m5bos, keltner_hier_m1close,
  ha_bearish_harami_m15_hier_m1close,
  bb_reversion_counter_m1close, ifvg_hier_retest,
  ha_bearish_harami_m15_hier_retest, qm_m5_hier_retest.
  The per-playbook kill switch (`/set playbook.<name> off`) is the
  opt-out. Registry: `goldenswing/execution/playbook_registry.py`.
  Scope: 139 registered playbooks + 2 connected order routes
  outside the registry (`hot_scalp`, `arrival_zone`) = 141 live
  order paths; "139" alone undercounts the executing surface.
- **Consolidated desk** (`execution/consolidated_desk.py`): one
  intelligence over all playbooks — overlap/conflict resolution,
  low/medium/high risk class on every trade (measurable criteria),
  sizing separate from risk class, opportunity ledger (coverage and
  missed opportunities, so abstaining cannot hide behind win rate),
  trade lifecycle management from setup to close.
- **Judgment** (`execution/judgment.py`): fixed code, always.
  Reversal context reads are evidence, never votes.
  `direction.flip` is a veto. Geometry floor is fail-closed
  (invalidation ≥ 0.50×ATR, target ≥ 1.00×ATR, Wilder ATR — one
  ruler everywhere). Spread/stop > 0.10 is a hard friction refusal.
  XAUUSDm point is 0.001; measured spread median is $0.24/trade.
- **Census** (`live/census_evidence.py`, `execution/census_reads.py`):
  8 evidence families recorded on every evaluation. **None votes
  in the judgment today**: premium/discount and the named-candle
  taxonomy earned reads, then failed confirmation on the full
  inversion population in the 2026-12-12 re-measure and were
  demoted to recorded-only with the rest, each with its measured
  reason on the evidence map — recorded-only is a deliberate
  state, not a gap.
- **Conviction** (`execution/conviction.py`): measured, never a
  declared score, on two rungs. Per (playbook, session, regime)
  cells: only order_block is measured today; anything else says
  "unmeasured", never a placeholder. Score-bin calibration: only
  inversion passed the holdout gate; the other measured tables
  ship the fixed multiplier with their numbers kept as evidence.
- **Tick management:** trades are managed on tick, not poll.
  Breakeven is earned (a funding event pays for the risk; +1R alone
  is only the backstop). Failed modifies retry on the next tick,
  never booked as done.
- **Decision funnel:** every playbook evaluation — including
  no-setup outcomes — is journaled with its clock, the timeframe it
  actually read, a reason code (gate / floor / regime / direction /
  friction kept distinct), and for candidates the evidence weighed.
  Floor refusals write a record with the verdict and numbers.
  Unknown PnL stays unknown (None, excluded and counted in
  aggregates — never invented as zero).

## Registered earners (2026-12-12)

Measured earners registered live in the desk (registry
36 -> 43 -> 46 -> 57 -> 60 -> 64), each desk-native through
judgment/desk/journal: `owner_shape` +0.091R, `breaker_seq`
+0.170R, `two_touch_seq` +0.179R, `mm_displacement` +0.390R
PF 2.01, `kijun_bounce` +0.181R, `double_top` +0.385R,
`sweep_reclaim_a` strict A+-only +0.085R, `rectangle_dn_bias`
+0.610R PF 2.88, `diamond_dn` +0.228R, `abcd_loose_bias`
+0.379R (thin n=18). Multi-TF pattern earners (patterns are
TF-specific organs): M5 `pennant_m5` +0.133R, `triple_top_m5`
+0.202R, `bump_run_dn_m5` +0.106R, `triangle_break_dn_m5`
+0.084R; M15 `double_top_m15` +0.380R, `abcd_strict_m15`
+0.246R, `triangle_break_dn_m15` +0.109R, `bump_run_dn_m15`
+0.130R, `diamond_dn_m15` +0.081R; H1 `triangle_break_dn_h1`
+0.146R; H4 `rectangle_dn_h4` +0.392R (thin n=15).
killzone_open sessions extended to
asia/london/overlap/newyork. MACD momentum stays unregistered:
measured -0.046R (n=316, grade inverted) — registering a losing
engine is bleeding, not working; its surface stays as evidence.

Composition doctrine behind them: components are measured by
marginal contribution inside a sequenced system, never solo
pass/fail; validity is conviction re-judged against current
context, never bar-count expiry or a fixed condition list.

## Forecast

`goldenswing/forecast/` is offline. Its governance gate currently
fails (hit rate 0.388 on the Wilder mtf-v2 ruler, stability fail),
so `live_allowed` is `False` and no forecast output reaches a
decision. Reverting the ruler to pass the gate would be holdout
tuning and is not done. `/forecast_train` exists for training;
training is not promotion. The committed verdict artifact is
`docs/forecast-gate-verdict.json` (blocked, `live_allowed: false`);
gate values not stated in-repo stay null there, never invented.

## Risk guards (hard)

- Max daily drawdown 15% — the sole hard halt.
- `max_positions = 3`, `max_consecutive_losses = 6` (latched halt).
- Demo only by default; real accounts refused unless explicitly
  allowed. Stop with `Ctrl+C` or by creating `data\mt5_KILL`.
- Startup gate runs before the engine trades; journal anchor
  (Merkle epochs) halts on tamper.

## Run it (Windows box, MT5 terminal logged into demo)

```powershell
git clone https://github.com/Oluwacutyp/goldenswing.git
cd goldenswing
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install MetaTrader5
pip install -e .
.\.venv\Scripts\python.exe scripts\run_mt5.py
```

The plain command **is** the supervisor: it clears other
`run_mt5.py` processes, spawns its engine child, and restarts it on
death. `--detach` re-spawns detached so it survives RDP disconnect.
Unknown flags reject up front, never in a restart loop.

Pull + restart after an update:

```powershell
git pull
# stop the old supervisor (Ctrl+C), then:
.\.venv\Scripts\python.exe scripts\run_mt5.py
```

Environment: `GS_TELEGRAM_BOT_TOKEN` + `GS_TELEGRAM_CHAT_ID` for
Telegram (the engine owns `getUpdates` — one poller only).
`GS_DASHBOARD_TOKEN` enables terminal divergence resolves.
MT5 credentials only via env (`GS_MT5_LOGIN` / `GS_MT5_PASSWORD` /
`GS_MT5_SERVER`) when the terminal is not already logged in — never
on the command line. See `docs/EC2_MT5_RUNBOOK.md`.

## Surfaces

- **Telegram:** `/status` (hub: positions, pendings, funnel, reader,
  MACD + unregistered reads, health; `/status details` for the rest),
  `/playbooks /desk /marketread /assess /position /pending /trades
  /report /recap /health /config /set /pause /resume /harvest
  /ticks /journal /snapshot /reconcile /terminal` and more
  (`/help` is the live list). Signals and fills carry a
  multi-timeframe chart (JS canvas; matplotlib is a stamped
  fallback). `/harvest` bundles journal, state, tick CSVs, results.
- **Terminal (web):** `/terminal` starts the engine's own read-only
  server — live charts, MTF state, status, divergences, and
  `/evidence` (per-playbook evidence map + census vote states).
- **Signal web:** coverage KPI, session tracker, evidence map —
  built from journal/export (`goldenswing/charts/signal_web.py`);
  the evidence section is also served live at terminal `/evidence`.

## Layout

- `scripts/run_mt5.py` — supervisor + engine entry.
- `goldenswing/execution/mt5_runner.py` — the engine loop.
- `goldenswing/execution/playbook_registry.py` — the 139.
- `goldenswing/execution/consolidated_desk.py` — the desk.
- `goldenswing/execution/judgment.py` — fixed-code judgment.
- `goldenswing/execution/census_reads.py`, `conviction.py`,
  `evidence_map.py`, `coverage_report.py`, `unregistered_reads.py`.
- `goldenswing/live/` — hierarchy, census evidence, reader surface,
  ATR (Wilder, one ruler), patterns, anchor, divergence API.
- `goldenswing/playbooks/` — playbooks incl. registered earners.
- `goldenswing/scalping/` — one-setup scalping department:
  5m bias + support/resistance zone rejection wicks decide
  buy-only/sell-only, 1m structure-breakout trigger aligned
  with bias (three confirmations: 5m bias + trendline + S/R
  break; wait for the break, no early entry), predefined
  entry/invalidation/target (min 1:2.5-1:3R, zone targets
  1:3-1:5), breakeven at prior zone, break-retest second
  entry, spread/slippage/session filters (session/min-break/
  candle-close/sizing values are GoldenSwing's own, not the
  benchmark's), fixed-% risk + prop daily-drawdown sizing,
  psychology guardrails (max trades/day, loss lockout,
  cooldown, journal, A+ only), optional Fib 0.5-0.618
  confluence (off default), candle-by-candle replay/backtest
  proof stats, scanner alerts on bias+break alignment.
  Paper only, no order path, `live_allowed: False`.
  Benchmark credit: MambaFx scalping videos Stephanie fed the
  team (5m bias/zone + 1m break; break-retest, prop sizing,
  risk/small-account guardrails). Marketing claims unverified;
  no sweep/FVG rule attributed to him.
- `goldenswing/charts/` — signal/fill charts, terminal, signal web.
- `goldenswing/forecast/` — offline forecast + governance gate.
- `gs-core/` — Rust nine-timeframe reference + MQL5 bridge. The live
  path is the Python MT5 engine; Rust/EA is reference only.

Research/backtest/experiment trees (`backtest/`, `experiments/`,
`research/`, `intelligence/`, `smc_reference/`, `godce/`, `modes/`,
`v2_confluence/`) are not on the live path; they exist to measure
before anything earns a wire. `goldenswing/backtest/orderblock_marginal.py` measures each mined order-block validity filter (FVG after, unmitigated first touch, structure break, liquidity sweep before, HTF alignment, OTE zone) as a marginal delta over caller-declared closed outcomes, split by half — measurement only, no audited-stats claim, forecast BLOCKED, `live_allowed: False`. The test suite (27,149 test
functions in 1869 files — pinned against the tree by`tests/test_stale_numbers.py`, so this line cannot silently
rot) runs against a fake terminal in the build environment.

Team system gate adopted (review2): tools/team_system_gate.py + team_lanes.json freeze treadmill successors (witness164+ etc.) unless closes_gap names a live/product gap; plan items 1-7 owned; scripts/forecast_readiness.py BLOCKED verdict until fit MT5 bundle + fresh blocks + causal PASS (live_allowed=false until then); CI .github/workflows/team-system-gate.yml. Landed is not live.

Team system gate v3 (review3, Merlin challenge): treadmill <=0.34, real progress >=0.34 across >=2 buckets, evidence audit over diffs catches renamed lexicon slices, finite guard lists must shrink via shape engine or name closes_gap, plan 1-7 named owners verified. Canary motion.py finite registry/exact-keep lists deleted by shape rules (-576KB). Landed is not live.

Bundle-or-park (goldenswing-bundle1): scripts/forecast_readiness.py no longer forges READY/live from a junk bundle dir, any fresh file, or a substring PASS ("NOT PASS" earned live_allowed=true before, thresholds unmeasured). It always reports BLOCKED/live_allowed=false with state PARKED (reason + future review date) / BUNDLE_OWED / READY_FOR_GATE (strict manifest+blocks+causal JSON+measured thresholds; gate alone earns live) / UNDECIDED_BLOCKED. Operator decision owed: fit MT5 bundle path or park. Landed is not live.
