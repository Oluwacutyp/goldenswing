"""Multi-horizon forecaster API (Phase 6.5).

The deployment-side counterpart of horizons.py: given a trained
multi-horizon bundle (``scripts/train_forecast.py``) and market
states, score every bar at every horizon the bundle carries and
express each score as a RANK — the percentile of that bar's ensemble
score within the scored history, per horizon per direction.  Ranks,
not probabilities: Phase 6 established the raw outputs are
uncalibrated ranking scores, and the rank is the honest way to cite
them ("big-move rank high @1d and @3d").

Bundle formats accepted:

- Phase-6.5 bundle: ``{"features": [...], "horizons": {horizon:
  {"models": {"up": {...}, "dn": {...}}, ...}}, "models": <72-bar
  legacy entry>, ...}``
- Phase-6 legacy bundle: only the top-level ``"models"`` /
  ``"features"`` — treated as the single 72-bar horizon, so old
  artefacts keep working unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ..backtest.data import REPO_ROOT
from ._guard import (
    _numeric_array,
    class_labels,
    prob_array,
    proba_ok,
    rank100,
    stored_dict,
)
from ._guard import fin as _fin
from .labels import HORIZONS, spec_for

DEFAULT_BUNDLE = REPO_ROOT / "data" / "forecast_models.joblib"

# Round12 plain-English / nested-wrapper dissent + plain-
# phrase secrets.  Honest names (session_*, pin_bar,
# token_count, fencing_token, sweep_index, planned_targets,
# <redacted>) survive; a second live/pass/blocked statement
# in an extra meta/execution/detail wrapper does not.
_CLAIM_ROOTS12 = (
    "live", "pass", "verdict", "shadow", "blocked", "failed",
    "failure", "refused", "refusal", "rejected", "veto",
    "abstain", "untrusted", "trusted", "weighed", "graduat",
    "approved", "cleared", "promot", "placement", "tradable",
    "tradeable", "donottrade", "donotplace", "donotweigh",
    "anticalibrated", "unblocked", "enabled")
_HONEST12 = frozenset({
    "sessionid", "sessionopen", "sessionclose",
    "sessionstart", "sessionend", "sessiondate",
    "sessionindex", "sessioncount", "pinbar", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "redacted"})
_SECRET12 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken")


def _norm12(text) -> str:
    if type(text) is not str:
        return ""
    import unicodedata as _ud
    norm = _ud.normalize("NFKC", text).casefold()
    return "".join(ch for ch in norm if ch.isalnum())


def _secret12(text) -> bool:
    compact = _norm12(text)
    return bool(compact) and compact != "redacted" and any(
        root in compact for root in _SECRET12)


def _phrase_dissent12(text) -> bool:
    if type(text) is not str:
        return False
    if _secret12(text):
        return True
    import re as _re
    import unicodedata as _ud
    words = _re.findall(
        r"[a-z0-9]+",
        _ud.normalize("NFKC", text).casefold())
    joined = " ".join(words)
    if joined in ("pass", "passed", "live", "trusted",
                  "approved", "cleared", "graduated",
                  "weighed", "blocked", "failed", "fail"):
        return True
    if any(p in joined for p in (
            "gate failed", "gate passed", "do not trade",
            "do not place", "do not weigh", "do not use",
            "not live", "live blocked", "live allowed",
            "shadow only", "placement refused",
            "placement denied", "anti calibrated",
            "not trusted", "no vote", "vote withheld")):
        return True
    return any(w in words for w in (
        "failed", "failure", "blocked", "refused",
        "rejected", "veto", "abstain", "untrusted"))


def _claim_key12(key) -> bool:
    norm = _norm12(key)
    if not norm or norm in _HONEST12:
        return False
    if norm.startswith("session") and norm[7:] in (
            "id", "open", "close", "start", "end", "date",
            "index", "count"):
        return False
    return any(root in norm for root in _CLAIM_ROOTS12)


def _dissent12(node, _depth=0, _seen=None) -> bool:
    if _depth > 6:
        return True
    if type(node) is str:
        return _phrase_dissent12(node)
    if node is None or type(node) in (bool, int, float):
        return False
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        return True
    if type(node) is dict:
        _seen = _seen if _seen is not None else set()
        if id(node) in _seen:
            return True
        _seen = _seen | {id(node)}
        for key, value in node.items():
            if type(key) is str and _norm12(key) in (
                    "meta", "detail", "execution", "note"):
                # A nested wrapper carrying a False leaf is
                # dissent even when its inner keys are plain
                # ("execution": {"place": False}).
                def _false_leaf(v, _d=0):
                    if v is False:
                        return True
                    if _d > 6:
                        return True
                    if type(v) is dict:
                        return any(_false_leaf(x, _d + 1)
                                   for x in v.values())
                    if type(v) in (list, tuple, set,
                                   frozenset):
                        return any(_false_leaf(x, _d + 1)
                                   for x in v)
                    return False
                if _false_leaf(value):
                    return True
            if type(key) is str and (
                    _secret12(key) or _claim_key12(key)
                    or _phrase_dissent12(key)):
                return True
            if _dissent12(value, _depth + 1, _seen):
                return True
        return False
    if type(node) in (list, tuple, set, frozenset):
        return any(_dissent12(v, _depth + 1, _seen)
                   for v in node)
    return False


def _exact_int(value) -> bool:
    return type(value) is int or (
        isinstance(value, np.integer)
        and type(value).__module__ == "numpy")


def _exact_fin(value):
    """Exact-scalar finite float (lying subclasses absent)."""
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _fin(value)


def rank_series(values: np.ndarray) -> np.ndarray:
    """Percentile rank (0-100) of each value within the finite
    values of the series itself — the same definition the live
    runner uses for its single-horizon note (share of history at or
    below the value).  NaN in, NaN out."""
    # Bool/string elements are not measurements: dtype=float
    # coerced True->1.0 and "0.9"->0.9 into fabricated ranks.
    # Lying float/int subclass elements are absent, never
    # their __float__ claim (intel6b).
    if isinstance(values, np.ma.MaskedArray):
        # Masked values are absent; np.asarray would read the
        # hidden stored values as measurements (round6).
        values = np.where(np.ma.getmaskarray(values), np.nan,
                          np.asarray(values.data, dtype=float)) \
            if values.dtype.kind in "fiu" else np.full(
                values.shape, np.nan)
    raw = np.asarray(values, dtype=object) \
        if not (isinstance(values, np.ndarray)
                and values.dtype.kind in "fiu") else None
    if raw is not None and raw.ndim > 0:
        values = np.array(
            [_exact_fin(v) if _exact_fin(v) is not None
             else np.nan for v in raw.ravel()],
            dtype=float).reshape(raw.shape)
    values = _numeric_array(values)
    if values.ndim != 1:
        return np.full(values.shape, np.nan)
    finite = np.sort(values[np.isfinite(values)])
    out = np.full(len(values), np.nan)
    if len(finite) < 2:
        return out
    if finite[-1] - finite[0] <= 1e-7:
        # No spread: share-<= called every identical bar rank
        # 100 (top 1%). A constant series is the middle (round8);
        # an epsilon spread (1e-12 between scores) is the same
        # dressing at float resolution, not a top decile (round9).
        out[np.isfinite(values)] = 50.0
        return out
    idx = np.searchsorted(finite, values[np.isfinite(values)],
                          side="right")
    out[np.isfinite(values)] = idx / len(finite) * 100.0
    return out


@dataclass
class HorizonScores:
    """Per-bar ensemble scores + ranks for one horizon."""
    horizon: int
    tag: str
    prob_up: np.ndarray
    prob_dn: np.ndarray
    rank_up: np.ndarray
    rank_dn: np.ndarray

    def __post_init__(self):
        # Copy arrays in: mutating the caller's arrays after
        # construction must not rewrite the scored table.
        if not _exact_int(self.horizon) \
                or not 0 < int(self.horizon) <= 10 ** 9:
            # A huge-int horizon crashed int->str conversion
            # instead of refusing cleanly (round12).
            raise ValueError("HorizonScores horizon not exact int")
        if type(self.tag) is not str or _secret12(self.tag) \
                or _phrase_dissent12(self.tag):
            self.tag = "—"
        lengths = set()
        for name in ("prob_up", "prob_dn", "rank_up", "rank_dn"):
            v = getattr(self, name)
            if isinstance(v, np.ma.MaskedArray):
                v = np.where(np.ma.getmaskarray(v), np.nan,
                             np.asarray(v.data, dtype=float)) \
                    if v.dtype.kind in "fiu" else np.full(
                        v.shape, np.nan)
            raw = np.asarray(v)
            if raw.dtype == np.longdouble and np.isfinite(
                    raw).any():
                # Longdouble hair past the bound rounds back
                # inside it in float64 (round11).
                _b = 1.0 if name.startswith("prob") else 100.0
                _f = raw[np.isfinite(raw)]
                if (_f < 0).any() or (_f > _b).any():
                    raise ValueError(
                        "HorizonScores series out of range")
            if raw.dtype.kind not in "fiu":
                # Bool/string/lying-object cells are absent,
                # never coerced through __float__ claims.
                raw = np.full(raw.shape, np.nan)
            arr = np.array(raw, dtype=float, copy=True)
            if arr.ndim != 1:
                raise ValueError(
                    "HorizonScores series must be 1-D")
            lengths.add(len(arr))
            bound = 1.0 if name.startswith("prob") else 100.0
            if np.isfinite(arr).any() and (
                    (arr[np.isfinite(arr)] < 0.0).any()
                    or (arr[np.isfinite(arr)] > bound).any()):
                # A prob of 999 / rank of 9999 is not a scored
                # table, however it is cited downstream (round8).
                raise ValueError(
                    "HorizonScores series out of range")
            setattr(self, name, arr)
        if len(lengths) != 1:
            # A rank series longer than the prob series cited
            # bars the scorer never scored (round7).
            raise ValueError(
                "HorizonScores series lengths disagree")
        # Rank ordering must not reverse prob ordering: a
        # lower prob cited top-1% while a higher prob cited
        # bottom is incoherent (round10). Constant probs with
        # reference-distribution ranks (fixture-blessed) and
        # single bars state no ordering and pass.
        for _p, _r in (("prob_up", "rank_up"),
                       ("prob_dn", "rank_dn")):
            _pv, _rv = getattr(self, _p), getattr(self, _r)
            _ok = np.isfinite(_pv) & np.isfinite(_rv)
            if _ok.sum() >= 2:
                _order = np.argsort(_pv[_ok], kind="stable")
                _ps, _rs = _pv[_ok][_order], _rv[_ok][_order]
                _jump = np.diff(_ps) > 1e-9
                if (_jump & (np.diff(_rs) < -1e-9)).any():
                    raise ValueError(
                        "HorizonScores rank reverses prob order")

    def rank(self, direction: int, t: int) -> float:
        if not _exact_int(direction) \
                or int(direction) not in (1, -1):
            return float("nan")
        if not _exact_int(t):
            return float("nan")
        direction, t = int(direction), int(t)
        series = self.rank_up if direction == 1 else self.rank_dn
        if not 0 <= t < len(series):
            return float("nan")
        v = rank100(_exact_fin(series[t]))
        return v if v is not None else float("nan")


@dataclass
class ForecastTable:
    """All horizons' scores for a scored history, bar-aligned."""
    scores: dict[int, HorizonScores]

    def __post_init__(self):
        # Snapshot the mapping's STORED items and each
        # horizon's arrays. An entry whose scores belong to a
        # different horizon than its key (72-bar scores cited
        # as @1d) is dropped, never relabelled (round7).
        snap = stored_dict(self.scores) \
            if isinstance(self.scores, dict) else None
        # Round12: dissent in a non-horizon wrapper beside
        # the scores voids the table; honest extras survive.
        if snap and any(
                _dissent12({k: v}) for k, v in snap.items()
                if not (type(k) is int and k in HORIZONS)):
            snap = {}
        self.scores = {}
        for h, hs in (snap or {}).items():
            if not (isinstance(hs, HorizonScores)
                    and _exact_int(h) and _exact_int(hs.horizon)
                    and int(h) == int(hs.horizon)):
                continue
            try:
                self.scores[h] = HorizonScores(
                    horizon=hs.horizon, tag=hs.tag,
                    prob_up=hs.prob_up, prob_dn=hs.prob_dn,
                    rank_up=hs.rank_up, rank_dn=hs.rank_dn)
            except ValueError:
                continue  # mutated into incoherence: absent

    @property
    def horizons(self) -> tuple[int, ...]:
        # Only exact registered horizon keys vote: a lying
        # int key (999 claiming 1) minted a horizon (intel6b).
        return tuple(sorted(
            int(h) for h in self.scores
            if _exact_int(h) and int(h) in HORIZONS))

    def ranks_at(self, direction: int, t: int) -> list[tuple[int, float]]:
        """(horizon, rank) pairs at bar ``t``, best rank first."""
        pairs = [(h, self.scores[h].rank(direction, t))
                 for h in self.horizons
                 if isinstance(self.scores[h], HorizonScores)]
        pairs = [(h, r) for h, r in pairs if np.isfinite(r)]
        return sorted(pairs, key=lambda p: -p[1])

    def line(self, direction: int, t: int,
             top_pct: float = 10.0) -> str | None:
        """The alert citation: horizons whose rank for ``direction``
        at bar ``t`` sits in the top ``top_pct`` of their history,
        e.g. ``big-move rank high @1d (top 8%), @3d (top 4%)``.
        None when no horizon qualifies — silence over decoration."""
        top = _exact_fin(top_pct)
        if top is None or not 0.0 < top <= 100.0:
            return None
        hits = [(h, r) for h, r in self.ranks_at(direction, t)
                if r >= 100.0 - top]
        if not hits:
            return None
        hits.sort()                      # cite short -> long horizon
        def _tag(h):
            # The registered spec's tag, never a stored label
            # a forged table supplied ("banana" cited @banana).
            return spec_for(h).tag
        parts = [f"@{_tag(h)} "
                 f"(top {max(1.0, 100.0 - r):.0f}%)" for h, r in hits]
        return "Forecaster: big-move rank high " + ", ".join(parts)


class MultiHorizonScorer:
    """Scores states with a saved bundle at every horizon it
    carries.  Construction takes the bundle dict directly (tests
    inject fake models); :meth:`try_load` mirrors
    ``ForecasterScorer.try_load`` — every failure returns
    (None, reason), never an exception."""

    def __init__(self, bundle: dict, states):
        # Snapshot helpers before any model callback
        # (round12): predict_proba rebinding rank_series /
        # HorizonScores / ForecastTable forged the table.
        _rank_series12 = rank_series
        _scores12, _table12 = HorizonScores, ForecastTable
        _spec12 = spec_for
        from .features import build_feature_frame
        X = build_feature_frame(states)
        if type(bundle) is not dict \
                or type(bundle.get("features")) is not list \
                or not bundle["features"] \
                or not all(type(c) is str and c
                           for c in bundle["features"]) \
                or len(set(bundle["features"])) \
                != len(bundle["features"]):
            raise ValueError("bundle has no clean feature list")
        if any(type(k) is not str for k in bundle):
            raise ValueError("bundle keys malformed")
        # Round12: dissent in an extra bundle wrapper beside
        # the exact features/models refuses the bundle;
        # honest producer/honest-name extras survive.
        _bundle_known = {
            "features", "horizons", "models", "version",
            "feature_set", "symbol", "trained_at",
            "trained_through", "train_bars", "train_rows",
            "validation", "ref_quantiles", "labelled_bars",
            "skipped_horizons"}
        def _bundle_dissent():
            if any(_dissent12({k: v})
                   for k, v in bundle.items()
                   if k not in _bundle_known):
                return True
            _entries = []
            if type(bundle.get("horizons")) is dict:
                _entries = list(bundle["horizons"].values())
            if "models" in bundle:
                _entries.append({"models": bundle["models"]})
            for _entry in _entries:
                if type(_entry) is not dict:
                    continue
                if any(_dissent12({k: v})
                       for k, v in _entry.items()
                       if k not in ("models", "base_rates",
                                    "labelled_bars")):
                    return True
                _models = _entry.get("models")
                if type(_models) is dict:
                    if any(_dissent12({k: v})
                           for k, v in _models.items()
                           if k not in ("up", "dn")):
                        return True
                    for _side in _models.values():
                        if type(_side) is dict and any(
                                _claim_key12(k)
                                or _dissent12(v)
                                for k, v in _side.items()
                                if type(v) is dict):
                            return True
            return False
        if _bundle_dissent() or any(
                _secret12(c) for c in bundle["features"]):
            raise ValueError("bundle carries dissent")
        cols = list(bundle["features"])
        for c in cols:
            if c not in X.columns or X[c].dtype.kind not in "fiu":
                X[c] = np.nan
        Xv = X[cols].to_numpy(dtype=float)

        entries: dict[int, dict] = {}
        if "horizons" in bundle \
                and type(bundle.get("horizons")) is not dict:
            raise ValueError("bundle horizons malformed")
        if type(bundle.get("horizons")) is dict:
            for key, entry in bundle["horizons"].items():
                # Exact int, or the exact ASCII digit string a
                # JSON bundle carries. Unicode digits / leading
                # zeros / lying subclasses respelled a horizon
                # into existence (intel6b).
                if _exact_int(key) or (
                        type(key) is str and key.isascii()
                        and key.isdigit()
                        and str(int(key)) == key):
                    h = int(key)
                else:
                    raise ValueError(
                        f"bundle horizon key {key!r} malformed")
                if type(entry) is not dict:
                    continue
                if h not in HORIZONS:
                    # Unregistered horizon has no label geometry;
                    # a forged 999999b rank is not a forecast.
                    raise ValueError(
                        f"bundle horizon {h} is not registered")
                if h in entries:
                    raise ValueError(
                        "bundle has duplicate horizon keys")
                entries[h] = entry
        if not entries and "models" in bundle:
            entries[72] = {"models": bundle["models"]}   # legacy bundle

        self.table_scores: dict[int, HorizonScores] = {}
        # One object cannot be several clocks either: the same
        # model aliased across horizons cited @1d/@3d/@1w from a
        # single read (round8). First horizon wins, rest absent.
        bundle_model_ids: set[int] = set()
        # Snapshot every horizon/direction member list and
        # classes_ before any predict callback: a model
        # flipping a sibling's classes_ (or removing it from
        # the bundle) mid-scoring reversed/dropped its read
        # (round10 TOCTOU).
        _snap_members: dict[tuple[int, str], list] = {}
        for _h, _entry in entries.items():
            for _d in ("up", "dn"):
                _models = _entry.get("models")
                _models = next(
                    (v for k, v in _models.items()
                     if type(k) is str and k == _d), None) \
                    if type(_models) is dict else None
                _snap_members[(_h, _d)] = [
                    (m, class_labels(
                        getattr(m, "classes_", [0, 1])))
                    for m in list(_models.values())] \
                    if type(_models) is dict else []
        for h, entry in sorted(entries.items()):
            probs: dict[str, np.ndarray] = {}
            horizon_model_ids = bundle_model_ids
            for dname in ("up", "dn"):
                models = entry.get("models")
                # Exact key only: a selective-equality "up"
                # key storing junk must not answer for "up".
                models = next(
                    (v for k, v in models.items()
                     if type(k) is str and k == dname), None) \
                    if type(models) is dict else None
                ps = []
                if type(models) is dict:
                    seen_models: set[int] = set()
                    for m, classes in _snap_members[(h, dname)]:
                        if id(m) in seen_models \
                                or id(m) in horizon_model_ids:
                            # Aliased object weights once and
                            # cannot be both barrier races.
                            continue
                        seen_models.add(id(m))
                        horizon_model_ids.add(id(m))
                        try:
                            # Copy per member: a model mutating
                            # the shared matrix poisoned every
                            # later member/horizon (round9).
                            raw_obj = m.predict_proba(Xv.copy())
                            if isinstance(
                                    raw_obj, np.ma.MaskedArray):
                                continue  # masked: absent
                            raw = np.asarray(raw_obj)
                        except Exception:  # noqa: BLE001,S112
                            continue  # crashing model: absent
                        if raw.dtype.kind not in "fiu":
                            continue  # bool/string proba: absent
                        proba = raw.astype(float)
                        if classes is None:
                            continue  # lying class labels
                        if len(proba) == len(Xv) and proba_ok(
                                proba, classes):
                            ps.append(prob_array(
                                proba[:, classes.index(1)]))
                if ps:
                    stacked = np.vstack(ps)
                    finite = np.isfinite(stacked)
                    counts = finite.sum(axis=0)
                    probs[dname] = np.where(
                        counts > 0,
                        np.nansum(np.where(finite, stacked, 0.0),
                                  axis=0) / np.maximum(counts, 1),
                        np.nan)
                else:
                    probs[dname] = np.full(len(Xv), np.nan)
            try:
                tag = _spec12(h).tag
            except KeyError:
                tag = f"{h}b"
            self.table_scores[h] = _scores12(
                horizon=h, tag=tag,
                prob_up=probs["up"], prob_dn=probs["dn"],
                rank_up=_rank_series12(probs["up"]),
                rank_dn=_rank_series12(probs["dn"]))
        if _bundle_dissent():
            # A model callback planting dissent mid-scoring
            # voids the table it just scored (round12).
            raise ValueError("bundle carries dissent")
        self._table = _table12(scores=self.table_scores)

    @classmethod
    def try_load(cls, path, states
                 ) -> tuple["MultiHorizonScorer | None", str]:
        if path is None:
            return None, "no forecaster bundle configured"
        if isinstance(path, (bool, int, float, np.bool_)):
            return None, "no forecaster bundle configured"
        try:
            path = Path(path)
        except (TypeError, ValueError):
            return None, "no forecaster bundle configured"
        # Plain-phrase secret in the path never echoes in a
        # reason; session_*/<redacted> paths state plainly.
        _shown = "<redacted>" if _secret12(str(path)) \
            else str(path)
        if not path.is_file():
            # FIFO/device would block joblib.load forever.
            return None, f"no forecaster bundle at {_shown}"
        try:
            import joblib
        except ImportError:
            return None, ("bundle exists but joblib/scikit-learn are "
                          "not installed on this host")
        try:
            bundle = joblib.load(path)
            if not isinstance(bundle, dict) \
                    or "features" not in bundle \
                    or ("models" not in bundle
                        and "horizons" not in bundle):
                return None, \
                    f"bundle at {_shown} has an unexpected shape"
            return cls(bundle, states), \
                f"multi-horizon bundle loaded ({_shown})"
        except Exception as exc:  # unpickle needs sklearn; say so
            # Type only: exception text can carry a secret path.
            return None, ("forecaster bundle could not be "
                          f"loaded: {type(exc).__name__}")

    def table(self) -> ForecastTable:
        return self._table

    def note_for(self, signal):
        """A charts.ForecastNote citing the horizons for one signal:
        the top-decile citation when any horizon qualifies, else the
        single best horizon — always a true statement about ranks."""
        from ..charts import ForecastNote
        if any(_dissent12(getattr(signal, attr, None))
               for attr in ("meta", "detail", "execution")):
            return None
        direction = getattr(signal, "direction", None)
        index = getattr(signal, "index", None)
        line = self._table.line(direction, index)
        if line is None:
            pairs = self._table.ranks_at(direction, index)
            if not pairs:
                return None
            h, r = pairs[0]
            line = (f"Forecaster: big-move rank best "
                    f"@{spec_for(h).tag} "
                    f"(top {max(1.0, 100.0 - r):.0f}%)")
        return ForecastNote(text=line)


def forecast(df: pd.DataFrame, peers: dict | None = None,
             bundle_path: Path | None = DEFAULT_BUNDLE
             ) -> ForecastTable | None:
    """Score ``df`` at every horizon the saved bundle carries.

    Returns per-horizon rank scores (see :class:`ForecastTable`), or
    None when no usable bundle exists on this host — callers that
    need the reason should use ``MultiHorizonScorer.try_load``."""
    if not isinstance(df, pd.DataFrame) \
            or (peers is not None and type(peers) is not dict):
        return None
    if type(peers) is dict and any(
            _dissent12({k: v}) for k, v in peers.items()
            if type(v) is not pd.DataFrame):
        return None
    from ..features import FeatureEngine
    from ..reader.reader import MarketReader
    states = MarketReader().read(df)
    FeatureEngine().attach(df, states, peers)
    scorer, _reason = MultiHorizonScorer.try_load(bundle_path, states)
    return scorer.table() if scorer is not None else None
