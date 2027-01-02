#!/usr/bin/env python3
"""Phase 10 methodology: measure each playbook's context-performance map.

For every playbook: where does the R concentrate across session,
killzone, volatility regime, trend, HTF-bias alignment, AMD phase and
day-of-week?  The map is the playbook's hunting ground — data, not
prose.  Prints per-dimension tables and saves the raw maps to
goldenswing/playbooks/context_maps.json.

Usage: python scripts/measure_context_maps.py [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from types import SimpleNamespace as NS

import pandas as pd

from goldenswing.backtest.data import REPO_ROOT, load_gold_h1, load_peers
from goldenswing.confluence import ConfluenceEngine
from goldenswing.contextmap import DIMENSIONS, derive_hunting_ground, measure_map
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.risk import RiskGuards
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import (
    FVGMidlinePlaybook,
    SweepReversalPlaybook,
    TrendlineRetestPlaybook,
)
from goldenswing.playbooks.base import EngineContext



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)
_spec_journal = _ilu_reg.spec_from_file_location(
    "_gs_publish_journal",
    _Path_reg(__file__).with_name("publish_journal.py"))
_journal = _ilu_reg.module_from_spec(_spec_journal)
_spec_journal.loader.exec_module(_journal)


def publish_context_maps(out_path, all_maps) -> dict:
    """Validate serialized bytes, crash-journaled publish
    (recover any crashed prior publish first), re-read
    through the reader; a failed re-read restores the
    prior map through the same journal. Raises ValueError
    naming the refusal; never leaves a truncated map."""
    out_path = Path(out_path)
    _validate_context_maps(all_maps)
    refusal = _out_refusal(out_path)
    if refusal is not None:
        raise ValueError(refusal)
    text = json.dumps(all_maps, indent=1, allow_nan=False)
    _validate_context_maps(json.loads(text))
    try:
        _rec = _journal.recover_publish(out_path.parent)
    except _journal.PublishRefused as exc:
        raise ValueError(
            f"context map recovery refused: {exc}") from exc
    _rec_alarms = _journal.surface_recover(
        _rec, where="context-recover")
    prior = out_path.read_bytes() \
        if out_path.is_file() else None
    # Anchor trace companion: exact map schema carries no
    # trace, so pre/post sealed records bind the map sha
    # in <name>.anchor.json, same journal transaction
    # (trace last = commit marker), post in a second
    # journaled publish like gate/vertical.
    _trace_path = out_path.with_name(
        out_path.name + ".anchor.json")
    _trace_refusal = _out_refusal(_trace_path)
    if _trace_refusal is not None:
        raise ValueError(_trace_refusal)
    prior_trace = _trace_path.read_bytes() \
        if _trace_path.is_file() else None
    _pre = _journal.anchor_status(out_path.parent)
    if _pre.get("blocked"):
        raise ValueError(
            "context map anchor blocked after "
            f"recovery: {_pre['blocked']}")
    _journal.surface_anchor(
        _pre.get("anchor_mode"), where="context-pre")
    _snap = _journal.anchor_key_snapshot()
    _map_sha = _journal._sha(text.encode("utf-8"))
    _cbind = _journal.anchor_bind(
        "context-map", out_path.name, _map_sha,
        _journal.dir_bind_token(out_path.parent))
    try:
        _trace = {
            "schema": "context-anchor-trace/1",
            "map_name": out_path.name,
            "map_sha256": _map_sha,
            "publish_anchor_pre":
                _journal.seal_anchor_record({
                    "anchor_mode":
                        _pre.get("anchor_mode"),
                    "alarms": _pre.get("alarms"),
                    "blocked": _pre.get("blocked"),
                    "anchor_seq": _pre.get("seq"),
                    "anchor_head": _pre.get("head"),
                "state_auth": _pre.get("state_auth")},
                    "context-pre", _cbind,
                    key=_snap)}
    except _journal.PublishRefused as exc:
        raise ValueError(
            f"context anchor pre seal refused: {exc}"
        ) from exc
    try:
        _txid = _journal.publish_files(
            out_path.parent,
            [(out_path.name, text.encode("utf-8")),
             (_trace_path.name, (json.dumps(
                 _trace, indent=2, sort_keys=True,
                 allow_nan=False) + "\n").encode())])
    except _journal.PublishRefused as exc:
        raise ValueError(
            f"context map publish refused: {exc}") from exc
    _alarms = _journal.surface_anchor(
        getattr(_txid, "anchor_mode", None),
        where="context-publish")
    try:
        _trace["publish_anchor_post"] = \
            _journal.seal_anchor_record({
                "recover_anchor_mode":
                    _rec.get("anchor_mode"),
                "publish_anchor_mode": getattr(
                    _txid, "anchor_mode", None),
                "alarms": sorted(set(
                    _rec_alarms + _alarms)),
                "recover_seq": _rec.get("anchor_seq"),
                "recover_head": _rec.get("anchor_head"),
                "publish_seq": getattr(
                    _txid, "seq", None),
                "publish_head": getattr(
                    _txid, "head", None),
                "recover_state_auth":
                    _rec.get("state_auth"),
                "publish_name_hashes": getattr(
                    _txid, "name_hashes", None),
                "publish_postbind_name_hash":
                    _journal._sha(
                        _trace_path.name.encode("utf-8"))},
                "context-post", _journal.anchor_bind(
                    "context-post-bind", _cbind,
                    _trace["publish_anchor_pre"]),
                key=_snap)
        _ptxid = _journal.publish_files(
            out_path.parent,
            [(_trace_path.name, (json.dumps(
                _trace, indent=2, sort_keys=True,
                allow_nan=False) + "\n").encode())])
    except _journal.PublishRefused as exc:
        raise ValueError(
            "context map published but anchor post-bind "
            f"refused: {exc}") from exc
    _journal.surface_anchor(
        getattr(_ptxid, "anchor_mode", None),
        where="context-postbind")
    _reread_info = {}
    try:
        # Writer self-read exempt from armed stale
        # policy: interleave must not tombstone a
        # fresh publish; alarms still surface.
        load_context_maps(
            out_path, anchor_info=_reread_info,
            require_current=False,
            max_seq_lag=False,
            require_external_anchor=False,
            require_ancestor_bound=False)
    except (ValueError, OSError) as exc:
        # Restore the prior map: a failed re-read must
        # not leave the bad publish in place.
        if prior is None:
            # Advance seq with a tombstone publish so
            # replaying the deleted pair reads stale,
            # not current; unlink itself is outside
            # the journal (named residual).
            try:
                _tomb = _journal.publish_files(
                    out_path.parent,
                    [(_trace_path.name,
                      b"{\"tombstone\": true}\n")])
                _journal.surface_anchor(
                    getattr(_tomb, "anchor_mode", None),
                    where="context-restore-tombstone")
            except _journal.PublishRefused:
                pass
            out_path.unlink(missing_ok=True)
            _trace_path.unlink(missing_ok=True)
        else:
            _restore = [(out_path.name, prior)]
            if prior_trace is not None:
                _restore.append(
                    (_trace_path.name, prior_trace))
            else:
                # Prior state had no trace: remove the
                # new trace so restore is coherent
                # legacy, not a sha-mismatched brick.
                _trace_path.unlink(missing_ok=True)
            try:
                _rtxid = _journal.publish_files(
                    out_path.parent, _restore)
            except _journal.PublishRefused as rexc:
                raise ValueError(
                    f"context map re-read refused: {exc}; "
                    f"restore of prior map also refused: "
                    f"{rexc}") from rexc
            _journal.surface_anchor(
                getattr(_rtxid, "anchor_mode", None),
                where="context-restore")
        raise ValueError(
            f"context map re-read refused: {exc}") from exc
    return {"anchor_mode": getattr(
                _txid, "anchor_mode", None),
            "recover_anchor_mode":
                _rec.get("anchor_mode"),
            "alarms": sorted(set(
                _rec_alarms + _alarms)),
            "anchor_seq": getattr(_txid, "seq", None),
            "anchor_head": getattr(
                _txid, "head", None),
            "anchor_auth": (
                _trace["publish_anchor_pre"].get(
                    "anchor_auth") or {}).get("auth"),
            "anchor_auth_alarms": (
                [] if (_trace["publish_anchor_pre"]
                       .get("anchor_auth") or {}
                       ).get("auth") == "hmac-sha256"
                else ["anchor_unauthenticated_no_key"]),
            "postbind_seq": getattr(
                _ptxid, "seq", None),
            "postbind_head": getattr(
                _ptxid, "head", None),
            "anchor_seq_alarms": _reread_info.get(
                "anchor_seq_alarms", []),
            "anchor_seq_status": _reread_info.get(
                "anchor_seq_status")}

def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error("duplicate flag (value redacted)")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag (value redacted)")
            if "h" in seen:
                parser.error("duplicate flag (value redacted)")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def _out_refusal(path):
    """Symlink/ancestor/non-regular/hardlink report destinations
    refuse: write_text truncates through every one of them."""
    path = Path(path)
    if not str(path).strip() or str(path).strip() == "-":
        return "refusing blank/dash report path"
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(a.is_symlink() for a in absolute.parents):
        return f"refusing symlinked ancestor for report path {path}"
    if path.is_symlink():
        return f"refusing symlinked report path {path}"
    if path.exists():
        if not path.is_file():
            return f"refusing non-regular report path {path}"
        try:
            if path.stat().st_nlink > 1:
                return f"refusing hardlinked report path {path}"
        except OSError:
            return f"refusing unstatable report path {path}"
    return None



def _book_outcomes(engine: ConfluenceEngine, ctx: EngineContext,
                   pb) -> list:
    """The playbook's traded book: live-book path for the anchor,
    greedy shadow path for sleeves (their live_threshold is 0)."""
    # Distinct copies of one signal are one trade; exact
    # score/threshold types only (bool/NaN comparisons hid
    # junk candidates in the book — scripts9a).
    if type(pb.live_threshold) not in (int, float):
        return []
    cands, seen = [], set()
    for c in pb.candidates(ctx):
        if type(c.base_score) not in (int, float) \
                or not c.base_score >= pb.live_threshold:
            continue
        key = (getattr(c, "signal_index", None),
               getattr(c, "direction", None),
               getattr(getattr(c, "outcome", None),
                       "exit_index", None))
        if id(c) in seen or key in seen:
            continue
        seen.add(id(c))
        seen.add(key)
        cands.append(c)
    return ConfluenceEngine._greedy(
        [c.outcome for c in cands], pb.live_threshold)


def _overall_avg_r(outs) -> float | None:
    """Mean R, or None on zero/non-finite sample — 0.0 used to
    read as a measured breakeven hunting ground."""
    import math

    vals = []
    seen = set()
    for o in outs:
        if id(o) in seen:
            continue
        seen.add(id(o))
        v = o.r_net
        # Exact stored types only: a class named float/float64
        # claiming another value through __float__ is not R.
        if type(v) in (int, float):
            try:
                value = float(v)
            except OverflowError:
                return None
        elif type(v).__module__ == "numpy" and type(v).__name__ in (
                "float64", "float32", "int64", "int32"):
            value = float(v.item())
        else:
            return None
        if not math.isfinite(value) or abs(value) > 1e6:
            return None
        vals.append(value)
    if not vals:
        return None
    try:
        mean = math.fsum(vals) / len(vals)
    except OverflowError:
        return None
    return mean if math.isfinite(mean) else None


_BASIS_KEYS = {"spread_price", "spread_source",
               "overlap_rule", "overlap_scope",
               "overlap_boundary",
               "overlap_comparable_group",
               "overlap_tie_break"}


_PLAYBOOKS = {"sweep_reversal", "fvg_midline",
              "trendline_retest"}
_CELL_CORE = {"n", "wins", "win_rate", "avg_r", "total_r",
              "half1_n", "half1_avg_r", "half2_n",
              "half2_avg_r"}


def _validate_context_maps(all_maps) -> None:
    """In-tree reader contract: exact playbook/entry/
    cell/hunting-ground schema, registered basis, and
    arithmetic coherence (wins/avg/halves/per-dimension
    partition sums/overall) or refuse by name. Legacy
    unstamped, foreign basis, zero-trade dressed, junk
    and incoherent maps all refuse; re-run, never
    relabel."""
    if type(all_maps) is not dict or \
            set(all_maps) != _PLAYBOOKS:
        raise ValueError(
            "context map playbooks are not the exact "
            f"measured set {sorted(_PLAYBOOKS)}")
    fields = _reg_basis.registry_fields(
        "measure_context_maps.py")
    cell_fields = _reg_basis.registry_fields(
        "measure_context_maps.py", basis="map_cells")
    for pb, entry in all_maps.items():
        if type(entry) is not dict:
            raise ValueError(
                f"context map {pb!r} entry junk")
        n_trades = entry.get("n_trades")
        if type(n_trades) is not int or n_trades < 0:
            raise ValueError(
                f"context map {pb!r} n_trades junk")
        core = {"n_trades", "overall_avg_r", "map",
                "hunting_ground"}
        if n_trades == 0:
            if set(entry) != core | {"row_basis_applies"} \
                    or entry.get("row_basis_applies") \
                    is not False \
                    or entry.get("overall_avg_r") is not None:
                raise ValueError(
                    f"context map {pb!r} zero-trade "
                    "entry dressed in a basis")
        else:
            if set(entry) != core | _BASIS_KEYS or any(
                    entry.get(k) != v
                    for k, v in fields.items()):
                raise ValueError(
                    f"context map {pb!r} entry basis "
                    "does not match the registered basis")
            overall = entry.get("overall_avg_r")
            if type(overall) not in (int, float) or \
                    not math.isfinite(overall) or \
                    abs(overall) > 1e6:
                raise ValueError(
                    f"context map {pb!r} overall_avg_r "
                    "junk")
        hg = entry.get("hunting_ground")
        if type(hg) is not dict or set(hg) != {
                "excluded", "bonuses"} or \
                type(hg["excluded"]) is not list or \
                type(hg["bonuses"]) is not dict or \
                any(type(x) is not str or
                    x.partition(":")[0] not in DIMENSIONS
                    or not x.partition(":")[2]
                    for x in hg["excluded"]) or \
                any(type(k) is not str or
                    k.partition(":")[0] not in DIMENSIONS
                    or not k.partition(":")[2]
                    or type(v) not in (int, float)
                    or not math.isfinite(v)
                    or not 0.0 <= v <= 100.0
                    for k, v in hg["bonuses"].items()):
            raise ValueError(
                f"context map {pb!r} hunting_ground "
                "junk")
        if n_trades == 0 and (hg["excluded"] or
                              hg["bonuses"]):
            raise ValueError(
                f"context map {pb!r} zero-trade "
                "hunting ground dressed")
        cmap = entry.get("map")
        if type(cmap) is not dict or \
                set(cmap) != set(DIMENSIONS):
            raise ValueError(
                f"context map {pb!r} map dimensions "
                "do not match DIMENSIONS")
        for dim, levels in cmap.items():
            if type(levels) is not dict or \
                    (n_trades > 0 and not levels):
                raise ValueError(
                    f"context map {pb!r} {dim} levels "
                    "junk")
            dim_n = 0
            dim_total = 0.0
            for lvl, cell in levels.items():
                if type(lvl) is not str or not lvl or \
                        type(cell) is not dict:
                    raise ValueError(
                        f"context map {pb!r} cell "
                        f"{dim}/{lvl} junk")
                want = _CELL_CORE | (
                    {"row_basis_applies"}
                    if n_trades == 0 else _BASIS_KEYS)
                if set(cell) != want:
                    raise ValueError(
                        f"context map {pb!r} cell "
                        f"{dim}/{lvl} schema junk")
                if n_trades == 0:
                    if cell.get("row_basis_applies") \
                            is not False:
                        raise ValueError(
                            f"context map {pb!r} cell "
                            f"{dim}/{lvl} zero-trade "
                            "cell dressed in a basis")
                elif any(cell.get(k) != v for k, v
                         in cell_fields.items()):
                    raise ValueError(
                        f"context map {pb!r} cell "
                        f"{dim}/{lvl} basis does "
                        "not match map_cells basis")
                n = cell["n"]
                wins = cell["wins"]
                if type(n) is not int or n < 0 or \
                        type(wins) is not int or \
                        not 0 <= wins <= n:
                    raise ValueError(
                        f"context map {pb!r} cell "
                        f"{dim}/{lvl} n/wins junk")
                for key in ("avg_r", "total_r",
                            "win_rate"):
                    v = cell[key]
                    if type(v) not in (int, float) or \
                            not math.isfinite(v) or \
                            abs(v) > 1e6:
                        raise ValueError(
                            f"context map {pb!r} cell "
                            f"{dim}/{lvl} {key} junk")
                h1n, h2n = cell["half1_n"], cell["half2_n"]
                if type(h1n) is not int or \
                        type(h2n) is not int or \
                        h1n < 0 or h2n < 0 or \
                        h1n + h2n != n:
                    raise ValueError(
                        f"context map {pb!r} cell "
                        f"{dim}/{lvl} halves junk")
                half_total = 0.0
                for hn, key in ((h1n, "half1_avg_r"),
                                (h2n, "half2_avg_r")):
                    hv = cell[key]
                    if hn == 0:
                        if hv is not None:
                            raise ValueError(
                                f"context map {pb!r} "
                                f"cell {dim}/{lvl} "
                                f"{key} junk")
                    elif type(hv) not in (int, float) \
                            or not math.isfinite(hv):
                        raise ValueError(
                            f"context map {pb!r} cell "
                            f"{dim}/{lvl} {key} junk")
                    else:
                        half_total += hn * hv
                if n == 0:
                    if wins or cell["win_rate"] != 0.0 \
                            or cell["avg_r"] != 0.0 \
                            or cell["total_r"] != 0.0:
                        raise ValueError(
                            f"context map {pb!r} cell "
                            f"{dim}/{lvl} zero cell "
                            "dressed")
                elif abs(cell["win_rate"] - wins / n) \
                        > 1e-9 or abs(
                            cell["avg_r"]
                            - cell["total_r"] / n) > 1e-9 \
                        or abs(half_total
                               - cell["total_r"]) > 1e-6:
                    raise ValueError(
                        f"context map {pb!r} cell "
                        f"{dim}/{lvl} incoherent "
                        "wins/avg/halves")
                dim_n += n
                dim_total += cell["total_r"]
            if dim_n != n_trades:
                raise ValueError(
                    f"context map {pb!r} {dim} level "
                    f"n sums {dim_n} != n_trades "
                    f"{n_trades}: incoherent partition")
            if n_trades and abs(
                    dim_total / n_trades
                    - entry["overall_avg_r"]) > 1e-9:
                raise ValueError(
                    f"context map {pb!r} {dim} total "
                    "does not earn overall_avg_r")


def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def load_context_maps(path, anchor_info=None,
                      require_current=None,
                      max_seq_lag=None,
                      require_external_anchor=None,
                               require_ancestor_bound=None) -> dict:
    with _journal.reader_lock(
            path.parent if isinstance(path, (str, Path))
            else '.') as _held:
        if not _held:
            raise ValueError(
                "context map reader lock unavailable "
                "(live publisher or unreadable dir); "
                "refusing unlocked read")
        """Read + validate a published context-map document.
        Missing/aliased/legacy/junk refuses by name."""
        if type(path) is not str and not isinstance(path, Path):
            raise ValueError(
                f"context map path junk: {type(path).__name__}")
        path = Path(path)
        _pol = _journal._stale_policy(
            require_current, max_seq_lag)
        _pref = _pol[4]
        if _pref is not None:
            raise ValueError(f"context map {_pref}")
        _blocked = _journal.journal_blocks(
            path.parent, names=[path.name],
            allow_rollback=False, allow_unbound=False,
            allow_unauthenticated=False) \
            if path.parent.is_dir() else None
        if _blocked is not None:
            raise ValueError(f"context map {_blocked}")
        _snap_read = _journal.anchor_key_snapshot()
        _status = _journal.anchor_status_at(
            _held, path.parent, allow_rollback=False,
            allow_unbound=False,
            allow_unauthenticated=False,
            key=_snap_read) \
            if path.parent.is_dir() else None
        if _status is not None:
            if _status.get("blocked"):
                raise ValueError(
                    "context map anchor blocked: "
                    + str(_status["blocked"]))
            _journal.surface_anchor(
                _status.get("anchor_mode"),
                where="context-read")
        refusal = _out_refusal(path)
        if refusal is not None or not path.is_file():
            raise ValueError(
                f"context map missing or aliased: {path} "
                "(legacy unstamped maps are stale; re-run, "
                "never relabel)")

        def _no_dupes(pairs):
            doc = {}
            for k, v in pairs:
                if k in doc:
                    raise ValueError(
                        f"duplicate JSON key {k!r}")
                doc[k] = v
            return doc

        def _no_constant(name):
            raise ValueError(
                f"non-finite JSON constant {name}")

        def _bounded_float(token):
            # 1e999 mints inf without spelling Infinity.
            value = float(token)
            if value - value != 0:
                raise ValueError("non-finite JSON number")
            return value

        def _bounded_int(token):
            if len(token.lstrip("-")) > 30:
                raise ValueError("JSON integer too large")
            return int(token)

        try:
            _map_bytes = _journal.reader_read(
                _held, path.name)
        except (_journal.PublishRefused,
                OSError) as exc:
            raise ValueError(
                "context map pinned read refused: "
                f"{exc}") from exc
        try:
            doc = _no_lone_surrogates(json.loads(
                _map_bytes.decode("utf-8"),
                object_pairs_hook=_no_dupes,
                parse_constant=_no_constant,
                parse_float=_bounded_float,
                parse_int=_bounded_int))
        except RecursionError as exc:
            raise ValueError(
                "context map nested too deep") from exc
        _validate_context_maps(doc)
        _trace_path = path.with_name(
            path.name + ".anchor.json")
        _snap = _snap_read
        if not _trace_path.is_file():
            if _journal.key_available(_snap):
                raise ValueError(
                    "context anchor trace missing "
                    "while a key is available "
                    "(deletion downgrade); refusing "
                    "-- republish")
            if _pol[0] or _pol[1] is not None:
                raise ValueError(
                    "context anchor trace missing "
                    "(legacy) under armed stale "
                    f"policy {_pol[2]} (lag "
                    "unmeasurable); refusing -- "
                    "republish")
            _journal.surface_auth_alarms(
                ["anchor_trace_missing_legacy"],
                where="context-read")
            _recheck = _journal.reader_lock_recheck(
                _held)
            if _recheck is not None:
                raise ValueError(
                    f"context map {_recheck}")
            if type(anchor_info) is dict:
                anchor_info.update({
                    "anchor_auth_alarms": [
                        "anchor_trace_missing_legacy",
                        "anchor_auth_missing"],
                    "anchor_seq_alarms": [
                        "anchor_seq_missing"],
                    "anchor_seq_status":
                        "legacy_missing",
                    "reader_lock_mode": getattr(
                        _held, "mode", "unknown"),
                    "reader_lock_alarms": list(
                        getattr(_held, "alarms", [])
                        or [])})
            return doc
        if _out_refusal(_trace_path) is not None:
            raise ValueError(
                f"context anchor trace aliased: "
                f"{_trace_path}")
        try:
            _trace_bytes = _journal.reader_read(
                _held, _trace_path.name)
            _trace = _no_lone_surrogates(json.loads(
                _trace_bytes.decode("utf-8"),
                object_pairs_hook=_no_dupes,
                parse_constant=_no_constant,
                parse_float=_bounded_float,
                parse_int=_bounded_int))
        except (ValueError, UnicodeDecodeError,
                RecursionError) as exc:
            raise ValueError(
                f"context anchor trace unreadable: {exc}"
            ) from exc
        _map_sha = _journal._sha(_map_bytes)
        if type(_trace) is not dict or \
                set(_trace) not in (
                    {"schema", "map_name", "map_sha256",
                     "publish_anchor_pre"},
                    {"schema", "map_name", "map_sha256",
                     "publish_anchor_pre",
                     "publish_anchor_post"}) or \
                _trace.get("schema") != \
                "context-anchor-trace/1" or \
                _trace.get("map_name") != path.name or \
                _trace.get("map_sha256") != _map_sha:
            raise ValueError(
                "context anchor trace junk/map mismatch: "
                "refusing")
        _cbind = _journal.anchor_bind(
            "context-map", path.name, _map_sha,
            _journal.dir_bind_token(path.parent))
        _pre = _trace["publish_anchor_pre"]
        if type(_pre) is not dict or \
                set(_pre) not in (
                    {"anchor_mode", "alarms", "blocked"},
                    {"anchor_mode", "alarms", "blocked",
                     "anchor_auth"},
                    {"anchor_mode", "alarms", "blocked",
                     "anchor_seq", "anchor_head",
                     "state_auth"},
                    {"anchor_mode", "alarms", "blocked",
                     "anchor_seq", "anchor_head",
                     "state_auth", "anchor_auth"}) or \
                _pre.get("blocked") is not None or \
                type(_pre.get("alarms")) is not list or \
                not all(type(a) is str
                        for a in _pre["alarms"]) or \
                type(_pre.get("anchor_mode")) \
                not in (str, type(None)) or \
                _pre.get("alarms") != \
                _journal.anchor_alarms(
                    _pre.get("anchor_mode")):
            raise ValueError(
                "context anchor trace pre junk: refusing")
        _journal.surface_anchor(
            _pre.get("anchor_mode"),
            where="context-trace-pre")
        _post = _trace.get("publish_anchor_post")
        if _post is None and _journal.key_available(
                _snap):
            raise ValueError(
                "context anchor trace post missing "
                "while a key is available (incomplete "
                "publish); refusing -- republish")
        if _post is None:
            _journal.surface_auth_alarms(
                ["anchor_post_missing"],
                where="context-trace-post")
        elif type(_post) is not dict or \
                set(_post) not in (
                    {"recover_anchor_mode",
                     "publish_anchor_mode", "alarms"},
                    {"recover_anchor_mode",
                     "publish_anchor_mode", "alarms",
                     "anchor_auth"},
                    {"recover_anchor_mode",
                     "publish_anchor_mode", "alarms",
                     "recover_seq", "recover_head",
                     "publish_seq", "publish_head",
                             "recover_state_auth"},
                    {"recover_anchor_mode",
                     "publish_anchor_mode", "alarms",
                     "recover_seq", "recover_head",
                     "publish_seq", "publish_head",
                     "recover_state_auth",
                     "anchor_auth"},
                    {"recover_anchor_mode",
                     "publish_anchor_mode", "alarms",
                     "recover_seq", "recover_head",
                     "publish_seq", "publish_head",
                     "recover_state_auth",
                     "publish_name_hashes",
                     "publish_postbind_name_hash"},
                    {"recover_anchor_mode",
                     "publish_anchor_mode", "alarms",
                     "recover_seq", "recover_head",
                     "publish_seq", "publish_head",
                     "recover_state_auth",
                     "publish_name_hashes",
                     "publish_postbind_name_hash",
                     "anchor_auth"}) or \
                type(_post.get("alarms")) is not list or \
                not all(type(a) is str
                        for a in _post["alarms"]) or \
                type(_post.get("recover_anchor_mode")) \
                not in (str, type(None)) or \
                type(_post.get("publish_anchor_mode")) \
                not in (str, type(None)) or \
                not (set(_journal.anchor_alarms(
                    _post.get("recover_anchor_mode"))) |
                    set(_journal.anchor_alarms(
                        _post.get("publish_anchor_mode")))) \
                <= set(_post["alarms"]):
            raise ValueError(
                "context anchor trace post junk: refusing")
        else:
            _journal.surface_anchor(
                _post.get("publish_anchor_mode"),
                where="context-trace-post")
        _auth_alarms_all = []
        if _post is None:
            _auth_alarms_all.append(
                "anchor_post_missing")
        for _label, _rec_doc, _bind in (
                ("pre", _pre, _cbind),
                ("post", _post, _journal.anchor_bind(
                    "context-post-bind", _cbind, _pre))):
            if _rec_doc is None:
                continue
            try:
                _aa = _journal.verify_anchor_record(
                    _rec_doc, f"context-{_label}", _bind,
                key=_snap)
            except _journal.PublishRefused as exc:
                raise ValueError(
                    f"context anchor trace {_label} auth "
                    f"refused: {exc}") from exc
            _journal.surface_auth_alarms(
                _aa, where=f"context-trace-{_label}")
            _auth_alarms_all.extend(_aa)
        _keyed = _journal.key_available(_snap)
        _seq_alarms, _seq_refusal, _seq_info = \
            _journal.anchor_record_seq_check(
                _pre, _post, _status or
                {"seq": None, "head": None},
                keyed=_keyed,
                authenticated=_keyed and not
                _auth_alarms_all and
                (_status or {}).get("state_auth")
                == "hmac-sha256",
                require_current=_pol[0],
                max_seq_lag=(_pol[1]
                             if _pol[1] is not None
                             else False),  # resolved
                # veto: None would re-read env lag
                key=_snap,
                require_external_anchor=
                require_external_anchor,
                require_ancestor_bound=
                require_ancestor_bound,
                _stale_source=_pol[3])
        _journal.surface_auth_alarms(
            _seq_alarms, where="context-trace-seq")
        if type(anchor_info) is dict:
            anchor_info.update({
                "anchor_auth_alarms": sorted(set(
                    _auth_alarms_all)),
                "anchor_seq_alarms": _seq_alarms,
                "reader_lock_mode": getattr(
                    _held, "mode", "unknown"),
                "reader_lock_alarms": list(
                    getattr(_held, "alarms", [])
                    or []),
                **_seq_info})
        if _seq_refusal is not None:
            raise ValueError(
                "context anchor trace seq replay "
                f"refused: {_seq_refusal}")
        _lock_alarms = list(
            getattr(_held, "alarms", []) or [])
        _journal.surface_auth_alarms(
            _lock_alarms, where="context-reader-lock")
        _recheck = _journal.reader_lock_recheck(_held)
        if _recheck is not None:
            raise ValueError(f"context map {_recheck}")
        _srecheck = _journal.reader_status_recheck(
            _held, _status, path.parent, key=_snap) \
            if _status is not None else None
        if _srecheck is not None:
            raise ValueError(
                f"context map {_srecheck}")
        _sand = _journal.reader_verify_unchanged(
            _held, [(path.name, _map_bytes),
                    (_trace_path.name, _trace_bytes)])
        if _sand is not None:
            raise ValueError(f"context map {_sand}")
        _final = _journal.reader_final_recheck(
            _held, _status, path.parent, key=_snap) \
            if _status is not None else \
            _journal.reader_final_recheck(_held)
        if _final is not None:
            raise ValueError(f"context map {_final}")
        _lock_alarms = list(
            getattr(_held, "alarms", []) or [])
        if type(anchor_info) is dict:
            anchor_info["identity_strength"] = \
                _journal.reader_identity_strength(
                    _held)
            anchor_info["sandwich_final_window"] = \
                ("named_post_final_swap_same_inode_"
                 "same_tick_dir_pinned_content_after_"
                 "status_post_lock_window"
                 if _status is not None else
                 "named_post_final_swap_same_inode_"
                 "same_tick_dir_pinned_status_not_"
                 "rechecked_post_lock_window")
        if type(anchor_info) is dict:
            anchor_info.update({
                "anchor_auth_alarms": sorted(set(
                    _auth_alarms_all)),
                "anchor_seq_alarms": _seq_alarms,
                "reader_lock_mode": getattr(
                    _held, "mode", "unknown"),
                "reader_lock_alarms": _lock_alarms,
                **_seq_info})
        return doc

def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile24): non-list argv crashed, argparse/guard
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="context-performance maps", allow_abbrev=False)
    ap.add_argument("--out", type=str, default=str(
        REPO_ROOT / "goldenswing" / "playbooks" / "context_maps.json"))
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if _code is not None:
        return _code
    print(_reg_basis.basis_line("measure_context_maps.py"))
    if not args.out.strip():
        print("--out must not be blank", file=sys.stderr)
        return 2
    out_path = Path(args.out)
    _refusal = _out_refusal(out_path)
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2

    df = load_gold_h1()
    if len(df) < 2:
        print("INCONCLUSIVE: fewer than 2 H1 bars")
        return 3
    # Future/corrupt bars featurized as a context map before
    # the index check ever ran (scripts9a).
    from datetime import datetime, timedelta, timezone
    try:
        _cols = df[["open", "high", "low", "close"]] \
            .to_numpy(dtype=float)
        _last = df.index[-1].to_pydatetime()
        if _last.tzinfo is None:
            _last = _last.replace(tzinfo=timezone.utc)
        _bad = (not isinstance(df.index, pd.DatetimeIndex)
                or df.index.hasnans
                or df.index.has_duplicates
                or not df.index.is_monotonic_increasing
                or not all(math.isfinite(v)
                           for v in _cols.ravel())
                or (_cols <= 0).any() or (_cols > 1e6).any()
                or _last > datetime.now(timezone.utc)
                + timedelta(days=1))
    except Exception:  # noqa: BLE001 - corrupt frame
        _bad = True
    if _bad:
        print("INCONCLUSIVE: H1 frame is future/corrupt — "
              "no context map is stated")
        return 3
    peers = load_peers()
    states = read_and_featurize(df, peers)
    if not df.index.is_monotonic_increasing \
            or df.index.has_duplicates:
        print("INCONCLUSIVE: H1 index not strictly increasing")
        return 3
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    if not years > 0:
        print("INCONCLUSIVE: H1 span is not positive")
        return 3
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="GC=F")

    playbooks = [SweepReversalPlaybook(), FVGMidlinePlaybook(),
                 TrendlineRetestPlaybook()]
    # engine only needed for the greedy book-builder; risk/journal unused
    tmp = Path(tempfile.mkdtemp())
    engine = ConfluenceEngine(playbooks, RiskGuards(tmp / "r.json"),
                              TradeJournal(tmp / "j.jsonl"))

    all_maps: dict[str, dict] = {}
    for pb in playbooks:
        outs = _book_outcomes(engine, ctx, pb)
        overall = _overall_avg_r(outs)
        m = measure_map(outs, states)
        # Hunting ground derives only from a measured overall;
        # zero trades gets an empty verdict, not bonuses
        # computed against a fabricated 0.0.
        if overall is None:
            hg = NS(excluded=set(), bonuses={},
                    to_dict=lambda: {"excluded": [],
                                     "bonuses": {}})
        else:
            hg = derive_hunting_ground(m, overall)
        # Nested map cells are rows too: stamp each cell,
        # not only the playbook entry carrying them.
        if outs:
            m = {dim: {level:
                        _reg_basis.stamp_registry_row(
                            "measure_context_maps.py",
                            cell, basis="map_cells")
                        for level, cell in levels.items()}
                 for dim, levels in m.items()}
            _entry = _reg_basis.stamp_registry_row(
                "measure_context_maps.py", {
                    "n_trades": len(outs),
                    "overall_avg_r": overall,
                    "map": m,
                    "hunting_ground": hg.to_dict(),
                })
        else:
            # Zero trades: no basis over no rows.
            m = {dim: {level: {**cell,
                                "row_basis_applies": False}
                        for level, cell in levels.items()}
                 for dim, levels in m.items()}
            _entry = {
                "n_trades": 0, "overall_avg_r": overall,
                "map": m,
                "hunting_ground": hg.to_dict(),
                "row_basis_applies": False}
        all_maps[pb.name] = _entry
        overall_s = (f"{overall:+.3f}" if overall is not None
                     else "n/a INCONCLUSIVE")
        print(f"\n{'=' * 70}\n{pb.name}: {len(outs)} trades, "
              f"overall avg R {overall_s}")
        for dim in DIMENSIONS:
            print(f"  [{dim}]")
            levels = sorted(m[dim].items(),
                            key=lambda kv: kv[1]["avg_r"])
            for lvl, c in levels:
                flag = ""
                if (dim, lvl) in hg.excluded:
                    flag = "  <-- EXCLUDE (decisively bad)"
                elif (dim, lvl) in hg.bonuses:
                    flag = (f"  <-- PROVEN (+{hg.bonuses[(dim, lvl)]:.0f} "
                            f"bonus)")
                h1 = c["half1_avg_r"]
                h2 = c["half2_avg_r"]
                htxt = (f"h1 {h1:+.3f} h2 {h2:+.3f}"
                        if h1 is not None and h2 is not None else "halves n/a")
                print(f"    {lvl:>14}: n={c['n']:>4} win={c['win_rate']:.0%} "
                      f"avgR={c['avg_r']:+.3f} totR={c['total_r']:+.1f} "
                      f"{htxt}{flag}")
        if not hg.excluded and not hg.bonuses:
            print("  no exclusions, no proven cells — fires everywhere, "
                  "no map bonuses")

    if all(v["n_trades"] == 0 for v in all_maps.values()):
        print("INCONCLUSIVE: no trades for any playbook — "
              "maps not overwritten")
        return 3
    # Loader contract: validate, crash-journaled
    # publish, re-read through the in-tree reader.
    try:
        _pub = publish_context_maps(out_path, all_maps)
        print(f"publish anchor_mode="
              f"{_pub.get('anchor_mode')} alarms="
              f"{_pub.get('alarms')}")
    except (ValueError, KeyError, AttributeError) as exc:
        print(f"context map basis refused: {exc}",
              file=sys.stderr)
        return 2
    print(f"\nmaps saved to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
