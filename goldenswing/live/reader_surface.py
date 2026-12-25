"""Reader evidence, presented — one surface model for every surface.

The Paul reader (``live/chart_read.py`` + ``live/tf_reader.py``)
measures per-TF chart reads, TF agreement, confluence at the zone,
the entry-source decision and the setup's validity state.  Before
this module each surface presented a different fragment of that
evidence, or none:

- the Telegram take card appended two raw lines (the confluence
  note with jargon pieces like ``fib_flip:H1@0.5`` and the
  entry-source reason) — no agreement, no per-TF bias, no validity;
- the reader chart page drew bars/fib/trendlines but named none of
  the reads behind them (no POC, no agreement, no validity);
- the signal web showed NO reader evidence at all — its status hub
  re-measured trend with a different tool (``charts.structure``),
  so the web and the engine could disagree without saying so;
- /status and the dashboard/terminal pages showed no reader state;
- there was no CLI to run the reader on an export and read it.

This module is the one presentation layer: ``reader_surface_model``
turns a reader measurement (the dict ``_reader_measure`` returns,
or the same shape rebuilt from journal dicts) into a verdict-first,
plain-words model; ``render_reader_text`` renders it for Telegram
and the CLI; the web surfaces render the same model as a table.
Numbers are the reader's own, never re-measured here; a TF with no
read says so (missing is not flat); absent evidence is named, never
filled in.

Design provenance (design-first; names + links in the lane record):
- MTF Candle Bias Table, jferheart, TradingView — one at-a-glance
  table, a row per timeframe, a bias score row: the per-TF table
  shape (bias / phase / state per TF, agreement as the headline).
- NextGet Crypto Trading Terminal, Anthony Avi, Dribbble — verdict
  and key numbers first, supporting panels calm around them: the
  compact card order (verdict line, then evidence lines).
- Mobbin dashboard patterns / Fey panel (via Mobbin's dashboard
  study) — the panel beside the chart says what the chart means in
  plain language: every row carries its meaning, no raw codes.
- Finance Dashboard Workspace, @wrapcoders, 21st.dev — already the
  signal web's shell; the reader section sits inside it in that
  surface's own HUD language, not a copied skin.
"""
from __future__ import annotations

import math
import sys

from .chart_read import READER_TFS
from .chart_read import _clean_text as _scrub_text

_BIAS_WORD = {1: "long", -1: "short", 0: "flat"}
_STATE_WORD = {
    "agree": "agrees",
    "conflict": "fights it",
    "neutral": "no direction",
    "missing": "no data",
}
_DECISION_WORD = {
    "hunt": "hunt the entry on the lower timeframe",
    "setup": "use the setup's own entry",
    "wait": "WAIT — no lower timeframe confirms yet",
}


def _stored_str(value):
    """Plain stored text of a str (subclass claims ignored)."""
    if not isinstance(value, str):
        return None
    try:
        return str.__str__(value)
    except Exception:  # noqa: BLE001
        return None


def _clean_text(value, cap=200) -> str:
    """Surface free text, secret/claim-scrubbed (reader14c):
    confusable/invisible/encoded credential dress in a reason
    or as-of stamp never renders; honest fields survive."""
    stored = _stored_str(value)
    if stored is None:
        return ""
    return _scrub_text(stored, cap).strip()


# Callback TOCTOU (reader14c): a read getter rebinding the
# surface vocabulary mid-model cannot mint a TAKE row or a
# secret entry line; import-time words are restored after
# every freeze and before rendering.
_GUARDED = (
    ("_BIAS_WORD", tuple(_BIAS_WORD.items())),
    ("_STATE_WORD", tuple(_STATE_WORD.items())),
    ("_DECISION_WORD", tuple(_DECISION_WORD.items())),
    ("READER_TFS", tuple(READER_TFS)),
)


def _restore_guarded(_guarded=_GUARDED) -> None:
    for _name, _value in _guarded:
        _want = dict(_value) if _name != "READER_TFS" \
            else tuple(_value)
        if globals().get(_name) != _want:
            globals()[_name] = _want


def _numpy_scalar(value):
    """A real numpy scalar (module strings are forgeable), or
    None: np.bool_/np.str_ dress is not a number."""
    numpy = sys.modules.get("numpy")
    if numpy is None or not isinstance(value, numpy.generic):
        return None
    return value


def _exact_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        try:
            return int.__int__(value)
        except Exception:  # noqa: BLE001
            return None
    scalar = _numpy_scalar(value)
    if scalar is not None and type(scalar).__name__.startswith(
            ("int", "uint")):
        try:
            return int(scalar)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _snapshot(value) -> dict:
    """Stored items, exact-str keys, first wins (lying dict /
    duplicate lying key / TOCTOU get cannot swap facts)."""
    if not isinstance(value, dict):
        return {}
    out = {}
    try:
        # Bounded scan of stored items; keys past the cap are
        # absent (fail-closed), never a stall.
        for scanned, (key, val) in enumerate(dict.items(value)):
            if scanned >= 8192:
                break
            if type(key) is str and key not in out:
                out[key] = val
    except Exception:  # noqa: BLE001
        return {}
    return out


def _seq_list(value, cap):
    """Stored items of a list/tuple, capped — an evil subclass
    ``__iter__`` never runs."""
    if isinstance(value, list):
        return list.__getitem__(value, slice(None, cap))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None, cap)))
    return []


def _freeze_reads(reads, fields) -> dict:
    """One frozen plain dict per TF, or None when absent: each
    field read once (flipping getters cannot split headline
    from rows), identity aliases count once, and a read whose
    own ``tf`` contradicts its key is missing."""
    reads = _snapshot(reads)
    out = {}
    seen = set()
    for tf in READER_TFS:
        read = reads.get(tf)
        if read is None or id(read) in seen:
            out[tf] = None
            continue
        seen.add(id(read))
        if isinstance(read, dict):
            snap = _snapshot(read)
            if _stored_str(snap.get("tf", tf)) != tf:
                out[tf] = None
                continue
            out[tf] = {name: snap.get(name) for name in fields}
        else:
            if _stored_str(_read_field(read, "tf", tf)) != tf:
                out[tf] = None
                continue
            out[tf] = {name: _read_field(read, name)
                       for name in fields}
        if "phase" in fields and "bias" in fields:
            _phase = _stored_str(out[tf].get("phase"))
            _bias = _direction(out[tf].get("bias"))
            if (_phase == "range" and _bias) or (
                    _phase == "trend" and not _bias):
                out[tf] = None
    _restore_guarded()
    return out


def _read_field(read, name, default=None):
    if read is None:
        return default
    if isinstance(read, dict):
        return _snapshot(read).get(name, default)
    try:
        return getattr(read, name, default)
    except Exception:  # noqa: BLE001
        return default


def _direction(value) -> int:
    v = _exact_int(value)
    return v if v in (1, -1) else 0


def _price(value) -> float | None:
    if isinstance(value, (bool, str, bytes)):
        return None
    try:
        if isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, float):
            v = float.__float__(value)
        elif (_numpy_scalar(value) is not None and
                type(value).__name__.startswith(
                    ("int", "uint", "float", "longdouble"))) \
                or (type(value).__module__ == "decimal"
                    and "decimal" in sys.modules and isinstance(
                        value, sys.modules["decimal"].Decimal)):
            v = float(value)
        else:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and 1e-9 < v < 1e15 else None


def _dict_or_empty(value) -> dict:
    return _snapshot(value)


def _tf_list(value) -> list:
    """Agreement TF names, sanitized: real reader TFs only,
    de-duplicated, order kept.  A bare string is not a list."""
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for tf in _seq_list(value, 64):
        stored = _stored_str(tf)
        if stored in READER_TFS and stored not in out:
            out.append(stored)
    return out


def _piece_words(piece: str) -> str:
    """One confluence piece code in plain words."""
    if piece == "fresh_zone":
        return "the zone is fresh (lightly tested)"
    kind, _, rest = piece.partition(":")
    tf, _, frac = rest.partition("@")
    if kind in ("trendline", "fib_flip", "poc") and not tf:
        return piece
    if kind == "trendline":
        return f"{tf} trendline runs with the trade"
    if kind == "fib_flip":
        return f"zone sits on the {tf} fib {frac} flip level"
    if kind == "poc":
        return f"{tf} point of control (most-traded price) is at the zone"
    return piece


def reader_surface_model(reader_data, *, direction: int = 0,
                         as_of: str = "") -> dict:
    """The verdict-first plain-words model of one reader measurement.

    ``reader_data`` is the ``_reader_measure`` shape:
    ``{chart_reads, tf_agreement, confluence, validity,
    entry_source}`` (chart_reads values ChartRead or journal dicts,
    None = missing).  ``direction`` is the candidate's (+1/-1);
    0 means no candidate — agreement is then read against the
    majority, and the verdict says so.  Absent reader data yields
    an explicit absent model, never an invented read.
    """
    reader_data = _snapshot(reader_data)
    if not reader_data:
        return {"available": False,
                "verdict_line": "Reader: no measurement — the reader "
                                "did not run for this candidate.",
                "rows": [], "confluence_line": "",
                "entry_line": "", "validity_line": "",
                "as_of": _clean_text(as_of, 64)}
    reads = _freeze_reads(reader_data.get("chart_reads"), (
        "bias", "phase", "poc", "ote_band", "bars_count",
        "displacement", "displacement_direction",
        "acceptance", "acceptance_direction"))
    has_reads = any(read is not None for read in reads.values())
    agreement = _dict_or_empty(reader_data.get("tf_agreement"))
    confluence = _dict_or_empty(reader_data.get("confluence"))
    entry_source = _dict_or_empty(reader_data.get("entry_source"))
    validity = _dict_or_empty(reader_data.get("validity"))
    direction = _direction(direction)
    if has_reads:
        # Headline counts come from the reads themselves, never
        # from agreement lists that may be stale beside them.
        agree, conflict, neutral, missing = [], [], [], []
        votes = {1: 0, -1: 0}
        for tf in READER_TFS:
            read = reads.get(tf)
            if read is None:
                missing.append(tf)
                continue
            bias = _direction(read.get("bias"))
            if bias:
                votes[bias] += 1
            if bias == 0:
                neutral.append(tf)
            elif direction and bias == direction:
                agree.append(tf)
            elif direction:
                conflict.append(tf)
        majority = (1 if votes[1] > votes[-1]
                    else -1 if votes[-1] > votes[1] else 0)
        if not direction and majority:
            agree = [tf for tf in READER_TFS
                     if reads.get(tf) is not None
                     and _direction(reads[tf].get("bias")) == majority]
            conflict = [tf for tf in READER_TFS
                        if reads.get(tf) is not None
                        and _direction(reads[tf].get("bias"))
                        == -majority]
    else:
        agree = _tf_list(agreement.get("agree"))
        conflict = [tf for tf in _tf_list(agreement.get("conflict"))
                    if tf not in agree]
        neutral = [tf for tf in _tf_list(agreement.get("neutral"))
                   if tf not in agree and tf not in conflict]
        missing = [tf for tf in _tf_list(agreement.get("missing"))
                   if tf not in agree and tf not in conflict
                   and tf not in neutral]
        # TFs named in no list are missing, never vanished; and
        # the majority is derived from the lists themselves — a
        # stored majority contradicting its own agree/conflict
        # counts must not headline the opposite verdict.
        named = set(agree + conflict + neutral + missing)
        missing += [tf for tf in READER_TFS if tf not in named]
        ref_sign = direction or _direction(
            agreement.get("majority")) or 1
        majority = (ref_sign if len(agree) > len(conflict)
                    else -ref_sign if len(conflict) > len(agree)
                    else 0)
    ref = direction if direction else majority
    if direction:
        side = "long" if direction > 0 else "short"
        # Structure clocks (D1/H4/H1) outrank an LTF majority in
        # the headline: four fast clocks agreeing while structure
        # fights is a split read, never "timeframes back it"
        # (real export 2026-12-11: H4/H2 short, M15-M1 long).
        structure = [_direction(reads[tf].get("bias"))
                     for tf in ("D1", "H4", "H1")
                     if reads.get(tf) is not None]
        struct_for = sum(1 for b in structure if b == direction)
        struct_against = sum(1 for b in structure
                             if b == -direction)
        if struct_against > struct_for and majority == direction:
            head = (f"Lower timeframes back the {side}, "
                    f"structure fights it")
        elif struct_for > struct_against and majority == -direction:
            head = (f"Structure backs the {side}, "
                    f"lower timeframes fight it")
        elif majority == direction:
            head = f"Timeframes back the {side}"
        elif majority == -direction:
            head = f"Timeframes fight the {side}"
        else:
            head = f"Timeframes are split on the {side}"
    elif majority:
        head = (f"Timeframes lean {'long' if majority > 0 else 'short'} "
                f"(no candidate — read against the majority)")
    else:
        head = "Timeframes give no direction"
    verdict_line = (
        f"{head}: {len(agree)} agree ({', '.join(agree) or 'none'}), "
        f"{len(conflict)} fight it ({', '.join(conflict) or 'none'}), "
        f"{len(neutral)} flat ({', '.join(neutral) or 'none'}), "
        f"{len(missing)} missing ({', '.join(missing) or 'none'}).")
    rows = []
    for tf in READER_TFS:
        read = reads.get(tf)
        if read is None:
            rows.append({"tf": tf, "state": "missing",
                         "bias_word": "no data", "phase": "",
                         "poc": None, "ote_band": None,
                         "reaction": "", "bars_count": 0})
            continue
        bias = _direction(read.get("bias"))
        if bias == 0:
            state = "neutral"
        elif ref and bias == ref:
            state = "agree"
        elif ref:
            state = "conflict"
        else:
            state = "neutral"
        disp = _stored_str(read.get("displacement")) or "absent"
        if disp not in ("absent", "none", "weak", "strong"):
            disp = "absent"
        acc = _stored_str(read.get("acceptance")) or "absent"
        if acc not in ("absent", "accepted", "forming", "rejected"):
            acc = "absent"
        # Reaction dissent (reader14c): acceptance in the
        # opposite direction to displacement is no reaction.
        if disp in ("weak", "strong") and acc != "absent" \
                and _direction(read.get(
                    "acceptance_direction")) not in (
                        0, _direction(read.get(
                            "displacement_direction"))):
            acc = "absent"
        reaction = ""
        if disp != "absent" or acc != "absent":
            reaction = f"displacement {disp}, acceptance {acc}"
        ote = _seq_list(read.get("ote_band"), 2)
        ote_band = None
        if len(ote) == 2:
            lo, hi = _price(ote[0]), _price(ote[1])
            if lo is not None and hi is not None \
                    and lo <= hi <= lo * 1.25:
                ote_band = [lo, hi]
        bars = _exact_int(read.get("bars_count"))
        rows.append({
            "tf": tf, "state": state,
            "bias_word": _BIAS_WORD.get(bias, "flat"),
            "phase": (_stored_str(read.get("phase"))
                      if _stored_str(read.get("phase"))
                      in ("trend", "range", "unknown") else ""),
            "poc": _price(read.get("poc")),
            "ote_band": ote_band,
            "reaction": reaction,
            "bars_count": min(10_000_000, max(0, bars or 0)),
        })
    raw_pieces = confluence.get("pieces")
    pieces = []
    if isinstance(raw_pieces, (list, tuple)):
        seen_pieces = set()
        for raw in _seq_list(raw_pieces, 32):
            piece = _stored_str(raw)
            if piece is None or piece in seen_pieces:
                continue
            # Only real confluence piece shapes render; forged /
            # duplicate / homoglyph pieces cannot inflate the count.
            kind, _, rest = piece.partition(":")
            piece_tf, _, frac = rest.partition("@")
            valid = piece == "fresh_zone" or (
                kind in ("trendline", "poc")
                and piece_tf in READER_TFS and not frac) or (
                kind == "fib_flip" and piece_tf in READER_TFS
                and frac in ("0.5", "0.618", "0.786"))
            if valid:
                seen_pieces.add(piece)
                pieces.append(_piece_words(piece))
    zone = _dict_or_empty(confluence.get("zone"))
    z_top, z_bottom = _price(zone.get("top")), _price(zone.get("bottom"))
    if z_top is not None and z_bottom is not None \
            and z_bottom <= z_top <= z_bottom * 1.25:
        zone_tf = _stored_str(zone.get("tf"))
        where = (f"zone {z_bottom:,.1f}–{z_top:,.1f} "
                 f"({zone_tf if zone_tf in READER_TFS else '?'})")
    else:
        where = "no zone measured"
    if z_top is not None and z_bottom is not None \
            and z_bottom <= z_top <= z_bottom * 1.25:
        _mid = (z_top + z_bottom) / 2
        for _row in rows:
            if _row["poc"] is not None and not (
                    _mid / 2 <= _row["poc"] <= _mid * 2):
                _row["poc"] = None
            if _row["ote_band"] is not None and not all(
                    _mid / 2 <= v <= _mid * 2
                    for v in _row["ote_band"]):
                _row["ote_band"] = None
    votes = _direction(confluence.get("direction"))
    confluence_line = (
        f"Confluence ({where}): "
        + ("; ".join(pieces) if pieces else "no pieces met")
        + f" ({len(pieces)} piece(s)"
        # Forged vote (reader14c): a stored direction beside
        # fewer than two real pieces is not enough to vote.
        + (", enough to vote" if votes and votes == ref
           and len(pieces) >= 2
           else ", not enough to vote") + ").")
    decision = _stored_str(entry_source.get("decision")) or ""
    entry_line = ""
    if decision in _DECISION_WORD:
        reason = _clean_text(entry_source.get("reason"), 300)
        entry_line = (f"Entry: {_DECISION_WORD[decision]}"
                      + (f" — {reason}" if reason else ""))
    validity_line = ""
    if validity:
        # Exact bools only: "false" strings read broken/absent,
        # never intact.
        zone_ok = validity.get("zone_intact") \
            if type(validity.get("zone_intact")) is bool else None
        thesis_ok = validity.get("thesis_intact") \
            if type(validity.get("thesis_intact")) is bool else None
        holds = validity.get("holds") \
            if type(validity.get("holds")) is bool else None
        if holds is None and zone_ok is not None \
                and thesis_ok is not None:
            holds = zone_ok and thesis_ok
        if holds and (zone_ok is False or thesis_ok is False):
            holds = False
        if holds and not (zone_ok is True
                          and thesis_ok is True):
            # Forged authority (reader14c): holds without both
            # legs measured is unmeasured, never "still holds".
            holds = None
        bits = []
        if holds is not None:
            bits.append("idea still holds" if holds
                        else "idea no longer holds")
        if zone_ok is not None:
            bits.append("zone intact" if zone_ok else "zone broken")
        if thesis_ok is not None:
            bits.append("thesis intact" if thesis_ok
                        else "thesis broken")
        stop_at = _price(validity.get("stop_belongs_at"))
        moved = _price(validity.get("entry_moved_to"))
        # Foreign-scale stop/entry (reader14c): bound to the
        # zone scale, and to each other when no zone anchors.
        _anchor = (z_top + z_bottom) / 2 if (
            z_top is not None and z_bottom is not None
            and z_bottom <= z_top <= z_bottom * 1.25) else None
        if _anchor is not None:
            if stop_at is not None and not (
                    _anchor / 2 <= stop_at <= _anchor * 2):
                stop_at = None
            if moved is not None and not (
                    _anchor / 2 <= moved <= _anchor * 2):
                moved = None
        elif stop_at is not None and moved is not None \
                and not (moved / 2 <= stop_at <= moved * 2):
            stop_at = moved = None
        if stop_at is not None:
            bits.append(f"stop belongs at {stop_at:,.1f}")
        if moved is not None:
            bits.append(f"entry moved to {moved:,.1f}")
        left = _exact_int(validity.get("reentry_left"))
        if left is not None:
            bits.append(f"{min(2, max(0, left))} re-entry "
                        f"attempt(s) left")
        if bits:
            validity_line = "Validity: " + "; ".join(bits) + "."
    return {"available": True, "verdict_line": verdict_line,
            "rows": rows, "confluence_line": confluence_line,
            "entry_line": entry_line, "validity_line": validity_line,
            "majority": majority, "direction": direction,
            "as_of": _clean_text(as_of, 64)}


def render_reader_text(model: dict, *, compact: bool = False) -> str:
    """The model as text — Telegram card (compact) or CLI (full).

    Compact keeps the ``reader:`` prefix the take card has always
    carried, then verdict first and one line per evidence kind.
    Full adds the per-TF table (the MTF bias-table shape).
    """
    model = _snapshot(model)
    _restore_guarded()
    if model.get("available") is not True:
        # A forged "false" string is absent, and its verdict
        # line is not echoed as if the reader had spoken.
        return "reader: Reader: no measurement — the reader " \
            "did not run for this candidate."
    lines = [f"reader: {_clean_text(model.get('verdict_line'), 500)}"]
    for key in ("confluence_line", "entry_line", "validity_line"):
        cleaned = _clean_text(model.get(key), 500)
        if cleaned:
            lines.append(cleaned)
    if not compact:
        lines.append("")
        lines.append(f"{'TF':<5}{'bias':<8}{'phase':<9}{'state':<14}"
                     f"{'POC':>10}  reaction")
        rows = model.get("rows")
        for r in _seq_list(rows, 32):
            if not isinstance(r, dict):
                continue
            r = _snapshot(r)
            poc_v = _price(r.get("poc"))
            poc = f"{poc_v:,.1f}" if poc_v is not None else "—"
            tf = _stored_str(r.get("tf"))
            bias_word = _stored_str(r.get("bias_word"))
            state = _stored_str(r.get("state"))
            lines.append(
                f"{tf if tf in READER_TFS else '?':<5}"
                f"{bias_word if bias_word in _BIAS_WORD.values() else 'flat':<8}"
                f"{_stored_str(r.get('phase')) if _stored_str(r.get('phase')) in ('trend', 'range', 'unknown') else '':<9}"
                f"{_STATE_WORD.get(state, 'no direction'):<14}"
                f"{poc:>10}  {_clean_text(r.get('reaction'), 200)}")
        as_of = _clean_text(model.get("as_of"), 64)
        if as_of:
            lines.append(f"as of {as_of} (closed bars only)")
    return "\n".join(lines)


def measure_reader_on_frames(frames, *, direction: int = 0,
                             level=None, stop=None, zone=None,
                             birth_tf: str = "H1",
                             playbook: str = "reader_surface") -> dict:
    """Run the real reader on frames and return reader_data shape.

    The same measurement the runner makes at fire time
    (``_reader_measure``), minus journal/registry: read every TF,
    agreement, confluence (fib-flip zone on the birth TF when no
    zone is given — the runner's own fallback), entry source,
    validity.  Used by the signal web and the CLI so those surfaces
    show the reader's evidence, not a re-measurement beside it.
    """
    from .tf_reader import TFReader

    frames = _snapshot(frames)
    direction = _direction(direction)
    level, stop = _price(level), _price(stop)
    birth_tf = _stored_str(birth_tf)
    # A respelled/confusable birth TF is unknown, never
    # guessed as H1 (reader14c); TFReader names it and waits.
    birth_known = birth_tf in READER_TFS
    playbook = _clean_text(playbook, 128) or "reader_surface"
    reader = TFReader(frames)
    reads = reader.read_all(direction=direction, level=level,
                            stop=stop)
    if zone is None and direction and birth_known:
        try:
            from .zones import fib_flip_zone_dict
            zone = fib_flip_zone_dict(
                reader.frames.get(birth_tf),
                direction=direction, tf=birth_tf)
        except Exception:  # noqa: BLE001 — no flip zone measured
            # means no zone, never an invented one
            zone = None
    agreement = reader.tf_agreement(reads, direction)
    confluence = reader.confluence_read(
        reads, direction=direction, zone=zone)
    entry_source = reader.entry_source_decision(
        {"setup_id": playbook, "playbook": playbook,
         "birth_tf": birth_tf, "direction": direction},
        reads, confluence)
    validity = reader.validity_for(
        {"setup_id": playbook, "playbook": playbook,
         "birth_tf": birth_tf},
        reads, direction=direction, entry=level, stop=stop,
        invalidation=stop, zone=zone)
    return {"chart_reads": reads, "tf_agreement": agreement,
            "confluence": confluence, "validity": validity.to_dict(),
            "entry_source": entry_source}


def _load_export_frames(export_dir) -> dict:
    """TF -> closed bars from a gs-mt5-export directory (all TFs)."""
    from pathlib import Path

    import pandas as pd

    frames = {}
    for tf in READER_TFS:
        try:
            paths = sorted(
                Path(export_dir).glob(f"mt5-{tf}-*.csv"))
            if len(paths) != 1:
                # Duplicate exports for one TF are ambiguous
                # (reader14c): that TF is missing, never an
                # arbitrary glob winner at a foreign scale.
                continue
            # Bounded read; one corrupt export is that TF
            # missing (named), never a CLI crash.  The reader
            # itself rejects >1M bars as absent.
            frame = pd.read_csv(
                paths[0], parse_dates=["time"],
                index_col="time", nrows=1_000_001)
            cols = [str(c) for c in frame.columns]
            if len(cols) != len(set(cols)) or any(
                    c.rsplit(".", 1)[0] in (
                        "open", "high", "low", "close",
                        "volume", "tick_volume", "time")
                    and c.rsplit(".", 1)[-1].isdigit()
                    for c in cols if "." in c):
                continue  # duplicate/mangled OHLC column
            frames[tf] = frame
        except Exception:  # noqa: BLE001, S112 — corrupt export
            continue
    return frames


def main(argv=None) -> int:
    """CLI: run the reader on an export and print its evidence.

    ``python -m goldenswing.live.reader_surface --export DIR
    [--direction 1|-1] [--level X --stop Y] [--json]``
    """
    import argparse
    import json

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", required=True,
                    help="gs-mt5-export directory")
    ap.add_argument("--direction", type=int, default=0,
                    choices=(-1, 0, 1))
    def _finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError(
                f"not a finite price: {text}")
        return value
    ap.add_argument("--level", type=_finite_float, default=None)
    ap.add_argument("--stop", type=_finite_float, default=None)
    ap.add_argument("--birth-tf", default="H1")
    ap.add_argument("--json", action="store_true",
                    help="print the surface model as JSON")
    args = ap.parse_args(argv)
    frames = _load_export_frames(args.export)
    if not frames:
        print("no mt5-<TF>-*.csv frames in "
              + _clean_text(args.export, 200))
        return 1
    data = measure_reader_on_frames(
        frames, direction=args.direction, level=args.level,
        stop=args.stop, birth_tf=args.birth_tf)
    as_of = ""
    for tf in ("M5", "M15", "H1"):
        if tf in frames and len(frames[tf]):
            as_of = str(frames[tf].index[-1])
            break
    model = reader_surface_model(data, direction=args.direction,
                                 as_of=as_of)
    if args.json:
        print(json.dumps(model, indent=2, default=str))
    else:
        print(render_reader_text(model))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
