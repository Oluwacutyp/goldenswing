"""Terminal evidence manifest: consistency-checked, honestly scoped.

Fake-terminal rehearsal proves request *shape*.  It can never prove a
real terminal was connected, what broker symbol spec it quoted, or
what positions/orders it held.  This module classifies a captured
terminal snapshot and binds it into a manifest:

- ``live_terminal`` only when the snapshot declares a live-terminal
  source, a connected terminal, a fresh capture, a fresh tick, a
  named account environment (demo/real/contest, never blurred), a
  bound account/server identity, a *valid* symbol spec, and
  well-shaped positions/orders -- with zero findings.
- ``rehearsal`` only for a complete, finding-free fake-terminal
  capture.  A fake capture that is stale, disconnected, or incomplete
  is ``blocked``, not rehearsal.
- ``blocked`` with named findings otherwise.

Honesty bound (Striker Breaker, PR #9): the manifest hash is an
unkeyed SHA-256 checksum and ``source`` is self-declared -- nothing
a hand-written snapshot can classify ``live_terminal`` by
construction.  ``terminal_snapshot.py`` is now the capture producer
(read-only, attach-only; injected fakes can only rehearse), but
until it runs against a real demo/real terminal on a Windows host
and that manifest is kept, live capture remains unproven.
``verify_manifest`` therefore proves *internal consistency and
freshness* (required fields, proof-vs-source/findings/connected/
environment agreement, spec ranges, tick bound + fresh, age at
verify time, exact key sets), never authenticity of capture.  Live
proof stays owed until a real snapshot producer runs against a
demo/real terminal.  Account login and server are HMAC-bound with a
caller-supplied identity key (never echoed, not dictionary-reversible
without the key); without a key the identity is unbound and the
manifest blocks.  ``promotion_authorized`` and ``live_allowed`` are
always False -- forecast/execution gates own that decision.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from datetime import datetime, timezone

SCHEMA = "goldenswing-terminal-evidence/1"
MAX_AGE_SECONDS = 900
MAX_TICK_AGE_SECONDS = 900
_SOURCES = {"live_terminal", "fake_terminal", "rehearsal"}
_ENVIRONMENTS = {"demo", "real", "contest"}
_SYMBOL_FIELDS = ("digits", "point", "volume_min", "volume_max",
                  "volume_step", "trade_mode", "filling_mode",
                  "trade_stops_level", "trade_freeze_level")
_INT_SYMBOL_FIELDS = ("digits", "trade_mode", "filling_mode",
                      "trade_stops_level", "trade_freeze_level")
_TRADE_MODES = {0, 1, 2, 3, 4}
_TOP_KEYS = {"schema", "proof_level", "source", "captured_at",
             "age_seconds", "terminal", "account", "symbol", "tick",
             "positions_count", "orders_count", "positions_hash",
             "orders_hash", "findings", "live_allowed",
             "promotion_authorized", "manifest_hash"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _identity_hmac(key, label, value):
    if key is None:
        return None
    if isinstance(key, str):
        key = key.encode()
    return hmac.new(key, f"{label}:{value}".encode(),
                    hashlib.sha256).hexdigest()


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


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


def _symbol_findings(symbol) -> list[str]:
    findings = []
    if not isinstance(symbol, dict):
        return ["symbol_not_object"]
    if not isinstance(symbol.get("name"), str) \
            or not symbol["name"].strip():
        findings.append("symbol_name_missing")
    for field in _SYMBOL_FIELDS:
        if _num(symbol.get(field)) is None:
            findings.append(f"symbol_{field}_missing")
    for field in _INT_SYMBOL_FIELDS:
        if symbol.get(field) is not None \
                and _int(symbol.get(field)) is None:
            findings.append(f"symbol_{field}_not_int")
    digits = _int(symbol.get("digits"))
    if digits is not None and not 0 <= digits <= 8:
        findings.append("symbol_digits_out_of_range")
    point = _num(symbol.get("point"))
    if point is not None and point <= 0:
        findings.append("symbol_point_not_positive")
    vmin = _num(symbol.get("volume_min"))
    vmax = _num(symbol.get("volume_max"))
    vstep = _num(symbol.get("volume_step"))
    if vmin is not None and vmin <= 0:
        findings.append("symbol_volume_min_not_positive")
    if vmax is not None and vmin is not None and vmax < vmin:
        findings.append("symbol_volume_max_below_min")
    if vstep is not None and vstep <= 0:
        findings.append("symbol_volume_step_not_positive")
    if vstep is not None and vmax is not None and vstep > vmax:
        findings.append("symbol_volume_step_above_max")
    trade_mode = _int(symbol.get("trade_mode"))
    if trade_mode is not None and trade_mode not in _TRADE_MODES:
        findings.append("symbol_trade_mode_unknown")
    filling = _int(symbol.get("filling_mode"))
    if filling is not None and not 0 <= filling <= 7:
        findings.append("symbol_filling_mode_out_of_range")
    for field in ("trade_stops_level", "trade_freeze_level"):
        level = _int(symbol.get(field))
        if level is not None and level < 0:
            findings.append(f"symbol_{field}_negative")
    return findings


def _book_findings(label, rows) -> list[str]:
    if not isinstance(rows, list):
        return [f"{label}_not_list"]
    findings = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) \
                or _int(row.get("ticket")) is None \
                or row["ticket"] <= 0 \
                or not isinstance(row.get("symbol"), str) \
                or not row["symbol"].strip():
            findings.append(f"{label}_shape_invalid:{index}")
    return findings


def build_manifest(snapshot, *, now=None, identity_key=None) -> dict:
    """Classify + checksum-bind one captured terminal snapshot."""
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
    if _int(build) is None or build <= 0:
        findings.append("terminal_build_missing")
    server = terminal.get("server")
    if not isinstance(server, str) or not server.strip():
        findings.append("terminal_server_missing")

    account = snapshot.get("account") or {}
    if not isinstance(account, dict):
        account, findings = {}, findings + ["account_not_object"]
    environment = account.get("environment")
    if environment not in _ENVIRONMENTS:
        findings.append(f"account_environment_unknown:{environment!r}")
    login = account.get("login")
    if login is None or isinstance(login, bool) \
            or not isinstance(login, (int, str)) \
            or (isinstance(login, str) and not login.strip()) \
            or (_int(login) is not None and login <= 0):
        findings.append("account_login_missing")
    for field in ("balance", "equity", "margin_free"):
        if _num(account.get(field)) is None:
            findings.append(f"account_{field}_missing")
    margin_free = _num(account.get("margin_free"))
    if margin_free is not None and margin_free < 0:
        findings.append("account_margin_free_negative")
    currency = account.get("currency")
    if not isinstance(currency, str) \
            or not re.fullmatch(r"[A-Z]{3}", currency or ""):
        findings.append("account_currency_missing")
    if identity_key is None:
        findings.append("identity_key_missing")

    symbol = snapshot.get("symbol") or {}
    findings += _symbol_findings(symbol)
    tick = snapshot.get("tick") or {}
    if not isinstance(tick, dict):
        tick, findings = {}, findings + ["tick_not_object"]
    bid, ask = _num(tick.get("bid")), _num(tick.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask < bid:
        findings.append("tick_invalid")
    tick_time = _parse_time(tick.get("time"))
    tick_age = None
    if tick_time is None:
        findings.append("tick_time_missing")
    elif captured is not None:
        tick_age = (captured - tick_time).total_seconds()
        if tick_age < -60:
            findings.append("tick_time_in_future")
        elif tick_age > MAX_TICK_AGE_SECONDS:
            findings.append(f"tick_stale:{int(tick_age)}s")

    positions = snapshot.get("positions")
    orders = snapshot.get("orders")
    findings += _book_findings("positions", positions)
    findings += _book_findings("orders", orders)
    if not isinstance(positions, list):
        positions = []
    if not isinstance(orders, list):
        orders = []

    findings = sorted(set(findings))
    if findings:
        proof_level = "blocked"
    elif source in ("fake_terminal", "rehearsal"):
        proof_level = "rehearsal"
    else:
        proof_level = "live_terminal"

    body = {
        "schema": SCHEMA,
        "proof_level": proof_level,
        "source": source,
        "captured_at": captured.isoformat() if captured else None,
        "age_seconds": int(age) if age is not None else None,
        "terminal": {
            "connected": terminal.get("connected") is True,
            "build": build if _int(build) is not None else None,
            "server_hmac": _identity_hmac(identity_key, "server", server)
            if isinstance(server, str) and server.strip() else None},
        "account": {
            "environment": environment,
            "currency": currency if isinstance(currency, str) else None,
            "login_hmac": _identity_hmac(identity_key, "login", login)
            if login is not None else None,
            "balance": _num(account.get("balance")),
            "equity": _num(account.get("equity")),
            "margin_free": margin_free},
        "symbol": {field: symbol.get(field)
                   if isinstance(symbol, dict) else None
                   for field in ("name",) + _SYMBOL_FIELDS},
        "tick": {"bid": bid, "ask": ask,
                 "spread": round(ask - bid, 10)
                 if bid is not None and ask is not None else None,
                 "time": tick_time.isoformat() if tick_time else None,
                 "age_at_capture_seconds":
                     int(tick_age) if tick_age is not None else None},
        "positions_count": len(positions),
        "orders_count": len(orders),
        "positions_hash": _hash(positions),
        "orders_hash": _hash(orders),
        "findings": findings,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    body["manifest_hash"] = _hash(body)
    return body


def verify_manifest(manifest, *, now=None) -> dict:
    """Re-derive consistency + freshness; checksum alone never passes.

    Proves the manifest is internally consistent and still fresh at
    verify time.  It cannot prove the snapshot was really captured
    from a live terminal (self-declared source, unkeyed checksum).
    """
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"],
                "proof_level": None}
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    findings: list[str] = []
    if set(manifest) != _TOP_KEYS:
        findings.append("manifest_keys_mismatch")
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    if manifest.get("promotion_authorized") is not False:
        findings.append("promotion_claimed")
    if manifest.get("live_allowed") is not False:
        findings.append("live_allowed_claimed")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    if not isinstance(manifest.get("manifest_hash"), str) \
            or not _HEX64.match(manifest["manifest_hash"]) \
            or manifest["manifest_hash"] != _hash(body):
        findings.append("manifest_hash_mismatch")

    proof = manifest.get("proof_level")
    source = manifest.get("source")
    declared = manifest.get("findings")
    if proof not in ("live_terminal", "rehearsal", "blocked"):
        findings.append("proof_level_unknown")
    if source not in _SOURCES:
        findings.append("source_unknown")
    if not isinstance(declared, list) \
            or not all(isinstance(f, str) for f in declared) \
            or declared != sorted(set(declared)):
        findings.append("findings_malformed")
        declared = declared if isinstance(declared, list) else []
    if proof in ("live_terminal", "rehearsal") and declared:
        findings.append("proof_with_findings")
    if proof == "blocked" and not declared:
        findings.append("blocked_without_findings")
    if proof == "live_terminal" and source != "live_terminal":
        findings.append("live_proof_from_non_live_source")
    if proof == "rehearsal" \
            and source not in ("fake_terminal", "rehearsal"):
        findings.append("rehearsal_proof_from_non_fake_source")

    captured = _parse_time(manifest.get("captured_at"))
    if proof in ("live_terminal", "rehearsal"):
        if captured is None:
            findings.append("captured_at_missing_or_naive")
        else:
            age_now = (now - captured).total_seconds()
            if age_now < -60:
                findings.append("captured_at_in_future")
            elif age_now > MAX_AGE_SECONDS:
                findings.append(f"manifest_expired:{int(age_now)}s")
        age_seconds = manifest.get("age_seconds")
        if _int(age_seconds) is None \
                or not -60 <= age_seconds <= MAX_AGE_SECONDS:
            findings.append("age_seconds_inconsistent")

    terminal = manifest.get("terminal")
    if not isinstance(terminal, dict) \
            or set(terminal) != {"connected", "build", "server_hmac"}:
        findings.append("terminal_malformed")
        terminal = terminal if isinstance(terminal, dict) else {}
    account = manifest.get("account")
    if not isinstance(account, dict) or set(account) != {
            "environment", "currency", "login_hmac", "balance",
            "equity", "margin_free"}:
        findings.append("account_malformed")
        account = account if isinstance(account, dict) else {}
    tick = manifest.get("tick")
    if not isinstance(tick, dict) or set(tick) != {
            "bid", "ask", "spread", "time", "age_at_capture_seconds"}:
        findings.append("tick_malformed")
        tick = tick if isinstance(tick, dict) else {}

    if proof in ("live_terminal", "rehearsal"):
        if terminal.get("connected") is not True:
            findings.append("terminal_not_connected")
        if _int(terminal.get("build")) is None \
                or terminal["build"] <= 0:
            findings.append("terminal_build_missing")
        if not isinstance(terminal.get("server_hmac"), str) \
                or not _HEX64.match(terminal["server_hmac"]):
            findings.append("server_identity_unbound")
        if account.get("environment") not in _ENVIRONMENTS:
            findings.append("account_environment_unknown")
        if not isinstance(account.get("login_hmac"), str) \
                or not _HEX64.match(account["login_hmac"]):
            findings.append("login_identity_unbound")
        if not isinstance(account.get("currency"), str) \
                or not re.fullmatch(r"[A-Z]{3}", account["currency"]):
            findings.append("account_currency_missing")
        for field in ("balance", "equity", "margin_free"):
            if _num(account.get(field)) is None:
                findings.append(f"account_{field}_missing")
        if _num(account.get("margin_free")) is not None \
                and account["margin_free"] < 0:
            findings.append("account_margin_free_negative")
        findings += _symbol_findings(manifest.get("symbol"))
        bid, ask = _num(tick.get("bid")), _num(tick.get("ask"))
        if bid is None or ask is None or bid <= 0 or ask < bid:
            findings.append("tick_invalid")
        elif tick.get("spread") != round(ask - bid, 10):
            findings.append("tick_spread_inconsistent")
        tick_time = _parse_time(tick.get("time"))
        if tick_time is None:
            findings.append("tick_time_missing")
        elif captured is not None:
            tick_age = (captured - tick_time).total_seconds()
            if tick_age < -60:
                findings.append("tick_time_in_future")
            elif tick_age > MAX_TICK_AGE_SECONDS:
                findings.append(f"tick_stale:{int(tick_age)}s")
            if tick.get("age_at_capture_seconds") != int(tick_age):
                findings.append("tick_age_inconsistent")
        for label in ("positions", "orders"):
            count = manifest.get(f"{label}_count")
            if _int(count) is None or count < 0:
                findings.append(f"{label}_count_invalid")
            digest = manifest.get(f"{label}_hash")
            if not isinstance(digest, str) or not _HEX64.match(digest):
                findings.append(f"{label}_hash_invalid")

    findings = sorted(set(findings))
    return {"ok": not findings, "findings": findings,
            "proof_level": proof}
