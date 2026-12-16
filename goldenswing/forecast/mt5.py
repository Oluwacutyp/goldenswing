"""MT5 forecast service: the engine's own stack frames -> forecast alerts.

Owner rulings §3: the ensemble forecasts big moves (horizons 1 day and
above) and the engine ALERTS those forecasts. It NEVER trades, never
sizes, never gates, never vetoes an order. Forecast output and order
decisions are separate by construction.

The forecast is genuinely multi-timeframe (see forecast/mtf.py): its
features come from the engine's actual M5/M15/H1/H4/D1 closed bars,
as-of aligned, trailing-only — never from one H1 frame with higher
timeframes resampled out of it. The H1-only trainer is retired; it
lives in git history, not in this path.

Lifecycle: the engine trains itself (warm start when untrained or
invalid, D1 closes when 500+ new H1 bars arrived), in the background,
atomically — nobody runs a command, nobody tells it. /forecast_train
exists as the operator's explicit lever, not the only way a fresh
install gets a model. Readiness is full bundle validation, never a
single-key sniff test. Ranks are percentiles against the training
distribution, never probabilities, and every alert says so.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ._guard import count as _count, fin as _fin, rank100
from .calibration import magnitude_block
from .labels import HORIZONS
from .mtf import (
    BUNDLE_VERSION,
    MIN_USABLE_ROWS_TRAIN,
    build_mtf_frame,
    needs_training,
    score_last_row,
    train_from_frames,
    _validate_bundle,
)

# Alert gate (build default, tunable — not an owner ruling): a forecast
# alerts when a 1d or 3d big-move rank reaches this percentile.
DEFAULT_THRESHOLD = 80.0
# Horizons that GATE an alert. Longer horizons are displayed, not gating.
ALERT_HORIZONS = (24, 72)


@dataclass
class ForecastRanks:
    """Ranks at the last scored row, per horizon."""

    bar_time: object
    close: float
    ranks: dict[int, dict[str, float]]  # horizon -> {"up":, "dn":}
    horizons: tuple[int, ...] = ()
    # F1: per-model raw probabilities behind each rank
    # ({horizon: {"up": [p, ...], "dn": [p, ...]}}) — the outlook
    # reads their spread as ensemble disagreement.  Empty when a
    # scorer did not carry them; disagreement then reports absent.
    model_probs: dict = field(default_factory=dict)

    def rank(self, horizon: int, direction: str) -> float:
        if direction not in ("up", "dn") \
                or isinstance(horizon, (bool, np.bool_)) \
                or horizon not in HORIZONS \
                or not isinstance(self.ranks, dict):
            return float("nan")
        pair = self.ranks.get(horizon) or self.ranks.get(
            str(horizon))
        if not isinstance(pair, dict):
            return float("nan")
        v = rank100(pair.get(direction))
        return v if v is not None else float("nan")


def notable(
    ranks: ForecastRanks, *, threshold: float = DEFAULT_THRESHOLD
) -> tuple[str, int, float] | None:
    """Strongest gating-horizon forecast at/above ``threshold``.

    Returns (direction, horizon, rank) or None. Only 1d/3d gate an
    alert; longer horizons are displayed by format_forecast_alert but
    never trigger one on their own.
    """
    th = rank100(threshold)
    if th is None:
        return None
    threshold = th
    best: tuple[str, int, float] | None = None
    for h in ALERT_HORIZONS:
        if ranks.rank(h, "up") == ranks.rank(h, "dn"):
            continue  # exact tie states no direction
        for direction in ("up", "dn"):
            r = ranks.rank(h, direction)
            if np.isfinite(r) and r >= threshold:
                if best is None or r > best[2]:
                    best = (direction, h, float(r))
    return best


def _horizon_label(h: int) -> str:
    return {12: "12h", 24: "1d", 72: "3d", 168: "7d", 360: "15d"}.get(h, f"{h}b")


def format_forecast_alert(ranks: ForecastRanks,
                          *, headline: tuple[str, int, float] | None = None) -> str:
    """Alert text. Labeled a forecast, never a signal, ranks only.

    ``headline`` is the crossing that fired the alert; when omitted
    it falls back to the strongest gating rank (display callers).
    """
    def _clean(value):
        first = str(value).splitlines()[0] if str(value) else ""
        return "".join(c for c in first if c.isprintable())[:64]
    parts = []
    for h in ranks.horizons:
        if h not in HORIZONS:
            continue
        up, dn = ranks.rank(h, "up"), ranks.rank(h, "dn")
        up_s = f"{up:.0f}" if np.isfinite(up) else "—"
        dn_s = f"{dn:.0f}" if np.isfinite(dn) else "—"
        parts.append(f"{_horizon_label(h)} up {up_s} / dn {dn_s}")
    top = headline if headline is not None else notable(ranks)
    if top is not None:
        # A forged headline tuple crashed formatting or printed
        # a direction/rank no crossing ever stated.
        try:
            _dir, _h, _r = top[0], top[1], rank100(top[2])
        except (TypeError, IndexError):
            _dir, _h, _r = None, None, None
        top = (_dir, _h, _r) if _dir in ("up", "dn") \
            and _h in HORIZONS and _r is not None else notable(ranks)
    headline_txt = (
        f"big-move rank {top[2]:.0f} {top[0].upper()} "
        f"@{_horizon_label(top[1])}" if top else "no gating rank above threshold"
    )
    head = (
        f"XAUUSD {ranks.close:,.1f} @ {_clean(ranks.bar_time)}"
        if _fin(ranks.close) is not None and ranks.close > 0
        else f"XAUUSD — @ {_clean(ranks.bar_time)}")
    return (
        "🔮 FORECAST — not a trade signal, not an order\n"
        f"{head} — {headline_txt}\n"
        + " · ".join(parts)
        + "\nRanks, not probabilities: uncalibrated ensemble scores."
    )


@dataclass
class MT5Forecaster:
    """Runner-side forecast service: score daily closes, alert crossings.

    The runner calls :meth:`maybe_alert` on each closed D1 bar with
    the stack's frames (the frames are the model's input; the D1
    close is the cadence — a days-ahead forecast is daily news, not
    hourly noise). Alerts fire ONLY when a gating rank crosses from
    below to at/above threshold: a rank sitting above threshold does
    not re-alert, and dropping below re-arms the crossing. Never
    touches orders — the runner's order paths do not read this object
    at all.

    The bundle dict is cached and reloaded only when its file mtime
    changes (a retrain), so scoring a new bar does not re-read a
    multi-hundred-MB file.
    """

    bundle_path: str | Path
    threshold: float = DEFAULT_THRESHOLD
    _above: dict[tuple[str, int], bool] = field(
        default_factory=dict, repr=False)
    _bundle: dict | None = field(default=None, repr=False)
    _bundle_mtime: float | None = field(default=None, repr=False)
    _train_result: tuple[bool, str] | None = field(
        default=None, repr=False)
    _training: bool = field(default=False, repr=False)
    _last_evaluation: tuple[object, "ForecastRanks"] | None = field(
        default=None, repr=False)
    _last_error: str | None = field(default=None, repr=False)
    # Concurrency lane: maybe_train is called from the tick
    # thread (D1 close / warm start) AND the /forecast_train
    # command worker.  The check-then-set on _training let both
    # start a trainer writing the same bundle path; the claim
    # is atomic under this lock.  The bundle cache pair is
    # guarded by the same lock (assign only if not older).
    _train_lock: threading.Lock = field(
        default_factory=threading.Lock, repr=False, compare=False)
    # win6b: _above crossing state + _last_evaluation had no
    # lock — concurrent scorings of one crossing both alerted,
    # and score_and_record could journal the other call's ranks.
    _alert_lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False)

    def _load_bundle(self) -> tuple[dict | None, str]:
        if isinstance(self.bundle_path,
                      (bool, int, float, np.bool_)):
            return None, "no forecaster bundle configured"
        path = Path(self.bundle_path)
        if not path.is_file():
            return None, f"no forecaster bundle at {path}"
        try:
            import joblib
        except ImportError:
            # Missing optional dependency, not a broken bundle:
            # the forecast reports unavailable and the engine
            # keeps running on the detector (same shape as
            # ForecasterScorer / MultiHorizonScorer.try_load).
            return None, ("bundle exists but joblib is not installed "
                          "on this host — forecast unavailable")
        try:
            mtime = path.stat().st_mtime
        except OSError as exc:
            return None, f"bundle unreadable: {exc}"
        with self._train_lock:
            if self._bundle is not None \
                    and self._bundle_mtime == mtime:
                return self._bundle, "bundle cached"
        try:
            bundle = joblib.load(path)
        except Exception as exc:  # noqa: BLE001 — loader honesty
            return None, f"bundle unloadable: {exc}"
        valid, reason = _validate_bundle(bundle)
        if not valid:
            return None, f"bundle invalid: {reason}"
        with self._train_lock:
            # A concurrent loader may have cached a NEWER bundle
            # while this load ran; never overwrite it with the
            # older read (the pair would read stale-as-current).
            if self._bundle_mtime is None \
                    or mtime >= self._bundle_mtime:
                self._bundle, self._bundle_mtime = bundle, mtime
            else:
                return self._bundle, "bundle cached"
        return bundle, "bundle loaded"

    def maybe_train(
        self, frames: dict
    ) -> tuple[threading.Thread | None, str]:
        """Start background training if the bundle needs it.

        Returns (thread, note). ``thread`` is None when no training is
        needed, one is already running, or history is too short for
        MTF training (under MIN_USABLE_ROWS_TRAIN usable MTF rows —
        the same floor the trainer enforces, measured on the actual
        stacked frame rather than a raw H1 count). The outcome lands in
        ``_train_result`` for the runner to journal on the tick
        thread; the worker thread never touches the journal. A failed
        train leaves the old bundle untouched (atomic swap) and
        records the failure — the next D1 close retries. Nothing here
        needs an owner command: the engine knows it needs training
        because this method is called on every D1 close and at warm
        start; /forecast_train is the operator's explicit lever.
        """
        # Atomic claim BEFORE the expensive gates: the tick
        # thread and a /forecast_train worker racing here both
        # passed the old check-then-set and started two
        # trainers on the same bundle path.
        with self._train_lock:
            if self._training:
                return None, "training already running"
            self._training = True
        handed_off = False
        try:
            h1 = frames.get("H1") \
                if isinstance(frames, dict) else None
            if h1 is None or len(h1) == 0:
                return None, "no H1 frame — cannot train"
            try:
                usable = len(build_mtf_frame(frames))
            except Exception as exc:  # noqa: BLE001 — gate honesty
                return None, f"cannot build MTF frame: {exc}"
            if usable < MIN_USABLE_ROWS_TRAIN:
                return None, (
                    f"too few usable MTF rows for training "
                    f"({usable} < {MIN_USABLE_ROWS_TRAIN})")
            # D7: the cached bundle, not another joblib.load — the
            # D1 close used to re-read the multi-hundred-MB file here
            # on top of the scoring load.
            bundle, _bundle_note = self._load_bundle()
            need, reason = needs_training(
                self.bundle_path, h1, bundle=bundle)
            if not need:
                return None, f"bundle current: {reason}"
            handed_off = True
        finally:
            # Every no-train return above releases the claim;
            # only a started thread owns it from here.
            if not handed_off:
                with self._train_lock:
                    self._training = False
        # Only a train that actually starts clears the previous
        # result; a no-need check must not wipe a finished
        # outcome the tick thread has not journaled yet.
        with self._train_lock:
            self._train_result = None
        frames_copy = dict(frames)

        def _run() -> None:
            try:
                summary = train_from_frames(
                    frames_copy, self.bundle_path)
                result = (
                    True,
                    f"trained through {summary['trained_through']}")
            except BaseException as exc:  # noqa: BLE001 — recorded
                # win5b: SystemExit/KeyboardInterrupt in the
                # trainer left _training=True for the process
                # life — training silently never ran again.
                result = (False, f"training failed: {exc}")
            with self._train_lock:
                self._train_result = result
                self._training = False

        try:
            thread = threading.Thread(
                target=_run, name="forecast-train", daemon=True)
            thread.start()
        except BaseException as exc:  # noqa: BLE001 — claim released
            # A thread that never starts must not wedge training
            # off for the process life (the flag's only other
            # reset lives in the thread).
            with self._train_lock:
                self._training = False
                self._train_result = (
                    False, f"training failed to start: {exc}")
            return None, f"training failed to start: {exc}"
        return thread, f"training started: {reason}"

    def _decide(self, ranks: ForecastRanks) -> tuple[str | None, str]:
        """Crossing-only alert decision for one scored close."""
        with self._alert_lock:
            return self._decide_locked(ranks)

    def _decide_locked(
            self, ranks: ForecastRanks) -> tuple[str | None, str]:
        # Threshold is a percentile rank or it is nothing: a
        # str threshold crashed the comparison, NaN silenced
        # every alert, -5 alerted on everything, True meant 1.
        threshold = rank100(self.threshold)
        if threshold is None:
            return None, (f"invalid alert threshold "
                          f"{self.threshold!r} — no alert")
        crossed: list[tuple[str, int, float]] = []
        for h in ALERT_HORIZONS:
            if ranks.rank(h, "up") == ranks.rank(h, "dn"):
                for direction in ("up", "dn"):
                    self._above[(direction, h)] = False
                continue
            for direction in ("up", "dn"):
                r = ranks.rank(h, direction)
                is_above = bool(np.isfinite(r) and r >= threshold)
                was_above = self._above.get((direction, h), False)
                self._above[(direction, h)] = is_above
                if is_above and not was_above:
                    crossed.append((direction, h, float(r)))
        if not crossed:
            return None, "no new threshold crossing"
        top = max(crossed, key=lambda c: c[2])
        return format_forecast_alert(ranks, headline=top), "forecast alert"

    def maybe_alert(
        self, frames: dict
    ) -> tuple[str | None, str]:
        with self._alert_lock:
            return self._maybe_alert_locked(frames)

    def _maybe_alert_locked(
        self, frames: dict
    ) -> tuple[str | None, str]:
        """(alert_text | None, note). ``note`` explains every None.
        Successful scorings update the last evaluation (for /status);
        failures record the last error."""
        bundle, note = self._load_bundle()
        if bundle is None:
            self._last_error = note
            return None, note
        ranks, note = score_last_row(frames, bundle)
        if ranks is None:
            self._last_error = note
            return None, note
        self._last_error = None
        self._last_evaluation = (ranks.bar_time, ranks)
        return self._decide(ranks)

    def score_and_record(
        self, frames: dict
    ) -> tuple[str | None, str, dict | None]:
        # win6b: one scoring at a time — the record below reads
        # _last_evaluation/_last_error the scoring just wrote; a
        # concurrent scoring swapped them mid-record.
        with self._alert_lock:
            return self._score_and_record_locked(frames)

    def _score_and_record_locked(
        self, frames: dict
    ) -> tuple[str | None, str, dict | None]:
        """Score once and return the structured record of what was
        scored (E1: journaled, versioned forecasts).

        ``record`` is None when no scoring happened — no bundle, or
        scoring failed; the failure stays visible in ``_last_error``
        and the note, never dressed up as a forecast.  The record
        carries every supported horizon's ranks, the model version
        and training provenance from the bundle itself, and whether
        the independent alert evaluation fired — prediction
        generation and alerting are separate facts and are recorded
        as such (Nov 3 audit acceptance)."""
        try:
            import time as _time

            _t0 = _time.perf_counter()
            text, note = self.maybe_alert(frames)
            _scored_s = _time.perf_counter() - _t0
        except Exception as exc:  # noqa: BLE001 — recorded, then raised
            # A scoring raise must still land on the status surface:
            # /status reads _last_error, and a raise bypassing it is
            # how the 2026-11-04 scalar failure stayed invisible
            # there while the journal filled with alert-loop notes.
            self._last_error = (
                f"scoring raised {type(exc).__name__}: {exc}")
            raise
        if self._last_error is not None \
                or self._last_evaluation is None:
            return text, note, None
        bar_time, ranks = self._last_evaluation
        # D7: the scoring cost rides the note, so the journal shows
        # how long a scoring took instead of the command just
        # taking years in silence.
        note = f"{note} (scored in {_scored_s:.2f}s)"
        bundle, _bundle_note = self._load_bundle()
        meta = bundle if isinstance(bundle, dict) else {}
        horizon_ranks = {
            str(h): {"up": ranks.rank(h, "up"),
                     "dn": ranks.rank(h, "dn")}
            for h in ranks.horizons}
        record = {
            "bar_time": str(bar_time),
            "close": ranks.close,
            "horizons": horizon_ranks,
            # E2: the large-move read as its own journaled fact —
            # move pressure / lean / conviction per horizon,
            # derived from the same ranks (see calibration.py).
            "magnitude": magnitude_block(horizon_ranks),
            "model_version": meta.get("version"),
            "feature_set": meta.get("feature_set"),
            "trained_through": meta.get("trained_through"),
            "alert_fired": text is not None,
            "note": note,
        }
        return text, note, record

    def status_dict(self, *, h1_bars: int | None = None) -> dict:
        """Real runtime forecast status for /status. Every value is
        read from the live bundle / live state — nothing hard-coded.
        ``ready`` is True only when a fully validated bundle is
        present; an untrained, unloadable, corrupt, or old-format
        bundle reports ready False with the precise reason."""
        bundle, note = self._load_bundle()
        ready = bundle is not None
        meta = bundle if isinstance(bundle, dict) else {}
        last_eval = None
        if self._last_evaluation is not None:
            bar_time, ranks = self._last_evaluation
            last_eval = {
                "bar_time": str(bar_time),
                "ranks": {h: ranks.ranks[h] for h in ranks.horizons
                          if h in HORIZONS
                          and isinstance(ranks.ranks, dict)
                          and h in ranks.ranks},
            }
        horizons_meta = meta.get("horizons")
        horizons_meta = horizons_meta if isinstance(
            horizons_meta, dict) else {}
        return {
            "ready": ready,
            "reason": note,
            "bundle_path": str(self.bundle_path),
            "model_loaded": ready,
            "version": meta.get("version"),
            "feature_set": meta.get("feature_set"),
            "symbol": meta.get("symbol"),
            "trained_at": meta.get("trained_at"),
            "trained_through": meta.get("trained_through"),
            "train_bars": meta.get("train_bars"),
            "h1_bars": _count(h1_bars),
            "labelled_bars": {
                h: (entry.get("labelled_bars")
                    if isinstance(entry, dict) else None)
                for h in (12, 24, 72, 168, 360)
                for entry in [horizons_meta.get(h)
                              or horizons_meta.get(str(h), {})]}
            if ready else None,
            "validation": meta.get("validation"),
            "last_evaluation": last_eval,
            "last_error": self._last_error,
            "training_running": self._training,
            "last_train_result": self._train_result,
            "alerts_enabled": ready,
            "threshold": self.threshold,
        }
