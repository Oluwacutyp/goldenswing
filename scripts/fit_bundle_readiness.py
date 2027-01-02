#!/usr/bin/env python3
"""Fit-bundle readiness operator.

Names the exact missing pieces between here and a
forecast gate that could pass on fresh blocks, without
faking a PASS: this operator promotes nothing,
live_allowed stays false, and readiness is not fit,
not a gate verdict, and not capture authenticity.

Pieces, each named present/missing/blocked:
- mt5_export: export dir + ingest manifest + private
  identity file + identity key, verified through
  verify_export_bundle (fit_for_remeasure re-earned
  from bundle bytes, never the manifest's claim);
- identity_key: GS_TERMINAL_IDENTITY_KEY present and
  >=32 bytes (presence only; the key is never echoed,
  only its non-secret key_id fingerprint);
- demo_first: terminal runbook verdict complete /
  live_terminal with demo_first required+satisfied in
  a mint-eligible scope (shape named; minting itself
  stays with provenance, bound to evaluated frames);
- fresh_gate: a gate verdict + basis sidecar that
  revalidates, status PASS, live_allowed true -- the
  only piece that could ever unblock, and only the
  gate itself earns it.

Exit 0 = every piece present (still BLOCKED until the
gate passes on fresh blocks; readiness != PASS).
Exit 3 = pieces missing/blocked, each named.
Exit 2 = usage refusal (duplicate/blank/aliased flags).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Row basis stamping (counts policy: checklist, no rows).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

_PIECES = ("mt5_export", "identity_key", "demo_first",
           "fresh_gate")
_DEMO_SCOPES = ("demo_bundle_reverified_bound",
                "demo_bundle_reverified_"
                "identity_change_declared")


def _piece(status, detail):
    return {"status": status, "detail": detail,
            "row_basis_applies": False}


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


def _strict_json(path):
    """Strict JSON object: aliased/duplicate/NaN refuse."""
    path = Path(path)
    if path.is_symlink() or not path.is_file() \
            or path.stat().st_nlink != 1:
        raise ValueError(f"{path.name} missing/aliased")
    def _no_dupes(pairs):
        doc = {}
        for k, v in pairs:
            if k in doc:
                raise ValueError(f"duplicate key {k!r}")
            doc[k] = v
        return doc

    def _no_constant(name):
        raise ValueError(f"non-finite constant {name}")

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

    doc = _no_lone_surrogates(json.loads(
        path.read_bytes().decode("utf-8"),
        object_pairs_hook=_no_dupes,
        parse_constant=_no_constant,
        parse_float=_bounded_float,
        parse_int=_bounded_int))
    if type(doc) is not dict:
        raise ValueError("not a plain JSON object")
    return doc


def readiness(*, export=None, manifest=None, identity=None,
              terminal_verdict=None, gate_verdict=None,
              environ=None) -> dict:
    """Pure readiness report; reads only named inputs.
    environ defaults to os.environ (identity key
    presence only, never echoed)."""
    import os
    env = os.environ if environ is None else environ
    pieces = {}

    # identity key: presence + fingerprint only.
    from goldenswing.forecast.provenance import (
        IDENTITY_KEY_ENV, identity_key_bytes,
        identity_key_id)
    key = env.get(IDENTITY_KEY_ENV)
    if identity_key_bytes(key) is None:
        pieces["identity_key"] = _piece(
            "missing",
            f"{IDENTITY_KEY_ENV} absent or <32 bytes; "
            "export identity cannot bind and no verdict "
            "can attest")
    else:
        pieces["identity_key"] = _piece(
            "present",
            f"key_id {identity_key_id(key)} "
            "(fingerprint only, key never echoed)")

    # MT5 export bundle, re-earned from bytes.
    if export is None or manifest is None \
            or identity is None:
        missing = [name for name, value in (
            ("--export", export),
            ("--manifest", manifest),
            ("--identity", identity)) if value is None]
        pieces["mt5_export"] = _piece(
            "missing",
            "not supplied: " + ", ".join(missing)
            + "; a real MT5 export bundle + ingest "
            "manifest + private identity file are owed")
    else:
        try:
            from goldenswing.forecast.export_verify import (
                load_manifest, verify_export_bundle)
            from goldenswing.forecast.ingest import (
                load_export_identity)
            report = verify_export_bundle(
                Path(export), load_manifest(manifest),
                identity=load_export_identity(identity),
                identity_key=key)
        except Exception as exc:  # noqa: BLE001 - named
            pieces["mt5_export"] = _piece(
                "blocked",
                f"export verification could not run: "
                f"{type(exc).__name__}: {exc}")
        else:
            if report.get("fit_for_remeasure") is True:
                pieces["mt5_export"] = _piece(
                    "present",
                    "fit_for_remeasure re-earned from "
                    "bundle bytes (fit is not a gate "
                    "PASS; live_allowed stays false)")
            else:
                blockers = report.get("blockers") or []
                pieces["mt5_export"] = _piece(
                    "blocked",
                    "export not fit; blockers: "
                    + (", ".join(str(b) for b in blockers)
                       or "unnamed"))

    # Demo-first terminal verdict shape.
    if terminal_verdict is None:
        pieces["demo_first"] = _piece(
            "missing",
            "no terminal runbook verdict supplied; a "
            "Windows demo-first capture (demo bundle "
            "reverified + bound, then real) is owed")
    else:
        try:
            verdict = _strict_json(terminal_verdict)
        except Exception as exc:  # noqa: BLE001 - named
            pieces["demo_first"] = _piece(
                "blocked",
                f"terminal verdict unreadable/aliased: "
                f"{type(exc).__name__}: {exc}")
        else:
            # Mint-eligibility re-earned through provenance
            # (demo shape/gap/binding, key generation,
            # verdict HMAC); frame binding is the only
            # later refusal and names present here.
            import os as _os
            from goldenswing.forecast.provenance import (
                IDENTITY_KEY_ENV,
                mint_live_provenance_diagnosed)
            _saved = _os.environ.get(IDENTITY_KEY_ENV)
            try:
                if key is None:
                    _os.environ.pop(IDENTITY_KEY_ENV, None)
                else:
                    _os.environ[IDENTITY_KEY_ENV] = key
                _token, _reason = \
                    mint_live_provenance_diagnosed(
                        verdict, {},
                        symbol=verdict.get("symbol"))
            finally:
                if _saved is None:
                    _os.environ.pop(IDENTITY_KEY_ENV, None)
                else:
                    _os.environ[IDENTITY_KEY_ENV] = _saved
            if _reason is not None and _reason.startswith(
                    ("frame_", "tape_")):
                pieces["demo_first"] = _piece(
                    "present",
                    "demo-first mint-eligible re-earned "
                    "through provenance incl. verdict "
                    "HMAC (frame binding at mint time "
                    "still owed)")
            else:
                pieces["demo_first"] = _piece(
                    "blocked",
                    f"terminal verdict not mint-eligible: "
                    f"{_reason}")

    # Fresh gate verdict: only the gate earns PASS.
    if gate_verdict is None:
        pieces["fresh_gate"] = _piece(
            "missing",
            "no gate verdict supplied; >=1 complete "
            "fresh block gate PASS + causal pass owed")
    else:
        _ainfo = {}
        try:
            _verdict_bytes = Path(
                gate_verdict).read_bytes()
            doc = _strict_json(gate_verdict)
            import importlib.util as _ilu
            _spec = _ilu.spec_from_file_location(
                "_gs_gate_evaluation_readiness",
                Path(__file__).with_name(
                    "gate_evaluation.py"))
            _gate_mod = _ilu.module_from_spec(_spec)
            _spec.loader.exec_module(_gate_mod)
            # fresh_gate earns freshness: stale/
            # replayed verdict refuses, not alarms.
            _gate_mod.validate_gate_basis_sidecar(
                Path(gate_verdict), anchor_info=_ainfo,
                require_current=True,
                require_external_anchor=True,
                require_ancestor_bound=True)
            import hashlib as _hl
            if _ainfo.get("verdict_sha256") != \
                    _hl.sha256(
                        _verdict_bytes).hexdigest():
                raise ValueError(
                    "gate verdict decided doc is not "
                    "the validated pair (sha mismatch); "
                    "refusing")
            if Path(gate_verdict).read_bytes() != \
                    _verdict_bytes:
                raise ValueError(
                    "gate verdict changed during "
                    "validation (decided doc is not "
                    "the validated doc); refusing")
            _mode = str(_ainfo.get(
                "current_anchor_mode") or "")
            if _ainfo.get("reader_lock_alarms") or \
                    _ainfo.get("current_alarms") or \
                    _ainfo.get("state_auth") != \
                    "hmac-sha256" or \
                    not (
                        _ainfo.get("restore_scope") in (
                            "operator_configured_external",
                            "witness_external")
                        or (_ainfo.get("restore_scope")
                            in ("witness_external_"
                                "post_migration",
                                "operator_configured_"
                                "external_post_migration")
                            and type(_ainfo.get(
                                "record_publish_seq"))
                            is int
                            and type(_ainfo.get(
                                "witness_migration_at_seq"))
                            is int
                            and _ainfo[
                                "record_publish_seq"]
                            > _ainfo[
                                "witness_migration_at_seq"])
                    ) or _ainfo.get(
                        "restore_scope_bound") not in (
                        "dir_and_parent_only_ancestor_"
                        "restore_unprotected",
                        "dir_and_parent_only_post_"
                        "migration_ancestor_restore_"
                        "unprotected") or \
                    _ainfo.get(
                        "restore_ancestor_placement") \
                    != "earned_separate_mount_domain" or \
                    type(_ainfo.get(
                        "record_publish_seq")) is not int \
                    or type(_ainfo.get(
                        "ancestor_placement_at_seq")) \
                    is not int \
                    or _ainfo["record_publish_seq"] <= \
                    _ainfo[
                        "ancestor_placement_at_seq"] or \
                    _ainfo.get("sandwich_final_window") \
                    != ("named_post_final_swap_same_" \
                        "inode_same_tick_dir_pinned_" \
                        "content_after_status_post_" \
                        "lock_window") or \
                    _ainfo.get(
                        "ancestor_placement_"
                        "attestation") \
                    != ("operator_attested_labels_"
                        "not_restore_domain_proof") or \
                    _ainfo.get("identity_strength") \
                    != "btime" or \
                    any(t in _mode for t in (
                        "optout", "genesis",
                        "migration_unverified",
                        "in_dir_only", "unavailable",
                        "witness_unconfigured",
                        "witness_missing")):
                raise ValueError(
                    "gate verdict anchor honesty "
                    f"mode={_mode!r} restore_scope="
                    f"{_ainfo.get('restore_scope')} "
                    f"bound={_ainfo.get('restore_scope_bound')} "
                    f"placement={_ainfo.get('restore_ancestor_placement')} "
                    f"stream_lag="
                    f"{_ainfo.get('stream_seq_lag')} "
                    "reader_lock="
                    f"{_ainfo.get('reader_lock_alarms')} "
                    "lag="
                    f"{_ainfo.get('seq_lag')} policy="
                    f"{_ainfo.get('stale_policy')} "
                    "(whole-directory restore / "
                    "dir-only read earns no "
                    "fresh_gate; dedicated anchored "
                    "directory owed)")
            if _ainfo.get("anchor_seq_alarms") or \
                    _ainfo.get("anchor_auth_alarms"):
                raise ValueError(
                    "gate verdict anchor alarms "
                    f"seq={_ainfo.get('anchor_seq_alarms')} "
                    "auth="
                    f"{_ainfo.get('anchor_auth_alarms')} "
                    "status="
                    f"{_ainfo.get('anchor_seq_status')} "
                    "(stale/replayed or unauthenticated "
                    "verdict earns no fresh_gate)")
            from goldenswing.forecast import governance
            _decision = governance.live_use_decision(doc)
        except Exception as exc:  # noqa: BLE001 - named
            pieces["fresh_gate"] = _piece(
                "blocked",
                f"gate verdict/sidecar does not "
                f"revalidate: {type(exc).__name__}: "
                f"{exc} seq_status="
                f"{_ainfo.get('anchor_seq_status')} "
                f"seq_lag={_ainfo.get('seq_lag')} "
                f"policy={_ainfo.get('stale_policy')}/"
                f"{_ainfo.get('stale_policy_source')} "
                f"mode="
                f"{_ainfo.get('current_anchor_mode')}")
        else:
            if doc.get("status") == "live" \
                    and doc.get("live_allowed") is True \
                    and doc.get("blockers") == [] \
                    and _decision == "live":
                pieces["fresh_gate"] = _piece(
                    "present",
                    "gate verdict live, sidecar "
                    "revalidated, live_use_decision=live "
                    "(readiness still promotes nothing)")
            else:
                pieces["fresh_gate"] = _piece(
                    "blocked",
                    f"gate status {doc.get('status')!r} "
                    "is not live; forecast stays BLOCKED")

    missing = [name for name in _PIECES
               if pieces[name]["status"] != "present"]
    return {
        "schema": "fit-bundle-readiness/1",
        "pieces": {name: pieces[name] for name in _PIECES},
        "missing_or_blocked": missing,
        "ready": not missing,
        "forecast_status": "BLOCKED",
        "live_allowed": False,
        "promotion_authorized": False,
        "scope": ("readiness checklist only; not fit, "
                  "not a gate PASS, not capture "
                  "authenticity; promotes nothing"),
    }



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in duplicate-only parse_args (hostile17)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    toks = _argv_guard(_Parser(allow_abbrev=False), argv)
    flags = ("--export", "--manifest", "--identity",
             "--terminal-verdict", "--gate-verdict")
    seen = set()
    for tok in toks:
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                print(f"duplicate flag {name} — refusing",
                      file=sys.stderr)
                return 2
            seen.add(name)
    ap = _Parser(
        description=__doc__, allow_abbrev=False)
    for flag in flags:
        ap.add_argument(flag, default=None)
    args = ap.parse_args(_argv_guard(ap, toks))
    print(_reg_basis.basis_line("fit_bundle_readiness.py"))
    for flag in flags:
        value = getattr(args, flag[2:].replace("-", "_"))
        if value is not None and value.strip() in ("", "-"):
            print(f"{flag} must not be blank",
                  file=sys.stderr)
            return 2
    report = readiness(
        export=args.export, manifest=args.manifest,
        identity=args.identity,
        terminal_verdict=args.terminal_verdict,
        gate_verdict=args.gate_verdict)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ready"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
