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

from .chart_read import READER_TFS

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


def _read_field(read, name, default=None):
    if read is None:
        return default
    if isinstance(read, dict):
        return read.get(name, default)
    return getattr(read, name, default)


def _piece_words(piece: str) -> str:
    """One confluence piece code in plain words."""
    if piece == "fresh_zone":
        return "the zone is fresh (lightly tested)"
    kind, _, rest = piece.partition(":")
    tf, _, frac = rest.partition("@")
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
    if not reader_data:
        return {"available": False,
                "verdict_line": "Reader: no measurement — the reader "
                                "did not run for this candidate.",
                "rows": [], "confluence_line": "",
                "entry_line": "", "validity_line": "",
                "as_of": as_of}
    reads = reader_data.get("chart_reads") or {}
    agreement = reader_data.get("tf_agreement") or {}
    confluence = reader_data.get("confluence") or {}
    entry_source = reader_data.get("entry_source") or {}
    validity = reader_data.get("validity") or {}
    majority = int(agreement.get("majority") or 0)
    ref = direction if direction in (1, -1) else majority
    agree = list(agreement.get("agree") or [])
    conflict = list(agreement.get("conflict") or [])
    neutral = list(agreement.get("neutral") or [])
    missing = list(agreement.get("missing") or [])
    if direction in (1, -1):
        side = "long" if direction > 0 else "short"
        # Structure clocks (D1/H4/H1) outrank an LTF majority in
        # the headline: four fast clocks agreeing while structure
        # fights is a split read, never "timeframes back it"
        # (real export 2026-12-11: H4/H2 short, M15-M1 long).
        structure = [int(_read_field(reads.get(tf), "bias", 0) or 0)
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
        # Re-derive agree/conflict against the majority for display.
        agree, conflict = [], []
        for tf in READER_TFS:
            bias = int(_read_field(reads.get(tf), "bias", 0) or 0)
            if bias == majority:
                agree.append(tf)
            elif bias == -majority:
                conflict.append(tf)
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
        bias = int(_read_field(read, "bias", 0) or 0)
        if bias == 0:
            state = "neutral"
        elif ref and bias == ref:
            state = "agree"
        elif ref:
            state = "conflict"
        else:
            state = "neutral"
        disp = str(_read_field(read, "displacement", "absent"))
        acc = str(_read_field(read, "acceptance", "absent"))
        reaction = ""
        if disp != "absent" or acc != "absent":
            reaction = f"displacement {disp}, acceptance {acc}"
        ote = _read_field(read, "ote_band")
        rows.append({
            "tf": tf, "state": state,
            "bias_word": _BIAS_WORD.get(bias, "flat"),
            "phase": str(_read_field(read, "phase", "") or ""),
            "poc": _read_field(read, "poc"),
            "ote_band": ([float(ote[0]), float(ote[1])]
                         if ote else None),
            "reaction": reaction,
            "bars_count": int(_read_field(read, "bars_count", 0) or 0),
        })
    pieces = [_piece_words(str(p))
              for p in (confluence.get("pieces") or [])]
    zone = confluence.get("zone") or {}
    if zone.get("top") is not None and zone.get("bottom") is not None:
        where = (f"zone {float(zone['bottom']):,.1f}–"
                 f"{float(zone['top']):,.1f} ({zone.get('tf') or '?'})")
    else:
        where = "no zone measured"
    confluence_line = (
        f"Confluence ({where}): "
        + ("; ".join(pieces) if pieces else "no pieces met")
        + f" ({len(pieces)} piece(s)"
        + (", enough to vote" if confluence.get("direction")
           else ", not enough to vote") + ").")
    decision = str(entry_source.get("decision") or "")
    entry_line = ""
    if decision:
        entry_line = (f"Entry: {_DECISION_WORD.get(decision, decision)}"
                      f" — {entry_source.get('reason') or ''}").rstrip(" —")
    validity_line = ""
    if validity:
        holds = validity.get("holds")
        if holds is None:
            holds = bool(validity.get("zone_intact")
                         and validity.get("thesis_intact"))
        bits = ["idea still holds" if holds else "idea no longer holds",
                "zone intact" if validity.get("zone_intact")
                else "zone broken",
                "thesis intact" if validity.get("thesis_intact")
                else "thesis broken"]
        if validity.get("stop_belongs_at") is not None:
            bits.append("stop belongs at "
                        f"{float(validity['stop_belongs_at']):,.1f}")
        if validity.get("entry_moved_to") is not None:
            bits.append("entry moved to "
                        f"{float(validity['entry_moved_to']):,.1f}")
        if validity.get("reentry_left") is not None:
            bits.append(f"{validity['reentry_left']} re-entry "
                        f"attempt(s) left")
        validity_line = "Validity: " + "; ".join(bits) + "."
    return {"available": True, "verdict_line": verdict_line,
            "rows": rows, "confluence_line": confluence_line,
            "entry_line": entry_line, "validity_line": validity_line,
            "majority": majority, "direction": direction,
            "as_of": as_of}


def render_reader_text(model: dict, *, compact: bool = False) -> str:
    """The model as text — Telegram card (compact) or CLI (full).

    Compact keeps the ``reader:`` prefix the take card has always
    carried, then verdict first and one line per evidence kind.
    Full adds the per-TF table (the MTF bias-table shape).
    """
    if not model.get("available"):
        return f"reader: {model['verdict_line']}"
    lines = [f"reader: {model['verdict_line']}"]
    if model.get("confluence_line"):
        lines.append(model["confluence_line"])
    if model.get("entry_line"):
        lines.append(model["entry_line"])
    if model.get("validity_line"):
        lines.append(model["validity_line"])
    if not compact:
        lines.append("")
        lines.append(f"{'TF':<5}{'bias':<8}{'phase':<9}{'state':<14}"
                     f"{'POC':>10}  reaction")
        for r in model["rows"]:
            poc = f"{r['poc']:,.1f}" if r["poc"] is not None else "—"
            lines.append(
                f"{r['tf']:<5}{r['bias_word']:<8}{r['phase']:<9}"
                f"{_STATE_WORD.get(r['state'], r['state']):<14}"
                f"{poc:>10}  {r['reaction']}")
        if model.get("as_of"):
            lines.append(f"as of {model['as_of']} (closed bars only)")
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

    reader = TFReader(frames)
    reads = reader.read_all(direction=int(direction), level=level,
                            stop=stop)
    if zone is None and direction in (1, -1):
        try:
            from .zones import fib_flip_zone_dict
            zone = fib_flip_zone_dict(
                (frames or {}).get(birth_tf),
                direction=int(direction), tf=birth_tf)
        except Exception:  # noqa: BLE001 — no flip zone measured
            # means no zone, never an invented one
            zone = None
    agreement = reader.tf_agreement(reads, int(direction))
    confluence = reader.confluence_read(
        reads, direction=int(direction), zone=zone)
    entry_source = reader.entry_source_decision(
        {"setup_id": playbook, "playbook": playbook,
         "birth_tf": birth_tf, "direction": int(direction)},
        reads, confluence)
    validity = reader.validity_for(
        {"setup_id": playbook, "playbook": playbook,
         "birth_tf": birth_tf},
        reads, direction=int(direction), entry=level, stop=stop,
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
        path = next(Path(export_dir).glob(f"mt5-{tf}-*.csv"), None)
        if path is None:
            continue
        frames[tf] = pd.read_csv(path, parse_dates=["time"],
                                  index_col="time")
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
    ap.add_argument("--level", type=float, default=None)
    ap.add_argument("--stop", type=float, default=None)
    ap.add_argument("--birth-tf", default="H1")
    ap.add_argument("--json", action="store_true",
                    help="print the surface model as JSON")
    args = ap.parse_args(argv)
    frames = _load_export_frames(args.export)
    if not frames:
        print(f"no mt5-<TF>-*.csv frames in {args.export}")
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
