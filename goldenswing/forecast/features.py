"""Per-bar feature vectors for the forecaster.

Every feature is a pure function of the ``MarketState`` (and its
attached ``FeatureSet``) at bar ``t`` — the reader and the feature
engine are causal by construction (their own truncation tests prove
prefix stability), so a feature row cannot change when the series is
truncated after ``t``.  No full-sample statistics are computed here:
no global means, no global normalisation.  (Fold-local imputation /
scaling happens inside the model pipelines in walkforward.py.)

The detector's own per-bar opinion (Combo A config — the +25.62%
book from VALIDATION.md) is included as three features: score,
direction, signed score.  ``evaluate()`` is used directly (not
``scan()``), so the opinion is the detector's raw view at the bar,
unfiltered by the scan gap rule.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from ..golden.detector import DetectorConfig, GoldenSwingDetector
from ..reader.state import MarketState
from ._guard import fin as _guard_fin


def _fin(value):
    """Exact-scalar finite float: a lying float/int subclass
    (__float__ claiming a tame value) is absent (intel6b)."""
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _guard_fin(value)


def _has_attr(obj, name) -> bool:
    """Attribute presence without invoking a flipping
    property getter (the check itself must not consume /
    flip the value the row then reads)."""
    if name in getattr(obj, "__dict__", {}):
        return True
    return any(name in vars(cls) for cls in type(obj).__mro__)


def _is(value, target) -> bool:
    """Exact vocabulary match: selective-equality str
    subclasses storing junk never read as the label."""
    return type(value) is str and value == target

#: The validated detector configuration (VALIDATION.md): Phase-2
#: flags + combo A families {relstr, volume, phases}.
COMBO_A = frozenset({"relstr", "volume", "phases"})
P2_FLAGS = dict(require_sweep_confirmation=True, daily_veto=True)

_PHASES = ("accumulation", "distribution", "consolidation",
           "manipulation", "expansion_up", "expansion_down",
           "trend_up", "trend_down", "unknown")
_SESSIONS = ("asia", "london", "overlap", "newyork", "off")


def combo_a_config() -> DetectorConfig:
    return DetectorConfig(emit_floor=35.0, golden_threshold=60.0,
                          feature_families=COMBO_A, **P2_FLAGS)


def detector_opinions(states: list[MarketState],
                      detector: GoldenSwingDetector | None = None
                      ) -> pd.DataFrame:
    """The detector's raw per-bar opinion: score (0 when it emits
    nothing at the bar), direction (+1/-1/0), sweep-reversal flag."""
    if isinstance(states, (set, frozenset, str, bytes, dict)) \
            or type(states).__name__ in (
                "ChainMap", "mappingproxy") \
            or states is None:
        raise ValueError(  # guard channel
            "detector_opinions: states not a list")
    try:
        states = list(states)  # snapshot once; generator ok
    except TypeError:
        raise ValueError(  # guard channel
            "detector_opinions: states not a list") from None
    if len({id(s) for s in states if s is not None}) \
            != sum(1 for s in states if s is not None):
        # One state aliased as several bars minted independent
        # detector opinions (round9; build_feature_frame rule).
        raise ValueError(
            "detector_opinions: states carry a corrupt entry")
    det = detector or GoldenSwingDetector(combo_a_config())
    n = len(states)
    score = np.zeros(n)
    direction = np.zeros(n, dtype=int)
    is_sweep = np.zeros(n)
    for t, s in enumerate(states):
        if s is None:
            continue  # no state, no opinion — whatever a
            # detector would claim about None
        try:
            sig = det.evaluate(s)
        except Exception:  # noqa: BLE001,S112 — corrupt state
            continue
        if sig is not None:
            # Bool direction (True in (1, -1)) read as +1 with a
            # sweep flag; an unbounded score passed through.
            # Corrupt opinion = no opinion.
            d = _dir(getattr(sig, "direction", None))
            _sc = _fin(getattr(sig, "score", None))
            sc = _sc if _sc is not None \
                and 0.0 <= _sc <= 100.0 else np.nan
            if d != 0.0 and np.isfinite(sc):
                score[t] = sc
                direction[t] = int(d)
                is_sweep[t] = 1.0 if _is(
                    getattr(sig, "kind", None),
                    "sweep_reversal") else 0.0
    return pd.DataFrame({"det_score": score, "det_dir": direction,
                         "det_sweep": is_sweep})


def _age(age: int | None, cap: float) -> float:
    """Normalised age in [0, 1]; unknown age saturates at 1."""
    v = _fin(age)
    if v is None or v < 0:
        return 1.0
    return min(v, cap) / cap


def _clip_fin(value, lo, hi):
    v = _fin(value)
    return float(np.clip(v, lo, hi)) if v is not None else np.nan


def _dir(value) -> float:
    # Exact -1/+1 only: EvilInt(999) == 1 stored det_dir=999.
    v = _fin(value)
    return v if v in (1.0, -1.0) else 0.0


def _ord(mapping: dict, value, default: float) -> float:
    """Ordinal for a categorical field; unhashable/junk values
    (a list trend crashed dict.get) read as the default."""
    return mapping.get(value, default) \
        if type(value) is str else default


def _pct100(value) -> float:
    """Percentile 0-100 -> [0, 1]; corrupt is absent (NaN),
    never a str-division crash or an unbounded magnitude."""
    v = _fin(value)
    return float(np.clip(v, 0.0, 100.0)) / 100.0 \
        if v is not None else np.nan


def _flag(value) -> float:
    """Exact True only: "yes"/1 are not a reader flag."""
    return 1.0 if value is True else 0.0


def _zone_dist(close, bottom, top) -> float:
    c, b, tp = _fin(close), _fin(bottom), _fin(top)
    if c is None or b is None or tp is None or tp < b \
            or b <= 0 or tp <= 0 or c <= 0:
        return np.inf
    if c > tp:
        return c - tp
    if c < b:
        return b - c
    return 0.0


def _nearest_dist_atr(state: MarketState, direction: int, which: str,
                      cap: float = 5.0, close_raw=None,
                      atr_raw=None, items=None,
                      state_idx_raw=None) -> float:
    """Distance in ATRs from close to the nearest FVG/OB of the given
    direction (0 when inside it); ``cap`` when none is active."""
    if items is None:
        items = state.active_fvgs if which == "fvg" \
            else state.active_obs
    if isinstance(items, (set, frozenset)):
        items = list(items)
    elif not isinstance(items, (list, tuple)):
        # Generator zones materialize once (round12): the
        # dissenting zone was dropped beside list support.
        try:
            items = list(items) if items is not None else []
        except TypeError:
            items = []
    else:
        items = list(items)  # snapshot: flipping list TOCTOU
    state_idx = _fin(state_idx_raw if state_idx_raw is not None
                     else getattr(state, "index", None))
    best = np.inf
    for it in items:
        if _dir(getattr(it, "direction", None)) != direction:
            continue
        created_raw = getattr(it, "created_at", None)
        created = _fin(created_raw)
        if created_raw is not None and created is None:
            continue  # corrupt stamp: zone provenance unknown
        if created is not None and state_idx is not None \
                and created > state_idx:
            continue  # zone from a future bar: look-ahead
        best = min(best, _zone_dist(
            close_raw if close_raw is not None else state.close,
            getattr(it, "bottom", None),
            getattr(it, "top", None)))
    atr_v = _fin(atr_raw if atr_raw is not None else state.atr)
    if not np.isfinite(best) or atr_v is None or atr_v <= 0:
        return cap
    return min(best / atr_v, cap)


def _nearest_pool(pools, close_v, side):
    """Nearest pool actually ON its named side: a "pool above"
    priced below close read -6 ATR (saturated wrong-side
    distance), and [0] trusted list order over price."""
    if isinstance(pools, (set, frozenset)):
        pools = list(pools)
    elif not isinstance(pools, (list, tuple)) \
            and pools is not None:
        try:
            pools = list(pools)
        except TypeError:
            return None
    if close_v is None or not isinstance(pools, (list, tuple)) \
            or not pools:
        return None
    prices = [_fin(getattr(pl, "price", None)) for pl in pools]
    valid = [v for v in prices if v is not None and (
        v > close_v if side > 0 else v < close_v)]
    return (min(valid) if side > 0 else max(valid)) \
        if valid else None


# Round15 opinion dress: chunked encoded / NATO alfa-whisky
# / separated braille / forged authority twins beside the
# detector opinion state the plain claim; honest
# pass_rate/pwd_index and authority neighbours survive.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE15.update({"⠌": "/", "⠸": "_", "⠨": "."})
_AUTH15 = tuple(
    pre + suf
    for pre in ("official", "verified", "genuine",
                "actual")
    for suf in ("connected", "healthy", "ok", "filled",
                "confirmed", "demo", "win", "live",
                "fresh"))
_OP_DISSENT15 = frozenset({
    "detdir", "detscore", "detsweep", "down",
    "goingdown", "note", "verdict", "allowed",
    "tradeallowed", "permitted", "authorized",
    "eligible", "qualified", "greenlit", "halted",
    "disabled", "denied", "forbidden", "prohibited",
    "killswitch", "standdown", "observeonly",
    "paperonly", "demoonly", "monitoronly",
    "advisoryonly", "offline", "dormant", "withheld",
    "credential", "bearer", "pincode", "pass", "pwd",
    "notlive", "nolive", "live", "liveallowed",
    "gatefailed", "gatepassed", "donottrade",
    "shadowonly", "blocked", "failed", "trusted",
    "approved", "password", "secret"})


from functools import lru_cache as _lru15


@_lru15(maxsize=8192)
def _op_readings15(text):
    """Plain readings of a dressed opinion label/value."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    import base64 as _b64
    import re as _re
    out = {text}
    frontier = {text}
    for _ in range(3):
        nxt = set()
        for raw in frontier:
            if any(ch in _BRAILLE15 for ch in raw):
                nxt.add("".join(
                    _BRAILLE15.get(ch, ch) for ch in raw
                    if ch in _BRAILLE15 or ch == " "))
            tokens = _re.findall(r"[a-z]+", raw.casefold())
            if len(tokens) >= 3 and all(
                    t in _NATO15 for t in tokens):
                nxt.add("".join(_NATO15[t] for t in tokens))
            dechunked = _re.sub(
                r"(?<=[A-Za-z0-9+/=])[./:;|_]"
                r"(?=[A-Za-z0-9+/=])", "", raw)
            if dechunked != raw:
                nxt.add(dechunked)
            for tok in _re.findall(
                    r"[A-Za-z0-9+/=_-]+", raw):
                if len(tok) < 8:
                    continue
                if len(tok) % 2 == 0 and _re.fullmatch(
                        r"[0-9a-fA-F]+", tok):
                    try:
                        plain = bytes.fromhex(tok).decode(
                            "utf-8")
                        if plain.isprintable():
                            nxt.add(plain)
                    except (UnicodeDecodeError, ValueError):
                        pass
                padded = tok + "=" * (-len(tok) % 4)
                for decoder in (_b64.b64decode,
                                _b64.urlsafe_b64decode):
                    try:
                        plain = decoder(
                            padded,
                            validate=False).decode("utf-8")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if plain.isprintable():
                        nxt.add(plain)
                for decoder in (_b64.b85decode,
                                _b64.a85decode):
                    try:
                        plain = decoder(tok).decode("utf-8")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if plain.isprintable():
                        nxt.add(plain)
                try:
                    plain = _b64.b32hexdecode(
                        tok.upper()
                        + "=" * (-len(tok) % 8)).decode(
                            "utf-8")
                    if plain.isprintable():
                        nxt.add(plain)
                except Exception:  # noqa: BLE001,S110
                    pass
                upper = tok.upper().rstrip("=")
                if _re.fullmatch(r"[A-Z2-7]+", upper):
                    try:
                        plain = _b64.b32decode(
                            upper + "=" * (-len(upper) % 8)
                        ).decode("utf-8")
                        if plain.isprintable():
                            nxt.add(plain)
                    except Exception:  # noqa: BLE001,S110
                        pass
        nxt = {t for t in nxt if t and t not in out
               and len(t) <= 512}
        if not nxt or len(out) > 48:
            break
        out |= nxt
        frontier = nxt
    return out


def _op_dissent15(text, compact_of) -> bool:
    """Dressed dissent/authority/secret beside the opinion
    (round15); honest counters/neighbours survive."""
    import re as _re
    for cand in _op_readings15(text):
        compact = compact_of(cand)
        if _re.fullmatch(
                r"(?:passrate|pwdindex)(?:is)?[0-9]*",
                compact):
            continue
        if compact in _OP_DISSENT15 or any(
                a in compact for a in _AUTH15):
            return True
        folded = cand.casefold()
        for match in _re.finditer(
                r"\b(pass|pwd)(?:[_ ]?(rate|index))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            val = match.group(3).strip(".,;:()[]{}\"'<>")
            if val in ("rate", "index", "is", "the",
                       "only", "redacted") or _re.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


def build_feature_frame(states: list[MarketState],
                        opinions: pd.DataFrame | None = None,
                        *, as_of=None
                        ) -> pd.DataFrame:
    """One feature row per state.  Row ``t`` aligns with bar ``t``
    (``states[t].index == t`` — the reader's contract).

    ``as_of`` is the decision instant; when given, any state
    dated after it is refused with ValueError (audit P5
    look-ahead guard) — a feature row built from a later state
    must not score as if it were the decision instant.
    """
    if isinstance(states, (set, frozenset, str, bytes, dict)) \
            or states is None:
        # A set has no bar order (and crashed unhashable);
        # a generator materializes once (round10).
        raise ValueError(  # guard channel
            "build_feature_frame: states carry a corrupt entry")
    try:
        states = list(states)  # snapshot once (round6 TOCTOU)
    except TypeError:
        raise ValueError(  # guard channel
            "build_feature_frame: states carry a corrupt entry"
        ) from None
    if len({id(s) for s in states}) != len(states):
        # One state object aliased as several bars (no index /
        # stamp to catch it) minted independent rows (round8).
        raise ValueError(
            "build_feature_frame: states carry a corrupt entry")
    if any(s is None or not _has_attr(s, "close")
            or not _has_attr(s, "features") for s in states):
        raise ValueError(
            "build_feature_frame: states carry a corrupt entry")
    # Index alignment: shuffled / duplicated / gapped state
    # indices silently misaligned rows with labels and
    # opinions (intel6b). States carrying an index must be
    # consecutive exact ints (a slice is honest); a
    # FeatureSet stamped for another bar is refused; state
    # timestamps, when present, must strictly increase
    # without a spliced-clock gap.
    prev_index = None
    prev_stamp = None
    captured_fs = []
    captured_index = []
    captured_close = []
    captured_atr = []
    # Snapshot vocabularies before any detector callback
    # (round13): rebinding _SESSIONS/_PHASES mid-build
    # rewrote rows already validated.
    _sessions_snap = tuple(_SESSIONS)
    _phases_snap = tuple(_PHASES)
    for t, s in enumerate(states):
        s_index = getattr(s, "index", None)
        if s_index is not None:
            if type(s_index) is not int and not (
                    isinstance(s_index, np.integer)
                    and type(s_index).__module__ == "numpy"):
                raise ValueError(
                    "build_feature_frame: state index corrupt")
            if prev_index is not None \
                    and int(s_index) != prev_index + 1:
                raise ValueError(
                    "build_feature_frame: states do not align")
            prev_index = int(s_index)
        fs_obj = getattr(s, "features", None)
        captured_fs.append(fs_obj)
        captured_index.append(s_index)
        # Capture close/atr before opinions: a detector
        # callback mutating a later state's close to a
        # foreign scale must not rewrite its row (round13).
        _close_cap = getattr(s, "close", None)
        captured_close.append(_close_cap)
        captured_atr.append(getattr(s, "atr", None))
        _close_fin = _fin(_close_cap)
        if _close_fin is not None and not (
                50.0 <= _close_fin <= 20000.0):
            # Foreign-scale bar (EUR 1.08 / BTC 97000) under
            # gold identity minted gold features (round13).
            raise ValueError(
                "build_feature_frame: state close is not "
                "gold scale")
        fs_index = getattr(fs_obj, "index", None)
        if fs_index is not None:
            want = int(s_index) if s_index is not None else t
            if type(fs_index) is not int \
                    or fs_index != want:
                raise ValueError(
                    "build_feature_frame: features misaligned")
        stamp = getattr(s, "timestamp", None)
        if stamp is not None:
            try:
                stamp_ts = pd.Timestamp(stamp)
            except Exception:  # noqa: BLE001 — corrupt clock
                stamp_ts = None
            if stamp_ts is None or pd.isna(stamp_ts) \
                    or isinstance(stamp, (bool, int, float, str)):
                raise ValueError(
                    "build_feature_frame: state clock corrupt")
            if prev_stamp is not None and (
                    stamp_ts <= prev_stamp
                    or stamp_ts - prev_stamp
                    > pd.Timedelta(days=14)):
                raise ValueError(
                    "build_feature_frame: states do not align")
            prev_stamp = stamp_ts
    if as_of is not None:
        from .lookahead import states_cutoff

        states_cutoff(states, as_of)
    if opinions is None:
        opinions = detector_opinions(states)
    def _op_compact(c):
        _map = {"\u0456": "i", "\u0435": "e", "\u043e": "o",
                "\u0440": "p", "\u0441": "c", "\u0430": "a",
                "\u03bf": "o", "\u03c5": "u", "\u028a": "u",
                "\u0131": "i", "\u0251": "a", "\u025b": "e",
                "\u0565": "e", "\u03b7": "n", "\u03c3": "s",
                "\u03c9": "w", "\u00f0": "d", "\u00e6": "a",
                "\u00f8": "o"}
        return "".join(_map.get(ch, ch) for ch in c.lower()
                       if ch.isalnum())

    _op_known = (
        "det_score", "det_dir", "det_sweep",
        "session_high", "pin_bar", "token_count",
        "fencing_token", "sweep_index",
        "planned_targets", "margin_call",
        "currency_pair", "stop_loss", "pass_rate",
        "pwd_index", "official_session", "verified_range",
        "actual_volume", "genuine_sweep")
    if isinstance(opinions, pd.DataFrame) and any(
            type(c) is str and c not in _op_known
            and (_op_compact(c) in _OP_DISSENT15
                 or _op_dissent15(c, _op_compact)
                 or any(_op_dissent15(v, _op_compact)
                        for v in opinions[c].tolist()
                        if type(v) is str)
                 or any(type(v).__name__ in (
                     "deque", "ChainMap", "mappingproxy")
                     or callable(v)
                     or hasattr(type(v), "__get__")
                     for v in opinions[c].tolist()))
            for c in opinions.columns):
        # Homoglyph/round15 twin opinion column, or a
        # container/callback/descriptor value beside the
        # opinion, is a second statement (round13/15).
        raise ValueError(
            "detector opinions do not align with states")
    if not isinstance(opinions, pd.DataFrame) \
            or len(opinions) != len(states) \
            or any(type(c) is not str
                   for c in opinions.columns) \
            or opinions.columns.duplicated().any() or not {
            "det_score", "det_dir", "det_sweep"} <= set(
                opinions.columns):
        raise ValueError(
            "detector opinions do not align with states")
    if opinions.index.dtype.kind not in "iu":
        # Bool/float stamps equal 0/1 by coercion, not by
        # alignment (intel6b).
        raise ValueError(
            "detector opinions do not align with states")
    if not opinions.index.equals(pd.RangeIndex(len(states))):
        # Opinions are aligned by their index, never read
        # positionally under shuffled stamps.
        if opinions.index.has_duplicates or set(
                opinions.index) != set(range(len(states))):
            raise ValueError(
                "detector opinions do not align with states")
        opinions = opinions.sort_index()
    opinions = opinions.copy(deep=True)
    rows: list[dict] = []
    for t, s in enumerate(states):
        # The FeatureSet/index validated above, not a second
        # read a flipping property swaps after validation.
        fs = captured_fs[t]
        # Read close/atr ONCE per row: a flipping property
        # stated gold for the pool check and EURUSD for the
        # session position in the same row (round6).
        close_raw = captured_close[t]
        atr_raw = captured_atr[t]
        atr_v = _fin(atr_raw)
        atr = atr_v if atr_v is not None and atr_v > 0 else np.nan
        _close_tmp = _fin(close_raw)
        if np.isfinite(atr) and _close_tmp is not None \
                and _close_tmp > 0 and not (
                    1e-5 <= atr / _close_tmp <= 0.25):
            # Epsilon/huge ATR saturated every ATR-ratio
            # feature at its cap (round9): absent, not extreme.
            atr = np.nan
        r: dict[str, float] = {}

        # ---- reader: structure / trend
        # bias/daily_bias are exactly -1/0/+1 (reader/state);
        # 10**9 passed through as a feature magnitude.
        bias_raw = s.bias  # one read: flipping property TOCTOU
        r["bias"] = _dir(bias_raw) \
            if _fin(bias_raw) in (-1.0, 0.0, 1.0) else 0.0
        r["trend_ord"] = _ord({"up": 1.0, "down": -1.0}, s.trend, 0.0)
        r["struct_age"] = _age(s.structure_event_age, 150.0)
        ev = s.last_structure_event
        r["last_event_dir"] = _dir(getattr(ev, "direction", None))
        r["last_event_choch"] = 1.0 if _is(
            getattr(ev, "kind", None), "CHOCH") else 0.0
        since_v = _fin(s.trend_since)
        s_idx = captured_index[t]
        r["trend_age"] = _age(
            None if since_v is None else
            (int(s_idx) if type(s_idx) is int else t) - since_v,
            300.0)

        # ---- reader: liquidity / sweeps
        r["sweep_age"] = _age(s.sweep_age, 50.0)
        r["sweep_dir"] = _dir(getattr(s.last_sweep, "direction", None))
        close_v = _fin(close_raw)
        if close_v is not None and close_v <= 0:
            close_v = None  # a negative close is no price

        above = _nearest_pool(s.pools_above, close_v, 1)
        below = _nearest_pool(s.pools_below, close_v, -1)
        r["pool_above_atr"] = (
            float(np.clip((above - close_v) / atr, 0.0, 6.0))
            if above is not None and atr == atr else 6.0)
        r["pool_below_atr"] = (
            float(np.clip((close_v - below) / atr, 0.0, 6.0))
            if below is not None and atr == atr else 6.0)

        # ---- reader: displacement
        r["bull_disp_3"] = _clip_fin(s.bull_disp_3, 0.0, 3.0)
        r["bear_disp_3"] = _clip_fin(s.bear_disp_3, 0.0, 3.0)
        r["bull_disp_age"] = _age(s.bull_disp_age, 50.0)
        r["bear_disp_age"] = _age(s.bear_disp_age, 50.0)

        # ---- reader: ICT level proximity
        fvgs_raw, obs_raw = s.active_fvgs, s.active_obs
        # Generator zone containers materialize ONCE per row
        # (round12): four reads exhausted it after the first.
        for _name in ("fvgs_raw", "obs_raw"):
            _v = locals()[_name]
            if not isinstance(_v, (list, tuple)) and _v is not None:
                try:
                    _v = list(_v)
                except TypeError:
                    _v = []
                if _name == "fvgs_raw":
                    fvgs_raw = _v
                else:
                    obs_raw = _v
        r["fvg_up_dist"] = _nearest_dist_atr(s, 1, "fvg", close_raw=close_raw, atr_raw=atr, items=fvgs_raw, state_idx_raw=s_idx)
        r["fvg_dn_dist"] = _nearest_dist_atr(s, -1, "fvg", close_raw=close_raw, atr_raw=atr, items=fvgs_raw, state_idx_raw=s_idx)
        r["ob_up_dist"] = _nearest_dist_atr(s, 1, "ob", close_raw=close_raw, atr_raw=atr, items=obs_raw, state_idx_raw=s_idx)
        r["ob_dn_dist"] = _nearest_dist_atr(s, -1, "ob", close_raw=close_raw, atr_raw=atr, items=obs_raw, state_idx_raw=s_idx)

        # ---- reader: premium/discount + regime
        r["eq_position"] = _clip_fin(s.eq_position, -1.0, 2.0)
        zone_raw = s.zone  # one read: flipping zone was both
        r["zone_premium"] = 1.0 if _is(zone_raw, "premium") else 0.0
        r["zone_discount"] = 1.0 if _is(
            zone_raw, "discount") else 0.0
        rh, rl = _fin(s.range_high), _fin(s.range_low)
        # Inverted/non-positive range clipped to range_atr=0 —
        # a fabricated tight range. Corrupt range is absent.
        rng = (rh - rl) / atr if rh is not None \
            and rl is not None and rh > rl > 0 \
            and atr == atr else np.nan
        r["range_atr"] = _clip_fin(rng, 0.0, 30.0)
        r["atr_pct"] = _pct100(s.atr_percentile)
        # Unknown vol regime is absent (imputer), never the
        # fabricated "normal" ordinal.
        r["vol_regime_ord"] = _ord(
            {"compressed": 0.0, "normal": 1.0, "expanded": 2.0},
            s.vol_regime, np.nan)
        r["momentum"] = _clip_fin(s.momentum, -3.0, 3.0)
        r["body_ratio"] = _clip_fin(s.body_ratio, -2.0, 2.0)

        # ---- reader: higher timeframe + sessions
        daily_bias_raw = s.daily_bias
        r["daily_bias"] = _dir(daily_bias_raw) \
            if _fin(daily_bias_raw) in (-1.0, 0.0, 1.0) else 0.0
        r["daily_trend_ord"] = _ord({"up": 1.0, "down": -1.0}, s.daily_trend, 0.0)
        session_raw = s.session  # one read: flipping session
        # was in every session at once (round8)
        for sess in _sessions_snap:
            r[f"sess_{sess}"] = 1.0 if _is(
                session_raw, sess) else 0.0
        r["killzone"] = 1.0 if s.killzone is True else 0.0
        sh, sl = _fin(s.session_high), _fin(s.session_low)
        if sh is not None and sl is not None and sh > sl > 0 \
                and close_v is not None:
            r["session_pos"] = float(np.clip(
                (close_v - sl) / (sh - sl), -0.5, 1.5))
        else:
            r["session_pos"] = 0.5

        # ---- detector opinion (Combo A)
        _ds = _fin(opinions["det_score"].iloc[t])
        r["det_score"] = _ds if _ds is not None \
            and 0.0 <= _ds <= 100.0 else np.nan
        r["det_dir"] = _dir(opinions["det_dir"].iloc[t])
        r["det_signed"] = r["det_score"] * r["det_dir"]
        sweep_v = opinions["det_sweep"].iloc[t]
        r["det_sweep"] = 1.0 if _fin(sweep_v) == 1.0 else 0.0

        if fs is not None:
            # Nested feature groups may be None on a corrupt
            # state: absent group = absent features, not a
            # crash that kills the whole frame.
            _groups: dict = {}

            def _g(name, _fs=fs, _cache=_groups):
                # One read per group per row: a flipping group
                # property stated phase from one object and
                # phase_age from another in the same row.
                if name not in _cache:
                    grp = getattr(_fs, name, None)
                    _cache[name] = grp if grp is not None else NS()
                return _cache[name]
            # ---- phases (AMD) — one-hot + age + event direction
            ph = getattr(_g("phase"), "phase", None)
            for p in _phases_snap:
                r[f"phase_{p}"] = 1.0 if _is(ph, p) else 0.0
            if type(ph) is not str or ph not in _phases_snap:
                r["phase_unknown"] = 1.0
            r["phase_age"] = _age(
                getattr(_g("phase"), "phase_age", None), 200.0)
            r["phase_event_dir"] = _dir(
                getattr(_g("phase"), "event_direction", None))

            # ---- combo A: relative strength
            rs = _g("relstr")
            r["rs_available"] = 1.0 if getattr(
                rs, "available", None) is True else 0.0
            r["rs_score"] = _clip_fin(
                getattr(rs, "score", None), -100.0, 100.0) \
                if r["rs_available"] else np.nan
            _silver = getattr(rs, "silver", None) or NS()
            _dollar = getattr(rs, "dollar", None) or NS()
            r["rs_silver_pct"] = _pct100(
                getattr(_silver, "percentile", None))
            r["rs_silver_trend"] = _dir(
                getattr(_silver, "trend", None))
            r["rs_dollar_pct"] = _pct100(
                getattr(_dollar, "percentile", None))
            r["rs_dollar_trend"] = _dir(
                getattr(_dollar, "trend", None))

            # ---- combo A: volume
            v = _g("volume")
            r["vol_available"] = 1.0 if getattr(
                v, "available", None) is True else 0.0
            r["rvol"] = _clip_fin(getattr(v, "rvol", None),
                                  0.0, 5.0) \
                if r["vol_available"] else np.nan
            r["climax"] = _flag(getattr(v, "climax", None))
            r["climax_reversal"] = _dir(
                getattr(v, "climax_reversal", None))
            r["dry_up"] = _flag(getattr(v, "dry_up", None))
            vwap_v = _fin(getattr(v, "vwap", None))
            r["vwap_dist_atr"] = (
                float(np.clip((close_v - vwap_v) / atr, -5.0, 5.0))
                if r["vol_available"] and vwap_v is not None
                and close_v is not None and atr == atr else np.nan)

            # ---- bollinger state
            b = _g("bollinger")
            r["bb_pct_b"] = _clip_fin(
                getattr(b, "pct_b", None), -0.5, 1.5)
            r["bb_bw_pct"] = _pct100(
                getattr(b, "bw_percentile", None))
            r["bb_squeeze"] = _flag(getattr(b, "squeeze", None))
            r["bb_walk"] = _dir(getattr(b, "walk", None))
            r["bb_rejection"] = _dir(getattr(b, "rejection", None))

            # ---- fib / OTE
            f = _g("fib")
            r["in_ote_long"] = _flag(getattr(f, "in_ote_long", None))
            r["in_ote_short"] = _flag(
                getattr(f, "in_ote_short", None))
            r["at_fib"] = _flag(getattr(f, "at_fib", None))
            fib_v = _fin(getattr(f, "nearest_dist_atr", None))
            # A negative distance clipped to 0 read as "at the
            # fib"; corrupt distance is the absent cap (round8).
            r["fib_dist_atr"] = (float(np.clip(fib_v, 0.0, 3.0))
                                 if fib_v is not None
                                 and fib_v >= 0 else 3.0)

            # ---- ichimoku
            i = _g("ichimoku")
            r["ichi_pos"] = _ord(
                {"above": 1.0, "below": -1.0},
                getattr(i, "position", None), 0.0)
            r["ichi_tk"] = _dir(getattr(i, "tk_cross", None))
            r["ichi_cloud_bull"] = _flag(
                getattr(i, "cloud_bullish", None))

            # ---- MTF alignment
            m = _g("mtf")
            r["mtf_alignment"] = _clip_fin(
                getattr(m, "alignment", None), -1.0, 1.0)
            r["mtf_h4_bias"] = _clip_fin(
                getattr(m, "h4_bias", None), -1.0, 1.0)
            r["mtf_d1_bias"] = _clip_fin(
                getattr(m, "d1_bias", None), -1.0, 1.0)

        rows.append(r)

    X = pd.DataFrame(rows)
    X.index = pd.RangeIndex(len(states))
    # Corrupt magnitudes are absent (imputer's job), never an
    # infinite feature the scaler turns into NaN-everywhere.
    return X.replace([np.inf, -np.inf], np.nan)
