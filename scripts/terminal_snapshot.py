"""Capture a live terminal snapshot manifest (read-only).

Run on the Windows host where the MT5 terminal is logged in:

    set GS_TERMINAL_IDENTITY_KEY=<long random secret>
    python scripts/terminal_snapshot.py --symbol XAUUSD \
        --initialize --server-utc-offset-seconds 7200 \
        --out terminal-manifest.json --require-live

Attach-only: there is deliberately no login/password option; the
owner logs the terminal in by hand.  The identity key is read from
the named environment variable, never argv.  Exit 0 = manifest
written (and, with --require-live, proof_level=live_terminal and
verification ok); exit 3 = blocked / not live; exit 2 = usage.
The raw snapshot (login/server) is written only with the explicit
--snapshot-out flag.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_snapshot import produce_manifest


def _write_atomic(path, payload):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True)
                   + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--initialize", action="store_true",
                        help="attach to the logged-in terminal")
    parser.add_argument("--terminal-path", default=None,
                        help="pin initialize(path=...) to this exe")
    parser.add_argument("--select-symbol", action="store_true",
                        help="allow symbol_select if symbol missing")
    parser.add_argument("--server-utc-offset-seconds", type=int,
                        default=0)
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="manifest JSON path (default stdout)")
    parser.add_argument("--receipt-out", default=None)
    parser.add_argument("--snapshot-out", default=None,
                        help="explicitly also write the raw snapshot")
    parser.add_argument("--require-live", action="store_true")
    args = parser.parse_args(argv)

    identity_key = os.environ.get(args.identity_key_env) or None
    try:
        result = produce_manifest(
            symbol=args.symbol, identity_key=identity_key,
            initialize=args.initialize,
            terminal_path=args.terminal_path,
            select_symbol=args.select_symbol,
            server_utc_offset_seconds=args.server_utc_offset_seconds)
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    manifest, receipt = result["manifest"], result["receipt"]
    if args.out:
        _write_atomic(args.out, manifest)
    else:
        print(json.dumps(manifest, indent=2, sort_keys=True))
    if args.receipt_out:
        _write_atomic(args.receipt_out, receipt)
    if args.snapshot_out:
        _write_atomic(args.snapshot_out, result["snapshot"])
    print(f"proof_level={manifest['proof_level']} "
          f"verify_ok={result['verification']['ok']} "
          f"producer_findings={receipt['producer_findings']} "
          f"manifest_findings={manifest['findings']}",
          file=sys.stderr)
    if args.require_live and not (
            manifest["proof_level"] == "live_terminal"
            and result["verification"]["ok"]):
        return 3
    return 0 if manifest["proof_level"] != "blocked" else 3


if __name__ == "__main__":
    raise SystemExit(main())
