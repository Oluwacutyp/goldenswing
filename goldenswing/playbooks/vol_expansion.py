"""Volatility-expansion family (MarketSituation Pass 7a,
SPEC §6.2) — the two hypotheses of the coil:

- ``vol_expansion_escape``: compression → expansion escape,
  entered at the ACCEPTANCE close (the bar after the
  displacement trigger whose whole range holds beyond the
  coil).  Stop just inside the coil edge; target the
  measured move (edge ± coil width).
- ``vol_failed_expansion``: the escape that gets rejected —
  a close back inside the coil after the trigger.  Faded
  toward the coil mid, then the opposite edge; stop beyond
  the escape's excursion extreme.

The measurement core is ``live/vol_expansion.py`` (pure,
causal).  This module is the playbook plumbing: frames in,
``GoldenSignal`` out, on the family's scheduled shadow
route (playbook_registry.ROUTE_VOLATILITY_EXPANSION).  The
runner threads two facts in per scan, in the
``set_h4_frame`` idiom:

- ``set_formation_tf`` — the clock this scan evaluates
  (the family is vol-state-defined on H4 / H1 / M15; the
  scan's frame IS the formation frame);
- ``set_situation`` — the current MarketSituation snapshot.
  Compression corroboration reads the situation's TFStates:
  with a snapshot threaded, a detection becomes a
  hypothesis only when ANOTHER timeframe's state also
  reads contracting (the multi-timeframe state the family
  is defined on — never a single-indicator read).  Without
  a snapshot (the research path), the corroborating read
  is the formation frame's own bedrock structure phase
  ("compression").  Which source decided rides on every
  signal's context — stated, never hidden.

``live = True``: the family's candidates are live on demo —
the scheduled route governs by declaration since the
owner's 2026-11-25 order (everything goes live directly;
the promotion evaluation is measurement only now, and the
separate owner decision this flag waited for is that
order).
"""
from __future__ import annotations

from ..backtest.harness import ExitConfig, simulate_signal_v2
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live import vol_expansion as _vol
from ..live.regime import classify_regime
from ..live.shared_mechanisms import assess_r_floor, resolve_reentry_anchor
from .base import Candidate, EngineContext, Playbook, _plain_copy
from .signal_sanity import signal_sane
from .sweep_reversal import secret_text_r12, strict_band_ok

FAMILY = "volatility_expansion"


def _ts(frame, k):
    try:
        return str(frame.index[k])
    except Exception:
        return None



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

class _VolExpansionBase(Playbook):
    """Shared coil-sequence plumbing for the two
    hypotheses.  Subclasses name the resolution phase they
    trade (``_phase``: "accepted" | "rejected")."""

    regime_scope = "both"
    session_scope = "any"
    hunting_ground = HuntingGround(excluded=set(), bonuses={})
    live = True  # LIVE on demo (owner order 2026-11-25).
    live_threshold = 60.0

    #: Exit arm default (VOL slice A/B, tests/test_gs_vol.py):
    #: the pre-registered rule did NOT adopt the ladder (H1 n=2,
    #: the M15 ladder refuses every setup on the 1.50R floor), so
    #: the default stays the v2 partial+trail control.  The ladder
    #: arm stays available (exit_mode="ladder") for a future
    #: re-test on a longer window.
    default_exit_mode = "control"

    _phase: str = ""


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
        self._processed = -1  # last bar run through live_signal
        self._processed_ts = None  # its timestamp (sliding frames)
        # Threaded by the runner per scan (see the module
        # docstring).  Defaults are the bare/research path:
        # formation on the family's home clock, no snapshot.
        self._tf = "H1"
        self._situation = None

    def set_formation_tf(self, tf) -> None:
        """The formation clock of the scan about to run:
        the frame handed to live_signal is this TF's."""
        # Only the family's formation clocks: a junk clock
        # would silently re-label the scan's geometry.
        if type(tf) is str and tf in _vol.FORMATION_TFS:
            self._tf = tf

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

    # -- corroboration ---------------------------------------

    @staticmethod
    def _snapshot_applies(snap, df, j) -> bool:
        created = snap.get("created_at")
        if created is None:
            return True
        try:
            import pandas as pd
            created_ts = pd.Timestamp(created)
            bar_ts = pd.Timestamp(df.index[j])
            if created_ts.tzinfo is None:
                created_ts = created_ts.tz_localize("UTC")
            if bar_ts.tzinfo is None:
                bar_ts = bar_ts.tz_localize("UTC")
            if len(df) >= 2:
                diffs = df.index.to_series().diff().dropna()
                diffs = diffs[diffs > pd.Timedelta(0)]
                duration = diffs.median() if len(diffs) \
                    else pd.Timedelta(hours=1)
            else:
                duration = pd.Timedelta(hours=1)
        except Exception:  # noqa: BLE001 — unparseable stamp
            return False
        return bool(bar_ts >= created_ts - 2 * duration)

    def _corroboration(self, df, j: int) -> dict | None:
        """The multi-timeframe corroboration read (see the
        module docstring): the fact that turns a measured
        coil + sequence into a hypothesis.  None = the
        market's wider state does not corroborate — no
        signal, and the scan's no_setup record is the
        abstention."""
        snap = self._situation
        # Causality (vol lane audit): a timestamped snapshot
        # is the market state AS OF its creation — applying
        # it to bars long before that is lookahead (a future
        # contracting read minting a past hypothesis).
        # Bars older than two formation bars before the
        # snapshot take the causal frame-structure read
        # below; a snapshot inside its window that does not
        # corroborate still blocks (no fallback shopping).
        # An untimestamped snapshot is the caller's assertion
        # that it applies to the scan (research fixtures).
        if isinstance(snap, dict) and df is not None \
                and self._snapshot_applies(snap, df, j):
            per_tf = snap.get("per_tf")
            if not isinstance(per_tf, dict):
                return None
            own = per_tf.get(self._tf)
            phase = own.get("structure_phase") \
                if isinstance(own, dict) else None
            for tf in sorted(k for k in per_tf
                             if isinstance(k, str)):
                if tf == self._tf:
                    continue
                state = per_tf.get(tf)
                if not isinstance(state, dict):
                    continue
                vol = state.get("volatility")
                if isinstance(vol, dict) \
                        and vol.get("atr_state") == "contracting":
                    return {"source": "situation",
                            "by_tf": tf,
                            "formation_phase": phase,
                            "situation_id":
                                snap.get("situation_id")}
            return None
        try:
            regime = classify_regime(df.iloc[:j + 1])
        except Exception:
            return None
        if regime is not None \
                and regime.structure == "compression":
            return {"source": "frame_structure",
                    "by_tf": None, "situation_id": None}
        return None

    # -- arming (the runner's detection journal) --------------

    def pending_state(self, df) -> dict | None:
        """The family's live ARM as of the frame's last
        closed bar: a coil awaiting its trigger (phase
        "coil") or a triggered escape awaiting acceptance /
        rejection (phase "triggered") — with the
        corroboration read attached (an uncorroborated coil
        is a detection, not yet a hypothesis; the arm record
        says which).  None when no sequence is live.  The
        runner journals arm transitions from this read; the
        read itself is pure."""
        try:
            if df is None or len(df) < 2:
                return None
        except TypeError:
            return None
        j = len(df) - 1
        prep = _vol.PreparedFrame(df)
        if not prep.clock_ok:
            return None
        seq = _vol.sequence_at(prep, j)
        if seq is None or seq["phase"] not in (
                "coil", "triggered"):
            return None
        corr = self._corroboration(df, j)
        coil = seq["coil"]
        out = {
            "phase": seq["phase"],
            "formation_tf": self._tf,
            "coil": {
                "start_ts": _ts(df, coil["start"]),
                "end_ts": _ts(df, coil["end"]),
                "bars": coil["bars"],
                "high": coil["high"], "low": coil["low"],
                "mid": coil["mid"], "width": coil["width"],
                "atr": coil["atr"],
                "atr_ratio": coil["atr_ratio"],
                "bw_percentile": coil["bw_percentile"]},
            "corroborated": corr is not None,
            "corroboration": corr,
            "direction": (int(seq["direction"])
                          if seq["phase"] == "triggered"
                          else None),
            "trigger": None,
        }
        if seq["phase"] == "triggered":
            out["trigger"] = {
                "bar_ts": _ts(df, seq["trigger_bar"]),
                "close": float(prep.c[seq["trigger_bar"]])}
        return out

    # -- detection -------------------------------------------

    def _detect_at(self, prep: _vol.PreparedFrame, j: int,
                   df) -> GoldenSignal | None:
        raise NotImplementedError

    def _scan(self, df, start: int, end: int):
        """Yield (j, signal) for bars start..end.  One
        causal code path for live_signal and candidates:
        the prepared series are functions of the frame;
        each bar's sequence read sees bars <= that bar."""
        prep = _vol.PreparedFrame(df)
        for j in range(start, end + 1):
            sig = self._detect_at(prep, j, df)
            if sig is not None:
                yield j, sig

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or isinstance(t, bool) \
                or not isinstance(t, (int,)) \
                or t < 0 or t >= len(df):
            return []
        # Timestamp cursor: an index cursor dies on a
        # sliding capped frame (t pins at cap-1 and every
        # later bar compares <= processed).  Scan bars
        # after the last processed TIMESTAMP; legacy
        # index-only state falls back to the index.
        start = self._processed + 1
        if self._processed_ts is not None:
            start = t + 1
            for k in range(t + 1):
                if str(df.index[k]) > self._processed_ts:
                    start = k
                    break
        elif t <= self._processed:
            start = 0  # frame replaced/slid under the cursor
        out = [sig for _j, sig in self._scan(df, start, t)] \
            if start <= t else []
        self._processed = t
        self._processed_ts = str(df.index[t])
        return out

    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None) -> list[Candidate]:
        """Batch scan.  ``exit_mode`` selects the exit arm:

        - "control" (default): ``simulate_signal_v2`` as today —
          the partial+trail exit (50% at the first pool >= 1.0R,
          the rest trailing).
        - "ladder": the S1 Nina ladder (``simulate_signal_v2``
          with ``ExitConfig(nina_ladder=True)``) — TP1/TP2 at the
          coil's own targets, the runner on v2's trail, the 1.50R
          floor on the actual fill (refuse when no structural
          target clears it).

        The default is ``default_exit_mode``; the A/B in
        tests/test_gs_vol.py compares the arms on the same
        windows and the default follows its rule.  The entry set
        is identical in both arms — only the exit differs (the
        ladder may refuse sub-floor setups and drop unresolved
        ones; it never invents a trade).
        """
        mode = exit_mode or self.default_exit_mode
        if mode not in ("control", "ladder"):
            return []
        df = getattr(ctx, "df", None)
        try:
            if df is None or len(df) < 60:
                return []
        except TypeError:
            return []
        out: list[Candidate] = []
        exits = (ExitConfig(nina_ladder=True)
                 if mode == "ladder" else None)
        for j, sig in self._scan(df, 0, len(df) - 1):
            oc = simulate_signal_v2(df, sig, exits=exits)
            if oc is None:
                continue
            side = "long" if sig.direction > 0 else "short"
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=float(sig.score),
                thesis=(f"{self.name} {side} @ "
                        f"{sig.entry_ref:.1f} (bar {j}): "
                        f"{'; '.join(sig.factors)}; "
                        f"exit arm: {mode}"),
                context=dict(sig.live_context or {})))
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "processed_ts": self._processed_ts}

    def import_state(self, state: dict) -> None:
        # Total: corrupt persisted state resets the cursor
        # (re-scan is safe; a crash loop is not).
        if not isinstance(state, dict):
            self._processed, self._processed_ts = -1, None
            return
        raw = state.get("processed", -1)
        self._processed = raw if type(raw) is int \
            and -1 <= raw <= 10 ** 7 else -1
        ts = state.get("processed_ts")
        self._processed_ts = None
        if type(ts) is str and ts and len(ts) <= 64:
            # A timestamp, never free text (round11): a
            # secret/control processed_ts journalled verbatim.
            try:
                import pandas as _pd
                parsed = _pd.Timestamp(ts)
                if not _pd.isna(parsed):
                    self._processed_ts = ts
            except Exception:  # noqa: BLE001 - junk absent
                self._processed_ts = None

    # -- shared signal construction ---------------------------

    def _context(self, df, prep, seq, corr, *, hypothesis,
                 terms) -> dict:
        coil = seq["coil"]
        entry_tf = _vol.ENTRY_TF_DOWN.get(self._tf, "M5")
        # Slice S3 (audit §1/§2 (d)): the holding horizon is a
        # property of the setup, so it rides the signal.  The
        # family is intraday (H4/H1/M15 clocks); the position is
        # expected to reach the impulse extreme within one
        # validity window (16 management bars), and the setup
        # itself expires at fire time unless the acceptance /
        # rejection close that fired it still holds — the void
        # level is the coil edge in the escape's direction.
        edge = float(coil["high"] if seq["direction"] > 0
                     else coil["low"])
        expiry_condition = (
            "the acceptance close must still be beyond the coil "
            "edge at fire time; a close back inside the coil "
            "voids the setup"
            if hypothesis == "expansion_escape" else
            "the rejection close must still be inside the coil "
            "at fire time; a re-acceptance beyond the coil edge "
            "voids the fade")
        context = {
            "family": FAMILY,
            "hypothesis": hypothesis,
            "formation_tf": self._tf,
            "entry_tf": entry_tf,
            # The two additive wiring facts the runner's
            # shared builders read (management_block_for's
            # context clock; the book's per-scenario
            # clocks).  No other family's signals carry
            # these keys — their blocks are untouched.
            "management_context_timeframe": self._tf,
            "scenario_clocks": {
                "formation_tf": self._tf,
                "refinement_tf": None,
                "trigger_tf": self._tf,
                "entry_tf": entry_tf,
                "management_tf": self._tf},
            "coil": {
                "start_ts": _ts(df, coil["start"]),
                "end_ts": _ts(df, coil["end"]),
                "bars": coil["bars"],
                "high": coil["high"], "low": coil["low"],
                "mid": coil["mid"], "width": coil["width"],
                "atr": coil["atr"],
                "atr_ratio": coil["atr_ratio"],
                "bw_percentile": coil["bw_percentile"]},
            "trigger": {
                "bar_ts": _ts(df, seq["trigger_bar"]),
                "close": float(prep.c[seq["trigger_bar"]])},
            "corroboration": dict(corr),
            "situation_id": corr.get("situation_id"),
            "invalidation_terms": list(terms),
            "holding_horizon": "intraday",
            "expected_hold_bars": 16,
            "setup_expiry": {
                "condition": expiry_condition,
                "void_level": edge,
                "void_side": "long" if seq["direction"] > 0
                             else "short",
            },
        }
        # Slice S3 (audit §1/§2 (f)): the coil is the re-entry
        # zone this playbook offers — stamped explicitly on the
        # signal so the offer is visible (the runner's S1 anchor
        # resolution reads the same coil; the stamp changes no
        # behaviour, it names the anchor the order path will use).
        anchor = resolve_reentry_anchor(
            playbook=self.name, signal=None,
            ctx={"live_context": context})
        if anchor is not None:
            context["reentry_anchor"] = anchor
        return context

    def _signal(self, *, index, timestamp, direction, score,
                factors, entry_ref, invalidation, targets, atr,
                context) -> GoldenSignal:
        sig = GoldenSignal(
            index=index, timestamp=timestamp,
            direction=direction, score=float(score),
            kind=self.name, factors=list(factors),
            entry_zone=(float(entry_ref), float(entry_ref)),
            entry_ref=float(entry_ref),
            invalidation=float(invalidation),
            targets=[float(t) for t in targets],
            atr=float(atr))
        sig.live_context = dict(context)
        return sig


class VolExpansionEscapePlaybook(_VolExpansionBase):
    name = "vol_expansion_escape"
    _phase = "accepted"
    description = (
        "Volatility expansion escape: a multi-timeframe-"
        "corroborated volatility coil (Bollinger squeeze run "
        "+ ATR contraction) escapes on a displacement close; "
        "entry at the ACCEPTANCE close — the following bar "
        "whose whole range holds beyond the coil.  Stop just "
        "inside the coil edge; target the measured move."
    )
    context_description = (
        "Volatility state, any session: squeeze run >= 5 bars "
        "with ATR contracting on the formation TF (H4/H1/M15), "
        "corroborated by another TF's contracting state in "
        "the MarketSituation; displacement trigger close "
        "beyond the coil edge + 0.25 ATR; acceptance = a "
        "following close (within 3 bars) beyond the edge with "
        "the bar's whole range beyond it.  A close back "
        "inside voids the escape."
    )

    def _detect_at(self, prep, j, df):
        seq = _vol.sequence_at(prep, j)
        if seq is None or seq["phase"] != "accepted" \
                or seq["event_bar"] != j:
            return None
        corr = self._corroboration(df, j)
        if corr is None:
            return None
        geo = _vol.escape_geometry(prep, seq)
        if geo is None:
            return None
        d = int(seq["direction"])
        a = int(seq["event_bar"])
        score = 64.0 + (4.0 if prep.body_dominated(a, d)
                        else 0.0)
        terms = [
            f"{self._tf} close back inside the compression "
            f"range (beyond {geo['edge']:.2f}) voids the "
            "escape — the follow-through is the trade; the "
            "return inside is the thesis exit (Pass 6 plan)",
            "no acceptance within "
            f"{_vol.ACCEPT_WINDOW_BARS} formation bars of "
            "the trigger = drift, not expansion — no entry "
            "was taken",
        ]
        context = self._context(
            df, prep, seq, corr, hypothesis="expansion_escape",
            terms=terms)
        context["acceptance"] = {
            "bar_ts": _ts(df, a), "close": geo["entry"],
            "edge": geo["edge"]}
        # Slice S3 (audit §1 (a)/(c)): the R floor assessment
        # on the entry reference rides the signal (the harness
        # re-measures it on the actual fill at order time; the
        # fill re-measurement is the Group C follow-up).
        context["r_floor"] = assess_r_floor(
            entry_fill=geo["entry"], stop=geo["stop"],
            direction=d, targets=geo["targets"], spread=0.0)
        return self._signal(
            index=j, timestamp=df.index[j], direction=d,
            score=score,
            factors=["vol_expansion_escape", "squeeze_coil",
                     "atr_contraction", "displacement_trigger",
                     "acceptance_close"],
            entry_ref=geo["entry"], invalidation=geo["stop"],
            targets=geo["targets"], atr=geo["atr"],
            context=context)


class VolFailedExpansionPlaybook(_VolExpansionBase):
    name = "vol_failed_expansion"
    _phase = "rejected"
    description = (
        "Failed volatility expansion: an escape trigger out "
        "of a corroborated coil is REJECTED — a close back "
        "inside the coil within the acceptance window.  Fade "
        "toward the coil mid, then the opposite edge; stop "
        "beyond the escape's excursion extreme."
    )
    context_description = (
        "The mirror of vol_expansion_escape: same coil and "
        "trigger; the resolution is a close back inside the "
        "coil before any acceptance (within 3 formation bars "
        "of the trigger).  A close back beyond the escape "
        "extreme voids the rejection."
    )

    def _detect_at(self, prep, j, df):
        seq = _vol.sequence_at(prep, j)
        if seq is None or seq["phase"] != "rejected" \
                or seq["event_bar"] != j:
            return None
        corr = self._corroboration(df, j)
        if corr is None:
            return None
        geo = _vol.failed_geometry(prep, seq)
        if geo is None:
            return None
        d = int(seq["direction"])      # the escape's direction
        r = int(seq["event_bar"])
        score = 62.0 + (4.0 if prep.body_dominated(r, -d)
                        else 0.0)
        terms = [
            f"{self._tf} close back beyond the escape "
            f"extreme {geo['extreme']:.2f} voids the "
            "rejection — the escape was real after all",
            "price re-accepting beyond the coil edge ends "
            "the fade (thesis exit, Pass 6 plan)",
        ]
        context = self._context(
            df, prep, seq, corr,
            hypothesis="failed_expansion", terms=terms)
        context["rejection"] = {
            "bar_ts": _ts(df, r), "close": geo["entry"],
            "escape_direction": d, "extreme": geo["extreme"]}
        # Slice S3 (audit §2 (a)/(c)): the R floor assessment
        # on the entry reference rides the signal (the harness
        # re-measures it on the actual fill at order time; the
        # fill re-measurement is the Group C follow-up).
        context["r_floor"] = assess_r_floor(
            entry_fill=geo["entry"], stop=geo["stop"],
            direction=-d, targets=geo["targets"], spread=0.0)
        return self._signal(
            index=j, timestamp=df.index[j], direction=-d,
            score=score,
            factors=["vol_failed_expansion", "squeeze_coil",
                     "atr_contraction", "displacement_trigger",
                     "rejection_close_inside"],
            entry_ref=geo["entry"], invalidation=geo["stop"],
            targets=geo["targets"], atr=geo["atr"],
            context=context)


VOL_PLAYBOOKS = (
    VolExpansionEscapePlaybook,
    VolFailedExpansionPlaybook,
)
