"""Vertical slice driver — one complete slice end to end.

Receives real historical XAUUSD data, maintains independent
D1/H4/H2/H1/M30/M15/M5/M3/M1 intelligence, generates nine
synchronized charts, explains the relationships, evaluates every
registered playbook through the intelligence interfaces (31/31 —
the states-gated playbooks on real featurized MarketStates, Vol
across its full H4/H1/M15 contract), produces an explainable signal
+ chart bundle with one page per evaluated setup, tracks each setup
through simulated execution, and records the whole run.

Simulated execution ONLY — never the live executor.

Usage:
    PYTHONPATH=<tree>:<tree>/scripts python3 scripts/vertical_slice.py
        [--as-of 2026-09-16T08:15:00Z] [--out-dir <dir>]
        [--m1-dir <dir>]

M1 data is real Dukascopy bid M1 (xauusd_bid_m1_YYYY_MM.csv, one file
per month).  Point --m1-dir (or env GS_M1_DATA_DIR) at a directory
holding those files, or place them in data/m1/ under the repo.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.intelligence.bundle import build_bundle
from goldenswing.intelligence.data import load_frames
from goldenswing.intelligence.playbooks import evaluate_all, migration_status

DEFAULT_AS_OF = "2026-09-16T08:15:00Z"
SYMBOL = "XAUUSD"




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


def _stamp_bundle(out_dir, anchor_info=None) -> str | None:
    """Stamp the published bundle files with the registered
    basis: per-outcome row_basis inside run_record.json, a
    row_basis.json sidecar, and a visible basis line in the
    manifest pages (bundle.html, each setup page named in
    run_record, index.html when setups exist). bundle.json
    carries geometry/thesis only and chart pages are
    geometry only: both validated present/regular, neither
    stamped (stamping would overclaim). Validate-all-then-
    write: every file is read and checked before any write,
    then a single-transaction publish (stage all,
    swap with backups, sidecar last as commit marker,
    rollback on any failure), so a refusal or a failed
    swap leaves the published bundle untouched, never
    half-stamped. Stale pages from
    prior runs are not in the manifest and never relabelled.
    Legacy bundles are stale, re-run never relabel. Returns
    a refusal reason or None."""
    import json as _json
    import os as _os
    import re as _re
    import tempfile as _tempfile
    if out_dir.is_symlink() or not out_dir.is_dir():
        return f"bundle dir missing/aliased: {out_dir}"
    try:
        _rec = _journal.recover_publish(out_dir)
    except _journal.PublishRefused as exc:
        return f"bundle publish recovery refused: {exc}"
    _rec_alarms = _journal.surface_recover(
        _rec, where="bundle-recover")
    _pre = _journal.anchor_status(out_dir)
    if _pre.get("blocked"):
        return ("bundle anchor blocked after recovery: "
                + str(_pre["blocked"]))
    _journal.surface_anchor(
        _pre.get("anchor_mode"), where="bundle-pre")
    line = _reg_basis.basis_line(
        "vertical_slice.py", label="bundle_outcomes")
    comment = f"<!-- {line} -->"

    def _regular(path):
        return (path.is_file() and not path.is_symlink()
                and path.stat().st_nlink == 1)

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

    # --- validate everything before writing anything ---
    path = out_dir / "run_record.json"
    if not _regular(path):
        return f"bundle run_record.json missing/aliased: {path}"
    if not _regular(out_dir / "bundle.json"):
        return "bundle bundle.json missing/aliased: " \
            f"{out_dir / 'bundle.json'}"
    try:
        doc = _no_lone_surrogates(_json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_no_dupes,
            parse_constant=_no_constant,
            parse_float=_bounded_float,
            parse_int=_bounded_int))
        if type(doc) is not dict or not doc:
            return "bundle run_record.json unstamppable: " \
                "not a non-empty plain dict"
        doc = dict(doc)
        outcome = doc.get("simulated_outcome")
        setups = doc.get("setups")

        def _outcome_ok(o):
            if type(o) is not dict or not o:
                return False
            r = o.get("r_net")
            return r is None or (
                type(r) in (int, float) and r == r
                and abs(r) != float("inf"))

        _real_rows = (1 if _outcome_ok(outcome) else 0) + sum(
            1 for rec in (setups or [])
            if type(rec) is dict
            and _outcome_ok(rec.get("outcome")))
        if outcome is not None and not _outcome_ok(outcome):
            return "bundle simulated_outcome incoherent: " \
                "refusing to stamp junk outcome"
        if not _real_rows:
            return "bundle run_record.json carries no " \
                "outcome rows: refusing to stamp a basis " \
                "over no rows"
        if outcome is not None:
            doc["simulated_outcome"] = \
                _reg_basis.stamp_registry_row(
                    "vertical_slice.py", outcome)
        page_names = ["bundle.html"]
        if setups is not None:
            if type(setups) is not list:
                return "bundle run_record.json " \
                    "unstamppable: setups not a list"
            stamped_setups = []
            for rec in setups:
                if type(rec) is not dict:
                    return "bundle run_record.json " \
                        "unstamppable: setup not a dict"
                rec = dict(rec)
                if rec.get("outcome") is not None:
                    if not _outcome_ok(rec["outcome"]):
                        return "bundle setup outcome " \
                            "incoherent: refusing"
                    rec["outcome"] = \
                        _reg_basis.stamp_registry_row(
                            "vertical_slice.py",
                            rec["outcome"])
                page = rec.get("page")
                if page is not None:
                    if type(page) is not str or not \
                            _re.fullmatch(
                                r"setup_[A-Za-z0-9_]+\.html",
                                page):
                        return "bundle setup page name " \
                            f"unstamppable: {page!r}"
                    page_names.append(page)
                stamped_setups.append(rec)
            doc["setups"] = stamped_setups
            if setups:
                page_names.append("index.html")
        charts = doc.get("charts")
        if charts is not None:
            if type(charts) is not dict:
                return "bundle charts manifest junk: " \
                    "refusing"
            for tf in charts:
                if type(tf) is not str or not \
                        _re.fullmatch(r"[A-Za-z0-9]+", tf):
                    return "bundle chart tf junk: refusing"
                chart = out_dir / \
                    f"chart_{tf.lower()}.html"
                if not _regular(chart):
                    return "bundle chart page " \
                        f"missing/aliased: {chart}"
                page_names.append(chart.name)
                if "row_basis[" in chart.read_text(
                        encoding="utf-8", errors="replace"):
                    return "bundle chart page carries a " \
                        "basis line: geometry pages are " \
                        "unstamped, refusing spoof"
        if "row_basis" in (out_dir / "bundle.json") \
                .read_text(encoding="utf-8",
                           errors="replace"):
            return "bundle.json carries a basis claim: " \
                "geometry only, refusing spoof"
        stamped = _reg_basis.stamp_result_basis(
            "vertical_slice.py", doc)
    except (ValueError, OSError) as exc:
        return f"bundle run_record.json unstamppable: {exc}"
    writes = [(path, _json.dumps(
        stamped, indent=2, sort_keys=True,
        allow_nan=False) + "\n")]
    sidecar = out_dir / "row_basis.json"
    if sidecar.exists() and not _regular(sidecar):
        return f"bundle row_basis.json aliased: {sidecar}"
    page_names = list(dict.fromkeys(page_names))
    for name in page_names:
        if name.startswith("chart_"):
            continue
        page = out_dir / name
        if not _regular(page):
            return f"bundle page missing/aliased: {page}"
        try:
            text = page.read_text(encoding="utf-8")
        except OSError as exc:
            return f"bundle page unreadable: {page}: {exc}"
        if comment in text:
            continue
        if "row_basis[" in text:
            return (f"bundle page {page.name} already "
                    "carries a different basis line: "
                    "refusing to relabel")
        visible = f"<p>{line}</p>\n{comment}\n"
        if "</body>" in text:
            text = text.replace(
                "</body>", visible + "</body>", 1)
        else:
            text = text + "\n" + visible
        writes.append((page, text))

    # Manifest: sha256 of every bundle file's FINAL
    # bytes (written or untouched), so the sidecar
    # commit marker distinguishes this transaction from
    # any cross-run mix; validator recomputes all.
    import hashlib as _hashlib
    _write_bytes = {t.name: text.encode("utf-8")
                    for t, text in writes}
    manifest = {}
    for name in ["run_record.json", "bundle.json",
                 *page_names]:
        raw = _write_bytes.get(name)
        if raw is None:
            raw = (out_dir / name).read_bytes()
        manifest[name] = _hashlib.sha256(raw).hexdigest()
    _snap = _journal.anchor_key_snapshot()
    _mbind = _journal.anchor_bind(
        "vertical-manifest", manifest,
        _journal.dir_bind_token(out_dir))
    try:
        _pre_rec = _journal.seal_anchor_record({
            "anchor_mode": _pre.get("anchor_mode"),
            "alarms": _pre.get("alarms"),
            "blocked": _pre.get("blocked"),
            "anchor_seq": _pre.get("seq"),
            "anchor_head": _pre.get("head"),
                "state_auth": _pre.get("state_auth")},
            "vertical-pre", _mbind, key=_snap)
    except _journal.PublishRefused as exc:
        return f"bundle anchor pre seal refused: {exc}"
    writes.append((sidecar, _json.dumps(
        {"schema": "vertical-bundle-basis/1",
         "row_basis": _reg_basis.registry_fields(
             "vertical_slice.py"),
         "basis_line": line,
         "chart_pages_row_basis_applies": False,
         "chart_pages_scope": (
             "geometry only, no outcome rows; "
             "unstamped by design"),
         "bundle_json_row_basis_applies": False,
         "bundle_json_scope": (
             "geometry/thesis only, no outcome "
             "rows; unstamped by design"),
         "publish_anchor_pre": _pre_rec,
         "manifest_sha256": manifest},
        indent=2, sort_keys=True, allow_nan=False) + "\n"))

    # --- all validated: crash-journaled publish ---
    # Stage+backup+journal fsynced before any swap;
    # sidecar swaps LAST as commit marker. A crash
    # mid-swap is recovered by the next run (roll
    # forward iff the sidecar landed, else roll back),
    # never left as a half-stamped mix.
    writes.sort(key=lambda w: w[0].name == "row_basis.json")
    try:
        _txid = _journal.publish_files(
            out_dir,
            [(target.name, text.encode("utf-8"))
             for target, text in writes])
    except _journal.PublishRefused as exc:
        return f"bundle stamp publish refused: {exc}"
    _pub_alarms = _journal.surface_anchor(
        getattr(_txid, "anchor_mode", None),
        where="bundle-publish")
    try:
        _side = _json.loads(
            (out_dir / "row_basis.json").read_text(
                encoding="utf-8"))
        _side["publish_anchor_post"] = \
            _journal.seal_anchor_record({
                "recover_anchor_mode":
                    _rec.get("anchor_mode"),
                "publish_anchor_mode": getattr(
                    _txid, "anchor_mode", None),
                "alarms": sorted(set(
                    _rec_alarms + _pub_alarms)),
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
                        "row_basis.json".encode("utf-8"))},
                "vertical-post", _journal.anchor_bind(
                    "vertical-post-bind", _mbind,
                    _side.get("publish_anchor_pre")),
                key=_snap)
        _post_txid = _journal.publish_files(
            out_dir, [("row_basis.json", _json.dumps(
                _side, indent=2, sort_keys=True,
                allow_nan=False).encode("utf-8")
            + b"\n")])
    except (_journal.PublishRefused, OSError,
            ValueError) as exc:
        return ("bundle stamped but anchor post-bind "
                f"refused: {exc}")
    _journal.surface_anchor(
        getattr(_post_txid, "anchor_mode", None),
        where="bundle-postbind")
    if type(anchor_info) is dict:
        _auth = (_pre_rec.get("anchor_auth")
                 or {}).get("auth")
        anchor_info.update({
            "anchor_seq": getattr(_txid, "seq", None),
            "anchor_head": getattr(
                _txid, "head", None),
            "anchor_auth": _auth,
            "anchor_auth_alarms": (
                [] if _auth == "hmac-sha256" else
                ["anchor_unauthenticated_no_key"])})
    return None

def _validate_stamped_bundle(out_dir,
                             anchor_info=None,
                             require_current=None,
                             max_seq_lag=None,
                             require_external_anchor=None,
                             require_ancestor_bound=None) -> str | None:
    with _journal.reader_lock(out_dir) as _held:
        if not _held:
            return ("stamped bundle reader lock "
                    "unavailable (live publisher or "
                    "unreadable dir); refusing "
                    "unlocked read")
        """Read-only revalidation: strict parse (dup/NaN
        refuse), exact sidecar schema, manifest sha256 over
        EVERY bundle file recomputed (cross-run mixes
        refuse), outcomes coherent + idempotent, every
        manifest page carries the basis line, chart/bundle
        scope named. Returns refusal or None; writes
        nothing."""
        import hashlib as _hashlib
        import json as _json
        import re as _re
        line = _reg_basis.basis_line(
            "vertical_slice.py", label="bundle_outcomes")
        _pol = _journal._stale_policy(
            require_current, max_seq_lag)
        _pref = _pol[4]
        if _pref is not None:
            return f"stamped bundle {_pref}"
        if out_dir.is_symlink() or not out_dir.is_dir():
            return f"stamped bundle dir aliased: {out_dir}"
        _blocked = _journal.journal_blocks(
            out_dir, allow_rollback=False,
            allow_unbound=False,
            allow_unauthenticated=False)
        if _blocked is not None:
            return f"stamped bundle {_blocked}"
        _snap_read = _journal.anchor_key_snapshot()
        _status = _journal.anchor_status_at(
            _held, out_dir, allow_rollback=False,
            allow_unbound=False,
            allow_unauthenticated=False,
            key=_snap_read)
        if _status.get("blocked"):
            return ("stamped bundle anchor blocked: "
                    + str(_status["blocked"]))
        _journal.surface_anchor(
            _status.get("anchor_mode"), where="bundle-read")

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

        _sandwich_pairs = []

        def _load(name):
            _raw_b = _journal.reader_read(_held, name)
            _sandwich_pairs.append((name, _raw_b))
            return _no_lone_surrogates(_json.loads(
                _raw_b.decode("utf-8"),
                object_pairs_hook=_no_dupes,
                parse_constant=_no_constant,
                parse_float=_bounded_float,
                parse_int=_bounded_int))

        try:
            doc = _load("run_record.json")
            sidecar = _load("row_basis.json")
        except (OSError, ValueError) as exc:
            return f"stamped bundle unreadable: {exc}"
        if type(doc) is not dict or type(sidecar) is not dict:
            return "stamped bundle doc/sidecar not plain dicts"
        if set(sidecar) != {
                "schema", "row_basis", "basis_line",
                "chart_pages_row_basis_applies",
                "chart_pages_scope",
                "bundle_json_row_basis_applies",
                "bundle_json_scope", "manifest_sha256",
                "publish_anchor_pre",
                "publish_anchor_post"} and \
                set(sidecar) != {
                "schema", "row_basis", "basis_line",
                "chart_pages_row_basis_applies",
                "chart_pages_scope",
                "bundle_json_row_basis_applies",
                "bundle_json_scope", "manifest_sha256"} or \
                sidecar.get("schema") != \
                "vertical-bundle-basis/1" or \
                sidecar.get("basis_line") != line:
            return "stamped bundle sidecar schema junk"
        _snap = _snap_read
        if _journal.key_available(_snap) and (
                sidecar.get("publish_anchor_pre")
                is None or
                sidecar.get("publish_anchor_post")
                is None):
            return ("stamped bundle anchor record "
                    "missing while a key is available "
                    "(deletion downgrade); refusing")
        _pre = sidecar.get("publish_anchor_pre")
        if _pre is None:
            _journal.surface_anchor(
                None, where="bundle-sidecar-pre-legacy")
        elif type(_pre) is not dict or set(_pre) not in (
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
                _pre.get("alarms") != _journal.anchor_alarms(
                    _pre.get("anchor_mode")):
            return "stamped bundle publish_anchor_pre junk"
        else:
            _journal.surface_anchor(
                _pre.get("anchor_mode"),
                where="bundle-sidecar-pre")
        _post = sidecar.get("publish_anchor_post")
        if _post is None:
            _journal.surface_anchor(
                None, where="bundle-sidecar-post-legacy")
        elif type(_post) is not dict or set(_post) not in (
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
            return "stamped bundle publish_anchor_post junk"
        else:
            _journal.surface_anchor(
                _post.get("publish_anchor_mode"),
                where="bundle-sidecar-post")
        fields = _reg_basis.registry_fields("vertical_slice.py")
        if doc.get("row_basis") != fields or \
                sidecar.get("row_basis") != fields:
            return ("stamped bundle row_basis does not match "
                    "the registered basis: refusing")
        if sidecar.get("chart_pages_row_basis_applies") \
                is not False or sidecar.get(
                    "bundle_json_row_basis_applies") is not False:
            return ("stamped bundle sidecar does not name "
                    "the chart/bundle-json non-row scope")
        manifest = sidecar.get("manifest_sha256")
        _auth_alarms_all = []
        if _pre is None or _post is None:
            _auth_alarms_all.append(
                "anchor_auth_missing")
        if type(manifest) is dict:
            _mbind = _journal.anchor_bind(
                "vertical-manifest", manifest,
                _journal.dir_bind_token(out_dir))
            for _label, _rec_doc, _bind in (
                    ("pre", _pre, _mbind),
                    ("post", _post, _journal.anchor_bind(
                        "vertical-post-bind", _mbind, _pre)
                     if _pre is not None else None)):
                if _rec_doc is None:
                    continue
                if _bind is None:
                    _auth = _rec_doc.get("anchor_auth")
                    if not (type(_auth) is dict and
                            _auth.get("auth") ==
                            "hmac-sha256"):
                        try:
                            _aa = _journal.\
                                verify_anchor_record(
                                    _rec_doc,
                                    "vertical-post",
                                    _mbind, key=_snap)
                        except _journal.PublishRefused \
                                as exc:
                            return (
                                "stamped bundle "
                                "publish_anchor_post auth "
                                f"refused: {exc}")
                        _journal.surface_auth_alarms(
                            _aa,
                            where="bundle-sidecar-post")
                        _auth_alarms_all.extend(_aa)
                        continue
                    return ("stamped bundle sealed "
                            "publish_anchor_post without pre")
                try:
                    _aa = _journal.verify_anchor_record(
                        _rec_doc, f"vertical-{_label}",
                        _bind, key=_snap)
                except _journal.PublishRefused as exc:
                    return (f"stamped bundle publish_anchor_"
                            f"{_label} auth refused: {exc}")
                _journal.surface_auth_alarms(
                    _aa, where=f"bundle-sidecar-{_label}")
                _auth_alarms_all.extend(_aa)
        if type(manifest) is not dict or not manifest or \
                "run_record.json" not in manifest or \
                "bundle.json" not in manifest or \
                "bundle.html" not in manifest:
            return "stamped bundle manifest junk"
        for name, sha in manifest.items():
            if type(name) is not str or not _re.fullmatch(
                    r"[A-Za-z0-9_]+\.(?:json|html)", name) \
                    or type(sha) is not str or not _re.fullmatch(
                        r"[0-9a-f]{64}", sha):
                return f"stamped bundle manifest entry junk: {name!r}"
            path = out_dir / name
            if path.is_symlink() or not path.is_file() or \
                    path.stat().st_nlink != 1:
                return f"stamped bundle file aliased: {name}"
            try:
                _raw = _journal.reader_read(_held, name)
                _sandwich_pairs.append((name, _raw))
            except (_journal.PublishRefused,
                    OSError) as exc:
                return (f"stamped bundle pinned read "
                        f"refused: {name}: {exc}")
            if _hashlib.sha256(
                    _raw).hexdigest() != sha:
                return (f"stamped bundle manifest sha "
                        f"mismatch: {name} (cross-run mix "
                        "or half-stamped; refusing)")
            if name.endswith(".html") and \
                    not name.startswith("chart_"):
                if line not in _raw.decode(
                        "utf-8", errors="replace"):
                    return (f"stamped bundle {name} lacks "
                            "basis line")
        setups = doc.get("setups")
        if setups is not None and type(setups) is not list:
            return "stamped bundle setups junk"

        def _outcome_refusal(o):
            if type(o) is not dict:
                return "stamped outcome junk"
            r = o.get("r_net")
            if r is not None and (type(r) not in (int, float)
                                  or r != r
                                  or abs(r) == float("inf")):
                return "stamped outcome r_net junk"
            if _reg_basis.stamp_registry_row(
                    "vertical_slice.py", o) != o:
                return "stamped outcome not idempotent"
            return None

        try:
            outcome = doc.get("simulated_outcome")
            if outcome is not None:
                refusal = _outcome_refusal(outcome)
                if refusal:
                    return refusal
            for rec in setups or []:
                if type(rec) is not dict:
                    return "stamped bundle setup junk"
                if rec.get("outcome") is not None:
                    refusal = _outcome_refusal(rec["outcome"])
                    if refusal:
                        return refusal
        except ValueError as exc:
            return f"stamped bundle revalidation refused: {exc}"
        _keyed = _journal.key_available(_snap)
        _seq_alarms, _seq_refusal, _seq_info = \
            _journal.anchor_record_seq_check(
                _pre, _post, _status, keyed=_keyed,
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
            _seq_alarms, where="bundle-sidecar-seq")
        if type(anchor_info) is dict:
            anchor_info.update({
                "anchor_auth_alarms": sorted(set(
                    _auth_alarms_all)),
                "anchor_seq_alarms": _seq_alarms,
                **_seq_info})
        if _seq_refusal is not None:
            return ("stamped bundle anchor seq "
                    f"replay refused: {_seq_refusal}")
        _lock_alarms = list(
            getattr(_held, "alarms", []) or [])
        _journal.surface_auth_alarms(
            _lock_alarms, where="bundle-reader-lock")
        _recheck = _journal.reader_lock_recheck(_held)
        if _recheck is not None:
            return f"stamped bundle {_recheck}"
        _srecheck = _journal.reader_status_recheck(
            _held, _status, out_dir, key=_snap)
        if _srecheck is not None:
            return f"stamped bundle {_srecheck}"
        _sand = _journal.reader_verify_unchanged(
            _held, _sandwich_pairs)
        if _sand is not None:
            return f"stamped bundle {_sand}"
        _final = _journal.reader_final_recheck(
            _held, _status, out_dir, key=_snap) \
            if _status is not None else \
            _journal.reader_final_recheck(_held)
        if _final is not None:
            return f"stamped bundle {_final}"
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
        return None

def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None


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
    if argv is not None and (type(argv) not in (list, tuple)
            or any(type(t) is not str for t in argv)):
        print("argv is not a list of strings — refusing",
              file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--as-of', '--out-dir', '--m1-dir')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--as-of", default=DEFAULT_AS_OF,
                    help="decision instant (UTC, ISO 8601)")
    ap.add_argument("--out-dir", default=None,
                    help="bundle output directory")
    ap.add_argument("--m1-dir", default=None,
                    help="directory holding real Dukascopy bid M1 CSVs")
    args, _code = _hostile_parse(ap, argv)
    if _code is not None:
        return _code
    print(_reg_basis.basis_line("vertical_slice.py", label="bundle_outcomes"))
    for flag, value in (("--out-dir", args.out_dir),
                        ("--m1-dir", args.m1_dir)):
        if value is not None and value.strip() in ("", "-"):
            print(f"{flag} must not be blank", file=sys.stderr)
            return 2
    if args.m1_dir is not None and (
            Path(args.m1_dir).is_symlink()
            or any(p.is_symlink() for p in
                   (Path(args.m1_dir) if Path(args.m1_dir).is_absolute()
                    else Path.cwd() / args.m1_dir).parents)
            or not Path(args.m1_dir).is_dir()):
        print(f"--m1-dir is not a directory: {args.m1_dir}",
              file=sys.stderr)
        return 2
    if args.out_dir is not None:
        out_path = Path(args.out_dir)
        _abs_out = out_path if out_path.is_absolute() \
            else Path.cwd() / out_path
        if out_path.is_symlink() or any(
                p.is_symlink() for p in _abs_out.parents) or (
                out_path.exists() and not out_path.is_dir()):
            print(f"--out-dir refused (symlink or not a "
                  f"directory): {args.out_dir}", file=sys.stderr)
            return 2
    # Exact decision instant only: date-only / space / no-Z /
    # padded spellings named a different instant than typed.
    if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}"
            r":[0-9]{2}Z",
            args.as_of):
        # "now"/"2026" parse into instants the operator never
        # named; the decision instant must be spelled out.
        print(f"--as-of must be an ISO date/datetime: "
              f"{args.as_of!r}", file=sys.stderr)
        return 2
    try:
        as_of = pd.Timestamp(args.as_of, tz="UTC")
    except (ValueError, TypeError) as exc:
        print(f"--as-of unparseable: {exc}", file=sys.stderr)
        return 2
    if pd.isna(as_of):
        print("--as-of must be a real instant", file=sys.stderr)
        return 2
    if as_of > pd.Timestamp.now(tz="UTC"):
        # A future decision instant has no closed bars to decide
        # on; it used to run and chart whatever data existed.
        print(f"--as-of {as_of} is in the future — refusing",
              file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir) if args.out_dir else (
        Path.cwd() / "vertical_slice_bundle")
    print(f"GoldenSwing vertical slice — {SYMBOL} as of {as_of}")
    try:
        frames = load_frames(as_of, m1_dir=args.m1_dir)
    except Exception as exc:  # noqa: BLE001 - named, not a crash
        print(f"frames not loaded: {exc}", file=sys.stderr)
        return 1
    if not isinstance(frames, dict) or not frames:
        print("no frames loaded — slice cannot proceed",
              file=sys.stderr)
        return 1
    for tf, df in frames.items():
        if df is None or len(df) == 0 or "close" not in df.columns \
                or df.index.has_duplicates \
                or df.index.hasnans \
                or not df.index.is_monotonic_increasing:
            print(f"frame {tf} is empty/corrupt", file=sys.stderr)
            return 1
        last_close = df["close"].iloc[-1]
        if isinstance(last_close, bool) \
                or not isinstance(last_close, (int, float)) \
                or not math.isfinite(float(last_close)) \
                or float(last_close) <= 0:
            print(f"frame {tf} last close is not a real price: "
                  f"{last_close!r}", file=sys.stderr)
            return 1
        try:
            lookahead = df.index[-1] >= as_of
        except TypeError:
            print(f"frame {tf} index is not comparable to the "
                  "UTC as-of (tz-naive?)", file=sys.stderr)
            return 1
        if lookahead:
            # A bar starting at/after the decision instant is
            # lookahead, however it arrived in the frame.
            print(f"frame {tf} last bar {df.index[-1]} is not "
                  f"before as-of {as_of} — lookahead refused",
                  file=sys.stderr)
            return 1
        print(f"  {tf}: {len(df)} closed bars, last "
              f"{df.index[-1]} close {float(last_close):.2f}")
    print("\nPlaybook evaluation (31/31 through the intelligence "
          "interfaces):")
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, as_of, frames)
              for tf in frames}
    results = evaluate_all(frames, states, as_of)
    status = migration_status(results)
    print(f"  evaluated: {len(status['evaluated'])}, no_signal: "
          f"{len(status['no_signal'])}, remaining: "
          f"{status['n_remaining']}")
    for name in sorted(results):
        r = results[name]
        extra = ""
        if r.status == "evaluated":
            extra = (f" entry {r.setup.entry:.2f} stop "
                     f"{r.setup.stop:.2f}")
        if name in ("vol_expansion_escape", "vol_failed_expansion"):
            extra = "; ".join(
                f"{c}: {rec['status']} ({rec['n_candidates']})"
                for c, rec in r.clocks.items())
        print(f"  {name}: {r.status}{extra}")
    evaluated_n = len(status["evaluated"])
    no_signal_n = len(status["no_signal"])
    remaining_n = status["n_remaining"]
    if not results or not isinstance(remaining_n, int) \
            or isinstance(remaining_n, bool) or remaining_n != 0 \
            or evaluated_n + no_signal_n != len(results):
        print(f"playbook evaluation incomplete: evaluated="
              f"{evaluated_n} no_signal={no_signal_n} "
              f"remaining={remaining_n!r} of {len(results)} — "
              "the slice does not claim 31/31", file=sys.stderr)
        return 1
    try:
        bundle = build_bundle(SYMBOL, as_of, frames, out_dir=out_dir,
                              m1_dir=args.m1_dir, results=results)
    except Exception as exc:  # noqa: BLE001 - named, not a crash
        print(f"bundle not built: {exc}", file=sys.stderr)
        return 1
    refusal = _stamp_bundle(out_dir)
    if refusal is not None:
        print(f"bundle basis not stamped: {refusal}",
              file=sys.stderr)
        return 1
    _ainfo = {}
    refusal = _validate_stamped_bundle(
        out_dir, anchor_info=_ainfo,
        require_current=False,
        max_seq_lag=False,
        require_external_anchor=False,
        require_ancestor_bound=False)
    if refusal is not None:
        print(f"stamped bundle invalid: {refusal}",
              file=sys.stderr)
        return 1
    if _ainfo.get("anchor_seq_alarms") or \
            _ainfo.get("anchor_auth_alarms"):
        print("anchor validation alarms: "
              f"seq={_ainfo.get('anchor_seq_alarms')} "
              f"auth={_ainfo.get('anchor_auth_alarms')} "
              f"status={_ainfo.get('anchor_seq_status')}",
              file=sys.stderr)
    setup = bundle.setup
    if type(setup.direction) is not int \
            or setup.direction not in (1, -1) \
            or any(isinstance(v, bool)
                   or not isinstance(v, (int, float))
                   or not math.isfinite(float(v))
                   for v in (setup.entry, setup.stop,
                             *(setup.targets or ()))):
        print("bundle setup geometry is not finite/directional",
              file=sys.stderr)
        return 1
    print("\nPer-timeframe intelligence (independent reads):")
    for tf, st in bundle.states.items():
        print(f"  {st.summary()}")
    print("\nRelationships:")
    print(bundle.relationships.plain_language)
    print(f"\nSetup: {bundle.setup.setup_id} "
          f"({bundle.setup.playbook}, direction "
          f"{bundle.setup.direction:+d})")
    print(f"  entry {bundle.setup.entry:.2f} stop {bundle.setup.stop:.2f} "
          f"targets {bundle.setup.targets}")
    print(f"  role map: {bundle.setup.role_map.as_dict()}")
    print(f"  lifecycle: {' -> '.join(h['state'] for h in bundle.setup.history)}")
    print(f"\nSimulated outcome: {bundle.outcome.as_dict()}")
    print(f"\nBundle: {out_dir}")
    for tf, spec in bundle.charts.items():
        print(f"  {Path(spec.image_path).name}  ({len(spec.candles)} candles, "
              f"{len(spec.overlays)} overlays)")
    print("  bundle.html  run_record.json  bundle.json")
    print(f"\nSetups charted + simulated ({len(bundle.setups)}):")
    for rec in bundle.setups:
        out = rec["outcome"]
        r_net = out["r_net"]
        r_txt = (f"{float(r_net):+.2f}R"
                 if isinstance(r_net, (int, float))
                 and not isinstance(r_net, bool)
                 and math.isfinite(float(r_net)) else "—")
        print(f"  {rec['playbook']}: {out['exit']} {r_txt}  "
              f"({rec['page']})")
    print("  index.html")
    print(f"\nFeed snapshot: {bundle.feed_snapshot_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
