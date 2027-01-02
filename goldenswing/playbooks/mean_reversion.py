"""Mean reversion family (MarketSituation Pass 7d,
SPEC §6.4) — the two hypotheses of the extension:

- ``mean_reversion_extension_fade``: price extended a
  stated ATR multiple beyond the anchored developing
  value and the extension STALLED (value stopped
  migrating after it, momentum at the extreme decaying
  or absorbed, closes no longer progressing) → entry
  on the trigger clock's structure turn back toward
  value; targets the POC, then the opposite value
  edge (the rotation, staged); stop beyond the
  extension extreme.
- ``mean_reversion_failed_continuation``: the mirror
  the SPEC registers in this family so the bookkeeping
  lives in one place — a continuation thesis (any
  family's) whose structure DIED at extension: the
  formation close through the extension's defended
  swing.  Entry at the first trigger close after the
  break, while the fade still has room to value; same
  staged targets; same stop beyond the extreme.  The
  two hypotheses are temporally disjoint by
  construction: the fade's turn hunt ends where the
  break begins (a stalled episode that breaks hands
  its ground to the mirror), so they can never
  double-fire on one episode.

THE REGIME GATE is this family's honesty, stated in
SPEC §6.4 as an exclusion: the family does NOT fade a
clean trend.  The gate reads the formation TF's
structure phase (the situation's, when a snapshot is
threaded; the formation frame's own bedrock read on
the research path — source stated on every record):

- phase clean_trend / breakout → REFUSED, unless the
  episode is the named post-exhaustion state: stalled
  with momentum ABSORBED and >= POST_EXHAUSTION_MIN_
  BARS without close progress — then the gate passes
  and names the override (a blow-off top whose
  follow-through the market itself absorbed is not
  "a clean trend" any more; the reads say so);
- any other phase (range / compression / choppy /
  reversal / unclear / transition) → rotational
  ground, the gate passes on the stall's own
  evidence;
- a BROKE episode passes on the break itself: the
  continuation claim died on its own timeframe,
  which is the fact the gate exists to wait for.

A refusal is a journaled fact, not a silent absence:
the family's arm stream carries a ``regime_refused``
record with the gate's reason (Pass 9 grades what
this family refused and why).

Divergence (SPEC §6.4 names it an input) rides as a WEIGHED
VERDICT on the signal: the situation's per-TF momentum read
when a snapshot is threaded, else the formation frame's own
read at the decision bar via the situation's own
``build_tf_state`` (the same function the situation engine
runs — never a re-derivation inside the detector).  The
verdict is for / against / none / absent against the fade
direction, from the RSI family's own semantics (regular =
reversal, hidden = continuation; the direction field is the
read's implied direction).  Whether the verdict refuses a
signal is decided by the family's measured hit-rate (the
REVERSION lane record's pre-registered adoption rules), never
by an invented threshold — until measured it is evidence on
the signal, weighed only where the measurement supports it.

Absorption is UNMEASURABLE on MT5 tick volume (audit gap 8
root cause: it needs resting + traded volume at a level and
tick volume has neither) and is labeled so on every signal —
never faked.  The stall trio stays the entry evidence:
exhaustion evidence, not absorption at a level.

The management clock is PER INSTANCE (audit §4(e)): an M5
instance is managed on its trigger clock (M5) — the scalp
profile's numbers are trigger bars and the turn window's own
scale is 24 M5 bars — while an M15 instance keeps the
formation clock (H1), whose closes its thesis terms name.
The declaration drives the resolved profile through
``management_block_for`` (validity 24 M5 bars / stall 12 M5
bars for the scalp instance), so it is a clock fix, not a
rename.

The measurement core is ``live/mean_reversion.py``
over ``live/developing_value.py`` (the shared §6.3
extension — value is a TICK-VOLUME profile, named on
every record, never dressed as traded volume) and
``live/trend_momentum.py``'s momentum read.

The reference is selectable exactly like the exit arm
(round-5 fade prior-day VA lane): ``reference_mode=
"developing_anchor"`` (the control — the anchored
developing state) or ``"prior_day"`` (the prior trading
day's completed value area, fixed all day, known at day
start — round 4 measured the anchored reference's
MIN_BARS delay as the family's big scarcity lever, and
the round-5 A/B earned prior-day the default live read
under the lane record's pre-registered rule).  Only the reference swaps;
extension multiple, stall trio, defended swing, targets,
stop and gate are unchanged.  ``candidates(...,
reference_mode=...)`` selects the arm for measurement;
live_signal / pending_state read
``default_reference_mode``, which flips only under the
lane record's pre-registered adoption rule.

The runner threads three facts in per scan, in the
``set_h4_frame`` idiom:

- ``set_formation(frame, tf)`` — the formation clock
  (H1) and its frame (the scan itself runs on the
  TRIGGER clock: the turn and the first post-break
  read are trigger-clock events);
- ``set_formation_tf(tf)`` — the scan's own clock,
  which for this family IS its trigger clock (M15
  intraday / M5 scalp): the instance's horizon
  follows it;
- ``set_situation`` — the current MarketSituation
  snapshot.

``live = True``: the family's candidates are live on demo —
the scheduled route governs by declaration since the
owner's 2026-11-25 order (everything goes live directly;
the promotion evaluation is measurement only now, and the
separate owner decision this flag waited for is that
order).
"""
from __future__ import annotations

import functools
import math

import numpy as np

from ..backtest.harness import ExitConfig, simulate_signal_v2
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live import mean_reversion as _mr
from ..live import multitf
from ..live import situation as _situation
from ..live import trend_momentum as _tm
from ..live.regime import classify_regime
from ..live.shared_mechanisms import (
    assess_r_floor,
    declare_ladder,
)
from .base import Candidate, EngineContext, Playbook, _plain_copy
from .signal_sanity import signal_sane
from .sweep_reversal import secret_text_r12, strict_band_ok

FAMILY = "mean_reversion"

FORMATION_TF = "H1"
TRIGGER_TFS = ("M15", "M5")

#: The failed continuation's HTF clock (audit §5(c)): one step
#: above formation — the regime read that can refuse a break
#: dying inside a larger clean trend.  D1 stays context-only
#: (the §G precedent: D1 never vetoes).
HTF_TF = "H4"

#: Expected hold, in management-clock bars (the hold policy's
#: expectation): one validity window of the instance's profile
#: — trend 8 H1 bars -> 16 (M15 instance), scalp 12 trigger
#: bars -> 24 (M5 instance).  Derived from the profile table
#: (two progress windows), not invented.
EXPECTED_HOLD_BARS: dict[str, int] = {"M15": 16, "M5": 24}

#: Absorption, labeled unmeasurable on every signal (audit gap
#: 8 root cause): absorption needs resting + traded volume at
#: a level; MT5 tick volume has neither.  The stall trio is
#: exhaustion evidence, not absorption at a level; real order
#: flow lives on GC (COMEX/CME) and is paid data.
ABSORPTION_READ: dict = {
    "measured": False,
    "basis": "tick_volume",
    "reason": (
        "absorption is unmeasurable on MT5 tick volume: it "
        "needs resting + traded volume at a level and tick "
        "volume has neither (audit gap 8 root cause) — the "
        "stall trio is exhaustion evidence, not absorption "
        "at a level; real order flow lives on GC (COMEX/CME) "
        "and is paid data"),
}

#: Bedrock structure phases that count as trend-phased
#: (live/relationships.py's TREND_PHASES — one
#: vocabulary for the situation and the families).
TREND_PHASES = frozenset({"clean_trend", "breakout"})

#: Arm phase the runner journals when a stalled
#: episode's fade is refused by the regime gate (the
#: refusal record — see the module docstring).
PHASE_REGIME_REFUSED = "regime_refused"


def _ts(frame, k):
    try:
        return str(frame.index[k])
    except Exception:
        return None


#: Exact scalar types (round10): a lying int/float subclass,
#: Decimal/text/bytes dress or bool fabricated direction 2 and
#: prices nobody measured through float()/isinstance coercion.
_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _exact_dir(value) -> int | None:
    """Exactly +/-1 (bool / float / string refused)."""
    if type(value) not in _EXACT_INTS:
        return None
    out = int(value)
    return out if out in (1, -1) else None


def _fin_pos(value) -> float | None:
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and 0 < out <= 10 ** 7 \
        else None


def _migration_ok(migration) -> bool:
    """Developing-value migration: None, or the producer's exact
    delta/word dict — never an echoed text blob (round10)."""
    if migration is None:
        return True
    if type(migration) is not dict or set(migration) != {
            "poc", "vah", "val",
            "poc_delta", "vah_delta", "val_delta"}:
        return False
    for key in ("poc", "vah", "val"):
        word = migration[key]
        if word is not None and not (
                type(word) is str
                and word in ("rising", "falling", "steady")):
            return False
        delta = migration[f"{key}_delta"]
        if type(delta) not in _EXACT_NUMBERS:
            return False
        try:
            delta_f = float(delta)
        except (OverflowError, ValueError):
            return False
        if not math.isfinite(delta_f) or abs(delta_f) > 10 ** 6:
            return False
    return True


def _day_key_ok(day_key: str) -> bool:
    """A day key is a date, never free text: a secret-shaped
    day_key journalled verbatim (round11).  ISO date, or the
    producer's compact YYYYMMDD."""
    import datetime as _dt
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            _dt.datetime.strptime(day_key, fmt)
            return True
        except ValueError:
            continue
    return False


def _value_block(state: dict | None) -> dict | None:
    """The developing-value summary carried on contexts
    and arm records: levels, day, migration — and the
    volume basis, named on every record (tick volume,
    never dressed as traded volume)."""
    if type(state) is not dict or state.get("status") != "ok" \
            or type(state.get("status")) is not str:
        return None
    poc = _fin_pos(state.get("poc"))
    vah = _fin_pos(state.get("vah"))
    val = _fin_pos(state.get("val"))
    # A value area wider than the price itself (val=1 beside
    # poc=4000) is foreign-scale geometry, and the descriptive
    # facts are journalled verbatim: exact bounded text / counts
    # only, never a secret/newline echo (round10).
    day_key = state.get("day_key")
    bars = state.get("bars")
    basis = state.get("volume_basis")
    migration = state.get("migration")
    if poc is None or vah is None or val is None \
            or vah < val or not val <= poc <= vah \
            or vah - val > poc * 0.2 \
            or type(day_key) is not str or not day_key \
            or len(day_key) > 32 \
            or any(ord(ch) < 32 for ch in day_key) \
            or not _day_key_ok(day_key) \
            or type(bars) not in _EXACT_INTS \
            or not 0 <= int(bars) <= 100000 \
            or basis not in ("tick", "tick_volume", "volume") \
            or type(basis) is not str \
            or not _migration_ok(migration):
        return None
    return {"poc": poc, "vah": vah, "val": val,
            "day_key": day_key,
            "bars": int(bars),
            "volume_basis": basis,
            "migration": (dict(migration)
                          if migration is not None else None)}



# Plain-English secret vocabulary (round12): login code /
# one-time code / card + account number / authvalue and
# kin, plurals/compounds/reversed, plus encoded dress.
# The shared secret gate (signal_sanity, another slice)
# does not know these synonyms yet, so text this module
# journals is checked locally until the root learns them.
# Honest facts (sweep_index, session_*, pin_bar, pinned,
# keyboard, author) normalize to none of these compounds.
_SECRET_SYNONYMS = frozenset({
    "logincode", "onetimecode", "recoverycode",
    "securitycode", "verificationpin", "cardnumber",
    "accountnumber", "routingnumber", "socialsecurity",
    "socialsecuritynumber", "dateofbirth", "passportnumber",
    "driverslicense", "keyvalue", "authvalue", "authdata",
    "keydata", "pwdvalue", "otpvalue", "jwtvalue",
    "hmacvalue", "hmacdata", "pinvalue", "seedvalue",
    "seeddata", "securityanswer", "recoverywords",
    "backupphrase", "keychain", "keyring", "truststore",
    "dotenv", "keyfile", "keypair", "csrf", "xsrf",
    "cvv", "cvc", "iban", "ssn", "cred", "creds",
    "nekot", "terces", "drowssap", "sklive",
})


def _secret_synonym_text(value, _depth=0) -> bool:
    if type(value) is str:
        return _secret_synonym_text_cached(value, _depth)
    return _secret_synonym_text_inner(value, _depth)


@functools.lru_cache(maxsize=8192)
def _secret_synonym_text_cached(value, _depth) -> bool:
    return _secret_synonym_text_inner(value, _depth)


def _secret_synonym_text_inner(value, _depth=0) -> bool:
    if type(value) is not str or _depth > 3:
        return False
    # Round13: confusable/zero-width/bidi dress and the
    # round12 phrase vocabulary are credentials here too.
    if secret_text_r12(value):
        return True
    norm = "".join(ch for ch in value.lower() if ch.isalnum())
    if any(word in norm for word in _SECRET_SYNONYMS):
        return True
    if norm == "login" or value.strip().lower().startswith(
            ("login:", "login =")):
        return True
    if _depth == 3 or len(value) > 4096:
        return False
    import base64
    import codecs
    blobs = [value[::-1], codecs.encode(value, "rot13")]
    compact = "".join(value.split())
    for decoder in (base64.b64decode, base64.b32decode):
        try:
            blobs.append(decoder(
                compact + "=" * (-len(compact) % 8)).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not encoding
            pass
    return any(_secret_synonym_text(b, _depth + 1)
               for b in blobs if b != value)



def _secret_synonym_facts(value, _depth=0) -> bool:
    """Nested/wrapper secret facts (round12): a secret key
    or synonym/encoded value anywhere in the snapshot."""
    if _depth > 12:
        return True
    if isinstance(value, dict):
        return any(
            (type(k) is not str or _secret_synonym_text(k))
            or _secret_synonym_facts(v, _depth + 1)
            for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_secret_synonym_facts(v, _depth + 1)
                   for v in value)
    if type(value) is str:
        return _secret_synonym_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _secret_synonym_text(
            bytes(value).decode("utf-8", "ignore"))
    return False

class _MeanReversionBase(Playbook):
    """Shared plumbing for the two hypotheses.  The
    scan frame is the TRIGGER frame (M15 / M5); the
    formation frame (H1) + its clock are threaded per
    scan, and the scan's own clock (the trigger clock)
    with them."""

    regime_scope = "both"
    session_scope = "any"
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
    live = True  # LIVE on demo (owner order 2026-11-25).
    live_threshold = 60.0


    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        # No fact gate of its own: the signal must still be a
        # tradable shape (exact direction/bar, invalidation on
        # the loss side, targets ahead) — a scanner regression
        # minting wrong-side geometry dies here, not at the desk.
        ok, reason = signal_sane(signal, ctx)
        return strict_band_ok(signal, ctx) if ok else (ok, reason)

    def __init__(self) -> None:
        self._processed = -1  # last TRIGGER bar scanned
        # Threaded by the runner per scan (see the module
        # docstring).  Defaults are the bare/research path:
        # formation H1, trigger M15 (the family's intraday
        # home trigger), no formation frame, no snapshot, no
        # HTF frame.
        self._formation_tf = FORMATION_TF
        self._formation_frame = None
        self._trigger_tf = "M15"
        self._situation = None
        self._htf_frame = None
        self._htf_tf = HTF_TF

    # -- threading (the set_h4_frame idiom) -------------------

    def set_formation(self, frame, tf) -> None:
        """The formation clock + its frame for the scan
        about to run (the scan's own frame is the trigger
        clock's)."""
        if type(tf) is str and tf == FORMATION_TF:
            self._formation_tf = tf
        self._formation_frame = frame.copy(deep=True) \
            if type(frame).__name__ == "DataFrame" else frame

    def set_htf_frame(self, frame, tf="H4") -> None:
        """The HTF frame for the failed continuation's H4
        regime read (audit §5(c)): the runner threads the
        stack's H4 frame per scan, the research path threads
        it directly.  The read prefers the situation
        snapshot's H4 state when threaded; the frame is the
        fallback that makes the read measurable without one."""
        if type(tf) is str and tf in ("H1", "H4", "D1"):
            self._htf_tf = tf
        self._htf_frame = frame.copy(deep=True) \
            if type(frame).__name__ == "DataFrame" else frame

    def set_formation_tf(self, tf) -> None:
        """The scan's own clock.  For this family the
        scan runs on the TRIGGER clock, so this names
        the instance's trigger (M15 / M5) — and with it
        the instance's horizon."""
        if type(tf) is str and tf in TRIGGER_TFS:
            self._trigger_tf = tf

    def set_situation(self, snapshot) -> None:
        """Thread the current MarketSituation snapshot (a
        dict in live/situation.py's schema, or None)."""
        # Snapshot (round11): caller mutation after
        # threading rewrote the scan's market read.
        if not isinstance(snapshot, dict):
            self._situation = None
            return
        # Secret facts never thread (round12): plain-English
        # synonyms, wrapper/nested dicts and triple-encoded
        # values stored verbatim and journalled downstream.
        # Honest sweep_index/session_*/pin_bar facts survive.
        try:
            from .signal_sanity import secret_free_facts
            if _secret_synonym_facts(snapshot) \
                    or not secret_free_facts(snapshot):
                self._situation = None
                return
            self._situation = _plain_copy(snapshot)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil snapshot
            self._situation = None

    @property
    def _horizon(self) -> str:
        """SPEC §6.4: intraday, scalp for M5-triggered —
        declared per instance on the signal (the registry
        spec carries the intraday default)."""
        return "scalp" if self._trigger_tf == "M5" \
            else "intraday"

    @property
    def _management_tf(self) -> str:
        """The instance's management clock (audit §4(e)):
        the M5 instance is managed on its trigger clock
        (M5) — the scalp profile's numbers are trigger
        bars and the turn window's own scale is 24 M5 bars;
        the M15 instance keeps the formation clock (H1) —
        its thesis terms are H1 closes and the trend
        profile's 8 H1 bars are its own scale.  The
        declaration drives the resolved profile through
        management_block_for, so this is a clock fix, not
        a rename."""
        return self._trigger_tf \
            if self._trigger_tf == "M5" else self._formation_tf

    # -- value anchor (S1 re-entry) ---------------------------

    def _value_anchor(self, state: dict | None) -> dict | None:
        """The family's re-entry anchor (S1 precedence 1):
        the developing value area the fade rotates into
        (VAH/VAL band on the formation clock) — the shared
        structure a manipulation stop-out re-enters against.
        None when the value state is unmeasurable (the
        resolver then falls through to the signal's own
        levels, never to an invented anchor)."""
        value = _value_block(state)
        if value is None:
            return None
        return {"top": float(value["vah"]),
                "bottom": float(value["val"]),
                "tf": self._formation_tf,
                "kind": "value_area"}

    # -- situation reads ---------------------------------------

    def _situation_id(self):
        snap = self._situation
        if isinstance(snap, dict):
            return snap.get("situation_id")
        return None

    def _pair_kinds(self, snap: dict) -> dict:
        kinds: dict = {}
        rels = snap.get("relationships") \
            if isinstance(snap, dict) else None
        if not isinstance(rels, (list, tuple)):
            return kinds
        for rel in rels:
            if not isinstance(rel, dict):
                continue
            if rel.get("source") == "engine":
                kinds[(rel.get("htf"), rel.get("ltf"))] = \
                    rel.get("kind")
        if not kinds:
            for rel in rels:
                if not isinstance(rel, dict):
                    continue
                kinds.setdefault(
                    (rel.get("htf"), rel.get("ltf")),
                    rel.get("kind"))
        return kinds

    def _divergence_evidence(self) -> dict | None:
        """The situation's divergence read for the
        formation TF (SPEC §6.4 input) — recorded
        evidence on the signal's context when a snapshot
        is threaded; absent (None) otherwise, never
        synthesized by the detector."""
        snap = self._situation
        if not isinstance(snap, dict):
            return None
        per_tf = snap.get("per_tf")
        own = per_tf.get(self._formation_tf) \
            if isinstance(per_tf, dict) else None
        if not isinstance(own, dict):
            return None
        mom = own.get("momentum")
        div = mom.get("divergence") \
            if isinstance(mom, dict) else None
        return dict(div) if isinstance(div, dict) else None

    @staticmethod
    def _classify_divergence(div: dict | None,
                             fade_d: int) -> dict:
        """The divergence verdict, pre-declared from the RSI
        family's own semantics (``features/divergence.py``:
        regular = reversal, hidden = continuation; the
        direction field is the read's implied direction):
        "for" iff active and pointing with the fade,
        "against" iff active and pointing with the
        extension, "none" iff measured and inactive,
        "absent" iff unmeasured.  Pure — the weighing (what
        the verdict refuses) is decided by the measured
        adoption rules in the lane record, never here."""
        if not isinstance(div, dict):
            return {"verdict": "absent", "family": None,
                    "direction": None}
        fade = _exact_dir(fade_d)
        if fade is None:
            return {"verdict": "absent", "family": None,
                    "direction": None}
        if div.get("active") is not True:
            return {"verdict": "none",
                    "family": div.get("family"),
                    "direction": div.get("direction", 0)}
        direction = _exact_dir(div.get("direction"))
        if direction is None:
            return {"verdict": "absent",
                    "family": div.get("family"),
                    "direction": None}
        if direction == fade:
            verdict = "for"
        elif direction == -fade:
            verdict = "against"
        else:
            verdict = "none"
        return {"verdict": verdict,
                "family": div.get("family"),
                "direction": direction}

    def _divergence_verdict(self, fade_d: int, *,
                            f_idx: int) -> dict:
        """The divergence verdict at the decision formation
        bar ``f_idx``: the situation's per-TF read when a
        snapshot is threaded (the situation engine's own
        read), else the formation frame's own read at
        ``f_idx`` via the situation's own ``build_tf_state``
        (the same function the situation engine runs —
        never a re-derivation inside the detector).  The
        source rides on the verdict, stated, never hidden."""
        raw = self._divergence_evidence()
        if raw is not None:
            return {**self._classify_divergence(raw, fade_d),
                    "source": "situation"}
        frame = self._formation_frame
        if frame is not None and 0 <= f_idx < len(frame):
            # The frame was consulted: the source is "frame"
            # even when the family's read is unmeasured on it
            # (verdict "absent") — the source names where the
            # read came from, the verdict whether it measured
            # anything.
            try:
                state = _situation.build_tf_state(
                    self._formation_tf, frame.iloc[:f_idx + 1])
                raw = (state.get("momentum") or {}).get(
                    "divergence")
            except Exception:  # noqa: BLE001 — read degrades
                raw = None  # to absent, never a raise
            return {**self._classify_divergence(raw, fade_d),
                    "source": "frame"}
        return {"verdict": "absent", "family": None,
                "direction": None, "source": "absent"}

    def _htf_regime(self, d: int, *, m: int, df) -> dict:
        """The H4 regime read for the failed continuation
        (audit §5(c)): the snapshot's H4 state when
        threaded (the situation engine's own read), else
        the threaded H4 frame's own read at the last H4
        bar closed by trigger bar ``m``, via the
        situation's own ``build_tf_state``.  ``d`` is the
        extension direction: ``agrees_with_extension`` is
        True iff H4 reads a trend phase (clean_trend /
        breakout) WITH bias in the extension direction —
        the break dying a continuation inside a larger
        clean trend pointing the same way.  Absent /
        unmeasured reads never agree (recorded, never a
        refusal on unmeasured evidence).  D1 is NOT read
        here: it stays context-only (the §G precedent)."""
        snap = self._situation
        if isinstance(snap, dict):
            per_tf = snap.get("per_tf")
            h4 = per_tf.get(self._htf_tf) \
                if isinstance(per_tf, dict) else None
            if not isinstance(h4, dict):
                h4 = {}
            phase = h4.get("structure_phase")
            bias = h4.get("bias")
            if phase is not None or bias is not None:
                return {
                    "tf": self._htf_tf,
                    "structure_phase": phase, "bias": bias,
                    "source": "situation",
                    "agrees_with_extension": bool(
                        phase in TREND_PHASES
                        and _exact_dir(bias) is not None
                        and _exact_dir(bias) == _exact_dir(d))}
        frame = self._htf_frame
        if frame is not None and df is not None \
                and 0 <= m < len(df):
            h_idx = _mr.last_formation_bar(
                df, m, frame, formation_tf=self._htf_tf,
                trigger_tf=self._trigger_tf)
            if h_idx >= 0:
                try:
                    state = _situation.build_tf_state(
                        self._htf_tf, frame.iloc[:h_idx + 1])
                except Exception:  # noqa: BLE001 — degrades
                    state = None  # to absent, never a raise
                if state is not None:
                    phase = state.get("structure_phase")
                    bias = state.get("bias")
                    return {
                        "tf": self._htf_tf,
                        "structure_phase": phase, "bias": bias,
                        "source": "frame",
                        "agrees_with_extension": bool(
                            phase in TREND_PHASES
                            and _exact_dir(bias) is not None
                            and _exact_dir(bias)
                            == _exact_dir(d))}
        return {"tf": self._htf_tf, "structure_phase": None,
                "bias": None, "source": "absent",
                "agrees_with_extension": None}

    # -- the regime gate (the family's honesty) ---------------

    def _regime_gate(self, prep: _mr.PreparedReversion,
                     ep: dict, f_idx: int) -> dict:
        """The gate read for episode ``ep`` as of
        formation bar ``f_idx`` (see the module
        docstring for the rules).  Returns the gate
        block carried on signals, arm records and
        refusal records: verdict pass / refused, the
        basis that decided it, the phase read and its
        source — stated, never hidden."""
        formation_tf = self._formation_tf
        d = int(ep["direction"])
        phase = None
        bias = None
        pair = None
        source = None
        snap = self._situation
        if isinstance(snap, dict):
            per_tf = snap.get("per_tf")
            own = per_tf.get(formation_tf) \
                if isinstance(per_tf, dict) else None
            if not isinstance(own, dict):
                own = {}
            phase = own.get("structure_phase")
            bias = own.get("bias")
            pair = self._pair_kinds(snap).get(
                (formation_tf, self._trigger_tf))
            source = "situation"
        if phase is None:
            # Research path: the formation frame's own
            # bedrock read, causally at f_idx (the same
            # classifier the situation engine runs per
            # TF — classify_regime + canonical bias).
            frame = self._formation_frame
            if frame is not None and 0 <= f_idx < len(frame):
                sliced = frame.iloc[:f_idx + 1]
                try:
                    regime = classify_regime(sliced)
                    phase = regime.structure \
                        if regime is not None else None
                    bias = int(multitf.evaluate_bias(sliced))
                except Exception:  # noqa: BLE001 — read degrades
                    phase, bias = None, None
            source = "frame_structure"
        base = {"structure_phase": phase,
                "formation_bias": bias,
                "pair_kind": pair,
                "source": source,
                "situation_id": self._situation_id()}
        if ep["phase"] == _mr.PHASE_BROKE:
            return {**base, "verdict": "pass",
                    "basis": "structure_break",
                    "reason": (
                        "the extension's defended swing "
                        "broke on the formation clock — the "
                        "continuation claim died on its own "
                        "timeframe; the state the gate "
                        "protects against no longer stands")}
        if phase in TREND_PHASES:
            mom = ep.get("momentum_at_stall") or {}
            # Absorption is the exhaustion fact and can
            # land a bar or two AFTER the stall confirms
            # (the stall records the first non-sustained
            # read), so the override reads momentum at the
            # decision bar as well as at the stall, and
            # no-progress is measured to the decision bar.
            mom_now = {}
            try:
                mom_now = prep.f.momentum_at(f_idx, d) or {}
            except Exception:  # noqa: BLE001 — read degrades
                mom_now = {}
            no_progress = int(f_idx - ep["extreme_bar"])
            absorbed = (
                mom.get("state") == _tm.MOMENTUM_ABSORBED
                or mom_now.get("state")
                == _tm.MOMENTUM_ABSORBED)
            trend_block = {
                "momentum_at_stall": mom.get("state"),
                "momentum_now": mom_now.get("state"),
                "no_progress_bars": no_progress}
            if ep["phase"] == _mr.PHASE_STALLED \
                    and absorbed \
                    and no_progress \
                    >= _mr.POST_EXHAUSTION_MIN_BARS:
                return {**base, **trend_block,
                        "verdict": "pass",
                        "basis": "post_exhaustion",
                        "reason": (
                            f"formation TF reads {phase}, "
                            "but the extension is the named "
                            "post-exhaustion state: momentum "
                            "absorbed at the extreme and "
                            f"{no_progress} formation bars "
                            "without close progress — the "
                            "gate's override, named")}
            return {**base, **trend_block,
                    "verdict": "refused",
                    "basis": "clean_trend",
                    "reason": (
                        f"formation TF reads {phase} — this "
                        "family does not fade a clean trend "
                        "(an extension inside a live trend "
                        "may be the trend repricing, not "
                        "exhausting; fading it is how this "
                        "family dies)")}
        return {**base, "verdict": "pass",
                "basis": "rotational_state",
                "reason": (
                    f"formation TF reads "
                    f"{phase or 'unmeasured'} — balance / "
                    "rotation ground; the stall's own "
                    "evidence carries the hypothesis")}

    # -- arming (the runner's detection journal) --------------

    def pending_state(self, df) -> dict | None:
        """The family's live ARM as of the trigger frame's
        last closed bar (read off the EXTENSION FADE
        playbook — the episode machine is shared by both
        hypotheses, so one arm stream serves the family):
        the episode's phase (extended / stalled / broke /
        invalidated) with its geometry, the developing-
        value read, and the regime gate's verdict — a
        stalled episode the gate refuses reports as
        ``regime_refused`` so the refusal journals as
        its own record.  None when no episode is live or
        resolved-and-standing.  Pure."""
        try:
            if df is None or self._formation_frame is None \
                    or len(df) < 2:
                return None
        except Exception:  # noqa: BLE001 — degenerate absent
            return None
        m = len(df) - 1
        prep = _mr.PreparedReversion(
            self._formation_frame,
            reference_mode=self.default_reference_mode)
        f_idx = _mr.last_formation_bar(
            df, m, self._formation_frame,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if f_idx < 0:
            return None
        ep = _mr.reversion_episode_at(prep, f_idx)
        if ep is None or ep["phase"] not in (
                _mr.PHASE_EXTENDED, _mr.PHASE_STALLED,
                _mr.PHASE_BROKE, _mr.PHASE_INVALIDATED):
            return None
        gate = self._regime_gate(prep, ep, f_idx)
        phase = ep["phase"]
        if phase == _mr.PHASE_STALLED \
                and gate["verdict"] == "refused":
            phase = PHASE_REGIME_REFUSED
        state = prep.value_at(f_idx)
        corroborated = state.get("status") == "ok"
        snap = self._situation
        if corroborated and isinstance(snap, dict):
            snap_value = (snap.get("location") or {}).get(
                "value") or {}
            developing = snap_value.get("developing_state") \
                or {}
            if developing.get("day_key") not in (
                    None, state.get("day_key")) or not snap_value:
                corroborated = False
        return {
            "phase": phase,
            "episode_phase": ep["phase"],
            "formation_tf": self._formation_tf,
            "trigger_tf": self._trigger_tf,
            "direction": int(ep["direction"]),
            "episode": {
                "first_ts": ep["first_ts"],
                "ref": dict(ep["ref"]),
                "extension_atr_first":
                    ep["extension_atr_first"],
                "extreme_close": ep["extreme_close"],
                "extreme_price": ep["extreme_price"],
                "extreme_ts": ep["extreme_ts"],
                "defended_swing": ep["defended_swing"],
                "stall_ts": ep["stall_ts"],
                "momentum_at_stall":
                    ep["momentum_at_stall"],
                "break_ts": ep["break_ts"],
                "death_ts": ep["death_ts"],
                "death_kind": ep["death_kind"]},
            "extension_atr": ep["extension_atr"],
            "value": _value_block(state),
            "gate": gate,
            "corroborated": corroborated,
            "situation_id": self._situation_id(),
            "identity": "|".join([
                ep["identity"], phase]),
        }

    # -- detection -------------------------------------------

    def _detect_at(self, prep_f, prep_t, df, m: int,
                   f_idx: int) -> GoldenSignal | None:
        raise NotImplementedError

    def _scan(self, df, start: int, end: int,
              reference_mode: str | None = None):
        """Yield (m, signal) for trigger bars start..end.
        One causal code path for live_signal and
        candidates: each trigger bar's read sees
        formation bars closed by that trigger bar's
        close, and trigger bars <= itself.  The reference
        arm defaults to ``default_reference_mode`` (the
        live read); candidates() may select the measured
        alternative."""
        if self._formation_frame is None:
            return
        prep_f = _mr.PreparedReversion(
            self._formation_frame,
            reference_mode=reference_mode
            or self.default_reference_mode)
        prep_t = _tm.PreparedFrame(
            df, swing_n=_tm.TRIGGER_SWING_N)
        for m in range(start, end + 1):
            f_idx = _mr.last_formation_bar(
                df, m, self._formation_frame,
                formation_tf=self._formation_tf,
                trigger_tf=self._trigger_tf)
            if f_idx < 0:
                continue
            sig = self._detect_at(prep_f, prep_t, df, m, f_idx)
            if sig is not None:
                yield m, sig

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or isinstance(t, bool) \
                or not isinstance(t, int) \
                or t < 0 or t >= len(df):
            return []
        if t <= self._processed:
            return []  # replayed bar: never rewind (fvg_limit rule)
        out = [sig for _m, sig in
               self._scan(df, self._processed + 1, t)]
        self._processed = t
        return out

    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None,
                   cost: float | None = None,
                   reference_mode: str | None = None,
                   ) -> list[Candidate]:
        """The research path: ctx.df is the TRIGGER frame
        and the formation frame must be threaded via
        set_formation (the family is a two-clock detector;
        unthreaded, it honestly produces nothing).

        ``exit_mode`` selects the exit arm (Slice S6,
        audit §§4–5):

        - "control" (default): ``simulate_signal_v2`` as
          today — the partial+trail exit.
        - "ladder": the S1 Nina ladder
          (``simulate_signal_v2`` with
          ``ExitConfig(nina_ladder=True)``) — the 1.50R
          floor on the actual fill (refuse when no
          structural target clears it) plus the named
          structural ladder (TP1 = POC, TP2 = the next
          level at least 1.0R beyond TP1 else an R rung,
          the runner on v2's trail).

        ``reference_mode`` selects the reference arm
        (round-5 lane): "developing_anchor" (control) or
        "prior_day" (the prior day's completed value area);
        the default is ``default_reference_mode`` and the
        A/B in the lane record decides any flip under its
        pre-registered rule.  Only the reference differs
        between arms.

        ``cost`` threads the measurement spread through to
        the harness (the fresh export's $0.24/trade); None
        keeps the harness default.  The default is
        ``default_exit_mode``; the A/B in
        ``prove/measure_reversion.py`` compares the arms on
        the fresh export and the default follows its
        pre-registered rule (lane record).  The entry set is
        identical in both arms — only the exit differs (the
        ladder may refuse sub-floor setups; it never invents
        a trade)."""
        df = getattr(ctx, "df", None)
        try:
            if df is None or len(df) < 30 \
                    or self._formation_frame is None:
                return []
        except Exception:  # noqa: BLE001 — degenerate absent
            return []
        if cost is not None:
            try:
                cost = float(cost)
            except (TypeError, ValueError):
                raise ValueError(
                    f"degenerate cost {cost!r}") from None
            if not math.isfinite(cost) or cost < 0:
                raise ValueError(f"degenerate cost {cost!r}")
        mode = exit_mode or self.default_exit_mode
        if mode not in ("control", "ladder"):
            raise ValueError(
                f"unknown exit_mode {mode!r} (want 'control' "
                "or 'ladder')")
        ref_mode = reference_mode \
            or self.default_reference_mode
        if ref_mode not in _mr.REFERENCE_MODES:
            raise ValueError(
                f"unknown reference_mode {ref_mode!r} "
                f"(want one of {_mr.REFERENCE_MODES})")
        if cost is None:
            exits = (ExitConfig(nina_ladder=True)
                     if mode == "ladder" else None)
        else:
            exits = ExitConfig(
                nina_ladder=(mode == "ladder"),
                cost=cost)
        out: list[Candidate] = []
        for m, sig in self._scan(
                df, 0, len(df) - 1,
                reference_mode=ref_mode):
            oc = simulate_signal_v2(df, sig, exits=exits)
            if oc is None:
                continue
            side = "long" if sig.direction > 0 else "short"
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=float(sig.score),
                thesis=(f"{self.name} {side} @ "
                        f"{sig.entry_ref:.1f} (bar {m}): "
                        f"{'; '.join(sig.factors)}; "
                        f"exit arm: {mode}; "
                        f"reference arm: {ref_mode}"),
                context=dict(sig.live_context or {})))
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed}

    def import_state(self, state: dict) -> None:
        # Corrupt persisted cursor = rescan from -1,
        # never a crash and never a fabricated skip.
        proc = state.get("processed", -1) \
            if isinstance(state, dict) else -1
        self._processed = proc if type(proc) is int \
            and -1 <= proc <= 10 ** 7 else -1

    # -- shared signal construction ---------------------------

    # Slice S6: the default exit arm, decided by the A/B on
    # the fresh export under the lane record's pre-registered
    # rule (adopt the ladder iff H2 improves on both total R
    # and PF and the full window does not regress on total R).
    # Control until the measurement says otherwise — today's
    # behaviour is the default until the ladder earns it.
    default_exit_mode = "control"

    # Round-5 fade prior-day VA lane: the default reference
    # arm, decided by the A/B on the fresh export under the
    # lane record's pre-registered adoption rule (M15
    # control exits, fade+FC combined: H2 R and PF improve,
    # full R does not regress, H2 R > 0).  The prior-day
    # arm earned the flip on every clause (combined H2
    # +5.73R PF 2.16 vs -0.94R PF 0.79; full +3.69R vs
    # +2.17R; M5 combined +1.95R vs +0.30R the same way) —
    # stated with its limits in the lane record: H1 is
    # negative under prior-day on both triggers and the
    # fade itself still does not earn (n=2, negative; the
    # gate refuses 12 of 13 stalls).  The developing
    # anchor remains the measured alternative arm.
    default_reference_mode = "prior_day"

    def _targets(self, ep: dict, entry: float):
        """The staged rotation targets (POC first, the
        opposite value edge second), filtered to levels
        strictly beyond the entry in the fade's
        direction: a target the entry has already passed
        is consumed, not a target — if POC itself is
        behind the entry the rotation already ran
        without us and there is no signal."""
        if not isinstance(ep, dict):
            return []
        d = _exact_dir(ep.get("direction"))
        entry = _fin_pos(entry)
        ref = ep.get("ref")
        if d is None or entry is None \
                or not isinstance(ref, dict):
            return []
        poc = _fin_pos(ref.get("poc"))
        far_edge = _fin_pos(ref.get("val") if d > 0
                            else ref.get("vah"))
        if poc is None or far_edge is None:
            return []
        return [t for t in (poc, far_edge)
                if (t - entry) * -d > 0]

    def _context(self, *, hypothesis, ep, state, gate,
                 terms, extra) -> dict:
        formation_tf = self._formation_tf
        trigger_tf = self._trigger_tf
        management_tf = self._management_tf
        ctx = {
            "family": FAMILY,
            "hypothesis": hypothesis,
            "formation_tf": formation_tf,
            "trigger_tf": trigger_tf,
            "entry_tf": trigger_tf,
            # The additive wiring facts the runner's shared
            # builders read (management_block_for's context
            # clock + declared horizon; the book's
            # per-scenario clocks + horizon).  The instance
            # declares its horizon because it VARIES with
            # the trigger clock (M15 intraday / M5 scalp,
            # SPEC §6.4); the management clock is PER
            # INSTANCE (audit §4(e)): M5 on its trigger
            # clock, M15 on the formation clock.
            "management_context_timeframe": management_tf,
            "management_horizon": self._horizon,
            # Slice S6: the holding horizon is a property of
            # the setup — intraday for M15, scalp for M5 —
            # and the expected hold is one validity window
            # in management bars (16 H1 / 24 M5), the
            # progress expectation the S1 hold policy judges
            # against.
            "holding_horizon": self._horizon,
            "expected_hold_bars": EXPECTED_HOLD_BARS.get(
                trigger_tf, 16),
            "scenario_clocks": {
                "formation_tf": formation_tf,
                "refinement_tf": None,
                "trigger_tf": trigger_tf,
                "entry_tf": trigger_tf,
                "management_tf": management_tf},
            "situation_id": self._situation_id(),
            "volume_basis": (state or {}).get(
                "volume_basis"),
            "reference_mode": ep["ref"].get("reference"),
            "value": _value_block(state),
            "extension": {
                "first_ts": ep["first_ts"],
                "ref": dict(ep["ref"]),
                "extension_atr_first":
                    ep["extension_atr_first"],
                "extreme_close": ep["extreme_close"],
                "extreme_price": ep["extreme_price"],
                "extreme_ts": ep["extreme_ts"],
                "defended_swing": ep["defended_swing"]},
            "regime_gate": gate,
            "divergence": self._divergence_evidence(),
            # Absorption is unmeasurable on MT5 tick volume
            # (audit gap 8 root cause) — labeled so on every
            # signal, never faked.  The stall trio is
            # exhaustion evidence, not absorption at a level.
            "absorption": dict(ABSORPTION_READ),
            "invalidation_terms": list(terms),
        }
        ctx.update(extra)
        return ctx

    def _signal(self, *, index, timestamp, direction, score,
                factors, entry_ref, entry_zone, invalidation,
                targets, atr, context) -> GoldenSignal:
        sig = GoldenSignal(
            index=index, timestamp=timestamp,
            direction=direction, score=float(score),
            kind=self.name, factors=list(factors),
            entry_zone=(float(entry_zone[0]),
                        float(entry_zone[1])),
            entry_ref=float(entry_ref),
            invalidation=float(invalidation),
            targets=[float(t) for t in targets],
            atr=float(atr))
        sig.live_context = dict(context)
        return sig


class MeanReversionExtensionFadePlaybook(_MeanReversionBase):
    name = "mean_reversion_extension_fade"
    description = (
        "Mean reversion extension fade: price extended "
        ">= 2 formation ATRs beyond the reference value "
        "edge (default: the prior day's completed value "
        "area; developing-anchor arm selectable) and the "
        "extension STALLED "
        "— value stopped migrating after it, momentum at "
        "the extreme decaying or absorbed, closes no "
        "longer progressing beyond the extreme.  Entry "
        "on the trigger clock's structure turn back "
        "toward value; rotation targets the POC, then "
        "the opposite value edge; stop beyond the "
        "extension extreme.  The regime gate refuses the "
        "fade inside a clean trend (named post-exhaustion "
        "states excepted)."
    )
    context_description = (
        "Extension and stall from the shared layers "
        "(live/developing_value.py — tick-volume basis, "
        "named; live/trend_momentum.py's momentum read): "
        "the reference value is the prior day's completed "
        "value area by default (fixed all day; the "
        "developing-anchor arm reads the developing state "
        "at the last inside close, fixed for the episode); "
        "the stall needs >= 2 formation bars without "
        "close progress past the extreme, the trailing "
        "momentum read off 'sustained', and the current "
        "developing state NOT migrated toward price "
        "since the extreme bar.  The turn is the trigger "
        "clock's first minor-swing (n=2) break in the "
        "fade's direction after the stall confirms, on "
        "a swing formed after the extreme.  A formation "
        "close beyond the extreme after the stall kills "
        "the episode (acceptance / resumption); a "
        "formation close through the defended swing "
        "hands the ground to the failed-continuation "
        "hypothesis."
    )

    def _turn_bar(self, prep_t, df, m: int, m0: int,
                  m_ext: int, fade_d: int) -> bool:
        """Is trigger bar ``m`` THE turn bar — the first
        bar at/after the stall window's open (``m0``)
        whose close breaks the last confirmed minor
        swing (n=2) in the fade's direction, the swing
        formed at/after the extreme's first trigger bar
        (``m_ext``)?  Earlier turn bars inside the
        window disqualify later ones (one episode, one
        turn — the first break is the entry; bars after
        it are the trade running)."""
        closes = prep_t.c  # sanitized: corrupt = NaN absent
        if not isinstance(m, int) or isinstance(m, bool) \
                or m < 0 or m >= len(closes):
            return False
        m0 = max(0, m0)
        for k in range(m0, m + 1):
            known = [(p, v) for p, v in
                     prep_t.swings_known(
                         k, highs=fade_d > 0)
                     if p >= m_ext]
            if not known:
                continue
            level = known[-1][1]
            if (closes[k] - level) * fade_d > 0:
                return k == m
        return False

    def _detect_at(self, prep_f, prep_t, df, m, f_idx):
        ep = _mr.reversion_episode_at(prep_f, f_idx)
        if ep is None or ep["phase"] != _mr.PHASE_STALLED:
            return None
        d = int(ep["direction"])
        fade_d = -d
        gate = self._regime_gate(prep_f, ep, f_idx)
        if gate["verdict"] == "refused":
            return None
        stall_bar = ep["stall_bar"]
        if stall_bar is None:
            return None
        m0 = _mr.first_bar_after(
            self._formation_frame, stall_bar, df,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if m < m0 or m - m0 \
                >= _mr.TURN_WINDOW_BARS[self._trigger_tf]:
            return None
        m_ext = _mr.first_bar_after(
            self._formation_frame, ep["extreme_bar"], df,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if not self._turn_bar(prep_t, df, m, m0, m_ext,
                              fade_d):
            return None
        entry = _fin_pos(df["close"].iloc[m])
        if entry is None:
            return None
        targets = self._targets(ep, entry)
        if not targets:
            return None
        atr_f = _fin_pos(prep_f.atr(ep["stall_bar"]))
        if atr_f is None:
            return None
        extreme = _fin_pos(ep["extreme_price"])
        if extreme is None:
            return None
        stop = extreme + d * _mr.STOP_BUFFER_ATR * atr_f
        mom = ep["momentum_at_stall"] or {}
        score = 64.0 + (4.0 if prep_t.body_dominated(
            m, fade_d) else 0.0)
        terms = [
            f"{self._formation_tf} close beyond the "
            f"extension extreme {extreme:.2f} — the "
            "auction accepted beyond the extreme; the "
            "fade's premise is dead (thesis exit, "
            "Pass 6 plan)",
            f"{self._formation_tf} close back inside "
            "the reference value completes the rotation "
            "— the thesis is done, not extended",
        ]
        state = prep_f.value_at(ep["stall_bar"])
        # Slice S6: the divergence verdict at the decision
        # bar, the proposal-time R floor (the ladder arm
        # re-measures it on the actual fill), the declared
        # ladder, the runner rule, the re-entry anchor and
        # the setup expiry — all on the signal context.
        # The verdict is evidence until the measurement
        # adopts a refusal/score weighing for it (lane
        # record's pre-registered rules); the r_floor here
        # is the proposal-time check on the entry
        # reference, spread 0.0 — the fill assessment lives
        # in the ladder arm / order path.
        context = self._context(
            hypothesis="extension_fade", ep=ep, state=state,
            gate=gate, terms=terms,
            extra={
                "divergence": self._divergence_verdict(
                    fade_d, f_idx=f_idx),
                "r_floor": assess_r_floor(
                    entry_fill=entry, stop=stop, direction=fade_d,
                    targets=targets, spread=0.0),
                "ladder": declare_ladder(
                    entry=entry, stop=stop, direction=fade_d,
                    targets=targets).journal(),
                "runner_rule": (
                    "the runner rides while the fade thesis "
                    "holds: the formation still has not closed "
                    f"beyond the extension extreme {extreme:.2f} "
                    "and has not closed back inside the "
                    "reference value — a "
                    f"{self._formation_tf} close beyond the "
                    "extreme, or back inside value, ends it"),
                "reentry_anchor": self._value_anchor(state),
                "setup_expiry": {
                    "condition": (
                        "the turn must arrive within "
                        f"{_mr.TURN_WINDOW_BARS[self._trigger_tf]} "
                        f"{self._trigger_tf} bars of the stall "
                        "(else the fade is stale); a "
                        f"{self._formation_tf} close beyond the "
                        f"extension extreme {extreme:.2f} voids "
                        "it earlier"),
                    "void_level": extreme,
                    "void_side": "long" if d > 0 else "short",
                    "max_trigger_bars":
                        _mr.TURN_WINDOW_BARS[self._trigger_tf]},
                "stall": {
                    "bar_ts": ep["stall_ts"],
                    "bars_since_extreme": int(
                        ep["stall_bar"] - ep["extreme_bar"]),
                    "momentum_state": mom.get("state"),
                    "momentum_net_atr": mom.get("net_atr"),
                    "momentum_efficiency":
                        mom.get("efficiency"),
                    "value_migrated_toward": False},
                "turn": {
                    "bar_ts": _ts(df, m),
                    "trigger_tf": self._trigger_tf},
                "rotation": {
                    "first_target": "poc",
                    "second_target": "opposite_edge"}})
        return self._signal(
            index=m, timestamp=df.index[m], direction=fade_d,
            score=score,
            factors=["mean_reversion_extension_fade",
                     "extension_beyond_value", "stall_confirmed",
                     "ltf_structure_turn"],
            entry_ref=entry,
            entry_zone=(min(entry, float(ep["ref"]["poc"])),
                        max(entry, float(ep["ref"]["poc"]))),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


class MeanReversionFailedContinuationPlaybook(
        _MeanReversionBase):
    name = "mean_reversion_failed_continuation"
    description = (
        "Mean reversion failed continuation (SPEC §6.4's "
        "mirror, registered in this family): a "
        "continuation thesis died at extension — the "
        "formation close through the extended move's "
        "defended swing.  Entry at the first trigger "
        "close after the break, while price is still on "
        "the extension side of the POC (the fade still "
        "has its rotation); targets the POC, then the "
        "opposite value edge; stop beyond the extension "
        "extreme (a close back beyond it is the auction "
        "re-accepting the extension — the fade is dead)."
    )
    context_description = (
        "The break is the extension episode's own fact "
        "(live/mean_reversion.py): the defended swing is "
        "the most recent confirmed counter-swing (n=3) "
        "known at the extreme bar sitting on the "
        "extension side of the reference value edge (the "
        "last structure shelf outside value — an "
        "inside-value swing can never be broken while "
        "the episode lives, since a close through it "
        "closes the episode back inside value first), "
        "and the break is a formation close through it "
        "after the extreme. "
        "The hypothesis exists only after that close — "
        "there is no pre-break failed continuation — "
        "which is its regime honesty: it never fades a "
        "standing trend, it trades the trend claim's "
        "structural death at extension.  A formation "
        "close beyond the extreme after the break "
        "invalidates the episode before any entry."
    )

    def _detect_at(self, prep_f, prep_t, df, m, f_idx):
        ep = _mr.reversion_episode_at(prep_f, f_idx)
        if ep is None or ep["phase"] != _mr.PHASE_BROKE:
            return None
        d = int(ep["direction"])
        fade_d = -d
        break_bar = ep["break_bar"]
        if break_bar is None:
            return None
        # Entry at the FIRST trigger close after the
        # break formation close (the trend family's
        # acceleration / the auction rejection's
        # arrangement: the formation close is the fact,
        # the first trigger close after it is the entry
        # read) — and only while price is still on the
        # extension side of the POC (a first read already
        # at/past the POC has missed the rotation's
        # premise).
        m0 = _mr.first_bar_after(
            self._formation_frame, break_bar, df,
            formation_tf=self._formation_tf,
            trigger_tf=self._trigger_tf)
        if m != m0:
            return None
        entry = _fin_pos(df["close"].iloc[m])
        poc = _fin_pos(ep["ref"]["poc"])
        if entry is None or poc is None:
            return None
        if (entry - poc) * d <= 0:
            return None
        targets = self._targets(ep, entry)
        if not targets:
            return None
        atr_f = _fin_pos(prep_f.atr(break_bar))
        if atr_f is None:
            return None
        extreme = _fin_pos(ep["extreme_price"])
        if extreme is None:
            return None
        stop = extreme + d * _mr.STOP_BUFFER_ATR * atr_f
        gate = self._regime_gate(prep_f, ep, f_idx)
        defended = float(ep["defended_swing"])
        score = 63.0 + (4.0 if prep_t.body_dominated(
            m, fade_d) else 0.0)
        terms = [
            f"{self._formation_tf} close beyond the "
            f"extension extreme {extreme:.2f} — the "
            "auction re-accepted the extension after "
            "the break; the fade's premise is dead "
            "(thesis exit, Pass 6 plan)",
            f"{self._formation_tf} close back above "
            f"the defended swing {defended:.2f} — the "
            "break failed; the continuation claim "
            "stands again",
        ]
        state = prep_f.value_at(break_bar)
        # Slice S6: the break is no longer the whole
        # evidence — momentum at the break (the trend
        # family's own read), the divergence verdict and
        # the H4 regime read ride the context, each with
        # its source named.  All three are evidence until
        # the measurement adopts them as gates (lane
        # record's pre-registered rules).  The R floor,
        # ladder, runner rule, re-entry anchor and setup
        # expiry ride alongside, as on the fade.
        mom_break = prep_f.f.momentum_at(break_bar, d) or {}
        context = self._context(
            hypothesis="failed_continuation", ep=ep,
            state=state, gate=gate, terms=terms,
            extra={
                "divergence": self._divergence_verdict(
                    fade_d, f_idx=f_idx),
                "momentum_at_break": {
                    **mom_break, "source": "formation_frame"},
                "htf_regime": self._htf_regime(
                    d, m=m, df=df),
                "r_floor": assess_r_floor(
                    entry_fill=entry, stop=stop, direction=fade_d,
                    targets=targets, spread=0.0),
                "ladder": declare_ladder(
                    entry=entry, stop=stop, direction=fade_d,
                    targets=targets).journal(),
                "runner_rule": (
                    "the runner rides while the "
                    "failed-continuation thesis holds: no "
                    f"{self._formation_tf} close beyond the "
                    f"extension extreme {extreme:.2f} "
                    "(re-acceptance) and no "
                    f"{self._formation_tf} close back above "
                    f"the defended swing {defended:.2f} (the "
                    "break failed) — either ends it"),
                "reentry_anchor": self._value_anchor(state),
                "setup_expiry": {
                    "condition": (
                        "one-shot entry — the first trigger "
                        "close after the break formation close "
                        "only; a "
                        f"{self._formation_tf} close beyond the "
                        f"extension extreme {extreme:.2f} voids "
                        "it"),
                    "void_level": extreme,
                    "void_side": "long" if d > 0 else "short"},
                "break": {
                    "bar_ts": ep["break_ts"],
                    "defended_swing": defended},
                "rotation": {
                    "first_target": "poc",
                    "second_target": "opposite_edge"}})
        return self._signal(
            index=m, timestamp=df.index[m], direction=fade_d,
            score=score,
            factors=["mean_reversion_failed_continuation",
                     "continuation_structure_broke",
                     "extension_unwind"],
            entry_ref=entry,
            entry_zone=(min(entry, poc), max(entry, poc)),
            invalidation=stop, targets=targets,
            atr=atr_f, context=context)


REVERSION_PLAYBOOKS = (
    MeanReversionExtensionFadePlaybook,
    MeanReversionFailedContinuationPlaybook,
)
