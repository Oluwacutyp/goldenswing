"""Signal chart bundle + reproducible run record (blueprint §7.3).

One bundle per decision:
- one chart per timeframe materially used (D1, H4, H2, H1, M30, M15,
  M5, M3, M1 — the nine);
- one synchronized as-of timestamp + feed snapshot ID;
- exact overlay objects in data coordinates (time and price);
- a concise thesis annotation (what formed, what triggered, what
  confirms, what invalidates);
- the strategy version, timeframe-role map, and feature provenance;
- the setup, its lifecycle, the simulated execution, and the outcome.

The bundle is built from the repo's own playbook logic
(``QMM5Playbook.candidates`` on the real M5 frame) — the opportunity
is genuine, not invented.  Execution is SIMULATED ONLY.

Every evaluated setup gets its own page in the bundle
(``setup_<playbook>.html`` — nine charts, the same zone-vs-line
rule, the same ENTRY/STOP/TARGET labels, its own simulated
outcome) plus an ``index.html`` listing all of them; the run
record lists every setup with its outcome and R.  The lead page
(``bundle.html``) is still the QM M5 setup, as before.
"""
from __future__ import annotations

import copy
import html as _html
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from ..charts.safe_json import dumps_strict
from .charts import (
    ChartSpec,
    Overlay,
    build_chart_spec,
    copy_library,
    render_bundle_page,
    render_chart_html,
    visual_qa,
)
from .data import (
    MAX_PRICE,
    NINE_TFS,
    TF_MINUTES,
    clean_text,
    closed_bars,
    exact_frame,
    exact_int,
    feed_snapshot_id,
    finite_number,
    fold_key,
    grid_defects,
    is_stale,
    plain_dict,
    plain_list,
    plain_str,
    plain_tf,
    redact_secrets,
    safe_text,
    sound_bars,
    symbol_scale_ok,
    tape_coherent,
    to_utc,
)
from .relationships import (
    Relationship,
    RelationshipExplanation,
    explain_relationships,
)
from .roles import TimeframeRoleMap
from .setup import Setup, _validate_geometry, validate_setup
from .simulate import SimulatedOutcome, simulate_setup
from .timeframe import (
    TimeframeState,
    get_timeframe_snapshot,
    state_claim_ok,
)

# The nine slice timeframes, ladder order (top first).
SLICE_TFS = NINE_TFS
PLAYBOOK_VERSION = "qm_m5 v1 (repo 4bd5a5dd)"

# When the setup's span (target - stop) is under this fraction of a
# chart's visible price range, three separate price lines would cram
# into a few pixels and their axis labels would collide — so the
# setup is drawn as one shaded zone instead (see build_bundle).
ZONE_THRESHOLD = 0.10


@dataclass
class Thesis:
    formed: str
    triggered: str
    confirms: str
    invalidates: str

    def __post_init__(self):
        for name in ("formed", "triggered", "confirms",
                     "invalidates"):
            v = safe_text(getattr(self, name), 4000,
                          multiline=True)
            if v is None or not v.strip():
                raise ValueError(
                    f"thesis {name} must be bounded non-empty text")
            setattr(self, name, v)

    def as_dict(self) -> dict:
        clean = Thesis(self.formed, self.triggered, self.confirms,
                       self.invalidates)
        return {"formed": clean.formed,
                "triggered": clean.triggered,
                "confirms": clean.confirms,
                "invalidates": clean.invalidates}


def _present_bars(frame_index, fill_ts, exit_ts):
    """Present-bar count fill->exit on a frame index, or None
    when the frame cannot testify (not a sound tz-aware
    monotonic unique DatetimeIndex, or fill/exit not bars of
    it — e.g. an exit in forward bars past the bundle's
    as_of frame).  None never fabricates a count."""
    idx = frame_index
    if not isinstance(idx, pd.DatetimeIndex) or idx.tz is None \
            or not idx.is_monotonic_increasing \
            or idx.has_duplicates:
        return None
    try:
        fill = to_utc(fill_ts)
        exit_ = to_utc(exit_ts)
        fill_pos = idx.get_loc(fill)
        exit_pos = idx.get_loc(exit_)
    except (KeyError, TypeError, ValueError):
        return None
    if type(fill_pos) is not int \
            or type(exit_pos) is not int \
            or exit_pos < fill_pos:
        return None
    return exit_pos - fill_pos


def _outcome_coherence(direction, entry, stop, targets, outcome,
                       formed_ts=None, entry_tf=None,
                       frame_index=None) -> None:
    """A filled outcome must be THIS setup's outcome: fill at
    the entry, exit on the claimed side of stop/target, R the
    geometry's own arithmetic, bars_held the fill->exit span
    on the entry clock.  A fabricated R beside a real setup
    is refused, never serialized (intel6a).  Tolerances are
    float-exactness only: a simulated fill IS the entry and a
    target/stop exit IS at-or-beyond its level — a 0.01 epsilon
    booked exits that never reached the level (intel7a)."""
    # Clean capture once: flipping/lying outcome fields are
    # validated and read as one outcome.
    outcome = SimulatedOutcome(**{k: getattr(outcome, k) for k in (
        "filled", "fill_price", "fill_ts", "exit", "exit_price",
        "exit_ts", "r_net", "bars_held")})
    if not outcome.filled:
        return
    risk = abs(entry - stop)

    def _tol(price):
        return max(1e-9, abs(price) * 1e-12)

    if abs(outcome.fill_price - entry) > _tol(entry):
        raise ValueError(
            "bundle outcome fill_price != setup entry")
    if formed_ts is not None and outcome.fill_ts < to_utc(formed_ts):
        raise ValueError("bundle outcome fill precedes formation")
    exit_price = outcome.exit_price
    if outcome.exit == "target" and not targets:
        raise ValueError(
            "bundle outcome target exit, setup has no target")
    target = targets[0] if targets else None
    if outcome.exit == "target" and (
            direction > 0 and exit_price < target - _tol(target)
            or direction < 0 and exit_price > target + _tol(target)):
        raise ValueError(
            "bundle outcome target exit before the target")
    if outcome.exit in ("stop", "invalidated") and (
            direction > 0 and exit_price > stop + _tol(stop)
            or direction < 0 and exit_price < stop - _tol(stop)):
        raise ValueError(
            "bundle outcome stop exit before the stop")
    if outcome.r_net is not None and exit_price is not None:
        want = round(direction * (exit_price - entry) / risk, 2)
        # R is recorded rounded to cents; half a cent of
        # rounding is honest, a full cent-R is fabrication.
        if abs(outcome.r_net - want) > 0.0051:
            raise ValueError(
                f"bundle outcome r_net {outcome.r_net} != "
                f"geometry R {want}")
    tf = plain_tf(entry_tf)
    if tf is not None and outcome.exit_ts is not None:
        span = (outcome.exit_ts - outcome.fill_ts).total_seconds()
        step = TF_MINUTES[tf] * 60
        held = outcome.bars_held
        # bars_held counts bars actually examined (simulate's
        # contract: exit index - fill index on the replay
        # stream), NOT wall-clock steps: the daily break and
        # weekends are genuinely missing bars, so held is
        # legitimately BELOW span/step (battery40: M15 fill
        # 19:30 -> exit 02:00 across the 21:00-22:00 break is
        # 22 present bars in a 26-step span).  The wall span
        # is the upper bound; when the bundle's own entry
        # frame covers fill->exit, the present-bar count is
        # exact and a fabricated held is refused outright.
        bad_span = held is None or span < 0 \
            or span % step != 0 or held > int(span // step) \
            or (span == 0) != (held == 0)
        if not bad_span and frame_index is not None:
            expected = _present_bars(
                frame_index, outcome.fill_ts, outcome.exit_ts)
            if expected is not None and held != expected:
                bad_span = True
        if bad_span:
            raise ValueError(
                "bundle outcome bars_held != fill->exit span")



def _clean_record_value(value, depth=0, budget=None):
    """A relationships record as plain JSON facts or None:
    finite numbers, bounded clean text, plain containers with
    no respelled duplicate keys.  NaN/inf confidence, lying
    scalars and junk objects are absent, never serialized
    into the run record (intel7a forged calibration)."""
    if budget is None:
        budget = [10000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 8:
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return safe_text(value, 20000, allow_empty=True,
                         multiline=True)
    if isinstance(value, int):
        n = int.__int__(value)
        return n if abs(n) <= 10 ** 15 else None
    if isinstance(value, float):
        return finite_number(value)
    if isinstance(value, dict):
        raw = plain_dict(value)
        if raw is None or len(raw) > 512:
            return None
        out = {}
        folded = set()
        for k, v in raw.items():
            key = clean_text(k, 256, allow_empty=True) \
                if isinstance(k, str) else None
            folded_key = fold_key(key) if key is not None else ""
            # Honest fields containing a credential stem
            # (reader13c): token_count/fencing_token/
            # session_open/... survive with a numeric/bool
            # value; a credential-shaped value under the
            # honest name is still refused below.
            honest = folded_key in (
                "sessionopen", "sessionhigh", "sessionlow",
                "sessionclose", "sessionvolume",
                "sessioncount", "sessionindex", "tokencount",
                "tokencounttotal", "fencingtoken",
                "passwordlength", "cookiecount",
                "authmethod") and (
                isinstance(v, bool)
                or finite_number(v) is not None
                or (folded_key == "authmethod"
                    and isinstance(v, str)
                    and plain_str(v).isalpha()
                    and len(plain_str(v)) <= 12))
            if key is None or key in out \
                    or folded_key in folded \
                    or (not honest and any(
                        stem in folded_key for stem in (
                        "apikey", "accesskey", "token", "secret",
                        "password",
                        "passwd", "credential", "authorization",
                        "privatekey", "bearer", "cookie",
                        "session", "jwt", "signingkey",
                        "encryptionkey", "masterkey",
                        "seedphrase", "mnemonic", "passphrase",
                        "csrf", "xsrf"))) \
                    or folded_key in (
                        "seed", "pin", "otp", "totp",
                        "recovery", "recoverycode",
                        "recoverykey", "recoveryphrase",
                        "backupcode", "verificationcode",
                        "securitycode", "accesscode",
                        "logincode", "resetcode", "authcode",
                        "seedwords", "walletseed",
                        "mnemonicphrase", "onetimecode",
                        "onetimepin", "pincode", "sessionid",
                        "webhook", "webhookurl"):
                # Respelled shadow keys and credential keys
                # (any stem, leet/homoglyph-folded: "t0ken",
                # "client_secret", "session_id") are a
                # poisoned record (intel8b/9b).
                return None
            folded.add(fold_key(key))
            clean = _clean_record_value(v, depth + 1, budget)
            if clean is None and v is not None:
                return None
            out[key] = clean
        return out
    if isinstance(value, (list, tuple)):
        raw = plain_list(value)
        if raw is None or len(raw) > 512:
            return None
        out = []
        for v in raw:
            clean = _clean_record_value(v, depth + 1, budget)
            if clean is None and v is not None:
                return None
            out.append(clean)
        return out
    return None


def _clean_state(st) -> TimeframeState:
    """One state captured once and re-validated plain: a
    flipping/forged field cannot validate as one state and
    record as another (intel7a)."""
    return TimeframeState(
        symbol=st.symbol, timeframe=st.timeframe, as_of=st.as_of,
        last_close_ts=st.last_close_ts, last_close=st.last_close,
        structure=st.structure, regime=st.regime, atr=st.atr,
        swings=st.swings, levels=st.levels, n_bars=st.n_bars,
        data_quality=st.data_quality, source=st.source,
        provenance=st.provenance)


def _plain_relationships(rel_clean):
    """The validated relationships snapshot as a plain object:
    a real RelationshipExplanation when the record has that
    shape, else a namespace whose as_dict returns a copy of
    the one captured record.  An explanation-SHAPED record
    (relationships/plain_language keys, respelled or not)
    that does not validate as an explanation is refused,
    never recorded as a dummy: a forged alignment with
    confidence 99 rode the record that way (intel9b).  Only
    a record with neither key stays a dummy."""
    folded = {fold_key(k) for k in rel_clean}
    if folded & {"relationships", "plainlanguage"}:
        if set(rel_clean) != {"relationships", "plain_language"} \
                or not isinstance(rel_clean["relationships"],
                                  list):
            raise ValueError(
                "bundle relationships explanation malformed")
        try:
            rels = [Relationship(**r)
                    for r in rel_clean["relationships"]]
            return RelationshipExplanation(
                relationships=rels,
                plain_language=rel_clean["plain_language"])
        except Exception as exc:
            raise ValueError(
                "bundle relationships explanation malformed"
            ) from exc
    record = copy.deepcopy(rel_clean)
    return SimpleNamespace(
        as_dict=lambda: copy.deepcopy(record),
        plain_language="")


@dataclass
class Bundle:
    symbol: str
    as_of: pd.Timestamp
    feed_snapshot_id: str
    charts: dict
    thesis: Thesis
    role_map: TimeframeRoleMap
    strategy_version: str
    setup: Setup
    relationships: object
    states: dict
    frames: dict
    outcome: SimulatedOutcome
    out_dir: str = ""
    # Every evaluated setup's page + outcome (the lead setup is one
    # of them); empty when the bundle was built without results.
    setups: list = field(default_factory=list)

    def __post_init__(self):
        snap = self._validate()
        # Own copies of everything mutable, from the validated
        # snapshot: caller mutation (swapping a state, junking
        # a frame, forging the setup/role map) or a flipping
        # property must not rewrite the record (intel7a).
        self.as_of = snap["as_of"]
        self.charts = copy.deepcopy(snap["charts"])
        self.states = copy.deepcopy(snap["states"])
        self.frames = {tf: pd.DataFrame(df.copy(deep=True))
                       for tf, df in snap["frames"].items()}
        self.thesis = Thesis(**snap["thesis"])
        self.role_map = TimeframeRoleMap(**snap["role_map"])
        setup_copy = copy.deepcopy(self.setup)
        if setup_copy.as_dict() != snap["setup"]:
            raise ValueError(
                "bundle setup changed during validation; "
                "refusing a flipping setup")
        self.setup = setup_copy
        # Never deepcopy the caller's object: its __deepcopy__
        # is arbitrary code and a flipping as_dict must not
        # rewrite the record between validations (intel8b).
        # Store the validated snapshot, reconstructed plain.
        self.relationships = _plain_relationships(
            snap["relationships"])
        self.outcome = SimulatedOutcome(**snap["outcome"])
        self.setups = copy.deepcopy(snap["setups"])

    def _validate(self) -> dict:
        """Every field is the type it claims — junk symbol /
        snapshot id / strategy version / states / relationships
        is refused by name, never serialized into the record.
        Re-run by run_record: post-construction forgery too.
        Containers/text are canonicalized to underlying plain
        values (intel6a lying subclasses/containers).

        Returns the validated SNAPSHOT: every fact captured
        once, plain.  run_record serializes the snapshot only,
        so a flipping property cannot validate as one bundle
        and record as another (intel7a TOCTOU)."""
        snap = {}
        for name in ("symbol", "feed_snapshot_id",
                     "strategy_version"):
            v = clean_text(getattr(self, name), 256)
            if v is None or not v.strip():
                raise ValueError(
                    f"bundle {name} must be bounded clean text")
            v = redact_secrets(v)
            snap[name] = v
            setattr(self, name, v)
        as_of = to_utc(self.as_of)
        snap["as_of"] = as_of
        self.as_of = as_of
        # A slice snapshot id names its instant: an id for a
        # different instant is another bundle's provenance
        # filed on this record (intel9b).
        slice_id = re.match(
            r"^slice-([0-9]{8}T[0-9]{6}Z)-",
            snap["feed_snapshot_id"])
        if slice_id and slice_id.group(1) != as_of.strftime(
                "%Y%m%dT%H%M%SZ"):
            raise ValueError(
                "bundle feed_snapshot_id instant != as_of")
        charts = plain_dict(self.charts)
        states = plain_dict(self.states)
        frames = plain_dict(self.frames)
        if charts is None or states is None or frames is None:
            raise ValueError("bundle charts/states/frames must be dicts")
        clean_charts = {}
        for tf, spec in charts.items():
            if plain_tf(tf) is None \
                    or not isinstance(spec, ChartSpec):
                raise ValueError(f"bundle chart {tf!r} mismatched")
            clean_spec = spec._revalidated()
            if plain_tf(clean_spec.timeframe) != tf:
                raise ValueError(f"bundle chart {tf!r} mismatched")
            if to_utc(clean_spec.as_of) != as_of:
                raise ValueError(
                    f"bundle chart {tf} as_of != bundle as_of")
            # Chart/bundle coherence (reader13c): foreign-
            # scale candles filed as this bundle's chart are
            # another instrument's tape on the record.
            if any(not symbol_scale_ok(snap["symbol"], c[k])
                   for c in clean_spec.candles
                   for k in ("open", "high", "low", "close")):
                raise ValueError(
                    f"bundle chart {tf} candles at a foreign "
                    "scale for its symbol")
            clean_charts[tf] = clean_spec
        self.charts = clean_charts
        snap["charts"] = clean_charts
        thesis = self.thesis
        if not isinstance(thesis, Thesis):
            raise ValueError("bundle thesis must be a Thesis")  # noqa: TRY004
        snap["thesis"] = thesis.as_dict()
        self.thesis = Thesis(**snap["thesis"])
        role_map = self.role_map
        if not isinstance(role_map, TimeframeRoleMap):
            raise ValueError("bundle role_map malformed")  # noqa: TRY004
        snap["role_map"] = role_map.as_dict()
        self.role_map = TimeframeRoleMap(**snap["role_map"])
        setup = self.setup
        validate_setup(setup)
        # The setup's facts from ONE validated capture.
        setup_dict = setup.as_dict()
        snap["setup"] = setup_dict
        if to_utc(setup_dict["formed_ts"]) > as_of:
            raise ValueError(
                "bundle setup formed after as_of (lookahead)")
        if not all(symbol_scale_ok(snap["symbol"], p) for p in (
                setup_dict["entry"], setup_dict["stop"],
                *setup_dict["targets"])):
            raise ValueError(
                "bundle setup geometry at a foreign scale "
                "for its symbol")
        if snap["role_map"] != setup_dict["role_map"]:
            raise ValueError(
                "bundle role_map != setup role_map (the setup "
                "carries its own clocks; the bundle must not "
                "claim different ones)")
        relationships = self.relationships
        if not callable(getattr(relationships, "as_dict", None)):
            raise ValueError(  # noqa: TRY004 - named refusal
                "bundle relationships malformed")
        try:
            rel_raw = relationships.as_dict()
        except Exception as exc:
            raise ValueError(
                "bundle relationships malformed") from exc
        rel_clean = _clean_record_value(rel_raw)
        if not isinstance(rel_clean, dict):
            raise ValueError(  # noqa: TRY004 - named refusal
                "bundle relationships malformed")
        # Explanation-shaped records validate as explanations
        # at this bundle's instant: a relationship stamped
        # after as_of is lookahead in the record (intel9b).
        plain_rel = _plain_relationships(rel_clean)
        if isinstance(plain_rel, RelationshipExplanation) and any(
                r.timestamp > as_of
                for r in plain_rel.relationships):
            raise ValueError(
                "bundle relationship after as_of (lookahead)")
        snap["relationships"] = rel_clean
        for tf, df in frames.items():
            if plain_tf(tf) is None \
                    or not isinstance(df, pd.DataFrame):
                raise ValueError(f"bundle frame {tf!r} mismatched")
            if len(df):
                # Future/unclosed/corrupt bars in a
                # bundle frame are lookahead evidence riding
                # the record (intel8b), never silently kept.
                sound = sound_bars(df)
                plain_cols = [plain_str(c) for c in df.columns]
                if not exact_frame(df) or df.index.tz is None \
                        or str(df.index.tz) != "UTC" \
                        or len(sound) != len(df) \
                        or set(sound.columns) != set(plain_cols) \
                        or df.index.max() > as_of \
                        or df.index.max() + pd.Timedelta(
                            minutes=TF_MINUTES[tf]) > as_of \
                        or grid_defects(df, tf) \
                        or any(not symbol_scale_ok(
                            snap["symbol"], v)
                            for c in ("open", "high", "low",
                                      "close")
                            for v in df[c].tolist()) \
                        or not tape_coherent(
                            df, snap["symbol"]):
                    # Forming (opens before as_of, closes
                    # after), off-grid/sparse, foreign-print
                    # and scale-spliced frames are lookahead
                    # or another instrument riding the
                    # record (reader12c).
                    raise ValueError(
                        f"bundle frame {tf} not sound closed "
                        "bars of its clock")
        # One sample filed under two clocks (same object or a
        # byte-identical copy) is aliased agreement, refused
        # in the Bundle itself, not only in build_bundle
        # (intel9b).
        frame_items = [(tf, df) for tf, df in frames.items()
                       if isinstance(df, pd.DataFrame) and len(df)]
        for i, (tf_a, df_a) in enumerate(frame_items):
            for tf_b, df_b in frame_items[i + 1:]:
                aliased = df_a is df_b or df_a.equals(df_b)
                if not aliased and len(df_a) == len(df_b) \
                        and df_a.index.equals(df_b.index) \
                        and set(df_a.columns) == set(
                            df_b.columns):
                    # Epsilon-perturbed copy: the same bars
                    # wearing 1e-9 of noise are one sample
                    # (reader12c; situation already knew).
                    try:
                        aliased = bool((
                            (df_a.sort_index(axis=1)
                             - df_b.sort_index(axis=1))
                            .abs() <= 1e-6).all().all())
                    except Exception:  # noqa: BLE001
                        aliased = False
                if aliased:
                    raise ValueError(
                        f"bundle frames aliased: {tf_a}/{tf_b} "
                        "are one sample")
        self.frames = frames
        snap["frames"] = frames
        clean_states = {}
        for tf, st in states.items():
            if plain_tf(tf) is None or not isinstance(
                    st, TimeframeState):
                raise ValueError(f"bundle state {tf!r} mismatched")
            clean_st = _clean_state(st)
            if plain_tf(clean_st.timeframe) != tf:
                raise ValueError(f"bundle state {tf!r} mismatched")
            if to_utc(clean_st.as_of) != as_of:
                raise ValueError(
                    f"bundle state {tf} as_of != bundle as_of")
            if plain_str(clean_st.symbol) != snap["symbol"]:
                # Another instrument's read (or a homoglyph
                # respelling of this one) filed in this
                # bundle is incoherent evidence (intel9b).
                raise ValueError(
                    f"bundle state {tf} symbol != bundle symbol")
            frame_tf = frames.get(tf)
            if clean_st.data_quality != "missing" \
                    and isinstance(frame_tf, pd.DataFrame) \
                    and len(frame_tf):
                # The state is the read OF its frame: its last
                # bar stamp and close are the frame's last
                # bar, never a different sample's (intel9b).
                frame_close = finite_number(
                    frame_tf["close"].iloc[-1]) \
                    if "close" in frame_tf.columns else None
                if clean_st.last_close_ts != frame_tf.index.max() \
                        or frame_close is None \
                        or finite_number(clean_st.last_close) \
                        is None \
                        or abs(finite_number(clean_st.last_close)
                               - frame_close) > max(
                                   1e-9, abs(frame_close) * 1e-12):
                    raise ValueError(
                        f"bundle state {tf} is not the read "
                        "of its frame")
            if clean_st.data_quality != "missing" and (
                    not state_claim_ok(clean_st)
                    or clean_st.last_close_ts > as_of
                    or (clean_st.data_quality == "ok"
                        and is_stale(clean_st.last_close_ts,
                                     tf, as_of))):
                # Stale/unclosed/impossible claimed ok is
                # refused, never recorded as a fresh read
                # (intel8b).
                raise ValueError(
                    f"bundle state {tf} claim incoherent")
            clean_states[tf] = clean_st
        self.states = clean_states
        snap["states"] = clean_states
        outcome = self.outcome
        if not isinstance(outcome, SimulatedOutcome):
            raise ValueError("bundle outcome malformed")  # noqa: TRY004
        clean_outcome = SimulatedOutcome(**{
            k: getattr(outcome, k) for k in (
                "filled", "fill_price", "fill_ts", "exit",
                "exit_price", "exit_ts", "r_net", "bars_held")})
        self.outcome = clean_outcome
        snap["outcome"] = clean_outcome.as_dict()
        direction, entry, stop, targets = _validate_geometry(
            setup_dict["direction"], setup_dict["entry"],
            setup_dict["stop"], setup_dict["targets"])
        _lead_tf = plain_tf(setup_dict["role_map"]["entry_tf"])
        _lead_frame = frames.get(_lead_tf) \
            if _lead_tf is not None else None
        _outcome_coherence(
            direction, entry, stop, targets, clean_outcome,
            formed_ts=setup_dict["formed_ts"],
            entry_tf=_lead_tf,
            frame_index=_lead_frame.index
            if isinstance(_lead_frame, pd.DataFrame) else None)
        setups = plain_list(self.setups)
        if setups is None or len(setups) > 512:
            raise ValueError("bundle setups must be a bounded list")
        known_keys = {"playbook", "setup_id", "direction", "entry",
                      "stop", "targets", "formed_ts", "role_map",
                      "outcome", "page", "r_net"}
        seen_playbooks = set()
        seen_setup_ids = set()
        seen_geometry = []
        clean_setups = []
        for raw_rec in setups:
            rec = plain_dict(raw_rec)
            if rec is None or not set(rec) <= known_keys:
                raise ValueError(
                    "bundle setup record keys malformed/extra")
            name = clean_text(rec.get("playbook"), 128)
            # The name becomes a page filename: a traversal /
            # respelled name is refused, never a path.
            if name is None or not re.fullmatch(
                    r"[A-Za-z0-9_.-]+", name) or ".." in name:
                raise ValueError("bundle setup record playbook")
            # Respelled identities are one identity: "QM-M5"
            # beside "qm_m5", " S2" beside "s2", mint no
            # second evaluated setup (intel9b).
            if fold_key(name) in seen_playbooks:
                raise ValueError(
                    f"bundle setup record duplicate {name!r}")
            seen_playbooks.add(fold_key(name))
            rec = {**rec, "playbook": name}
            if "setup_id" in rec:
                sid = clean_text(rec["setup_id"], 128)
                if sid is None or not sid.strip():
                    raise ValueError("bundle setup record setup_id")
                if fold_key(sid) in seen_setup_ids:
                    raise ValueError(
                        f"bundle setup record duplicate id {sid!r}")
                seen_setup_ids.add(fold_key(sid))
                rec["setup_id"] = sid
            if "formed_ts" in rec:
                formed = to_utc(rec["formed_ts"])
                if formed > as_of:
                    raise ValueError(
                        "bundle setup record formed after as_of")
                rec["formed_ts"] = formed.isoformat()
            for key in ("entry", "stop"):
                if key in rec:
                    v = finite_number(rec[key])
                    if v is None or not 0 < v <= MAX_PRICE:
                        raise ValueError(
                            f"bundle setup record {key} malformed")
                    rec[key] = v
            if "r_net" in rec:
                v = finite_number(rec["r_net"])
                if v is None or abs(v) > 1000:
                    raise ValueError(
                        "bundle setup record r_net malformed")
                rec["r_net"] = v
            if "direction" in rec:
                d = exact_int(rec["direction"], -1, 1)
                if d not in (1, -1):
                    raise ValueError(
                        "bundle setup record direction")
                rec["direction"] = d
            if "targets" in rec:
                tg = plain_list(rec["targets"])
                if tg is None or len(tg) > 64 or any(
                        finite_number(t) is None
                        or not 0 < finite_number(t) <= MAX_PRICE
                        for t in tg):
                    raise ValueError(
                        "bundle setup record targets")
                rec["targets"] = [finite_number(t) for t in tg]
            # Geometry is all-or-none: a partial claim (entry
            # without direction, targets alone) is unverifiable
            # and refused, never recorded as fact (intel7a).
            geometry_keys = {"direction", "entry", "stop",
                             "targets"} & set(rec)
            if geometry_keys and not {
                    "direction", "entry", "stop"} <= set(rec):
                raise ValueError(
                    "bundle setup record geometry partial")
            if geometry_keys and not all(
                    symbol_scale_ok(snap["symbol"], p) for p in (
                        rec["entry"], rec["stop"],
                        *rec.get("targets", []))):
                raise ValueError(
                    "bundle setup record geometry at a "
                    "foreign scale for its symbol")
            if geometry_keys:
                _d, _e, _st, clean_targets = _validate_geometry(
                    rec["direction"], rec["entry"], rec["stop"],
                    rec.get("targets", []))
                if "targets" in rec:
                    rec["targets"] = clean_targets
            if "role_map" in rec:
                rm = plain_dict(rec["role_map"])
                if rm is None or set(rm) != {
                        "context_tf", "formation_tf",
                        "refinement_tf", "trigger_tf", "entry_tf",
                        "management_tf", "invalidation_tf",
                        "expected_horizon"}:
                    raise ValueError(
                        "bundle setup record role_map keys")
                rec["role_map"] = TimeframeRoleMap(**rm).as_dict()
            if "r_net" in rec and "outcome" not in rec:
                # An R with no outcome behind it is fabricated.
                raise ValueError(
                    "bundle setup record r_net without outcome")
            if "outcome" in rec:
                out = plain_dict(rec["outcome"])
                if out is None or set(out) != {
                        "filled", "fill_price", "fill_ts", "exit",
                        "exit_price", "exit_ts", "r_net",
                        "bars_held"}:
                    raise ValueError(
                        "bundle setup record outcome keys")
                outcome = SimulatedOutcome(**out)
                rec["outcome"] = outcome.as_dict()
                if "r_net" in rec and rec["r_net"] != \
                        finite_number(outcome.r_net):
                    raise ValueError(
                        "bundle setup record r_net != outcome R")
                if outcome.filled and not (
                        geometry_keys
                        and "formed_ts" in rec
                        and "role_map" in rec):
                    # A filled outcome with no geometry /
                    # formation / clocks behind it cannot be
                    # checked — unverifiable R is refused.
                    raise ValueError(
                        "bundle setup record filled outcome "
                        "without geometry/formed_ts/role_map")
                if geometry_keys:
                    _rec_tf = plain_tf(
                        rec["role_map"]["entry_tf"]
                        if "role_map" in rec else None)
                    _rec_frame = frames.get(_rec_tf) \
                        if _rec_tf is not None else None
                    _outcome_coherence(
                        rec["direction"], rec["entry"],
                        rec["stop"],
                        sorted(rec.get("targets", []),
                               reverse=rec["direction"] < 0),
                        outcome,
                        formed_ts=rec.get("formed_ts"),
                        entry_tf=_rec_tf,
                        frame_index=_rec_frame.index
                        if isinstance(_rec_frame, pd.DataFrame)
                        else None)
            if geometry_keys:
                # One sample filed under two playbooks mints
                # two evaluated setups from one geometry
                # (intel8b aliased agreement); an epsilon
                # respelling of the prices is the same
                # geometry (intel9b).
                geo = (rec["direction"], rec["entry"],
                       rec["stop"],
                       tuple(rec.get("targets", [])),
                       rec.get("formed_ts"),
                       str(rec.get("role_map")))

                # Sub-tick respelling (entry +0.001) is the
                # same geometry stated twice, not a second
                # evaluated setup (reader12c).
                if any(g[0] == geo[0]
                       and abs(g[1] - geo[1]) <= 0.01
                       and abs(g[2] - geo[2]) <= 0.01
                       and len(g[3]) == len(geo[3])
                       and all(abs(a - b) <= 0.01 for a, b
                               in zip(g[3], geo[3],
                                      strict=True))
                       and g[4] == geo[4] and g[5] == geo[5]
                       for g in seen_geometry):
                    raise ValueError(
                        "bundle setup record aliased geometry")
                seen_geometry.append(geo)
                if fold_key(rec.get("setup_id") or "") \
                        == fold_key(setup_dict["setup_id"]) \
                        and rec.get("setup_id") is not None \
                        and (rec["direction"]
                             != setup_dict["direction"]
                             or round(rec["entry"], 6)
                             != round(setup_dict["entry"], 6)
                             or round(rec["stop"], 6)
                             != round(setup_dict["stop"], 6)
                             or [round(t, 6) for t in
                                 rec.get("targets", [])]
                             != [round(t, 6) for t in
                                 setup_dict["targets"]]):
                    raise ValueError(
                        "bundle setup record contradicts the "
                        "lead setup under its own id")
            if "page" in rec and plain_str(rec["page"]) != \
                    f"setup_{name}.html":
                raise ValueError("bundle setup record page")
            elif "page" in rec:
                rec["page"] = plain_str(rec["page"])
            clean_setups.append(rec)
        self.setups = clean_setups
        snap["setups"] = clean_setups
        out_dir = clean_text(self.out_dir, 4096, allow_empty=True)
        if out_dir is None:
            raise ValueError("bundle out_dir must be text")
        self.out_dir = out_dir
        snap["out_dir"] = out_dir
        return snap

    def run_record(self) -> dict:
        """The whole run, reproducible from data source + as_of.
        Serializes the validated snapshot only (intel7a)."""
        snap = self._validate()
        setup = snap["setup"]
        return {
            "symbol": snap["symbol"],
            "as_of": snap["as_of"].isoformat(),
            "feed_snapshot_id": snap["feed_snapshot_id"],
            "strategy_version": snap["strategy_version"],
            "timeframes": {
                tf: {
                    "structure": plain_str(st.structure),
                    "regime": plain_str(st.regime),
                    "atr": (round(finite_number(st.atr), 3)
                            if finite_number(st.atr) is not None
                            else None),
                    "last_close": finite_number(st.last_close),
                    "last_close_ts": to_utc(
                        st.last_close_ts).isoformat(),
                    "data_quality": plain_str(st.data_quality),
                    "n_bars": st.n_bars,
                    "source": plain_str(st.source),
                    "provenance": plain_str(st.provenance),
                } for tf, st in snap["states"].items()},
            "relationships": copy.deepcopy(snap["relationships"]),
            "setup": copy.deepcopy(setup),
            "signal": {
                "playbook": setup["playbook"],
                "direction": setup["direction"],
                "entry": setup["entry"],
                "stop": setup["stop"],
                "targets": list(setup["targets"]),
            },
            "thesis": dict(snap["thesis"]),
            "simulated_outcome": dict(snap["outcome"]),
            "charts": {tf: plain_str(spec.image_path)
                       for tf, spec in snap["charts"].items()},
            "setups": copy.deepcopy(snap["setups"]),
            "n_setups": len(snap["setups"]),
        }


def _find_qm_setup(m5_frame: pd.DataFrame, as_of: pd.Timestamp) -> Setup:
    """Find the genuine QM M5 opportunity: run the repo's own
    ``QMM5Playbook.candidates`` on the real closed M5 frame and take
    the touch nearest the as_of.  The setup is the playbook's own
    signal — entry/stop/targets are its geometry, not invented."""
    from goldenswing.playbooks.base import EngineContext
    from goldenswing.playbooks.qm_m5 import QMM5Playbook

    from .playbooks import role_map_for

    as_of = to_utc(as_of)
    # Closed M5 bars only: a forming/future touch is lookahead.
    m5_frame = closed_bars(m5_frame, "M5", as_of)
    if not len(m5_frame):
        raise ValueError("no closed M5 bars at or before as_of")
    pb = QMM5Playbook()
    ctx = EngineContext(df=m5_frame, states=[], years=1.0,
                        instrument="XAUUSD")
    cands = plain_list(pb.candidates(ctx))
    if not cands:
        raise ValueError("no QM M5 touch in the M5 frame")
    # Capture each candidate ONCE (playbook, index, signal):
    # a flipping candidate must not filter as one touch and
    # build the setup from another signal (intel7a TOCTOU),
    # and a candidate filed under another playbook is not
    # the QM touch.
    captured = []
    for cand in cands:
        if plain_str(getattr(cand, "playbook", None)) != "qm_m5":
            continue
        idx = exact_int(getattr(cand, "signal_index", None),
                        0, len(m5_frame) - 1)
        if idx is None or m5_frame.index[idx] > as_of:
            continue
        outcome = getattr(cand, "outcome", None)
        sig = getattr(outcome, "signal", None)
        if sig is None:
            continue
        captured.append((idx, sig))
    if not captured:
        raise ValueError("no QM M5 touch at or before as_of")
    # Latest touch at or before as_of.
    best_idx, sig = max(captured, key=lambda pair: pair[0])
    sig_idx = exact_int(getattr(sig, "index", None),
                        0, len(m5_frame) - 1)
    if sig_idx is None or sig_idx != best_idx:
        raise ValueError("QM signal index is not an exact bar index")
    touch_ts = m5_frame.index[sig_idx]
    if touch_ts > as_of:
        raise ValueError("QM touch after as_of (lookahead)")
    direction = exact_int(getattr(sig, "direction", None), -1, 1)
    if direction not in (1, -1):
        raise ValueError("QM signal direction malformed")
    sig_targets = plain_list(getattr(sig, "targets", None))
    if sig_targets is None:
        raise ValueError("QM signal targets must be a list")
    entry_ref = getattr(sig, "entry_ref", None)
    invalidation = getattr(sig, "invalidation", None)
    def _price(v):
        f = finite_number(v)
        if f is None:
            raise ValueError(f"QM signal price {v!r} not finite")
        return f
    # The bundle's established map, from the one source of truth
    # (intelligence.playbooks.role_map_for) — an equal copy of
    # the migration's qm_m5 map, so the two cannot drift.
    role_map = role_map_for("qm_m5")
    setup = Setup(
        setup_id=(f"qm_m5-{touch_ts.strftime('%Y%m%d-%H%M')}-"
                  f"{'long' if direction > 0 else 'short'}"),
        playbook="qm_m5", playbook_version=PLAYBOOK_VERSION,
        direction=direction, entry=_price(entry_ref),
        stop=_price(invalidation),
        targets=[_price(t) for t in sig_targets],
        role_map=role_map, formed_ts=touch_ts)
    setup.transition("formed", "QM touch confirmed on M5", touch_ts)
    setup.transition("refined", "M15 structural context checked", touch_ts)
    setup.transition("armed", "QM level touch + displacement present",
                     touch_ts)
    setup.transition("triggered", "price touched the QM level", touch_ts)
    setup.transition("candidate", "evaluated as a candidate", as_of)
    return setup


def _setup_overlays(setup: Setup) -> list[Overlay]:
    """One setup's overlays (entry/stop/target/touch) in data
    coordinates, sourced from the setup itself.  A setup with no
    targets carries no target overlay (the simulation then exits
    only on stop/expiry — see simulate.py)."""
    validate_setup(setup)
    _direction, entry, stop, targets = _validate_geometry(
        setup.direction, setup.entry, setup.stop, setup.targets)
    playbook = plain_str(setup.playbook)
    source = f"{playbook} setup geometry"
    ts = to_utc(setup.formed_ts)
    overlays = [
        Overlay(kind="entry", timestamp=ts, price=entry,
                label=f"entry {entry:.2f}", source=source),
        Overlay(kind="stop", timestamp=ts, price=stop,
                label=f"stop {stop:.2f}", source=source),
    ]
    if targets:
        overlays.append(Overlay(
            kind="target", timestamp=ts, price=targets[0],
            label=f"target {targets[0]:.2f}", source=source))
    # The bundle's established touch label is "QM touch" for qm_m5;
    # every other playbook names itself.
    touch_label = ("QM touch" if playbook == "qm_m5"
                   else f"{playbook} touch")
    overlays.append(Overlay(
        kind="touch", timestamp=ts, price=entry,
        label=touch_label,
        source=f"{playbook} candidates scan"))
    return overlays


def _setup_charts(symbol: str, setup: Setup, as_of: pd.Timestamp,
                  frames: dict[str, pd.DataFrame],
                  states: dict) -> dict[str, object]:
    """One setup's nine chart specs, with the zone-vs-line rule:
    three price-axis labels need ~10% of the pane height to sit
    without colliding.  When the setup's span (target - stop) is
    under 10% of a chart's visible price range, the three lines
    would cram into a few pixels — so the setup is drawn as ONE
    shaded zone (stop..target) instead.  On a tight chart the three
    separate lines are the honest view.  Setup overlays are drawn
    only on a chart whose visible range contains them."""
    as_of = to_utc(as_of)
    frames = plain_dict(frames)
    states = plain_dict(states)
    if frames is None or states is None:
        raise ValueError("setup charts need frames/states dicts")
    missing = [tf for tf in SLICE_TFS
               if tf not in frames or tf not in states]
    if missing:
        raise ValueError(f"setup charts missing timeframes {missing}")
    setup_overlays = _setup_overlays(setup)
    setup_dict = setup.as_dict()
    _direction, _entry, setup_stop, targets = _validate_geometry(
        setup_dict["direction"], setup_dict["entry"],
        setup_dict["stop"], setup_dict["targets"])
    # Span is direction-free: the distance between stop and target.
    setup_span = (abs(targets[0] - setup_stop) if targets else None)
    charts = {}
    for tf in SLICE_TFS:
        if not isinstance(states[tf], TimeframeState):
            raise ValueError(f"setup charts state {tf} is not a state")  # noqa: TRY004
        # Clean capture: a forged/flipping state is refused,
        # never charted under a sanitized label (intel7a).
        clean_state = _clean_state(states[tf])
        if plain_tf(clean_state.timeframe) != tf \
                or to_utc(clean_state.as_of) != as_of:
            raise ValueError(f"setup charts state {tf} mismatched")
        # One closed-bar snapshot for keep-range AND spec: a
        # flipping frame cannot keep overlays from one data
        # set and chart another (intel7a aliasing).  Keep-range
        # from CLOSED bars only: the tail used to read future
        # bars and keep overlays the closed chart could not
        # contain (lookahead in the keep decision).
        frame_snap = closed_bars(frames.get(tf), tf, as_of)
        view = frame_snap.tail(60)
        lo = float(view["low"].min()) if len(view) else 0.0
        hi = float(view["high"].max()) if len(view) else 0.0
        keep = [ov for ov in setup_overlays
                if lo - 1.0 <= ov.price <= hi + 1.0]
        lines = [ov for ov in keep
                 if ov.kind in ("entry", "stop", "target")]
        if (len(lines) == 3 and setup_span is not None
                and hi > lo and setup_span / (hi - lo) < ZONE_THRESHOLD):
            keep = [ov for ov in keep
                    if ov.kind not in ("entry", "stop", "target",
                                       "touch")]
            # The zone's bounds are ordered low..high: for a long
            # that is stop..target, for a short target..stop.
            z_lo = min(setup_stop, targets[0])
            z_hi = max(setup_stop, targets[0])
            keep.append(Overlay(
                kind="zone",
                timestamp=to_utc(setup_dict["formed_ts"]),
                price=z_lo, price_end=z_hi,
                label=(f"{setup_dict['role_map']['entry_tf']} "
                       f"setup zone {z_lo:.2f}-{z_hi:.2f}"),
                source=f"{setup_dict['playbook']} setup geometry"))
        charts[tf] = build_chart_spec(
            symbol, tf, as_of, frame_snap, clean_state,
            overlays=keep)
    return charts


def _setup_thesis(setup: Setup, states: dict,
                  thesis_text: str | None = None) -> Thesis:
    """One setup's thesis annotation.  ``thesis_text`` is the
    candidate's own thesis (the playbook's reasoning, verbatim) when
    the evaluation carried one; otherwise the formed line names the
    playbook, its formation clock, and its level from the setup's
    own facts — never invented."""
    validate_setup(setup)
    setup_dict = setup.as_dict()
    if thesis_text is not None:
        thesis_text = safe_text(thesis_text, 4000,
                                allow_empty=True, multiline=True)
        if thesis_text is None:
            raise ValueError("thesis_text must be bounded text")
    states = plain_dict(states)
    if states is None:
        raise ValueError("setup thesis needs a states dict")
    need = ("D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3")
    missing = [tf for tf in need
               if not isinstance(states.get(tf), TimeframeState)]
    if missing:
        raise ValueError(f"setup thesis missing states {missing}")
    # Clean captures: forged structure/regime text must not
    # embed in the thesis as market fact (intel7a).
    clean = {tf: _clean_state(states[tf]) for tf in need}
    for tf in need:
        if plain_tf(clean[tf].timeframe) != tf:
            raise ValueError(f"setup thesis state {tf} mismatched")
    d1, h4, h2, h1, m30, m15, m5, m3 = (clean[tf] for tf in need)
    formed = thesis_text or (
        f"{setup_dict['playbook']} pattern formed on "
        f"{setup_dict['role_map']['formation_tf']}: "
        f"entry {setup_dict['entry']:.2f}, "
        f"touch at {to_utc(setup_dict['formed_ts']).strftime('%H:%M')} UTC")
    return Thesis(
        formed=formed,
        triggered=(f"Price reached the {setup_dict['playbook']} level "
                   f"{setup_dict['entry']:.2f} on "
                   f"{setup_dict['role_map']['entry_tf']} at "
                   f"{to_utc(setup_dict['formed_ts'])}"),
        confirms=(f"D1 {plain_str(d1.structure)}/{plain_str(d1.regime)} context; H4 "
                  f"{plain_str(h4.structure)}/{plain_str(h4.regime)}; H2 {plain_str(h2.structure)}/"
                  f"{plain_str(h2.regime)}; H1 {plain_str(h1.structure)}/{plain_str(h1.regime)}; M30 "
                  f"{plain_str(m30.structure)}/{plain_str(m30.regime)}; M15 {plain_str(m15.structure)}/"
                  f"{plain_str(m15.regime)}; M5 {plain_str(m5.structure)}/{plain_str(m5.regime)}; M3 "
                  f"{plain_str(m3.structure)}/{plain_str(m3.regime)}"),
        invalidates=(f"A close through the stop {setup_dict['stop']:.2f} "
                     f"invalidates the thesis; the setup expires if "
                     f"the entry is not reached within the expected "
                     f"horizon ({setup_dict['role_map']['expected_horizon']})"))


def _forward_hours(entry_tf: str) -> float:
    """Forward replay window for one setup: 96 entry bars (the
    simulation's max_bars), at least 8 hours.  An 8h window cannot
    observe a D1/H4 setup's exit, so the window scales with the
    entry clock instead of a flat 8h."""
    entry_tf = plain_tf(entry_tf)
    if entry_tf is None:
        raise ValueError(f"unknown entry timeframe {entry_tf!r}")
    return max(8.0, TF_MINUTES[entry_tf] * 96 / 60.0)


def _simulate_and_walk(setup: Setup, as_of: pd.Timestamp,
                       frames: dict[str, pd.DataFrame],
                       m1_dir=None) -> SimulatedOutcome:
    """Simulate one setup and walk its lifecycle through the
    outcome.  The forward replay (bars after as_of) is loaded
    separately so the decision never reads it — only the outcome
    tracking does."""
    from .data import load_forward
    as_of = to_utc(as_of)
    entry_tf = plain_tf(setup.role_map.entry_tf)
    forward = load_forward(
        as_of, entry_tf, hours=_forward_hours(entry_tf),
        m1_dir=m1_dir)
    raw_outcome = simulate_setup(setup, as_of, frames,
                                 forward=forward)
    # Clean capture once: the lifecycle walks the validated
    # outcome, never flipping fields (intel7a).
    outcome = SimulatedOutcome(**{
        k: getattr(raw_outcome, k) for k in (
            "filled", "fill_price", "fill_ts", "exit",
            "exit_price", "exit_ts", "r_net", "bars_held")})
    setup.transition("approved", "candidate approved for simulation",
                     as_of)
    setup.transition("order_pending", "simulated order placed", as_of)
    if outcome.filled:
        setup.transition("filled", f"simulated fill at {outcome.fill_price}",
                         outcome.fill_ts)
        setup.transition("managed", "simulated management", outcome.fill_ts)
        # An expiry the data never reached has exit_ts None;
        # its lifecycle stamp is never BEFORE the fill (a
        # forward fill expires after it filled, not at the
        # decision instant — intel7a lookahead stamp).
        exit_ts = outcome.exit_ts or max(as_of, outcome.fill_ts)
        if outcome.exit == "target":
            setup.transition("closed", f"target hit at {outcome.exit_price}",
                             exit_ts)
        elif outcome.exit == "stop":
            setup.transition("invalidated",
                             f"stop hit at {outcome.exit_price}",
                             exit_ts)
        else:
            setup.transition("expired", "horizon expired", exit_ts)
    else:
        setup.transition("expired", "entry never reached", as_of)
    return outcome


def _build_setup_bundle(symbol: str, as_of: pd.Timestamp,
                        frames: dict[str, pd.DataFrame], states: dict,
                        relationships, setup: Setup, thesis: Thesis,
                        feed_id: str, strategy_version: str,
                        m1_dir=None) -> Bundle:
    """One setup's bundle page: nine charts with the setup's own
    overlays, deterministic visual QA (which must pass before the
    page is trusted), then simulated execution + lifecycle."""
    charts = _setup_charts(symbol, setup, as_of, frames, states)
    bundle = Bundle(
        symbol=symbol, as_of=as_of, feed_snapshot_id=feed_id,
        charts=charts, thesis=thesis, role_map=setup.role_map,
        strategy_version=strategy_version, setup=setup,
        relationships=relationships, states=states, frames=frames,
        outcome=SimulatedOutcome(filled=False, fill_price=None,
                                  fill_ts=None, exit="expired",
                                  exit_price=None, exit_ts=None,
                                  r_net=None))
    qa = visual_qa(bundle)
    if not qa.passed:
        raise ValueError(
            f"visual QA failed for {plain_str(setup.playbook)}: {qa.failures}")
    bundle.outcome = _simulate_and_walk(
        bundle.setup, as_of, frames, m1_dir)
    bundle._validate()
    return bundle


def _esc(v) -> str:
    if v is None:
        text = ""
    elif isinstance(v, str):
        text = plain_str(v)[:2000]
    elif hasattr(v, "isoformat") and hasattr(v, "tzinfo"):
        try:
            text = to_utc(v).isoformat()
        except ValueError:
            text = ""
    elif isinstance(v, bool) or not isinstance(v, (int, float)):
        text = ""
    else:
        f = finite_number(v)
        text = f"{f:g}" if f is not None else ""
    return _html.escape(redact_secrets(text), quote=True)


def _fmt(v) -> str:
    f = finite_number(v)
    return f"{f:.2f}" if f is not None else "n/a"


def _canonical_out_dir(value, what: str = "out_dir") -> Path:
    """A plain output directory path with no symlinked
    component: publishing through a symlink writes the bundle
    into the link target's tree (intel6a write-through)."""
    if not isinstance(value, (str, Path)):
        raise ValueError(  # noqa: TRY004 - named refusal
            f"{what} must be a path: {value!r}")
    # Underlying path only: a Path subclass whose __fspath__
    # claims another directory is checked AND used as the
    # path it actually stores (intel7a stored-vs-claimed).
    raw = plain_str(value) if isinstance(value, str) \
        else plain_str(Path.__fspath__(value))
    if raw is None or not raw or "\x00" in raw:
        raise ValueError(f"{what} must be a path: {value!r}")
    out = Path(raw)
    probe = out.absolute()
    while True:
        if probe.is_symlink():
            raise ValueError(
                f"{what} {out} has a symlinked component; "
                "refusing to follow it")
        if probe.parent == probe:
            break
        probe = probe.parent
    return out


def _render_index(out_dir: Path, bundle: Bundle, results: dict,
                  setup_records: list[dict]) -> str:
    """The bundle index: every evaluated setup with its outcome and
    a link to its page, plus the playbooks that found no signal (or
    errored/blocked) with their reasons — the complete migration
    record for this as_of, not just the setups.  Every interpolated
    value is escaped (symbol/playbook/reason/page are data, never
    markup); junk records render as n/a, never crash."""
    from .charts import _CSS
    out_dir = _canonical_out_dir(out_dir)
    records = plain_list(setup_records) or []
    rows = []
    for raw_rec in records:
        rec = plain_dict(raw_rec)
        if rec is None:
            continue
        out = plain_dict(rec.get("outcome")) or {}
        r = finite_number(out.get("r_net"))
        if r is not None and abs(r) > 1000:
            r = None
        r_txt = f"{r:+.2f}R" if r is not None else "—"
        # Only a bundle setup page is a link: a forged
        # javascript:/traversal page renders as no link.
        page = plain_str(rec.get("page"))
        playbook = plain_str(rec.get("playbook"))
        if page is None or playbook is None or page != \
                f"setup_{playbook}.html" or not re.fullmatch(
                    r"[A-Za-z0-9_.-]+", playbook) \
                or ".." in playbook:
            page = ""
        targets = plain_list(rec.get("targets"))
        target_text = ", ".join(
            _fmt(t) for t in targets) if targets else "—"
        direction = exact_int(rec.get("direction"), -1, 1)
        rows.append(
            f'<tr><td><a href="{_esc(page)}">'
            f'{_esc(rec.get("playbook", ""))}</a></td>'
            f'<td>{"LONG" if direction == 1 else "SHORT" if direction == -1 else "n/a"}</td>'
            f'<td>{_fmt(rec.get("entry"))}</td>'
            f'<td>{_fmt(rec.get("stop"))}</td>'
            f'<td>{target_text}</td>'
            f'<td>{_esc(rec.get("formed_ts", ""))}</td>'
            f'<td>{"filled" if out.get("filled") is True else "not filled"}'
            f' · {_esc(out.get("exit", ""))} · {r_txt}</td></tr>')
    other = []
    plain_results = plain_dict(results)
    if plain_results is not None:
        for name in sorted(plain_results,
                           key=lambda n: plain_str(n) or ""):
            r = plain_results[name]
            status = plain_str(getattr(r, "status", None))
            if status == "evaluated":
                continue
            other.append(
                f'<tr><td>{_esc(name)}</td><td>{_esc(status)}</td>'
                f'<td>{_esc(getattr(r, "reason", ""))}</td></tr>')
    symbol = getattr(bundle, "symbol", "")
    rel = getattr(bundle, "relationships", None)
    lead = getattr(getattr(bundle, "setup", None), "playbook", "")
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing signal bundle — {_esc(symbol)} as of {_esc(getattr(bundle, 'as_of', ''))} — all setups</title>
<style>{_CSS}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #2a2e39; padding: 6px 8px; text-align: left; }}
th {{ background: #1e222d; color: #fff; }}
a {{ color: #2962ff; }}
</style>
</head>
<body>
<div class="page">
<h1>GoldenSwing signal bundle — {_esc(symbol)} — all setups</h1>
<p class="sub">Decision instant {_esc(getattr(bundle, 'as_of', ''))} (UTC) &middot; feed snapshot
<code>{_esc(getattr(bundle, 'feed_snapshot_id', ''))}</code> &middot; lead setup
<a href="bundle.html">{_esc(lead)}</a> &middot;
{len(rows)} evaluated setups charted and simulated</p>
<div class="meta"><b>How the timeframes relate:</b><br>
{_esc(getattr(rel, 'plain_language', ''))}</div>
<h2>Evaluated setups</h2>
<table>
<tr><th>Playbook</th><th>Dir</th><th>Entry</th><th>Stop</th>
<th>Targets</th><th>Formed (UTC)</th><th>Simulated outcome</th></tr>
{''.join(rows)}
</table>
<h2>No signal / blocked / error</h2>
<table>
<tr><th>Playbook</th><th>Status</th><th>Reason</th></tr>
{''.join(other)}
</table>
<p class="note">Every setup page carries the same nine charts with the
same zone-vs-line rule and the same ENTRY/STOP/TARGET labels, and
the same simulated execution. Times in UTC.</p>
</div>
</body>
</html>
"""
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            f"index out_dir {out_dir} unusable: {exc}") from exc
    # Re-check after creation: a component swapped for a
    # symlink during rendering is refused before the write.
    out_dir = _canonical_out_dir(out_dir)
    if not out_dir.is_dir():
        raise ValueError(f"index out_dir {out_dir} not a directory")
    path = out_dir / "index.html"
    # Never write through a planted symlink/hardlink/FIFO:
    # atomic replace of the directory entry itself, and a
    # symlink target refused by name (intel6a).
    if path.is_symlink():
        raise ValueError(
            f"index target {path} is a symlink; refusing")
    if path.exists() and not path.is_file():
        raise ValueError(f"index target {path} not a regular file")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out_dir), prefix=".index.html.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(html)
        if path.is_symlink():
            raise ValueError(
                f"index target {path} is a symlink; refusing")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(path)


def build_bundle(symbol: str, as_of: pd.Timestamp,
                 frames: dict[str, pd.DataFrame],
                 out_dir: str | Path | None = None,
                 m1_dir: str | Path | None = None,
                 results: dict | None = None) -> Bundle:
    """Build the full slice bundle end to end on the given frames.

    ``results`` is the ``evaluate_all`` record for this as_of: when
    given, every evaluated setup gets its own charted + simulated
    page (``setup_<playbook>.html``) and an ``index.html`` listing
    them; when None, only the lead QM M5 bundle is built, as before.
    """
    as_of = to_utc(as_of)
    symbol = clean_text(symbol, 64)
    if symbol is None or not symbol.strip():
        raise ValueError(f"symbol must be non-empty text: {symbol!r}")
    frames = plain_dict(frames)
    if frames is None:
        raise ValueError("bundle frames must be a dict of "
                         "timeframe frames")
    missing = [tf for tf in SLICE_TFS
               if not isinstance(frames.get(tf), pd.DataFrame)]
    if missing:
        raise ValueError(f"bundle frames missing/invalid {missing}")
    # One plain snapshot of the nine frames for states /
    # charts / simulation / record: caller mutation or a
    # flipping DataFrame subclass cannot make the state read
    # one data set and the outcome another (intel7a aliasing).
    if len({id(frames[tf]) for tf in SLICE_TFS}) != len(SLICE_TFS):
        raise ValueError(
            "bundle frames aliased: one frame object filed "
            "under two timeframes is one sample")
    frames = {**frames, **{
        tf: pd.DataFrame(frames[tf].copy(deep=True))
        for tf in SLICE_TFS}}
    if results is not None:
        results = plain_dict(results)
        if results is None:
            raise ValueError("bundle results must be a dict or None")
    out_dir = _canonical_out_dir(
        out_dir if out_dir is not None
        else Path.cwd() / "slice_bundle")
    if m1_dir is not None:
        if not isinstance(m1_dir, (str, Path)):
            raise ValueError(f"m1_dir must be a path: {m1_dir!r}")
        raw_m1 = plain_str(m1_dir) if isinstance(m1_dir, str) \
            else plain_str(Path.__fspath__(m1_dir))
        if raw_m1 is None or not raw_m1 or "\x00" in raw_m1:
            raise ValueError(f"m1_dir must be a path: {m1_dir!r}")
        m1_dir = Path(raw_m1)
    # Validate the results record BEFORE any file is written:
    # a result filed under another playbook's name, an
    # evaluated result with no/terminal setup, or a junk
    # thesis is refused here — never discovered halfway
    # through rendering, leaving a partial bundle behind.
    evaluated = []
    index_results = {}
    if results is not None:
        for name in sorted(results,
                           key=lambda n: plain_str(n) or ""):
            r = results[name]
            # Capture status/reason once for the index: a
            # flipping result cannot validate as one status
            # and render as another (intel7a TOCTOU).
            status = plain_str(getattr(r, "status", None))
            reason = safe_text(getattr(r, "reason", ""), 4000,
                               allow_empty=True, multiline=True)
            index_results[plain_str(name) or ""] = SimpleNamespace(
                status=status, reason=reason or "")
            if status != "evaluated":
                continue
            if not isinstance(name, str) or not re.fullmatch(
                    r"[A-Za-z0-9_.-]+", plain_str(name)) \
                    or ".." in plain_str(name):
                raise ValueError(f"unsafe setup page name {name!r}")
            name = plain_str(name)
            setup_r = getattr(r, "setup", None)
            if setup_r is None:
                raise ValueError(
                    f"evaluated result {name} carries no setup")
            validate_setup(setup_r)
            # Capture the setup + thesis NOW, validated as
            # captured: later flips of the result object
            # cannot swap in another playbook's setup.
            setup_copy = copy.deepcopy(setup_r)
            validate_setup(setup_copy)
            setup_dict_r = setup_copy.as_dict()
            if setup_dict_r["playbook"] != name:
                raise ValueError(
                    f"result filed as {name!r} carries a "
                    f"{setup_dict_r['playbook']!r} setup")
            if setup_dict_r["state"] != "candidate":
                raise ValueError(
                    f"evaluated result {name} setup is "
                    f"{setup_dict_r['state']}, not a candidate")
            if to_utc(setup_dict_r["formed_ts"]) > as_of:
                raise ValueError(
                    f"evaluated result {name} formed after "
                    "as_of (lookahead)")
            thesis_r = safe_text(getattr(r, "thesis", ""), 4000,
                                 allow_empty=True,
                                 multiline=True)
            if thesis_r is None:
                raise ValueError(
                    f"result thesis for {name} not bounded text")
            evaluated.append((name, setup_copy, thesis_r))

    states = {tf: get_timeframe_snapshot(symbol, tf, as_of, frames)
              for tf in SLICE_TFS}
    relationships = explain_relationships(states)
    setup = _find_qm_setup(frames["M5"], as_of)

    # Thesis annotation (what formed / triggered / confirms / invalidates).
    d1, h4, h2, h1, m30, m15, m5, m3 = (
        states["D1"], states["H4"], states["H2"], states["H1"],
        states["M30"], states["M15"], states["M5"], states["M3"])
    setup_dict = setup.as_dict()
    thesis = Thesis(
        formed=(f"QM pattern on M5: head, neckline break, retracement "
                f"to the QM level {setup_dict['entry']:.2f}, touch at "
                f"{to_utc(setup_dict['formed_ts']).strftime('%H:%M')} UTC"),
        triggered=(f"Price touched the QM level {setup_dict['entry']:.2f} on "
                   f"M5 at {to_utc(setup_dict['formed_ts'])}; "
                   f"displacement through the neckline preceded it"),
        confirms=(f"D1 {plain_str(d1.structure)}/{plain_str(d1.regime)} context; H4 "
                  f"{plain_str(h4.structure)}/{plain_str(h4.regime)}; H2 {plain_str(h2.structure)}/"
                  f"{plain_str(h2.regime)}; H1 {plain_str(h1.structure)}/{plain_str(h1.regime)}; M30 "
                  f"{plain_str(m30.structure)}/{plain_str(m30.regime)}; M15 {plain_str(m15.structure)}/"
                  f"{plain_str(m15.regime)}; M5 {plain_str(m5.structure)}/{plain_str(m5.regime)}; M3 "
                  f"{plain_str(m3.structure)}/{plain_str(m3.regime)}"),
        invalidates=(f"A close through the stop {setup_dict['stop']:.2f} "
                     f"invalidates the thesis; the setup expires if "
                     f"the entry is not reached within the expected "
                     f"horizon ({setup_dict['role_map']['expected_horizon']})"))

    charts = _setup_charts(symbol, setup, as_of, frames, states)

    bundle = Bundle(
        symbol=symbol, as_of=as_of,
        feed_snapshot_id=feed_snapshot_id(as_of),
        charts=charts, thesis=thesis, role_map=setup.role_map,
        strategy_version=PLAYBOOK_VERSION, setup=setup,
        relationships=relationships, states=states, frames=frames,
        outcome=SimulatedOutcome(filled=False, fill_price=None,
                                  fill_ts=None, exit="expired",
                                  exit_price=None, exit_ts=None,
                                  r_net=None),
        out_dir=str(out_dir))
    # Deterministic visual QA must pass before the bundle is trusted.
    qa = visual_qa(bundle)
    if not qa.passed:
        raise ValueError(f"visual QA failed: {qa.failures}")

    # Simulated execution, then the lifecycle follows the outcome.
    bundle.outcome = _simulate_and_walk(
        bundle.setup, as_of, frames, m1_dir)

    # Every evaluated setup gets its own charted + simulated
    # bundle (computed fully before anything is written).
    setup_bundles = []
    setup_records: list[dict] = []
    for name, setup_copy, thesis_r in evaluated:
        # The captured copy: caller's results stay pristine
        # and the bundle is rebuildable from the same record.
        s = setup_copy
        sb = _build_setup_bundle(
            symbol, as_of, frames, states, relationships, s,
            _setup_thesis(s, states, thesis_r or None),
            bundle.feed_snapshot_id,
            s.as_dict()["playbook_version"], m1_dir)
        setup_bundles.append((name, sb))
        walked = sb.setup.as_dict()
        if walked["playbook"] != name:
            raise ValueError(
                f"evaluated setup {name} walked as "
                f"{walked['playbook']!r}")
        setup_records.append({
            "playbook": name,
            "setup_id": walked["setup_id"],
            "direction": walked["direction"],
            "entry": walked["entry"],
            "stop": walked["stop"],
            "targets": list(walked["targets"]),
            "formed_ts": walked["formed_ts"],
            "role_map": walked["role_map"],
            "outcome": sb.outcome.as_dict(),
            "page": f"setup_{name}.html"})
    bundle.setups = setup_records
    bundle._validate()

    # Publish atomically-ish: render everything into a staging
    # directory and move it into out_dir only when the whole
    # bundle succeeded.  A failure anywhere above leaves
    # out_dir exactly as it was — no partial chart pages.
    parent = out_dir.parent if str(out_dir.parent) else Path.cwd()
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            f"bundle out_dir parent {parent} unusable: {exc}"
        ) from exc
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"bundle out_dir {out_dir} not a directory")
    # Preflight publish targets BEFORE rendering/publishing: a
    # directory (or other non-file) squatting on a bundle
    # filename must not half-publish the bundle (intel6a).
    publish_names = (
        [f"chart_{tf.lower()}.html" for tf in SLICE_TFS]
        + [f"setup_{name}.html" for name, _sb in setup_bundles]
        + (["index.html"] if results is not None else [])
        + ["run_record.json", "bundle.json", "bundle.html",
           "lightweight-charts.standalone.production.js"])
    for fname in publish_names:
        dest = out_dir / fname
        if dest.is_symlink():
            raise ValueError(
                f"bundle publish target {dest} is a symlink; "
                "refusing to publish over it")
        if dest.exists() and not dest.is_file():
            raise ValueError(
                f"bundle publish target {dest} is not a "
                "regular file")
    stage = Path(tempfile.mkdtemp(
        prefix=".bundle-stage-", dir=str(parent)))
    try:
        for tf in SLICE_TFS:
            render_chart_html(
                bundle.charts[tf],
                str(stage / f"chart_{tf.lower()}.html"),
                symbol=symbol)
            # The record names the published path, not staging.
            bundle.charts[tf].image_path = str(
                out_dir / f"chart_{tf.lower()}.html")
        for name, sb in setup_bundles:
            render_bundle_page(sb, str(stage / f"setup_{name}.html"))
        if results is not None:
            _render_index(stage, bundle, index_results,
                          setup_records)
        record = bundle.run_record()

        def _write_stage(fname, text):
            # Exclusive create: a symlink planted in staging
            # during rendering is never written through.
            fd = os.open(stage / fname,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                         0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)

        _write_stage(
            "run_record.json",
            dumps_strict(record, indent=2, sort_keys=True))
        _write_stage(
            "bundle.json",
            dumps_strict({
                "symbol": symbol,
                "as_of": to_utc(as_of).isoformat(),
                "feed_snapshot_id": bundle.feed_snapshot_id,
                "strategy_version": PLAYBOOK_VERSION,
                "thesis": bundle.thesis.as_dict(),
                "role_map": bundle.setup.role_map.as_dict(),
                "charts": {tf: spec.as_dict() for tf, spec
                           in bundle.charts.items()},
            }, indent=2, sort_keys=True))
        copy_library(stage)
        render_bundle_page(bundle, str(stage / "bundle.html"))
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValueError(
                f"bundle out_dir {out_dir} unusable: {exc}"
            ) from exc
        # Re-check the whole path after rendering: a
        # component swapped for a symlink mid-render, or a
        # staged entry swapped for a symlink/non-file, is
        # refused before anything publishes (intel7a).
        out_dir = _canonical_out_dir(out_dir)
        if stage.is_symlink() or not stage.is_dir():
            raise ValueError("bundle staging dir changed; refusing")
        staged = sorted(stage.iterdir())
        for path in staged:
            if path.is_symlink() or not path.is_file():
                raise ValueError(
                    f"bundle staged entry {path} is not a "
                    "regular file; refusing")
            dest = out_dir / path.name
            if dest.is_symlink() or (dest.exists()
                                     and not dest.is_file()):
                raise ValueError(
                    f"bundle publish target {dest} changed "
                    "during render; refusing")
        for path in staged:
            os.replace(path, out_dir / path.name)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return bundle
