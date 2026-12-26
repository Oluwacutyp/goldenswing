"""Live-terminal evidence manifest: proof that cannot be faked by rehearsal.

Fake-terminal rehearsal proves request *shape*.  It can never prove a
real terminal was connected, what broker symbol spec it quoted, or
what positions/orders it held.  This module binds a captured terminal
snapshot into a hash-verified manifest and classifies it honestly:

- ``live_terminal`` only when the snapshot declares a live-terminal
  source, a connected terminal, a fresh capture time, an account
  environment (demo/real named, never blurred), and a complete
  symbol spec + tick for the traded symbol.
- ``rehearsal`` for fake-terminal captures, however complete.
- ``blocked`` with named findings otherwise.

Account login and server are hashed, never echoed.  A manifest is
evidence for review; ``promotion_authorized`` is always False and
``live_allowed`` is never set here -- forecast/execution gates own
that decision, this organ only proves what the terminal said.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone

SCHEMA = "goldenswing-terminal-evidence/1"
MAX_AGE_SECONDS = 900
_SOURCES = {"live_terminal", "fake_terminal", "rehearsal"}
_ENVIRONMENTS = {"demo", "real", "contest"}
_SYMBOL_FIELDS = ("digits", "point", "volume_min", "volume_max",
                  "volume_step", "trade_mode", "filling_mode",
                  "trade_stops_level", "trade_freeze_level")


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _parse_time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    return None


def build_manifest(snapshot, *, now=None) -> dict:
    """Classify + hash-bind one captured terminal snapshot."""
    findings: list[str] = []
    if not isinstance(snapshot, dict):
        snapshot = {}
        findings.append("snapshot_not_object")
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    source = snapshot.get("source")
    if source not in _SOURCES:
        findings.append(f"source_unknown:{source!r}")
    captured = _parse_time(snapshot.get("captured_at"))
    age = None
    if captured is None:
        findings.append("captured_at_missing_or_naive")
    else:
        age = (now - captured).total_seconds()
        if age < -60:
            findings.append("captured_at_in_future")
        elif age > MAX_AGE_SECONDS:
            findings.append(f"snapshot_stale:{int(age)}s")

    terminal = snapshot.get("terminal") or {}
    if not isinstance(terminal, dict):
        terminal, findings = {}, findings + ["terminal_not_object"]
    if terminal.get("connected") is not True:
        findings.append("terminal_not_connected")
    build = terminal.get("build")
    if not isinstance(build, int) or isinstance(build, bool) or build <= 0:
        findings.append("terminal_build_missing")

    account = snapshot.get("account") or {}
    if not isinstance(account, dict):
        account, findings = {}, findings + ["account_not_object"]
    environment = account.get("environment")
    if environment not in _ENVIRONMENTS:
        findings.append(f"account_environment_unknown:{environment!r}")
    for field in ("balance", "equity", "margin_free"):
        if _num(account.get(field)) is None:
            findings.append(f"account_{field}_missing")
    if not account.get("currency"):
        findings.append("account_currency_missing")

    symbol = snapshot.get("symbol") or {}
    if not isinstance(symbol, dict):
        symbol, findings = {}, findings + ["symbol_not_object"]
    if not symbol.get("name"):
        findings.append("symbol_name_missing")
    for field in _SYMBOL_FIELDS:
        if _num(symbol.get(field)) is None:
            findings.append(f"symbol_{field}_missing")
    tick = snapshot.get("tick") or {}
    bid, ask = _num(tick.get("bid")), _num(tick.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask < bid:
        findings.append("tick_invalid")
    if _parse_time(tick.get("time")) is None:
        findings.append("tick_time_missing")

    positions = snapshot.get("positions")
    orders = snapshot.get("orders")
    if not isinstance(positions, list):
        positions, findings = [], findings + ["positions_not_list"]
    if not isinstance(orders, list):
        orders, findings = [], findings + ["orders_not_list"]

    if source in ("fake_terminal", "rehearsal"):
        proof_level = "rehearsal"
    elif findings:
        proof_level = "blocked"
    else:
        proof_level = "live_terminal"

    body = {
        "schema": SCHEMA,
        "proof_level": proof_level,
        "source": source,
        "captured_at": captured.isoformat() if captured else None,
        "age_seconds": int(age) if age is not None else None,
        "terminal": {"connected": terminal.get("connected") is True,
                     "build": build if isinstance(build, int) else None,
                     "server_hash": _hash(str(terminal.get("server")))
                     if terminal.get("server") else None},
        "account": {"environment": environment,
                    "currency": account.get("currency"),
                    "login_hash": _hash(str(account.get("login")))
                    if account.get("login") is not None else None,
                    "balance": _num(account.get("balance")),
                    "equity": _num(account.get("equity")),
                    "margin_free": _num(account.get("margin_free"))},
        "symbol": {field: symbol.get(field)
                   for field in ("name",) + _SYMBOL_FIELDS},
        "tick": {"bid": bid, "ask": ask,
                 "spread": round(ask - bid, 10)
                 if bid is not None and ask is not None else None},
        "positions_count": len(positions),
        "orders_count": len(orders),
        "positions_hash": _hash(positions),
        "orders_hash": _hash(orders),
        "findings": sorted(set(findings)),
        "live_allowed": False,
        "promotion_authorized": False,
    }
    body["manifest_hash"] = _hash(body)
    return body


def verify_manifest(manifest) -> dict:
    """Recompute the hash; any tamper is a named finding."""
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"]}
    findings = []
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    if manifest.get("promotion_authorized") is not False:
        findings.append("promotion_claimed")
    if manifest.get("live_allowed") is not False:
        findings.append("live_allowed_claimed")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    if manifest.get("manifest_hash") != _hash(body):
        findings.append("manifest_hash_mismatch")
    return {"ok": not findings, "findings": findings,
            "proof_level": manifest.get("proof_level")}
