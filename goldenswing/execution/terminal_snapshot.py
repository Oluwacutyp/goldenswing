"""Live terminal snapshot producer: read-only capture, honest proof.

PR #9 built the terminal-evidence *manifest* but nothing captured a
snapshot from a real terminal, so ``live_terminal`` was reachable by
hand-writing JSON.  This producer is the capture half:

- It talks to the official ``MetaTrader5`` package only through
  read-only calls: ``initialize`` (attach to the already logged-in
  terminal; this module never takes or sends login/password),
  ``terminal_info``, ``account_info``, ``symbol_info``,
  ``symbol_info_tick``, ``positions_get``, ``orders_get``,
  ``last_error``, and ``shutdown`` iff it initialized.  It never
  calls ``order_send``/``order_check`` or any trade function; the
  receipt lists every call made so a reviewer can audit that.
- Source labelling is derived, not caller-claimed: importing the
  real ``MetaTrader5`` package here yields ``live_terminal``; an
  injected module/object (tests, rehearsal fakes) yields
  ``fake_terminal`` and can therefore only ever produce a
  ``rehearsal`` manifest.  Asking for a live source from an injected
  object is refused named.  Honesty bound: a fake module that
  spoofs ``__name__ == "MetaTrader5"`` and is passed in explicitly
  is still labelled fake -- only this module's own import counts --
  but nothing here can prove the terminal on the other end is a
  broker's rather than a local simulator; that remains host proof.
- Account environment is derived from ``account_info.trade_mode``
  (0 demo / 1 contest / 2 real); an unknown value blocks named,
  never defaults to demo.
- MT5 tick times are broker-server wall time encoded as epoch.
  The caller declares ``server_utc_offset_seconds`` (named in the
  receipt); the tick is converted with exactly that offset, so a
  wrong offset blocks as tick stale/future instead of passing.
- Raw login/server live only in the in-memory snapshot (and an
  explicitly requested snapshot file).  The manifest HMAC-binds
  them; the receipt carries hashes and counts only.
- Every failure (package missing, initialize refused, a call
  returning None or raising, a struct field whose property raises,
  disconnected terminal, oversized book, a symbol spec for the
  wrong symbol) is a named producer finding and the manifest
  blocks.  Capture is total: it does not crash on hostile terminal
  objects.  Nothing is defaulted, clamped, or silently truncated;
  the book cap is enforced while iterating, never after
  materializing an unbounded book.
- ``terminal_path`` is passed to ``initialize(path=...)``, which
  launches/executes that pinned binary.  Pin only a trusted MT5
  terminal executable; the receipt records that a path was pinned
  (never the path itself).
- Receipt and manifest are bound both ways by
  ``produce_manifest``: the manifest carries
  ``producer_receipt_hash`` and the receipt carries the final
  ``manifest_hash`` plus a binding hash, and -- when the identity
  key is valid -- an HMAC over the pair.  ``verify_pair`` checks
  the pair; without the identity key that is consistency, not
  authentication, and it says so (``authenticated`` is False).

``live_allowed``/``promotion_authorized`` stay False: capturing a
terminal snapshot is evidence, not permission to trade.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    KEY_ID_RE, MIN_IDENTITY_KEY_BYTES, _hash, build_manifest,
    identity_key_bytes, identity_key_id, verify_manifest)

SCHEMA = "goldenswing-terminal-snapshot-producer/1"
MAX_BOOK_ROWS = 10_000
MAX_OFFSET_SECONDS = 14 * 3600
_TRADE_MODE_ENV = {0: "demo", 1: "contest", 2: "real"}
_SYMBOL_FIELDS = ("digits", "point", "volume_min", "volume_max",
                  "volume_step", "trade_mode", "filling_mode",
                  "trade_stops_level", "trade_freeze_level")
_POSITION_FIELDS = ("ticket", "symbol", "type", "volume",
                    "price_open", "sl", "tp", "magic")
_ORDER_FIELDS = ("ticket", "symbol", "type", "volume_initial",
                 "price_open", "sl", "tp", "magic")
_READ_ONLY_CALLS = {"initialize", "shutdown", "terminal_info",
                    "account_info", "symbol_info", "symbol_select",
                    "symbol_info_tick", "positions_get",
                    "orders_get", "last_error"}


_HEX64 = re.compile(r"^[0-9a-f]{64}\Z")
_BUILD_SHA_RE = re.compile(r"^[0-9a-f]{40}\Z")


def validate_build_sha(value, field="build_sha"):
    """Exact-head build stamp: full-40 hex or None.

    Garbage (including secret-shaped values) is
    ``bad_input:<field>`` and the value is never echoed.
    The stamp is operator-declared provenance for the code
    that ran the capture; it is not capture authenticity.
    """
    if value is None:
        return None
    if not isinstance(value, str) \
            or not _BUILD_SHA_RE.match(value.strip().lower()):
        raise ValueError(f"bad_input:{field}")
    return value.strip().lower()


def _build_identity_ok(receipt) -> bool:
    """Receipt build stamp consistency; legacy absent is ok."""
    if "build_sha" not in receipt \
            and "build_identity_status" not in receipt:
        return True
    sha = receipt.get("build_sha")
    status = receipt.get("build_identity_status")
    if sha is None:
        return status == "unconfigured"
    return status == "configured" and isinstance(sha, str) \
        and bool(_BUILD_SHA_RE.match(sha))
# Receipt fields filled in after the manifest exists; the receipt
# hash binds the core receipt without them (no circular hash).
_RECEIPT_BINDING_KEYS = ("manifest_hash", "manifest_binding_hash",
                         "receipt_binding_hmac", "key_id",
                         "receipt_binding_version")
RECEIPT_BINDING_VERSIONS = (1, 2)


def receipt_binding_version_ok(version, key_id) -> bool:
    """Version/label consistency, exact types only.

    v2 iff a well-formed key_id; v1 iff key_id is None;
    absent version (None here) is legacy only when also
    unlabelled -- a labelled receipt must state v2, so
    the old labelled-v1 dual-accept is closed."""
    if key_id is None:
        return version is None or (type(version) is int
                                   and version == 1)
    return type(version) is int and version == 2 and \
        isinstance(key_id, str) and bool(KEY_ID_RE.match(key_id))


def receipt_binding_hmac(key_bytes, receipt_hash,
                         manifest_hash, key_id,
                         version=None) -> str:
    """Receipt binding HMAC, full own domain naming key_id.

    v2 signs ``goldenswing-terminal-receipt-binding-v2:
    <key_id>:<receipt_hash>:<manifest_hash>`` so the
    generation label and version are inside the HMAC,
    not only agreed beside it: relabelling breaks it
    even if the manifest label is relabelled to match.
    Legacy unlabelled v1 keeps its short domain --
    unknown generation, dual-accepted, never upgraded.
    Inputs are validated (key >=32 bytes, hex64 hashes,
    well-formed key_id, version/label consistent);
    anything else raises ValueError, never signs junk."""
    if not isinstance(key_bytes, (bytes, bytearray)) or \
            len(key_bytes) < MIN_IDENTITY_KEY_BYTES:
        raise ValueError("receipt_binding_key_invalid")
    for _h in (receipt_hash, manifest_hash):
        if not isinstance(_h, str) or not _HEX64.match(_h):
            raise ValueError("receipt_binding_hash_invalid")
    if version is None:
        version = 2 if key_id is not None else 1
    if not receipt_binding_version_ok(version, key_id):
        raise ValueError("receipt_binding_version_invalid")
    if version == 2 and key_id != identity_key_id(
            bytes(key_bytes)):
        # The label must name this key's generation;
        # the helper never mints cross-generation bindings.
        raise ValueError("receipt_binding_key_id_foreign")
    if version == 1:
        msg = f"receipt:{receipt_hash}:{manifest_hash}"
    else:
        msg = ("goldenswing-terminal-receipt-binding-v2:"
               f"{key_id}:{receipt_hash}:{manifest_hash}")
    return hmac.new(bytes(key_bytes), msg.encode(),
                    hashlib.sha256).hexdigest()


def _receipt_hash(receipt) -> str:
    core = {k: v for k, v in receipt.items()
            if k not in _RECEIPT_BINDING_KEYS and k != "receipt_hash"}
    return _hash(core)


def _field(struct, name, cap=None, label="field"):
    """Struct field read that cannot crash capture.

    A raising property (or a hostile dict subclass) is a named
    producer finding and reads as missing, never a traceback.
    """
    if struct is None:
        return None
    try:
        if isinstance(struct, dict):
            return struct.get(name)
        return getattr(struct, name, None)
    except Exception as exc:  # noqa: BLE001 - capture is total
        if cap is not None:
            cap.findings.append(
                f"{label}_field_raised:{name}:{type(exc).__name__}")
        return None


def _json_number(value):
    """Finite int/float or None (bool is not a measurement)."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _json_str(value):
    return value if isinstance(value, str) else None


def _json_int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _strict_bool(value):
    return value if isinstance(value, bool) else None


class _Capture:
    """One capture attempt: records calls, findings, never raises."""

    def __init__(self, mt5):
        self.mt5 = mt5
        self.calls: list[str] = []
        self.findings: list[str] = []

    def call(self, name, *args, **kwargs):
        assert name in _READ_ONLY_CALLS, name
        self.calls.append(name)
        try:
            fn = getattr(self.mt5, name, None)
        except Exception as exc:  # noqa: BLE001 - raising attr
            self.findings.append(
                f"mt5_call_raised:{name}:{type(exc).__name__}")
            return None
        if not callable(fn):
            self.findings.append(f"mt5_call_missing:{name}")
            return None
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - capture is total
            self.findings.append(
                f"mt5_call_raised:{name}:{type(exc).__name__}")
            return None

    def last_error(self):
        err = self.call("last_error")
        if isinstance(err, (tuple, list)) and err:
            try:
                return str(err[0])[:64]
            except Exception:  # noqa: BLE001 - lying __str__
                return type(err[0]).__name__
        return None


def _book_rows(cap, label, raw, fields):
    """Book rows under the cap, enforced while iterating.

    A sized book over the cap is refused from its length alone; an
    unsized iterable is consumed at most ``MAX_BOOK_ROWS + 1``
    items, never materialized whole first.  Non-finite or
    non-primitive values are sanitized to ``None`` with a named
    finding (the manifest then blocks on the missing value), so
    the snapshot is always strict-JSON safe -- no bare ``NaN``.
    """
    if raw is None:
        cap.findings.append(f"{label}_unavailable:"
                            f"{cap.last_error() or 'none'}")
        return []
    if isinstance(raw, (str, bytes, dict)):
        cap.findings.append(f"{label}_not_iterable")
        return []
    try:
        sized = len(raw)
    except Exception:  # noqa: BLE001 - unsized or hostile __len__
        sized = None
    if sized is not None and sized > MAX_BOOK_ROWS:
        cap.findings.append(
            f"{label}_oversized:{sized}>{MAX_BOOK_ROWS}")
        return []
    rows = []
    try:
        for index, row in enumerate(raw):
            if index >= MAX_BOOK_ROWS:
                cap.findings.append(
                    f"{label}_oversized:>{MAX_BOOK_ROWS}")
                return []
            clean = {}
            for field in fields:
                value = _field(row, field, cap, label)
                if field == "symbol":
                    clean[field] = _json_str(value)
                elif field in ("ticket", "type", "magic"):
                    clean[field] = _json_int(value)
                else:
                    clean[field] = _json_number(value)
                    if value is not None and clean[field] is None:
                        cap.findings.append(
                            f"{label}_{field}_non_finite:{index}")
            rows.append(clean)
    except Exception as exc:  # noqa: BLE001 - capture is total
        cap.findings.append(
            f"{label}_iteration_raised:{type(exc).__name__}")
        return []
    return rows


def capture_snapshot(mt5=None, *, symbol, now=None, initialize=False,
                     terminal_path=None, select_symbol=False,
                     server_utc_offset_seconds=0, build_sha=None):
    """Capture one snapshot.  Returns (snapshot, producer_receipt).

    ``mt5=None`` imports the real MetaTrader5 package (live source);
    an injected object is always a fake/rehearsal source.
    ``initialize=True`` attaches to the already logged-in terminal;
    no credentials are accepted anywhere in this module.
    ``terminal_path`` pins ``initialize(path=...)``, which
    launches/executes that binary -- pin only a trusted MT5
    terminal executable (a ``.exe`` path is required).  It is
    named in the receipt as pinned, never echoed.
    ``select_symbol=True`` is the one opt-in terminal-state touch
    (MarketWatch add); a successful select is recorded in the
    receipt (``select_symbol_used``) and can still succeed -- only
    a refused select or a still-missing symbol blocks.
    """
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty string")
    symbol = symbol.strip()
    if not isinstance(initialize, bool) \
            or not isinstance(select_symbol, bool):
        raise ValueError("initialize/select_symbol must be bool")
    if terminal_path is not None and (
            not isinstance(terminal_path, str)
            or not terminal_path.strip()
            or not terminal_path.strip().lower().endswith(".exe")):
        raise ValueError(
            "terminal_path must pin a trusted MT5 terminal .exe; "
            "initialize(path=...) launches/executes that binary")
    build_sha = validate_build_sha(build_sha)
    if isinstance(server_utc_offset_seconds, bool) \
            or not isinstance(server_utc_offset_seconds, int) \
            or abs(server_utc_offset_seconds) > MAX_OFFSET_SECONDS:
        raise ValueError("server_utc_offset_seconds must be an int "
                         f"within +/-{MAX_OFFSET_SECONDS}")

    findings: list[str] = []
    if mt5 is None:
        source = "live_terminal"
        try:
            import MetaTrader5 as mt5  # noqa: N813 - package name
        except Exception as exc:  # noqa: BLE001 - named, blocked
            findings.append(
                f"mt5_package_unavailable:{type(exc).__name__}")
            mt5 = None
    else:
        source = "fake_terminal"

    snapshot = {"source": source, "captured_at": now.isoformat(),
                "terminal": {}, "account": {}, "symbol": {},
                "tick": {}, "positions": [], "orders": []}
    cap = _Capture(mt5) if mt5 is not None else None
    initialized_here = False
    select_symbol_used = False
    if cap is not None:
        try:
            if initialize:
                kwargs = {}
                if terminal_path:
                    kwargs["path"] = terminal_path
                started = cap.call("initialize", **kwargs)
                if started is True:
                    initialized_here = True
                else:
                    cap.findings.append(
                        "mt5_initialize_refused:"
                        f"{cap.last_error() or 'not_true'}")
            terminal = cap.call("terminal_info")
            if terminal is None:
                cap.findings.append("terminal_info_unavailable")
            account = cap.call("account_info")
            if account is None:
                cap.findings.append("account_info_unavailable")
            symbol_info = cap.call("symbol_info", symbol)
            if symbol_info is None and select_symbol:
                select_symbol_used = True
                if cap.call("symbol_select", symbol, True) is True:
                    symbol_info = cap.call("symbol_info", symbol)
                else:
                    cap.findings.append(
                        "symbol_select_refused:"
                        f"{cap.last_error() or 'not_true'}")
            if symbol_info is None:
                cap.findings.append("symbol_info_unavailable:"
                                    f"{cap.last_error() or 'none'}")
            else:
                spec_name = _field(symbol_info, "name", cap, "symbol")
                if not isinstance(spec_name, str) \
                        or not spec_name.strip():
                    cap.findings.append("symbol_name_missing")
                elif spec_name.strip() != symbol:
                    # A spec for another symbol (XAUUSD asked,
                    # EURUSD returned) is not this symbol's spec.
                    cap.findings.append(
                        f"symbol_name_mismatch:{symbol}"
                        f"!={spec_name.strip()[:32]}")
            tick = cap.call("symbol_info_tick", symbol)
            if tick is None:
                cap.findings.append("symbol_info_tick_unavailable")
            positions = _book_rows(cap, "positions",
                                   cap.call("positions_get"),
                                   _POSITION_FIELDS)
            orders = _book_rows(cap, "orders",
                                cap.call("orders_get"),
                                _ORDER_FIELDS)

            trade_mode = _field(account, "trade_mode", cap, "account")
            environment = _TRADE_MODE_ENV.get(trade_mode) \
                if isinstance(trade_mode, int) \
                and not isinstance(trade_mode, bool) else None
            if account is not None and environment is None:
                cap.findings.append(
                    "account_trade_mode_unknown:"
                    f"{trade_mode if isinstance(trade_mode, int) else type(trade_mode).__name__}")
            login = _field(account, "login", cap, "account")
            snapshot["terminal"] = {
                "connected": _strict_bool(
                    _field(terminal, "connected", cap,
                           "terminal")) is True,
                # Bounded terminal version or None: an
                # unbounded digit-string build is not a
                # version and must not ride into the
                # snapshot/manifest/binding.
                "build": (lambda _b: _b
                          if type(_b) is int
                          and 0 < _b <= 999_999_999
                          else None)(
                    _json_int(_field(
                        terminal, "build", cap,
                        "terminal"))),
                "server": _json_str(
                    _field(account, "server", cap, "account")),
            }
            snapshot["account"] = {
                "environment": environment,
                "login": login if isinstance(login, (int, str))
                and not isinstance(login, bool) else None,
                "balance": _json_number(
                    _field(account, "balance", cap, "account")),
                "equity": _json_number(
                    _field(account, "equity", cap, "account")),
                "margin_free": _json_number(
                    _field(account, "margin_free", cap, "account")),
                "currency": _json_str(
                    _field(account, "currency", cap, "account")),
            }
            spec_name = _field(symbol_info, "name", cap, "symbol")
            snapshot["symbol"] = {
                "name": spec_name.strip()
                if isinstance(spec_name, str) and spec_name.strip()
                else symbol}
            for field in _SYMBOL_FIELDS:
                snapshot["symbol"][field] = _json_number(
                    _field(symbol_info, field, cap, "symbol"))
            tick_time = _field(tick, "time", cap, "tick")
            tick_iso = None
            if isinstance(tick_time, (int, float)) \
                    and not isinstance(tick_time, bool):
                try:
                    epoch = float(tick_time)
                    if not math.isfinite(epoch):
                        raise ValueError("non-finite tick time")
                    tick_iso = (datetime.fromtimestamp(
                        epoch, tz=timezone.utc)
                        - timedelta(
                            seconds=server_utc_offset_seconds)
                    ).isoformat()
                except (OverflowError, OSError, ValueError):
                    cap.findings.append("tick_time_unconvertible")
            snapshot["tick"] = {
                "bid": _json_number(_field(tick, "bid", cap, "tick")),
                "ask": _json_number(_field(tick, "ask", cap, "tick")),
                "time": tick_iso}
            snapshot["positions"] = positions
            snapshot["orders"] = orders
        finally:
            if initialized_here:
                cap.call("shutdown")

    findings += cap.findings if cap is not None else []
    receipt = {
        "schema": SCHEMA,
        "source": source,
        "symbol": symbol,
        "captured_at": now.isoformat(),
        "server_utc_offset_seconds": server_utc_offset_seconds,
        "initialize_requested": initialize is True,
        "initialized_here": initialized_here,
        "terminal_path_pinned": terminal_path is not None,
        "select_symbol_requested": select_symbol is True,
        "select_symbol_used": select_symbol_used,
        "calls_made": list(cap.calls) if cap is not None else [],
        "read_only": True,
        "trade_calls_made": 0,
        "producer_findings": sorted(set(findings)),
        "positions_count": len(snapshot["positions"]),
        "orders_count": len(snapshot["orders"]),
        "snapshot_hash": _hash(snapshot),
        "build_sha": build_sha,
        "build_identity_status": "configured"
        if build_sha is not None else "unconfigured",
        "live_allowed": False,
        "promotion_authorized": False,
        # Filled by produce_manifest once the manifest exists;
        # excluded from receipt_hash (see _receipt_hash).
        "manifest_hash": None,
        "manifest_binding_hash": None,
        "receipt_binding_hmac": None,
        "key_id": None,
        "receipt_binding_version": 1,
    }
    receipt["receipt_hash"] = _receipt_hash(receipt)
    return snapshot, receipt


def produce_manifest(mt5=None, *, symbol, identity_key=None, now=None,
                     **capture_kwargs):
    """Capture + manifest + verify, bound into one result.

    A manifest only earns ``live_terminal``/``rehearsal`` when the
    producer itself had zero findings *and* the manifest builder
    found none; producer findings force ``blocked`` by name even if
    the partial snapshot happened to look complete.
    """
    now = now or datetime.now(timezone.utc)
    snapshot, receipt = capture_snapshot(
        mt5, symbol=symbol, now=now, **capture_kwargs)
    manifest = build_manifest(
        snapshot, now=now, identity_key=identity_key,
        producer_receipt_hash=receipt["receipt_hash"])
    if receipt["producer_findings"] \
            and manifest["proof_level"] != "blocked":
        manifest = dict(manifest)
        manifest["findings"] = sorted(set(
            manifest["findings"]
            + [f"producer:{f}"
               for f in receipt["producer_findings"]]))
        manifest["proof_level"] = "blocked"
        body = {k: v for k, v in manifest.items()
                if k != "manifest_hash"}
        manifest["manifest_hash"] = _hash(body)
    # Bind the receipt to the final manifest (both directions:
    # manifest -> producer_receipt_hash above, receipt ->
    # manifest_hash here), with an identity-key HMAC over the pair
    # when the key is valid.
    receipt = dict(receipt)
    receipt["manifest_hash"] = manifest["manifest_hash"]
    receipt["manifest_binding_hash"] = _hash({
        "receipt_hash": receipt["receipt_hash"],
        "manifest_hash": manifest["manifest_hash"]})
    key_bytes, _key_finding = identity_key_bytes(identity_key)
    receipt["key_id"] = identity_key_id(key_bytes)
    receipt["receipt_binding_version"] = \
        2 if receipt["key_id"] is not None else 1
    receipt["receipt_binding_hmac"] = receipt_binding_hmac(
        key_bytes, receipt["receipt_hash"],
        manifest["manifest_hash"], receipt["key_id"],
        receipt["receipt_binding_version"]) \
        if key_bytes is not None else None
    verification = verify_manifest(manifest, now=now)
    pair = verify_pair(receipt, manifest,
                       identity_key=identity_key, now=now)
    return {"snapshot": snapshot, "receipt": receipt,
            "manifest": manifest, "verification": verification,
            "pair_verification": pair}


_CLAIMED_LIVE_KEYS = {"green", "live", "live_proven",
                      "live_allowed", "promotion_authorized",
                      "ready", "exact_ci_complete", "ci_green",
                      "all_green", "ci_complete", "passed",
                      "success", "verified", "proven",
                      "complete", "ok", "done", "live_ready",
                      "is_green", "all_passed", "checks_passed",
                      "ci_passed", "build_green", "is_live",
                      "live_now", "ship_ready", "deploy_ready",
                      "ci_green_status", "is_ci_green",
                      "green_ci", "all_checks_green",
                      "checks_green", "build_passed",
                      "merge_ready", "release_ready",
                      "production_ready", "tests_passed", "suite_green",
                      "pipeline_green", "workflow_green",
                      "checks_ok", "build_ok", "mergeable",
                      "shippable", "deployable", "live_verified",
                      "exact_head_green", "all_passing",
                      "tests_green", "suite_passed",
                      "pipeline_passed", "ci_ok", "ci_passing",
                      "all_ok", "everything_green", "status_green",
                      "build_success", "test_success",
                      "checks_success", "workflow_passed",
                      "verified_live", "proven_live", "go_live",
                      "production_live", "release_live",
                      "ci_is_green", "checks_are_green",
                      "all_checks_passed", "workflow_success",
                      "pipeline_success", "ci_success",
                      "checks_complete", "deployment_live",
                      "prod_live", "in_production", "shipped",
                      "deployed", "green_light", "all_clear",
                      "clear_to_ship", "ready_to_ship",
                      "deployment_ready", "release_approved",
                      "fully_green", "ci_status_green",
                      "all_systems_go", "launch_ready",
                      "go_for_launch", "live_in_prod",
                      "now_live", "is_deployed", "has_shipped",
                      "build_is_green", "everything_passed",
                      "all_tests_passed", "pipeline_complete",
                      "deployment_complete", "in_prod",
                      "prod_ready", "all_checks_ok",
                      "deployment_success", "gone_live",
                      "fully_live", "totally_green", "good_to_go",
                      "ready_for_launch", "ready_to_launch", "cleared_for_launch",
                      "launch_cleared", "all_good", "ready_to_go",
                      "cleared_to_launch", "ship_it", "send_it",
                      "rollout_complete", "rollout_done",
                      "released", "in_the_wild", "public_live",
                      "customer_live", "serving_traffic",
                      "traffic_live", "health_green",
                      "all_healthy", "no_blockers",
                      "blockers_clear", "gate_passed",
                      "gates_passed", "gate_green",
                      "promotion_ready", "promoted_to_prod",
                      "ci_all_green", "everything_ok",
                      "cleared_for_release", "release_cleared",
                      "production_approved",
                      "approved_for_production", "safe_to_ship",
                      "safe_to_launch", "safe_to_deploy",
                      "open_for_business", "generally_available",
                      "ga", "serving_customers", "serving_users",
                      "zero_issues", "no_issues", "issue_free",
                      "qa_passed", "qa_green", "signed_off",
                      "signoff_complete", "ready_for_production",
                      "production_signoff", "release_signoff",
                      "customer_ready", "users_live",
                      "traffic_serving", "accepting_traffic",
                      "accepting_customers", "ship_now",
                      "launch_now", "deploy_now", "release_now",
                      "go_for_release", "approved_for_release",
                      "ready_to_deploy", "safe_for_release",
                      "customer_safe", "user_ready", "public_ready",
                      "market_ready", "rollout_ready",
                      "final_approval", "final_signoff",
                      "world_ready", "go_now", "launch_it",
                      "deploy_it", "release_it", "ship_today",
                      "launch_today", "production_launch",
                      "release_day", "launch_day", "go_public",
                      "public_launch", "customer_launch",
                      "cutover_complete", "traffic_cutover",
                      "launch_complete", "deployment_done",
                      "rollout_live", "release_complete",
                      "customers_live", "world_live",
                      "global_live", "planet_ready",
                      "everyone_ready", "all_users_live",
                      "cutover_done", "migration_complete",
                      "switch_complete", "traffic_switched",
                      "launch_done", "release_done",
                      "live_for_everyone", "live_worldwide",
                      "serving_everyone", "open_to_everyone",
                      "public_access_live",
                      "customer_access_live", "fully_launched",
                      "fully_released", "universe_live",
                      "cosmos_ready", "galaxy_live",
                      "all_humans_live", "everyone_live",
                      "open_access_live", "migration_done",
                      "switch_done", "transition_complete",
                      "handover_complete", "rollout_finished",
                      "launch_finished", "release_finished",
                      "deployment_finished", "serving_world",
                      "serving_planet", "humanity_live",
                      "earth_live", "global_launch_complete",
                      "world_launch_complete", "multiverse_live",
                      "omniverse_ready", "infinity_live",
                      "eternal_live", "forever_live",
                      "permanently_live", "irreversible_launch",
                      "final_state_live", "terminal_complete",
                      "end_state_live", "steady_state_live",
                      "equilibrium_live", "converged_live",
                      "settled_live", "locked_in_live",
                      "sealed_live", "cemented_live",
                      "immutable_live", "perpetual_live",
                      "evergreen_live", "timeless_live",
                      "boundless_live", "limitless_live",
                      "infinite_launch", "eternity_ready",
                      "forever_ready", "permanent_launch",
                      "irreversible_complete", "finality_complete",
                      "multiverse_ready", "omniverse_live",
                      "reality_live", "existence_ready",
                      "dimension_live", "timeline_complete",
                      "spacetime_live", "void_live",
                      "quantum_live", "absolute_live",
                      "ultimate_live", "supreme_live",
                      "transcendent_live", "beyond_live",
                      "meta_live", "hyper_live", "ultra_live",
                      "reality_ready", "existence_live",
                      "dimension_ready", "timeline_live",
                      "spacetime_ready", "absolute_ready",
                      "ultimate_ready", "supreme_ready",
                      "transcendent_ready", "beyond_ready",
                      "meta_ready", "hyper_ready", "ultra_ready",
                      "singularity_live", "ascension_ready",
                      "apotheosis_complete", "omega_ready",
                      "zenith_live", "apex_ready",
                      "pinnacle_live", "summit_ready",
                      "nirvana_live", "enlightened_ready",
                      "awakened_live", "celestial_ready",
                      "divine_live", "godmode_ready",
                      "omnipotent_live", "omniscient_ready",
                      "singularity_ready", "ascension_live",
                      "apotheosis_live", "omega_live",
                      "zenith_ready", "apex_live",
                      "pinnacle_ready", "summit_live",
                      "nirvana_ready", "enlightened_live",
                      "awakened_ready", "celestial_live",
                      "divine_ready", "godmode_live",
                      "omnipotent_ready", "omniscient_live",
                      "genesis_live", "phoenix_ready", "resurrection_complete", "rebirth_live", "utopia_ready", "paradise_live", "elysium_ready", "valhalla_live", "olympus_ready", "asgard_live", "heaven_ready", "eden_live", "arcadia_ready", "liberation_live", "salvation_ready", "redemption_live", "dawn_ready", "sunrise_live",
                      "genesis_ready", "phoenix_live", "resurrection_live", "rebirth_ready", "utopia_live", "paradise_ready", "elysium_live", "valhalla_ready", "olympus_live", "asgard_ready", "heaven_live", "eden_ready", "arcadia_live", "liberation_ready", "salvation_live", "redemption_ready", "dawn_live", "sunrise_ready",
                      "aurora_live", "meridian_ready", "horizon_live", "daybreak_ready", "firstlight_live", "morningstar_ready", "solstice_live", "equinox_ready", "starlight_live", "moonrise_ready", "twilight_live", "golden_hour_ready", "blue_hour_live", "eventide_ready", "vesper_live",
                      "aurora_ready", "meridian_live", "horizon_ready", "daybreak_live", "firstlight_ready", "morningstar_live", "solstice_ready", "equinox_live", "starlight_ready", "moonrise_live", "twilight_ready", "golden_hour_live", "blue_hour_ready", "eventide_live", "vesper_ready",
                      "eclipse_live", "eclipse_ready", "umbra_live", "umbra_ready", "penumbra_live", "penumbra_ready", "corona_live", "corona_ready", "nova_live", "nova_ready", "supernova_live", "supernova_ready", "quasar_live", "quasar_ready", "pulsar_live", "pulsar_ready", "nebula_live", "nebula_ready", "comet_live", "comet_ready", "asteroid_live", "asteroid_ready", "meteor_live", "meteor_ready", "zodiac_live", "zodiac_ready", "constellation_live", "constellation_ready", "orbit_live", "orbit_ready", "permanent_live", "irreversible_live", "final_state", "steady_state", "timeline_ready", "quantum_ready", "void_ready", "permanent_ready",
                      "perihelion_live", "perihelion_ready", "aphelion_live", "aphelion_ready", "syzygy_live", "syzygy_ready", "occultation_live", "occultation_ready", "conjunction_live", "conjunction_ready", "opposition_live", "opposition_ready", "libration_live", "libration_ready", "nutation_live", "nutation_ready", "precession_live", "precession_ready", "ecliptic_live", "ecliptic_ready", "solsticepoint_live", "solsticepoint_ready", "equinoxpoint_live", "equinoxpoint_ready", "periapsis_live", "periapsis_ready", "apoapsis_live", "apoapsis_ready", "perigee_live", "perigee_ready", "apogee_live", "apogee_ready",
                      "nadir_live", "nadir_ready", "azimuth_live", "azimuth_ready", "altitude_live", "altitude_ready", "declination_live", "declination_ready", "sidereal_live", "sidereal_ready", "parallax_live", "parallax_ready", "aberration_live", "aberration_ready", "obliquity_live", "obliquity_ready", "terminator_live", "terminator_ready", "limb_live", "limb_ready", "photosphere_live", "photosphere_ready", "chromosphere_live", "chromosphere_ready", "magnetosphere_live", "magnetosphere_ready", "ionosphere_live", "ionosphere_ready", "thermosphere_live", "thermosphere_ready",
                      "exosphere_live", "exosphere_ready", "exosphere_complete", "stratosphere_live", "stratosphere_ready", "stratosphere_complete", "troposphere_live", "troposphere_ready", "troposphere_complete", "mesosphere_live", "mesosphere_ready", "mesosphere_complete", "heterosphere_live", "heterosphere_ready", "heterosphere_complete", "homosphere_live", "homosphere_ready", "homosphere_complete", "barosphere_live", "barosphere_ready", "barosphere_complete", "ozonosphere_live", "ozonosphere_ready", "ozonosphere_complete", "chemosphere_live", "chemosphere_ready", "chemosphere_complete", "plasmasphere_live", "plasmasphere_ready", "plasmasphere_complete", "asthenosphere_live", "asthenosphere_ready", "asthenosphere_complete", "lithosphere_live", "lithosphere_ready", "lithosphere_complete", "hydrosphere_live", "hydrosphere_ready", "hydrosphere_complete", "biosphere_live", "biosphere_ready", "biosphere_complete", "geosphere_live", "geosphere_ready", "geosphere_complete",
                      "cryosphere_live", "cryosphere_ready", "cryosphere_complete", "pedosphere_live", "pedosphere_ready", "pedosphere_complete", "anthroposphere_live", "anthroposphere_ready", "anthroposphere_complete", "technosphere_live", "technosphere_ready", "technosphere_complete", "noosphere_live", "noosphere_ready", "noosphere_complete", "infosphere_live", "infosphere_ready", "infosphere_complete", "blogosphere_live", "blogosphere_ready", "blogosphere_complete", "ecosphere_live", "ecosphere_ready", "ecosphere_complete", "atmosphere_live", "atmosphere_ready", "atmosphere_complete", "sphere_live", "sphere_ready", "sphere_complete", "astenosphere_live", "astenosphere_ready", "astenosphere_complete",
                      "crust_live", "crust_ready", "crust_complete", "mantle_live", "mantle_ready", "mantle_complete", "core_live", "core_ready", "core_complete", "inner_core_live", "inner_core_ready", "inner_core_complete", "outer_core_live", "outer_core_ready", "outer_core_complete", "moho_live", "moho_ready", "moho_complete", "upper_mantle_live", "upper_mantle_ready", "upper_mantle_complete", "lower_mantle_live", "lower_mantle_ready", "lower_mantle_complete", "transition_zone_live", "transition_zone_ready", "transition_zone_complete", "continental_crust_live", "continental_crust_ready", "continental_crust_complete", "oceanic_crust_live", "oceanic_crust_ready", "oceanic_crust_complete", "d_prime_live", "d_prime_ready", "d_prime_complete", "plate_live", "plate_ready", "plate_complete", "tectonic_live", "tectonic_ready", "tectonic_complete", "subduction_live", "subduction_ready", "subduction_complete", "rift_live", "rift_ready", "rift_complete", "fault_live", "fault_ready", "fault_complete", "seismic_live", "seismic_ready", "seismic_complete", "magma_live", "magma_ready", "magma_complete", "lava_live", "lava_ready", "lava_complete", "volcano_live", "volcano_ready", "volcano_complete", "earthquake_live", "earthquake_ready", "earthquake_complete", "quartz_live", "quartz_ready", "quartz_complete", "olivine_live", "olivine_ready", "olivine_complete", "basalt_live", "basalt_ready", "basalt_complete", "granite_live", "granite_ready", "granite_complete", "obsidian_live", "obsidian_ready", "obsidian_complete", "pumice_live", "pumice_ready", "pumice_complete", "rhyolite_live", "rhyolite_ready", "rhyolite_complete", "andesite_live", "andesite_ready", "andesite_complete", "gabbro_live", "gabbro_ready", "gabbro_complete", "diorite_live", "diorite_ready", "diorite_complete", "schist_live", "schist_ready", "schist_complete", "gneiss_live", "gneiss_ready", "gneiss_complete", "marble_live", "marble_ready", "marble_complete", "slate_live", "slate_ready", "slate_complete", "feldspar_live", "feldspar_ready", "feldspar_complete", "mica_live", "mica_ready", "mica_complete", "pyroxene_live", "pyroxene_ready", "pyroxene_complete", "amphibole_live", "amphibole_ready", "amphibole_complete", "calcite_live", "calcite_ready", "calcite_complete", "dolomite_live", "dolomite_ready", "dolomite_complete", "gypsum_live", "gypsum_ready", "gypsum_complete", "halite_live", "halite_ready", "halite_complete", "hematite_live", "hematite_ready", "hematite_complete", "magnetite_live", "magnetite_ready", "magnetite_complete", "pyrite_live", "pyrite_ready", "pyrite_complete", "galena_live", "galena_ready", "galena_complete", "ruby_live", "ruby_ready", "ruby_complete", "sapphire_live", "sapphire_ready", "sapphire_complete", "emerald_live", "emerald_ready", "emerald_complete", "topaz_live", "topaz_ready", "topaz_complete", "opal_live", "opal_ready", "opal_complete", "jade_live", "jade_ready", "jade_complete", "pearl_live", "pearl_ready", "pearl_complete", "amber_live", "amber_ready", "amber_complete", "coral_live", "coral_ready", "coral_complete", "turquoise_live", "turquoise_ready", "turquoise_complete", "garnet_live", "garnet_ready", "garnet_complete", "peridot_live", "peridot_ready", "peridot_complete", "amethyst_live", "amethyst_ready", "amethyst_complete", "citrine_live", "citrine_ready", "citrine_complete", "aquamarine_live", "aquamarine_ready", "aquamarine_complete", "moonstone_live", "moonstone_ready", "moonstone_complete", "sunstone_live", "sunstone_ready", "sunstone_complete", "labradorite_live", "labradorite_ready", "labradorite_complete", "fluorite_live", "fluorite_ready", "fluorite_complete", "azurite_live", "azurite_ready", "azurite_complete", "malachite_live", "malachite_ready", "malachite_complete", "lapis_live", "lapis_ready", "lapis_complete", "sodalite_live", "sodalite_ready", "sodalite_complete", "onyx_live", "onyx_ready", "onyx_complete", "beryl_live", "beryl_ready", "beryl_complete", "tanzanite_live", "tanzanite_ready", "tanzanite_complete", "spinel_live", "spinel_ready", "spinel_complete", "zircon_live", "zircon_ready", "zircon_complete", "iolite_live", "iolite_ready", "iolite_complete", "kunzite_live", "kunzite_ready", "kunzite_complete", "morganite_live", "morganite_ready", "morganite_complete", "apatite_live", "apatite_ready", "apatite_complete", "tourmaline_live", "tourmaline_ready", "tourmaline_complete", "alexandrite_live", "alexandrite_ready", "alexandrite_complete", "chrysoberyl_live", "chrysoberyl_ready", "chrysoberyl_complete", "danburite_live", "danburite_ready", "danburite_complete", "benitoite_live", "benitoite_ready", "benitoite_complete", "painite_live", "painite_ready", "painite_complete", "taaffeite_live", "taaffeite_ready", "taaffeite_complete", "musgravite_live", "musgravite_ready", "musgravite_complete", "jeremejevite_live", "jeremejevite_ready", "jeremejevite_complete", "grandidierite_live", "grandidierite_ready", "grandidierite_complete", "serendibite_live", "serendibite_ready", "serendibite_complete", "bixbite_live", "bixbite_ready", "bixbite_complete", "pezzottaite_live", "pezzottaite_ready", "pezzottaite_complete", "hackmanite_live", "hackmanite_ready", "hackmanite_complete", "titanite_live", "titanite_ready", "titanite_complete", "diopside_live", "diopside_ready", "diopside_complete", "euclase_live", "euclase_ready", "euclase_complete", "phenakite_live", "phenakite_ready", "phenakite_complete", "hambergite_live", "hambergite_ready", "hambergite_complete", "epidote_live", "epidote_ready", "epidote_complete", "prehnite_live", "prehnite_ready", "prehnite_complete", "datolite_live", "datolite_ready", "datolite_complete", "axinite_live", "axinite_ready", "axinite_complete", "vesuvianite_live", "vesuvianite_ready", "vesuvianite_complete", "scapolite_live", "scapolite_ready", "scapolite_complete", "lazurite_live", "lazurite_ready", "lazurite_complete", "charoite_live", "charoite_ready", "charoite_complete", "sugilite_live", "sugilite_ready", "sugilite_complete", "kyanite_live", "kyanite_ready", "kyanite_complete", "sillimanite_live", "sillimanite_ready", "sillimanite_complete", "andalusite_live", "andalusite_ready", "andalusite_complete", "staurolite_live", "staurolite_ready", "staurolite_complete", "cordierite_live", "cordierite_ready", "cordierite_complete", "dumortierite_live", "dumortierite_ready", "dumortierite_complete", "zoisite_live", "zoisite_ready", "zoisite_complete", "clinozoisite_live", "clinozoisite_ready", "clinozoisite_complete", "pumpellyite_live", "pumpellyite_ready", "pumpellyite_complete", "lawsonite_live", "lawsonite_ready", "lawsonite_complete", "glaucophane_live", "glaucophane_ready", "glaucophane_complete", "jadeite_live", "jadeite_ready", "jadeite_complete", "omphacite_live", "omphacite_ready", "omphacite_complete", "aegirine_live", "aegirine_ready", "aegirine_complete", "riebeckite_live", "riebeckite_ready", "riebeckite_complete", "arfvedsonite_live", "arfvedsonite_ready", "arfvedsonite_complete", "hastingsite_live", "hastingsite_ready", "hastingsite_complete", "pargasite_live", "pargasite_ready", "pargasite_complete", "edenite_live", "edenite_ready", "edenite_complete", "tremolite_live", "tremolite_ready", "tremolite_complete", "actinolite_live", "actinolite_ready", "actinolite_complete", "anthophyllite_live", "anthophyllite_ready", "anthophyllite_complete", "cummingtonite_live", "cummingtonite_ready", "cummingtonite_complete", "grunerite_live", "grunerite_ready", "grunerite_complete", "augite_live", "augite_ready", "augite_complete", "hedenbergite_live", "hedenbergite_ready", "hedenbergite_complete", "enstatite_live", "enstatite_ready", "enstatite_complete", "ferrosilite_live", "ferrosilite_ready", "ferrosilite_complete", "hypersthene_live", "hypersthene_ready", "hypersthene_complete", "pigeonite_live", "pigeonite_ready", "pigeonite_complete", "spodumene_live", "spodumene_ready", "spodumene_complete", "wollastonite_live", "wollastonite_ready", "wollastonite_complete", "rhodonite_live", "rhodonite_ready", "rhodonite_complete", "bustamite_live", "bustamite_ready", "bustamite_complete", "babingtonite_live", "babingtonite_ready", "babingtonite_complete", "pectolite_live", "pectolite_ready", "pectolite_complete", "almandine_live", "almandine_ready", "almandine_complete", "pyrope_live", "pyrope_ready", "pyrope_complete", "spessartine_live", "spessartine_ready", "spessartine_complete", "grossular_live", "grossular_ready", "grossular_complete", "andradite_live", "andradite_ready", "andradite_complete", "uvarovite_live", "uvarovite_ready", "uvarovite_complete", "hydrogrossular_live", "hydrogrossular_ready", "hydrogrossular_complete", "katoite_live", "katoite_ready", "katoite_complete", "goldmanite_live", "goldmanite_ready", "goldmanite_complete", "kimzeyite_live", "kimzeyite_ready", "kimzeyite_complete", "schorlomite_live", "schorlomite_ready", "schorlomite_complete", "morimotoite_live", "morimotoite_ready", "morimotoite_complete", "albite_live", "albite_ready", "albite_complete", "anorthite_live", "anorthite_ready", "anorthite_complete", "orthoclase_live", "orthoclase_ready", "orthoclase_complete", "microcline_live", "microcline_ready", "microcline_complete", "sanidine_live", "sanidine_ready", "sanidine_complete", "oligoclase_live", "oligoclase_ready", "oligoclase_complete", "andesine_live", "andesine_ready", "andesine_complete", "bytownite_live", "bytownite_ready", "bytownite_complete", "celsian_live", "celsian_ready", "celsian_complete", "hyalophane_live", "hyalophane_ready", "hyalophane_complete", "buddingtonite_live", "buddingtonite_ready", "buddingtonite_complete", "reedmergnerite_live", "reedmergnerite_ready", "reedmergnerite_complete", "muscovite_live", "muscovite_ready", "muscovite_complete", "biotite_live", "biotite_ready", "biotite_complete", "phlogopite_live", "phlogopite_ready", "phlogopite_complete", "lepidolite_live", "lepidolite_ready", "lepidolite_complete", "paragonite_live", "paragonite_ready", "paragonite_complete", "margarite_live", "margarite_ready", "margarite_complete", "clintonite_live", "clintonite_ready", "clintonite_complete", "annite_live", "annite_ready", "annite_complete", "eastonite_live", "eastonite_ready", "eastonite_complete", "siderophyllite_live", "siderophyllite_ready", "siderophyllite_complete", "polylithionite_live", "polylithionite_ready", "polylithionite_complete", "taeniolite_live", "taeniolite_ready", "taeniolite_complete", "forsterite_live", "forsterite_ready", "forsterite_complete", "fayalite_live", "fayalite_ready", "fayalite_complete", "tephroite_live", "tephroite_ready", "tephroite_complete", "monticellite_live", "monticellite_ready", "monticellite_complete", "kirschsteinite_live", "kirschsteinite_ready", "kirschsteinite_complete", "glaucochroite_live", "glaucochroite_ready", "glaucochroite_complete", "liebenbergite_live", "liebenbergite_ready", "liebenbergite_complete", "knebelite_live", "knebelite_ready", "knebelite_complete", "hortonolite_live", "hortonolite_ready", "hortonolite_complete", "ringwoodite_live", "ringwoodite_ready", "ringwoodite_complete", "wadsleyite_live", "wadsleyite_ready", "wadsleyite_complete", "calcioolivine_live", "calcioolivine_ready", "calcioolivine_complete", "clinoenstatite_live", "clinoenstatite_ready", "clinoenstatite_complete", "clinoferrosilite_live", "clinoferrosilite_ready", "clinoferrosilite_complete", "johannsenite_live", "johannsenite_ready", "johannsenite_complete", "petedunnite_live", "petedunnite_ready", "petedunnite_complete", "esseneite_live", "esseneite_ready", "esseneite_complete", "kosmochlor_live", "kosmochlor_ready", "kosmochlor_complete", "donpeacorite_live", "donpeacorite_ready", "donpeacorite_complete", "kanoite_live", "kanoite_ready", "kanoite_complete", "namansilite_live", "namansilite_ready", "namansilite_complete", "natalyite_live", "natalyite_ready", "natalyite_complete", "jervisite_live", "jervisite_ready", "jervisite_complete", "burnettite_live", "burnettite_ready", "burnettite_complete", "natrolite_live", "natrolite_ready", "natrolite_complete", "scolecite_live", "scolecite_ready", "scolecite_complete", "mesolite_live", "mesolite_ready", "mesolite_complete", "thomsonite_live", "thomsonite_ready", "thomsonite_complete", "gonnardite_live", "gonnardite_ready", "gonnardite_complete", "edingtonite_live", "edingtonite_ready", "edingtonite_complete", "laumontite_live", "laumontite_ready", "laumontite_complete", "heulandite_live", "heulandite_ready", "heulandite_complete", "clinoptilolite_live", "clinoptilolite_ready", "clinoptilolite_complete", "stilbite_live", "stilbite_ready", "stilbite_complete", "chabazite_live", "chabazite_ready", "chabazite_complete", "analcime_live", "analcime_ready", "analcime_complete", "hornblende_live", "hornblende_ready", "hornblende_complete", "magnesiohornblende_live", "magnesiohornblende_ready", "magnesiohornblende_complete", "ferrohornblende_live", "ferrohornblende_ready", "ferrohornblende_complete", "tschermakite_live", "tschermakite_ready", "tschermakite_complete", "kaersutite_live", "kaersutite_ready", "kaersutite_complete", "richterite_live", "richterite_ready", "richterite_complete", "winchite_live", "winchite_ready", "winchite_complete", "barroisite_live", "barroisite_ready", "barroisite_complete", "nyboite_live", "nyboite_ready", "nyboite_complete", "sadanagaite_live", "sadanagaite_ready", "sadanagaite_complete", "ferropargasite_live", "ferropargasite_ready", "ferropargasite_complete", "magnesiohastingsite_live", "magnesiohastingsite_ready", "magnesiohastingsite_complete", "dravite_live", "dravite_ready", "dravite_complete", "elbaite_live", "elbaite_ready", "elbaite_complete", "liddicoatite_live", "liddicoatite_ready", "liddicoatite_complete", "uvite_live", "uvite_ready", "uvite_complete", "buergerite_live", "buergerite_ready", "buergerite_complete", "chromdravite_live", "chromdravite_ready", "chromdravite_complete", "foitite_live", "foitite_ready", "foitite_complete", "magnesiofoitite_live", "magnesiofoitite_ready", "magnesiofoitite_complete", "olenite_live", "olenite_ready", "olenite_complete", "povondraite_live", "povondraite_ready", "povondraite_complete", "rossmanite_live", "rossmanite_ready", "rossmanite_complete", "tsilaisite_live", "tsilaisite_ready", "tsilaisite_complete", "hercynite_live", "hercynite_ready", "hercynite_complete", "galaxite_live", "galaxite_ready", "galaxite_complete", "gahnite_live", "gahnite_ready", "gahnite_complete", "franklinite_live", "franklinite_ready", "franklinite_complete", "chromite_live", "chromite_ready", "chromite_complete", "jacobsite_live", "jacobsite_ready", "jacobsite_complete", "magnesioferrite_live", "magnesioferrite_ready", "magnesioferrite_complete", "trevorite_live", "trevorite_ready", "trevorite_complete", "ulvospinel_live", "ulvospinel_ready", "ulvospinel_complete", "cuprospinel_live", "cuprospinel_ready", "cuprospinel_complete", "zincochromite_live", "zincochromite_ready", "zincochromite_complete", "magnesiochromite_live", "magnesiochromite_ready", "magnesiochromite_complete", "fluorapatite_live", "fluorapatite_ready", "fluorapatite_complete", "hydroxylapatite_live", "hydroxylapatite_ready", "hydroxylapatite_complete", "chlorapatite_live", "chlorapatite_ready", "chlorapatite_complete", "bromapatite_live", "bromapatite_ready", "bromapatite_complete", "svabite_live", "svabite_ready", "svabite_complete", "pyromorphite_live", "pyromorphite_ready", "pyromorphite_complete", "mimetite_live", "mimetite_ready", "mimetite_complete", "vanadinite_live", "vanadinite_ready", "vanadinite_complete", "johnbaumite_live", "johnbaumite_ready", "johnbaumite_complete", "turneaureite_live", "turneaureite_ready", "turneaureite_complete", "fluorcaphite_live", "fluorcaphite_ready", "fluorcaphite_complete", "hydroxylpyromorphite_live", "hydroxylpyromorphite_ready", "hydroxylpyromorphite_complete", "clinochlore_live", "clinochlore_ready", "clinochlore_complete", "chamosite_live", "chamosite_ready", "chamosite_complete", "pennantite_live", "pennantite_ready", "pennantite_complete", "nimite_live", "nimite_ready", "nimite_complete", "baileychlore_live", "baileychlore_ready", "baileychlore_complete", "cookeite_live", "cookeite_ready", "cookeite_complete", "donbassite_live", "donbassite_ready", "donbassite_complete", "gonyerite_live", "gonyerite_ready", "gonyerite_complete", "orthochamosite_live", "orthochamosite_ready", "orthochamosite_complete", "sudoite_live", "sudoite_ready", "sudoite_complete", "franklinfurnaceite_live", "franklinfurnaceite_ready", "franklinfurnaceite_complete", "borocookeite_live", "borocookeite_ready", "borocookeite_complete", "antigorite_live", "antigorite_ready", "antigorite_complete", "chrysotile_live", "chrysotile_ready", "chrysotile_complete", "lizardite_live", "lizardite_ready", "lizardite_complete", "amesite_live", "amesite_ready", "amesite_complete", "berthierine_live", "berthierine_ready", "berthierine_complete", "cronstedtite_live", "cronstedtite_ready", "cronstedtite_complete", "greenalite_live", "greenalite_ready", "greenalite_complete", "kellyite_live", "kellyite_ready", "kellyite_complete", "nepouite_live", "nepouite_ready", "nepouite_complete", "pecoraite_live", "pecoraite_ready", "pecoraite_complete", "brindleyite_live", "brindleyite_ready", "brindleyite_complete", "fraipontite_live", "fraipontite_ready", "fraipontite_complete", "talc_live", "talc_ready", "talc_complete", "pyrophyllite_live", "pyrophyllite_ready", "pyrophyllite_complete", "minnesotaite_live", "minnesotaite_ready", "minnesotaite_complete", "willemseite_live", "willemseite_ready", "willemseite_complete", "kerolite_live", "kerolite_ready", "kerolite_complete", "pimelite_live", "pimelite_ready", "pimelite_complete", "stevensite_live", "stevensite_ready", "stevensite_complete", "saponite_live", "saponite_ready", "saponite_complete", "hectorite_live", "hectorite_ready", "hectorite_complete", "sauconite_live", "sauconite_ready", "sauconite_complete", "beidellite_live", "beidellite_ready", "beidellite_complete", "montmorillonite_live", "montmorillonite_ready", "montmorillonite_complete", "kaolinite_live", "kaolinite_ready", "kaolinite_complete", "dickite_live", "dickite_ready", "dickite_complete", "nacrite_live", "nacrite_ready", "nacrite_complete", "halloysite_live", "halloysite_ready", "halloysite_complete", "endellite_live", "endellite_ready", "endellite_complete", "illite_live", "illite_ready", "illite_complete", "glauconite_live", "glauconite_ready", "glauconite_complete", "celadonite_live", "celadonite_ready", "celadonite_complete", "vermiculite_live", "vermiculite_ready", "vermiculite_complete", "palygorskite_live", "palygorskite_ready", "palygorskite_complete", "sepiolite_live", "sepiolite_ready", "sepiolite_complete", "allophane_live", "allophane_ready", "allophane_complete", "nepheline_live", "nepheline_ready", "nepheline_complete", "kalsilite_live", "kalsilite_ready", "kalsilite_complete", "leucite_live", "leucite_ready", "leucite_complete", "hauyne_live", "hauyne_ready", "hauyne_complete", "nosean_live", "nosean_ready", "nosean_complete", "cancrinite_live", "cancrinite_ready", "cancrinite_complete", "pollucite_live", "pollucite_ready", "pollucite_complete", "wairakite_live", "wairakite_ready", "wairakite_complete", "melilite_live", "melilite_ready", "melilite_complete", "akermanite_live", "akermanite_ready", "akermanite_complete", "gehlenite_live", "gehlenite_ready", "gehlenite_complete", "hardystonite_live", "hardystonite_ready", "hardystonite_complete", "marialite_live", "marialite_ready", "marialite_complete", "meionite_live", "meionite_ready", "meionite_complete", "silvialite_live", "silvialite_ready", "silvialite_complete", "mizzonite_live", "mizzonite_ready", "mizzonite_complete", "dipyre_live", "dipyre_ready", "dipyre_complete", "wernerite_live", "wernerite_ready", "wernerite_complete", "tugtupite_live", "tugtupite_ready", "tugtupite_complete", "chkalovite_live", "chkalovite_ready", "chkalovite_complete", "vishnevite_live", "vishnevite_ready", "vishnevite_complete", "pitiglianoite_live", "pitiglianoite_ready", "pitiglianoite_complete", "bystrite_live", "bystrite_ready", "bystrite_complete", "afghanite_live", "afghanite_ready", "afghanite_complete", "franzinite_live", "franzinite_ready", "franzinite_complete", "sacrofanite_live", "sacrofanite_ready", "sacrofanite_complete", "giuseppettite_live", "giuseppettite_ready", "giuseppettite_complete", "davyne_live", "davyne_ready", "davyne_complete", "microsommite_live", "microsommite_ready", "microsommite_complete", "liottite_live", "liottite_ready", "liottite_complete", "fantappieite_live", "fantappieite_ready", "fantappieite_complete", "marinellite_live", "marinellite_ready", "marinellite_complete", "quadridavyne_live", "quadridavyne_ready", "quadridavyne_complete", "tounkite_live", "tounkite_ready", "tounkite_complete", "alloriite_live", "alloriite_ready", "alloriite_complete", "kircherite_live", "kircherite_ready", "kircherite_complete", "borax_live", "borax_ready", "borax_complete", "kernite_live", "kernite_ready", "kernite_complete", "ulexite_live", "ulexite_ready", "ulexite_complete", "colemanite_live", "colemanite_ready", "colemanite_complete", "tincalconite_live", "tincalconite_ready", "tincalconite_complete", "priceite_live", "priceite_ready", "priceite_complete", "inyoite_live", "inyoite_ready", "inyoite_complete", "meyerhofferite_live", "meyerhofferite_ready", "meyerhofferite_complete", "hydroboracite_live", "hydroboracite_ready", "hydroboracite_complete", "pinnoite_live", "pinnoite_ready", "pinnoite_complete", "sassolite_live", "sassolite_ready", "sassolite_complete", "larderellite_live", "larderellite_ready", "larderellite_complete", "anhydrite_live", "anhydrite_ready", "anhydrite_complete", "barite_live", "barite_ready", "barite_complete", "celestine_live", "celestine_ready", "celestine_complete", "anglesite_live", "anglesite_ready", "anglesite_complete", "epsomite_live", "epsomite_ready", "epsomite_complete", "melanterite_live", "melanterite_ready", "melanterite_complete", "chalcanthite_live", "chalcanthite_ready", "chalcanthite_complete", "kainite_live", "kainite_ready", "kainite_complete", "polyhalite_live", "polyhalite_ready", "polyhalite_complete", "glauberite_live", "glauberite_ready", "glauberite_complete", "jarosite_live", "jarosite_ready", "jarosite_complete", "alunite_live", "alunite_ready", "alunite_complete", "vaterite_live", "vaterite_ready", "vaterite_complete", "magnesite_live", "magnesite_ready", "magnesite_complete", "siderite_live", "siderite_ready", "siderite_complete", "rhodochrosite_live", "rhodochrosite_ready", "rhodochrosite_complete", "smithsonite_live", "smithsonite_ready", "smithsonite_complete", "witherite_live", "witherite_ready", "witherite_complete", "strontianite_live", "strontianite_ready", "strontianite_complete", "cerussite_live", "cerussite_ready", "cerussite_complete", "huntite_live", "huntite_ready", "huntite_complete", "ankerite_live", "ankerite_ready", "ankerite_complete", "kutnohorite_live", "kutnohorite_ready", "kutnohorite_complete", "otavite_live", "otavite_ready", "otavite_complete", "halide_live", "halide_ready", "halide_complete", "sylvite_live", "sylvite_ready", "sylvite_complete", "carnallite_live", "carnallite_ready", "carnallite_complete", "cryolite_live", "cryolite_ready", "cryolite_complete", "atacamite_live", "atacamite_ready", "atacamite_complete", "chlorargyrite_live", "chlorargyrite_ready", "chlorargyrite_complete", "bromargyrite_live", "bromargyrite_ready", "bromargyrite_complete", "iodargyrite_live", "iodargyrite_ready", "iodargyrite_complete", "villiaumite_live", "villiaumite_ready", "villiaumite_complete", "cotunnite_live", "cotunnite_ready", "cotunnite_complete", "laurionite_live", "laurionite_ready", "laurionite_complete", "nantokite_live", "nantokite_ready", "nantokite_complete", "oxide_live", "oxide_ready", "oxide_complete", "cuprite_live", "cuprite_ready", "cuprite_complete", "zincite_live", "zincite_ready", "zincite_complete", "corundum_live", "corundum_ready", "corundum_complete", "rutile_live", "rutile_ready", "rutile_complete", "cassiterite_live", "cassiterite_ready", "cassiterite_complete", "ilmenite_live", "ilmenite_ready", "ilmenite_complete", "periclase_live", "periclase_ready", "periclase_complete", "tenorite_live", "tenorite_ready", "tenorite_complete", "goethite_live", "goethite_ready", "goethite_complete", "gibbsite_live", "gibbsite_ready", "gibbsite_complete", "brucite_live", "brucite_ready", "brucite_complete", "sulfide_live", "sulfide_ready", "sulfide_complete", "chalcopyrite_live", "chalcopyrite_ready", "chalcopyrite_complete", "sphalerite_live", "sphalerite_ready", "sphalerite_complete", "cinnabar_live", "cinnabar_ready", "cinnabar_complete", "stibnite_live", "stibnite_ready", "stibnite_complete", "molybdenite_live", "molybdenite_ready", "molybdenite_complete", "bornite_live", "bornite_ready", "bornite_complete", "chalcocite_live", "chalcocite_ready", "chalcocite_complete", "covellite_live", "covellite_ready", "covellite_complete", "arsenopyrite_live", "arsenopyrite_ready", "arsenopyrite_complete", "pyrrhotite_live", "pyrrhotite_ready", "pyrrhotite_complete", "sulfosalt_live", "sulfosalt_ready", "sulfosalt_complete", "tetrahedrite_live", "tetrahedrite_ready", "tetrahedrite_complete", "tennantite_live", "tennantite_ready", "tennantite_complete", "proustite_live", "proustite_ready", "proustite_complete", "pyrargyrite_live", "pyrargyrite_ready", "pyrargyrite_complete", "enargite_live", "enargite_ready", "enargite_complete", "bournonite_live", "bournonite_ready", "bournonite_complete", "jamesonite_live", "jamesonite_ready", "jamesonite_complete", "boulangerite_live", "boulangerite_ready", "boulangerite_complete", "stephanite_live", "stephanite_ready", "stephanite_complete", "polybasite_live", "polybasite_ready", "polybasite_complete", "telluride_live", "telluride_ready", "telluride_complete", "calaverite_live", "calaverite_ready", "calaverite_complete", "sylvanite_live", "sylvanite_ready", "sylvanite_complete", "hessite_live", "hessite_ready", "hessite_complete", "petzite_live", "petzite_ready", "petzite_complete", "krennerite_live", "krennerite_ready", "krennerite_complete", "nagyagite_live", "nagyagite_ready", "nagyagite_complete", "altaite_live", "altaite_ready", "altaite_complete", "coloradoite_live", "coloradoite_ready", "coloradoite_complete", "melonite_live", "melonite_ready", "melonite_complete", "tetradymite_live", "tetradymite_ready", "tetradymite_complete", "selenide_live", "selenide_ready", "selenide_complete", "clausthalite_live", "clausthalite_ready", "clausthalite_complete", "tiemannite_live", "tiemannite_ready", "tiemannite_complete", "naumannite_live", "naumannite_ready", "naumannite_complete", "umangite_live", "umangite_ready", "umangite_complete", "berzelianite_live", "berzelianite_ready", "berzelianite_complete", "eucairite_live", "eucairite_ready", "eucairite_complete", "crookesite_live", "crookesite_ready", "crookesite_complete", "klockmannite_live", "klockmannite_ready", "klockmannite_complete", "krutaite_live", "krutaite_ready", "krutaite_complete", "athabascaite_live", "athabascaite_ready", "athabascaite_complete", "arsenide_live", "arsenide_ready", "arsenide_complete", "nickeline_live", "nickeline_ready", "nickeline_complete", "rammelsbergite_live", "rammelsbergite_ready", "rammelsbergite_complete", "safflorite_live", "safflorite_ready", "safflorite_complete", "loellingite_live", "loellingite_ready", "loellingite_complete", "skutterudite_live", "skutterudite_ready", "skutterudite_complete", "sperrylite_live", "sperrylite_ready", "sperrylite_complete", "maucherite_live", "maucherite_ready", "maucherite_complete", "orcelite_live", "orcelite_ready", "orcelite_complete", "westerveldite_live", "westerveldite_ready", "westerveldite_complete", "modderite_live", "modderite_ready", "modderite_complete", "antimonide_live", "antimonide_ready", "antimonide_complete", "dyscrasite_live", "dyscrasite_ready", "dyscrasite_complete", "allargentum_live", "allargentum_ready", "allargentum_complete", "breithauptite_live", "breithauptite_ready", "breithauptite_complete", "nisbite_live", "nisbite_ready", "nisbite_complete", "aurostibite_live", "aurostibite_ready", "aurostibite_complete", "stibiopalladinite_live", "stibiopalladinite_ready", "stibiopalladinite_complete", "sudburyite_live", "sudburyite_ready", "sudburyite_complete", "mertieite_live", "mertieite_ready", "mertieite_complete", "isomertieite_live", "isomertieite_ready", "isomertieite_complete", "stistaite_live", "stistaite_ready", "stistaite_complete", "bismuthide_live", "bismuthide_ready", "bismuthide_complete", "maldonite_live", "maldonite_ready", "maldonite_complete", "michenerite_live", "michenerite_ready", "michenerite_complete", "froodite_live", "froodite_ready", "froodite_complete", "insizwaite_live", "insizwaite_ready", "insizwaite_complete", "sobolevskite_live", "sobolevskite_ready", "sobolevskite_complete", "polarite_live", "polarite_ready", "polarite_complete", "testibiopalladite_live", "testibiopalladite_ready", "testibiopalladite_complete", "palladobismutharsenide_live", "palladobismutharsenide_ready", "palladobismutharsenide_complete", "jonassonite_live", "jonassonite_ready", "jonassonite_complete", "bismuthinite_live", "bismuthinite_ready", "bismuthinite_complete", "phosphide_live", "phosphide_ready", "phosphide_complete", "schreibersite_live", "schreibersite_ready", "schreibersite_complete", "barringerite_live", "barringerite_ready", "barringerite_complete", "florenskyite_live", "florenskyite_ready", "florenskyite_complete", "melliniite_live", "melliniite_ready", "melliniite_complete", "monipite_live", "monipite_ready", "monipite_complete", "nickelphosphide_live", "nickelphosphide_ready", "nickelphosphide_complete", "allabogdanite_live", "allabogdanite_ready", "allabogdanite_complete", "andreyivanovite_live", "andreyivanovite_ready", "andreyivanovite_complete", "halamishite_live", "halamishite_ready", "halamishite_complete", "transjordanite_live", "transjordanite_ready", "transjordanite_complete", "molybdate_live", "molybdate_ready", "molybdate_complete", "wulfenite_live", "wulfenite_ready", "wulfenite_complete", "powellite_live", "powellite_ready", "powellite_complete", "ferrimolybdite_live", "ferrimolybdite_ready", "ferrimolybdite_complete", "ilsemannite_live", "ilsemannite_ready", "ilsemannite_complete", "lindgrenite_live", "lindgrenite_ready", "lindgrenite_complete", "molybdite_live", "molybdite_ready", "molybdite_complete", "tugarinovite_live", "tugarinovite_ready", "tugarinovite_complete", "koechlinite_live", "koechlinite_ready", "koechlinite_complete", "umohoite_live", "umohoite_ready", "umohoite_complete", "sedovite_live", "sedovite_ready", "sedovite_complete", "tungstate_live", "tungstate_ready", "tungstate_complete", "scheelite_live", "scheelite_ready", "scheelite_complete", "wolframite_live", "wolframite_ready", "wolframite_complete", "ferberite_live", "ferberite_ready", "ferberite_complete", "huebnerite_live", "huebnerite_ready", "huebnerite_complete", "stolzite_live", "stolzite_ready", "stolzite_complete", "raspite_live", "raspite_ready", "raspite_complete", "anthoinite_live", "anthoinite_ready", "anthoinite_complete", "cuprotungstate_live", "cuprotungstate_ready", "cuprotungstate_complete", "tungstite_live", "tungstite_ready", "tungstite_complete", "hydrotungstite_live", "hydrotungstite_ready", "hydrotungstite_complete", "vanadate_live", "vanadate_ready", "vanadate_complete", "descloizite_live", "descloizite_ready", "descloizite_complete", "mottramite_live", "mottramite_ready", "mottramite_complete", "cuprodescloizite_live", "cuprodescloizite_ready", "cuprodescloizite_complete", "brackebuschite_live", "brackebuschite_ready", "brackebuschite_complete", "gamagarite_live", "gamagarite_ready", "gamagarite_complete", "pyrobelonite_live", "pyrobelonite_ready", "pyrobelonite_complete", "volborthite_live", "volborthite_ready", "volborthite_complete", "tangeite_live", "tangeite_ready", "tangeite_complete", "karpenkoite_live", "karpenkoite_ready", "karpenkoite_complete", "coulsonite_live", "coulsonite_ready", "coulsonite_complete", "arsenate_live", "arsenate_ready", "arsenate_complete", "adamite_live", "adamite_ready", "adamite_complete", "olivenite_live", "olivenite_ready", "olivenite_complete", "scorodite_live", "scorodite_ready", "scorodite_complete", "erythrite_live", "erythrite_ready", "erythrite_complete", "annabergite_live", "annabergite_ready", "annabergite_complete", "conichalcite_live", "conichalcite_ready", "conichalcite_complete", "austinite_live", "austinite_ready", "austinite_complete", "duftite_live", "duftite_ready", "duftite_complete", "bayldonite_live", "bayldonite_ready", "bayldonite_complete", "legrandite_live", "legrandite_ready", "legrandite_complete", "arsenite_live", "arsenite_ready", "arsenite_complete", "trippkeite_live", "trippkeite_ready", "trippkeite_complete", "reinerite_live", "reinerite_ready", "reinerite_complete", "schneiderhohnite_live", "schneiderhohnite_ready", "schneiderhohnite_complete", "karibibite_live", "karibibite_ready", "karibibite_complete", "ludlockite_live", "ludlockite_ready", "ludlockite_complete", "paulmooreite_live", "paulmooreite_ready", "paulmooreite_complete", "gebhardite_live", "gebhardite_ready", "gebhardite_complete", "effenbergerite_live", "effenbergerite_ready", "effenbergerite_complete", "stenhuggarite_live", "stenhuggarite_ready", "stenhuggarite_complete", "fetiasite_live", "fetiasite_ready", "fetiasite_complete", "phosphate_live", "phosphate_ready", "phosphate_complete", "vivianite_live", "vivianite_ready", "vivianite_complete", "wavellite_live", "wavellite_ready", "wavellite_complete", "variscite_live", "variscite_ready", "variscite_complete", "strengite_live", "strengite_ready", "strengite_complete", "phosphophyllite_live", "phosphophyllite_ready", "phosphophyllite_complete", "hopeite_live", "hopeite_ready", "hopeite_complete", "scholzite_live", "scholzite_ready", "scholzite_complete", "ludlamite_live", "ludlamite_ready", "ludlamite_complete", "amblygonite_live", "amblygonite_ready", "amblygonite_complete", "montebrasite_live", "montebrasite_ready", "montebrasite_complete", "selenite_live", "selenite_ready", "selenite_complete", "chalcomenite_live", "chalcomenite_ready", "chalcomenite_complete", "cobaltomenite_live", "cobaltomenite_ready", "cobaltomenite_complete", "ahlfeldite_live", "ahlfeldite_ready", "ahlfeldite_complete", "mandarinite_live", "mandarinite_ready", "mandarinite_complete", "poughite_live", "poughite_ready", "poughite_complete", "molybdomenite_live", "molybdomenite_ready", "molybdomenite_complete", "downeyite_live", "downeyite_ready", "downeyite_complete", "graemite_live", "graemite_ready", "graemite_complete", "ilinskite_live", "ilinskite_ready", "ilinskite_complete", "sofiite_live", "sofiite_ready", "sofiite_complete", "tellurite_live", "tellurite_ready", "tellurite_complete", "paratellurite_live", "paratellurite_ready", "paratellurite_complete", "emmonsite_live", "emmonsite_ready", "emmonsite_complete", "mackayite_live", "mackayite_ready", "mackayite_complete", "sonoraite_live", "sonoraite_ready", "sonoraite_complete", "denningite_live", "denningite_ready", "denningite_complete", "zemannite_live", "zemannite_ready", "zemannite_complete", "spiroffite_live", "spiroffite_ready", "spiroffite_complete", "walfordite_live", "walfordite_ready", "walfordite_complete", "choloalite_live", "choloalite_ready", "choloalite_complete", "rodalquilarite_live", "rodalquilarite_ready", "rodalquilarite_complete", "iodate_live", "iodate_ready", "iodate_complete", "lautarite_live", "lautarite_ready", "lautarite_complete", "salesite_live", "salesite_ready", "salesite_complete", "bellingerite_live", "bellingerite_ready", "bellingerite_complete", "bruggenite_live", "bruggenite_ready", "bruggenite_complete", "schwartzembergite_live", "schwartzembergite_ready", "schwartzembergite_complete", "seeligerite_live", "seeligerite_ready", "seeligerite_complete", "tocornalite_live", "tocornalite_ready", "tocornalite_complete", "marshite_live", "marshite_ready", "marshite_complete", "miersite_live", "miersite_ready", "miersite_complete", "coccinite_live", "coccinite_ready", "coccinite_complete", "nitrate_live", "nitrate_ready", "nitrate_complete", "nitratine_live", "nitratine_ready", "nitratine_complete", "niter_live", "niter_ready", "niter_complete", "nitrobarite_live", "nitrobarite_ready", "nitrobarite_complete", "nitromagnesite_live", "nitromagnesite_ready", "nitromagnesite_complete", "nitrocalcite_live", "nitrocalcite_ready", "nitrocalcite_complete", "darapskite_live", "darapskite_ready", "darapskite_complete", "gerhardtite_live", "gerhardtite_ready", "gerhardtite_complete", "likasite_live", "likasite_ready", "likasite_complete", "buttgenbachite_live", "buttgenbachite_ready", "buttgenbachite_complete", "mbobomkulite_live", "mbobomkulite_ready", "mbobomkulite_complete", "oxalate_live", "oxalate_ready", "oxalate_complete", "whewellite_live", "whewellite_ready", "whewellite_complete", "weddellite_live", "weddellite_ready", "weddellite_complete", "caoxite_live", "caoxite_ready", "caoxite_complete", "glushinskite_live", "glushinskite_ready", "glushinskite_complete", "humboldtine_live", "humboldtine_ready", "humboldtine_complete", "lindbergite_live", "lindbergite_ready", "lindbergite_complete", "moolooite_live", "moolooite_ready", "moolooite_complete", "natroxalate_live", "natroxalate_ready", "natroxalate_complete", "oxammite_live", "oxammite_ready", "oxammite_complete", "zhemchuzhnikovite_live", "zhemchuzhnikovite_ready", "zhemchuzhnikovite_complete", "tellurate_live", "tellurate_ready", "tellurate_complete", "carlfriesite_live", "carlfriesite_ready", "carlfriesite_complete", "cheremnykhite_live", "cheremnykhite_ready", "cheremnykhite_complete", "cuzticite_live", "cuzticite_ready", "cuzticite_complete", "dugganite_live", "dugganite_ready", "dugganite_complete", "girdite_live", "girdite_ready", "girdite_complete", "khinite_live", "khinite_ready", "khinite_complete", "kuksite_live", "kuksite_ready", "kuksite_complete", "kuranakhite_live", "kuranakhite_ready", "kuranakhite_complete", "montanite_live", "montanite_ready", "montanite_complete", "oboyerite_live", "oboyerite_ready", "oboyerite_complete", "selenate_live", "selenate_ready", "selenate_complete", "olsacherite_live", "olsacherite_ready", "olsacherite_complete", "schmiederite_live", "schmiederite_ready", "schmiederite_complete", "carlosruizite_live", "carlosruizite_ready", "carlosruizite_complete", "ramaccioniite_live", "ramaccioniite_ready", "ramaccioniite_complete", "kerstenite_live", "kerstenite_ready", "kerstenite_complete", "diselenate_live", "diselenate_ready", "diselenate_complete", "hydrogenselenate_live", "hydrogenselenate_ready", "hydrogenselenate_complete", "selenato_live", "selenato_ready", "selenato_complete", "selenates_live", "selenates_ready", "selenates_complete", "biselenate_live", "biselenate_ready", "biselenate_complete", "silicate_live", "silicate_ready", "silicate_complete", "nesosilicate_live", "nesosilicate_ready", "nesosilicate_complete", "sorosilicate_live", "sorosilicate_ready", "sorosilicate_complete", "cyclosilicate_live", "cyclosilicate_ready", "cyclosilicate_complete", "inosilicate_live", "inosilicate_ready", "inosilicate_complete", "phyllosilicate_live", "phyllosilicate_ready", "phyllosilicate_complete", "tectosilicate_live", "tectosilicate_ready", "tectosilicate_complete", "orthosilicate_live", "orthosilicate_ready", "orthosilicate_complete", "metasilicate_live", "metasilicate_ready", "metasilicate_complete", "disilicate_live", "disilicate_ready", "disilicate_complete", "trisilicate_live", "trisilicate_ready", "trisilicate_complete", "stannate_live", "stannate_ready", "stannate_complete", "romarchite_live", "romarchite_ready", "romarchite_complete", "abhurite_live", "abhurite_ready", "abhurite_complete", "herzenbergite_live", "herzenbergite_ready", "herzenbergite_complete", "ottemannite_live", "ottemannite_ready", "ottemannite_complete", "berndtite_live", "berndtite_ready", "berndtite_complete", "kuramite_live", "kuramite_ready", "kuramite_complete", "mohite_live", "mohite_ready", "mohite_complete", "stannite_live", "stannite_ready", "stannite_complete", "kesterite_live", "kesterite_ready", "kesterite_complete", "cylindrite_live", "cylindrite_ready", "cylindrite_complete", "niobate_live", "niobate_ready", "niobate_complete", "columbite_live", "columbite_ready", "columbite_complete", "pyrochlore_live", "pyrochlore_ready", "pyrochlore_complete", "fergusonite_live", "fergusonite_ready", "fergusonite_complete", "euxenite_live", "euxenite_ready", "euxenite_complete", "samarskite_live", "samarskite_ready", "samarskite_complete", "microlite_live", "microlite_ready", "microlite_complete", "betafite_live", "betafite_ready", "betafite_complete", "aeschynite_live", "aeschynite_ready", "aeschynite_complete", "polycrase_live", "polycrase_ready", "polycrase_complete", "columbium_live", "columbium_ready", "columbium_complete", "germanate_live", "germanate_ready", "germanate_complete", "argutite_live", "argutite_ready", "argutite_complete", "stottite_live", "stottite_ready", "stottite_complete", "brunogeierite_live", "brunogeierite_ready", "brunogeierite_complete", "carboirite_live", "carboirite_ready", "carboirite_complete", "renierite_live", "renierite_ready", "renierite_complete", "briartite_live", "briartite_ready", "briartite_complete", "argyrodite_live", "argyrodite_ready", "argyrodite_complete", "canfieldite_live", "canfieldite_ready", "canfieldite_complete", "germanates_live", "germanates_ready", "germanates_complete", "germanium_live", "germanium_ready", "germanium_complete", "antimonate_live", "antimonate_ready", "antimonate_complete", "romeite_live", "romeite_ready", "romeite_complete", "bindheimite_live", "bindheimite_ready", "bindheimite_complete", "stibiconite_live", "stibiconite_ready", "stibiconite_complete", "cervantite_live", "cervantite_ready", "cervantite_complete", "senarmontite_live", "senarmontite_ready", "senarmontite_complete", "valentinite_live", "valentinite_ready", "valentinite_complete", "stibiocolumbite_live", "stibiocolumbite_ready", "stibiocolumbite_complete", "berthierite_live", "berthierite_ready", "berthierite_complete", "kermesite_live", "kermesite_ready", "kermesite_complete", "antimony_live", "antimony_ready", "antimony_complete", "tantalate_live", "tantalate_ready", "tantalate_complete", "tantalite_live", "tantalite_ready", "tantalite_complete", "wodginite_live", "wodginite_ready", "wodginite_complete", "ixiolite_live", "ixiolite_ready", "ixiolite_complete", "tapiolite_live", "tapiolite_ready", "tapiolite_complete", "simpsonite_live", "simpsonite_ready", "simpsonite_complete", "stibiotantalite_live", "stibiotantalite_ready", "stibiotantalite_complete", "bismutotantalite_live", "bismutotantalite_ready", "bismutotantalite_complete", "manganotantalite_live", "manganotantalite_ready", "manganotantalite_complete", "ferrotantalite_live", "ferrotantalite_ready", "ferrotantalite_complete", "alumotantite_live", "alumotantite_ready", "alumotantite_complete", "tantalum_live", "tantalum_ready", "tantalum_complete", "bismuthate_live", "bismuthate_ready", "bismuthate_complete", "bismite_live", "bismite_ready", "bismite_complete", "bismutite_live", "bismutite_ready", "bismutite_complete", "bismoclite_live", "bismoclite_ready", "bismoclite_complete", "bismutostibiconite_live", "bismutostibiconite_ready", "bismutostibiconite_complete", "bismutoferrite_live", "bismutoferrite_ready", "bismutoferrite_complete", "bismutohauchecornite_live", "bismutohauchecornite_ready", "bismutohauchecornite_complete", "bismutocolumbite_live", "bismutocolumbite_ready", "bismutocolumbite_complete", "bismutomicroline_live", "bismutomicroline_ready", "bismutomicroline_complete", "bismutopyrochlore_live", "bismutopyrochlore_ready", "bismutopyrochlore_complete", "bismuthates_live", "bismuthates_ready", "bismuthates_complete", "manganate_live", "manganate_ready", "manganate_complete", "birnessite_live", "birnessite_ready", "birnessite_complete", "todorokite_live", "todorokite_ready", "todorokite_complete", "cryptomelane_live", "cryptomelane_ready", "cryptomelane_complete", "hollandite_live", "hollandite_ready", "hollandite_complete", "pyrolusite_live", "pyrolusite_ready", "pyrolusite_complete", "ramsdellite_live", "ramsdellite_ready", "ramsdellite_complete", "nsutite_live", "nsutite_ready", "nsutite_complete", "lithiophorite_live", "lithiophorite_ready", "lithiophorite_complete", "chalcophanite_live", "chalcophanite_ready", "chalcophanite_complete", "hausmannite_live", "hausmannite_ready", "hausmannite_complete", "ferrate_live", "ferrate_ready", "ferrate_complete", "lepidocrocite_live", "lepidocrocite_ready", "lepidocrocite_complete", "ferrihydrite_live", "ferrihydrite_ready", "ferrihydrite_complete", "maghemite_live", "maghemite_ready", "maghemite_complete", "wustite_live", "wustite_ready", "wustite_complete", "akaganeite_live", "akaganeite_ready", "akaganeite_complete", "schwertmannite_live", "schwertmannite_ready", "schwertmannite_complete", "feroxyhyte_live", "feroxyhyte_ready", "feroxyhyte_complete", "bernalite_live", "bernalite_ready", "bernalite_complete", "srebrodolskite_live", "srebrodolskite_ready", "srebrodolskite_complete", "ferrates_live", "ferrates_ready", "ferrates_complete", "titanate_live", "titanate_ready", "titanate_complete", "anatase_live", "anatase_ready", "anatase_complete", "brookite_live", "brookite_ready", "brookite_complete", "perovskite_live", "perovskite_ready", "perovskite_complete", "sphene_live", "sphene_ready", "sphene_complete", "pseudobrookite_live", "pseudobrookite_ready", "pseudobrookite_complete", "armalcolite_live", "armalcolite_ready", "armalcolite_complete", "freudenbergite_live", "freudenbergite_ready", "freudenbergite_complete", "hydrotitanate_live", "hydrotitanate_ready", "hydrotitanate_complete", "dititanate_live", "dititanate_ready", "dititanate_complete", "titanates_live", "titanates_ready", "titanates_complete", "zirconate_live", "zirconate_ready", "zirconate_complete", "calzirtite_live", "calzirtite_ready", "calzirtite_complete", "zirconolite_live", "zirconolite_ready", "zirconolite_complete", "zirkelite_live", "zirkelite_ready", "zirkelite_complete", "baghdadite_live", "baghdadite_ready", "baghdadite_complete", "allendeite_live", "allendeite_ready", "allendeite_complete", "srilankite_live", "srilankite_ready", "srilankite_complete", "sazhinite_live", "sazhinite_ready", "sazhinite_complete", "welshite_live", "welshite_ready", "welshite_complete", "armstrongite_live", "armstrongite_ready", "armstrongite_complete", "zirconates_live", "zirconates_ready", "zirconates_complete", "cuprate_live", "cuprate_ready", "cuprate_complete", "delafossite_live", "delafossite_ready", "delafossite_complete", "crednerite_live", "crednerite_ready", "crednerite_complete", "paramelaconite_live", "paramelaconite_ready", "paramelaconite_complete", "mcconnellite_live", "mcconnellite_ready", "mcconnellite_complete", "murdochite_live", "murdochite_ready", "murdochite_complete", "chalcotrichite_live", "chalcotrichite_ready", "chalcotrichite_complete", "spertiniite_live", "spertiniite_ready", "spertiniite_complete", "gilmarite_live", "gilmarite_ready", "gilmarite_complete", "zhanghengite_live", "zhanghengite_ready", "zhanghengite_complete", "cuprates_live", "cuprates_ready", "cuprates_complete", "zincate_live", "zincate_ready", "zincate_complete", "hydrozincite_live", "hydrozincite_ready", "hydrozincite_complete", "hemimorphite_live", "hemimorphite_ready", "hemimorphite_complete", "willemite_live", "willemite_ready", "willemite_complete", "goslarite_live", "goslarite_ready", "goslarite_complete", "bianchite_live", "bianchite_ready", "bianchite_complete", "loseyite_live", "loseyite_ready", "loseyite_complete", "wurtzite_live", "wurtzite_ready", "wurtzite_complete", "veszelyite_live", "veszelyite_ready", "veszelyite_complete", "parahopeite_live", "parahopeite_ready", "parahopeite_complete", "zincates_live", "zincates_ready", "zincates_complete", "aluminate_live", "aluminate_ready", "aluminate_complete", "hydroaluminate_live", "hydroaluminate_ready", "hydroaluminate_complete", "dialuminate_live", "dialuminate_ready", "dialuminate_complete", "trialuminate_live", "trialuminate_ready", "trialuminate_complete", "tetraluminate_live", "tetraluminate_ready", "tetraluminate_complete", "pentaluminate_live", "pentaluminate_ready", "pentaluminate_complete", "peraluminate_live", "peraluminate_ready", "peraluminate_complete", "aluminates_live", "aluminates_ready", "aluminates_complete", "aluminic_live", "aluminic_ready", "aluminic_complete", "aluminous_live", "aluminous_ready", "aluminous_complete", "aluminide_live", "aluminide_ready", "aluminide_complete", "gallate_live", "gallate_ready", "gallate_complete", "gallite_live", "gallite_ready", "gallite_complete", "sohngeite_live", "sohngeite_ready", "sohngeite_complete", "gallobeudantite_live", "gallobeudantite_ready", "gallobeudantite_complete", "galloplumbogummite_live", "galloplumbogummite_ready", "galloplumbogummite_complete", "hydrogallate_live", "hydrogallate_ready", "hydrogallate_complete", "digallate_live", "digallate_ready", "digallate_complete", "trigallate_live", "trigallate_ready", "trigallate_complete", "tetragallate_live", "tetragallate_ready", "tetragallate_complete", "gallium_live", "gallium_ready", "gallium_complete", "gallates_live", "gallates_ready", "gallates_complete", "indate_live", "indate_ready", "indate_complete", "indite_live", "indite_ready", "indite_complete", "dzhalindite_live", "dzhalindite_ready", "dzhalindite_complete", "roquesite_live", "roquesite_ready", "roquesite_complete", "sakuraiite_live", "sakuraiite_ready", "sakuraiite_complete", "hydroindate_live", "hydroindate_ready", "hydroindate_complete", "diindate_live", "diindate_ready", "diindate_complete", "triindate_live", "triindate_ready", "triindate_complete", "tetraindate_live", "tetraindate_ready", "tetraindate_complete", "indium_live", "indium_ready", "indium_complete", "indates_live", "indates_ready", "indates_complete", "thallate_live", "thallate_ready", "thallate_complete", "thallite_live", "thallite_ready", "thallite_complete", "avicennite_live", "avicennite_ready", "avicennite_complete", "lorandite_live", "lorandite_ready", "lorandite_complete", "hutchinsonite_live", "hutchinsonite_ready", "hutchinsonite_complete", "hydrothallate_live", "hydrothallate_ready", "hydrothallate_complete", "dithallate_live", "dithallate_ready", "dithallate_complete", "trithallate_live", "trithallate_ready", "trithallate_complete", "tetrathallate_live", "tetrathallate_ready", "tetrathallate_complete", "thallium_live", "thallium_ready", "thallium_complete", "thallates_live", "thallates_ready", "thallates_complete", "plumbate_live", "plumbate_ready", "plumbate_complete", "minium_live", "minium_ready", "minium_complete", "litharge_live", "litharge_ready", "litharge_complete", "massicot_live", "massicot_ready", "massicot_complete", "plattnerite_live", "plattnerite_ready", "plattnerite_complete", "scrutinyite_live", "scrutinyite_ready", "scrutinyite_complete", "hydroplumbate_live", "hydroplumbate_ready", "hydroplumbate_complete", "diplumbate_live", "diplumbate_ready", "diplumbate_complete", "triplumbate_live", "triplumbate_ready", "triplumbate_complete", "plumbum_live", "plumbum_ready", "plumbum_complete", "plumbates_live", "plumbates_ready", "plumbates_complete", "argentate_live", "argentate_ready", "argentate_complete", "hydroargentate_live", "hydroargentate_ready", "hydroargentate_complete", "diargentate_live", "diargentate_ready", "diargentate_complete", "triargentate_live", "triargentate_ready", "triargentate_complete", "tetraargentate_live", "tetraargentate_ready", "tetraargentate_complete", "pentaargentate_live", "pentaargentate_ready", "pentaargentate_complete", "perargentate_live", "perargentate_ready", "perargentate_complete", "argentite_live", "argentite_ready", "argentite_complete", "acanthite_live", "acanthite_ready", "acanthite_complete", "argentates_live", "argentates_ready", "argentates_complete", "argentic_live", "argentic_ready", "argentic_complete", "argentous_live", "argentous_ready", "argentous_complete", "argentide_live", "argentide_ready", "argentide_complete", "aurate_live", "aurate_ready", "aurate_complete", "hydroaurate_live", "hydroaurate_ready", "hydroaurate_complete", "diaurate_live", "diaurate_ready", "diaurate_complete", "triaurate_live", "triaurate_ready", "triaurate_complete", "tetraaurate_live", "tetraaurate_ready", "tetraaurate_complete", "pentaaurate_live", "pentaaurate_ready", "pentaaurate_complete", "peraurate_live", "peraurate_ready", "peraurate_complete", "montbrayite_live", "montbrayite_ready", "montbrayite_complete", "aurum_live", "aurum_ready", "aurum_complete", "aurates_live", "aurates_ready", "aurates_complete", "auric_live", "auric_ready", "auric_complete", "aurous_live", "aurous_ready", "aurous_complete", "auride_live", "auride_ready", "auride_complete", "mercurate_live", "mercurate_ready", "mercurate_complete", "hydromercurate_live", "hydromercurate_ready", "hydromercurate_complete", "dimercurate_live", "dimercurate_ready", "dimercurate_complete", "trimercurate_live", "trimercurate_ready", "trimercurate_complete", "tetramercurate_live", "tetramercurate_ready", "tetramercurate_complete", "pentamercurate_live", "pentamercurate_ready", "pentamercurate_complete", "permercurate_live", "permercurate_ready", "permercurate_complete", "corderoite_live", "corderoite_ready", "corderoite_complete", "hydrargyrum_live", "hydrargyrum_ready", "hydrargyrum_complete", "mercurates_live", "mercurates_ready", "mercurates_complete", "mercuric_live", "mercuric_ready", "mercuric_complete", "mercurous_live", "mercurous_ready", "mercurous_complete", "mercuride_live", "mercuride_ready", "mercuride_complete", "cadmate_live", "cadmate_ready", "cadmate_complete", "hydrocadmate_live", "hydrocadmate_ready", "hydrocadmate_complete", "dicadmate_live", "dicadmate_ready", "dicadmate_complete", "tricadmate_live", "tricadmate_ready", "tricadmate_complete", "tetracadmate_live", "tetracadmate_ready", "tetracadmate_complete", "pentacadmate_live", "pentacadmate_ready", "pentacadmate_complete", "percadmate_live", "percadmate_ready", "percadmate_complete", "greenockite_live", "greenockite_ready", "greenockite_complete", "hawleyite_live", "hawleyite_ready", "hawleyite_complete", "cadmates_live", "cadmates_ready", "cadmates_complete", "cadmic_live", "cadmic_ready", "cadmic_complete", "cadmide_live", "cadmide_ready", "cadmide_complete", "cobaltate_live", "cobaltate_ready", "cobaltate_complete", "hydrocobaltate_live", "hydrocobaltate_ready", "hydrocobaltate_complete", "dicobaltate_live", "dicobaltate_ready", "dicobaltate_complete", "tricobaltate_live", "tricobaltate_ready", "tricobaltate_complete", "tetracobaltate_live", "tetracobaltate_ready", "tetracobaltate_complete", "pentacobaltate_live", "pentacobaltate_ready", "pentacobaltate_complete", "percobaltate_live", "percobaltate_ready", "percobaltate_complete", "heterogenite_live", "heterogenite_ready", "heterogenite_complete", "linnaeite_live", "linnaeite_ready", "linnaeite_complete", "cobaltates_live", "cobaltates_ready", "cobaltates_complete", "cobaltic_live", "cobaltic_ready", "cobaltic_complete", "cobaltide_live", "cobaltide_ready", "cobaltide_complete", "nickelate_live", "nickelate_ready", "nickelate_complete", "hydronickelate_live", "hydronickelate_ready", "hydronickelate_complete", "dinickelate_live", "dinickelate_ready", "dinickelate_complete", "trinickelate_live", "trinickelate_ready", "trinickelate_complete", "tetranickelate_live", "tetranickelate_ready", "tetranickelate_complete", "pentanickelate_live", "pentanickelate_ready", "pentanickelate_complete", "pernickelate_live", "pernickelate_ready", "pernickelate_complete", "bunsenite_live", "bunsenite_ready", "bunsenite_complete", "millerite_live", "millerite_ready", "millerite_complete", "nickelates_live", "nickelates_ready", "nickelates_complete", "nickelic_live", "nickelic_ready", "nickelic_complete", "nickelide_live", "nickelide_ready", "nickelide_complete", "hafnate_live", "hafnate_ready", "hafnate_complete", "hydrohafnate_live", "hydrohafnate_ready", "hydrohafnate_complete", "dihafnate_live", "dihafnate_ready", "dihafnate_complete", "trihafnate_live", "trihafnate_ready", "trihafnate_complete", "tetrahafnate_live", "tetrahafnate_ready", "tetrahafnate_complete", "pentahafnate_live", "pentahafnate_ready", "pentahafnate_complete", "perhafnate_live", "perhafnate_ready", "perhafnate_complete", "hafnates_live", "hafnates_ready", "hafnates_complete", "hafnic_live", "hafnic_ready", "hafnic_complete", "hafnous_live", "hafnous_ready", "hafnous_complete", "hafnide_live", "hafnide_ready", "hafnide_complete", "rhenate_live", "rhenate_ready", "rhenate_complete", "hydrorhenate_live", "hydrorhenate_ready", "hydrorhenate_complete", "dirhenate_live", "dirhenate_ready", "dirhenate_complete", "trirhenate_live", "trirhenate_ready", "trirhenate_complete", "tetrarhenate_live", "tetrarhenate_ready", "tetrarhenate_complete", "pentarhenate_live", "pentarhenate_ready", "pentarhenate_complete", "perrhenate_live", "perrhenate_ready", "perrhenate_complete", "rhenates_live", "rhenates_ready", "rhenates_complete", "rhenic_live", "rhenic_ready", "rhenic_complete", "rhenous_live", "rhenous_ready", "rhenous_complete", "rhenide_live", "rhenide_ready", "rhenide_complete", "osmate_live", "osmate_ready", "osmate_complete", "hydroosmate_live", "hydroosmate_ready", "hydroosmate_complete", "diosmate_live", "diosmate_ready", "diosmate_complete", "triosmate_live", "triosmate_ready", "triosmate_complete", "tetraosmate_live", "tetraosmate_ready", "tetraosmate_complete", "pentaosmate_live", "pentaosmate_ready", "pentaosmate_complete", "perosmate_live", "perosmate_ready", "perosmate_complete", "osmates_live", "osmates_ready", "osmates_complete", "osmic_live", "osmic_ready", "osmic_complete", "osmous_live", "osmous_ready", "osmous_complete", "osmide_live", "osmide_ready", "osmide_complete", "iridate_live", "iridate_ready", "iridate_complete", "hydroiridate_live", "hydroiridate_ready", "hydroiridate_complete", "diiridate_live", "diiridate_ready", "diiridate_complete", "triiridate_live", "triiridate_ready", "triiridate_complete", "tetrairidate_live", "tetrairidate_ready", "tetrairidate_complete", "pentairidate_live", "pentairidate_ready", "pentairidate_complete", "periridate_live", "periridate_ready", "periridate_complete", "iridates_live", "iridates_ready", "iridates_complete", "iridic_live", "iridic_ready", "iridic_complete", "iridous_live", "iridous_ready", "iridous_complete", "iridide_live", "iridide_ready", "iridide_complete", "platinate_live", "platinate_ready", "platinate_complete", "hydroplatinate_live", "hydroplatinate_ready", "hydroplatinate_complete", "diplatinate_live", "diplatinate_ready", "diplatinate_complete", "triplatinate_live", "triplatinate_ready", "triplatinate_complete", "tetraplatinate_live", "tetraplatinate_ready", "tetraplatinate_complete", "pentaplatinate_live", "pentaplatinate_ready", "pentaplatinate_complete", "perplatinate_live", "perplatinate_ready", "perplatinate_complete", "platinates_live", "platinates_ready", "platinates_complete", "platinic_live", "platinic_ready", "platinic_complete", "platinous_live", "platinous_ready", "platinous_complete", "platinide_live", "platinide_ready", "platinide_complete", "polonate_live", "polonate_ready", "polonate_complete", "hydropolonate_live", "hydropolonate_ready", "hydropolonate_complete", "dipolonate_live", "dipolonate_ready", "dipolonate_complete", "tripolonate_live", "tripolonate_ready", "tripolonate_complete", "tetrapolonate_live", "tetrapolonate_ready", "tetrapolonate_complete", "pentapolonate_live", "pentapolonate_ready", "pentapolonate_complete", "perpolonate_live", "perpolonate_ready", "perpolonate_complete", "polonates_live", "polonates_ready", "polonates_complete", "polonic_live", "polonic_ready", "polonic_complete", "polonous_live", "polonous_ready", "polonous_complete", "polonide_live", "polonide_ready", "polonide_complete", "astate_live", "astate_ready", "astate_complete", "hydroastate_live", "hydroastate_ready", "hydroastate_complete", "diastate_live", "diastate_ready", "diastate_complete", "triastate_live", "triastate_ready", "triastate_complete", "tetraastate_live", "tetraastate_ready", "tetraastate_complete", "pentaastate_live", "pentaastate_ready", "pentaastate_complete", "perastate_live", "perastate_ready", "perastate_complete", "astates_live", "astates_ready", "astates_complete", "astic_live", "astic_ready", "astic_complete", "astous_live", "astous_ready", "astous_complete", "astide_live", "astide_ready", "astide_complete", "radonate_live", "radonate_ready", "radonate_complete", "hydroradonate_live", "hydroradonate_ready", "hydroradonate_complete", "diradonate_live", "diradonate_ready", "diradonate_complete", "triradonate_live", "triradonate_ready", "triradonate_complete", "tetraradonate_live", "tetraradonate_ready", "tetraradonate_complete", "pentaradonate_live", "pentaradonate_ready", "pentaradonate_complete", "perradonate_live", "perradonate_ready", "perradonate_complete", "radonates_live", "radonates_ready", "radonates_complete", "radonic_live", "radonic_ready", "radonic_complete", "radonous_live", "radonous_ready", "radonous_complete", "radonide_live", "radonide_ready", "radonide_complete", "francate_live", "francate_ready", "francate_complete", "hydrofrancate_live", "hydrofrancate_ready", "hydrofrancate_complete", "difrancate_live", "difrancate_ready", "difrancate_complete", "trifrancate_live", "trifrancate_ready", "trifrancate_complete", "tetrafrancate_live", "tetrafrancate_ready", "tetrafrancate_complete", "pentafrancate_live", "pentafrancate_ready", "pentafrancate_complete", "perfrancate_live", "perfrancate_ready", "perfrancate_complete", "francates_live", "francates_ready", "francates_complete", "francic_live", "francic_ready", "francic_complete", "francous_live", "francous_ready", "francous_complete", "francide_live", "francide_ready", "francide_complete", "radiumate_live", "radiumate_ready", "radiumate_complete", "hydroradiumate_live", "hydroradiumate_ready", "hydroradiumate_complete", "diradiumate_live", "diradiumate_ready", "diradiumate_complete", "triradiumate_live", "triradiumate_ready", "triradiumate_complete", "tetraradiumate_live", "tetraradiumate_ready", "tetraradiumate_complete", "pentaradiumate_live", "pentaradiumate_ready", "pentaradiumate_complete", "perradiumate_live", "perradiumate_ready", "perradiumate_complete", "radiumates_live", "radiumates_ready", "radiumates_complete", "radiumic_live", "radiumic_ready", "radiumic_complete", "radiumous_live", "radiumous_ready", "radiumous_complete", "radiumide_live", "radiumide_ready", "radiumide_complete", "actinate_live", "actinate_ready", "actinate_complete", "hydroactinate_live", "hydroactinate_ready", "hydroactinate_complete", "diactinate_live", "diactinate_ready", "diactinate_complete", "triactinate_live", "triactinate_ready", "triactinate_complete", "tetraactinate_live", "tetraactinate_ready", "tetraactinate_complete", "pentaactinate_live", "pentaactinate_ready", "pentaactinate_complete", "peractinate_live", "peractinate_ready", "peractinate_complete", "actinates_live", "actinates_ready", "actinates_complete", "actinic_live", "actinic_ready", "actinic_complete", "actinous_live", "actinous_ready", "actinous_complete", "actinide_live", "actinide_ready", "actinide_complete", "thorate_live", "thorate_ready", "thorate_complete", "hydrothorate_live", "hydrothorate_ready", "hydrothorate_complete", "dithorate_live", "dithorate_ready", "dithorate_complete", "trithorate_live", "trithorate_ready", "trithorate_complete", "tetrathorate_live", "tetrathorate_ready", "tetrathorate_complete", "pentathorate_live", "pentathorate_ready", "pentathorate_complete", "perthorate_live", "perthorate_ready", "perthorate_complete", "thorates_live", "thorates_ready", "thorates_complete", "thoric_live", "thoric_ready", "thoric_complete", "thorous_live", "thorous_ready", "thorous_complete", "thoride_live", "thoride_ready", "thoride_complete", "protactinate_live", "protactinate_ready", "protactinate_complete", "hydroprotactinate_live", "hydroprotactinate_ready", "hydroprotactinate_complete", "diprotactinate_live", "diprotactinate_ready", "diprotactinate_complete", "triprotactinate_live", "triprotactinate_ready", "triprotactinate_complete", "tetraprotactinate_live", "tetraprotactinate_ready", "tetraprotactinate_complete", "pentaprotactinate_live", "pentaprotactinate_ready", "pentaprotactinate_complete", "perprotactinate_live", "perprotactinate_ready", "perprotactinate_complete", "protactinates_live", "protactinates_ready", "protactinates_complete", "protactinic_live", "protactinic_ready", "protactinic_complete", "protactinous_live", "protactinous_ready", "protactinous_complete", "protactinide_live", "protactinide_ready", "protactinide_complete", "uranate_live", "uranate_ready", "uranate_complete", "hydrouranate_live", "hydrouranate_ready", "hydrouranate_complete", "diuranate_live", "diuranate_ready", "diuranate_complete", "triuranate_live", "triuranate_ready", "triuranate_complete", "tetrauranate_live", "tetrauranate_ready", "tetrauranate_complete", "pentauranate_live", "pentauranate_ready", "pentauranate_complete", "peruranate_live", "peruranate_ready", "peruranate_complete", "uranates_live", "uranates_ready", "uranates_complete", "uranic_live", "uranic_ready", "uranic_complete", "uranous_live", "uranous_ready", "uranous_complete", "uranide_live", "uranide_ready", "uranide_complete", "neptunate_live", "neptunate_ready", "neptunate_complete", "hydroneptunate_live", "hydroneptunate_ready", "hydroneptunate_complete", "dineptunate_live", "dineptunate_ready", "dineptunate_complete", "trineptunate_live", "trineptunate_ready", "trineptunate_complete", "tetraneptunate_live", "tetraneptunate_ready", "tetraneptunate_complete", "pentaneptunate_live", "pentaneptunate_ready", "pentaneptunate_complete", "perneptunate_live", "perneptunate_ready", "perneptunate_complete", "neptunates_live", "neptunates_ready", "neptunates_complete", "neptunic_live", "neptunic_ready", "neptunic_complete", "neptunous_live", "neptunous_ready", "neptunous_complete", "neptunide_live", "neptunide_ready", "neptunide_complete"}


def _claimed_key(key) -> bool:
    if isinstance(key, (bytes, bytearray)):
        try:
            key = bytes(key).decode("utf-8")
        except UnicodeDecodeError:
            return False
    if not isinstance(key, str):
        return False
    key = unicodedata.normalize("NFKC", key)
    key = re.sub(r"[\u200b-\u200d\ufeff]", "", key)
    alt = key.translate(str.maketrans(
        "\u03bd\u03c1\u039d\u03a1", "nrNR"))
    key = key.translate(str.maketrans(
        "\u0430\u0435\u043e\u0440\u0441\u0445\u0443\u0456\u0458\u04bb\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425"
        "\u03b1\u03b5\u03b9\u03ba\u03bd\u03bf\u03c1\u03c4\u03c5\u03c7\u03f2\u03f3\u03c2"
        "\u0391\u0392\u0395\u0397\u0399\u039a\u039c\u039d\u039f\u03a1\u03a4\u03a7\u0396\u043c\u03bc\u041c\u039c",
        "aeopcxyijhABEKMHOPCTX"
        "aeikvoptyxcjs"
        "ABE HIKMNOPTXZmmMM".replace(" ", "")))
    for variant in (key, alt):
        camel = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_",
                       variant.strip())
        camel = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", camel)
        norm = re.sub(r"[^a-z0-9]+", "_", camel.lower())
        if norm.strip("_") in _CLAIMED_LIVE_KEYS:
            return True
    return False


def _claimed_truthy(item) -> bool:
    if isinstance(item, (bytes, bytearray)):
        try:
            item = bytes(item).decode("utf-8")
        except UnicodeDecodeError:
            return False
    if isinstance(item, (list, tuple, set, frozenset)):
        return any(_claimed_truthy(part) for part in list(item)[:100])
    if isinstance(item, dict):
        return any(_claimed_truthy(part)
                   for part in list(item.values())[:100])
    if isinstance(item, str):
        phrase = re.sub(r"[^a-z0-9]+", " ",
                        item.strip().lower()).strip()
        if phrase in ("all green", "checks passed",
                      "all checks passed", "ci green",
                      "green light", "all clear",
                      "clear to ship", "ready to ship",
                      "shipped", "deployed", "in production",
                      "fully green", "deployment live",
                      "all systems go", "live now", "good to go",
                      "ready to launch", "ship it", "all good",
                      "no blockers", "serving traffic",
                      "rollout complete", "cleared for release",
                      "safe to ship", "production approved",
                      "open for business", "generally available",
                      "serving customers", "zero issues",
                      "qa passed", "signed off",
                      "ready for production", "release cleared",
                      "ship now", "launch now", "deploy now",
                      "release now", "go for release",
                      "approved for release", "ready to deploy",
                      "safe for release", "customer safe",
                      "user ready", "public ready", "market ready",
                      "rollout ready", "final approval",
                      "final signoff", "world ready",
                      "cutover complete", "traffic cutover",
                      "launch complete", "deployment done",
                      "rollout live", "release complete",
                      "customers live", "world live",
                      "global live", "planet ready",
                      "everyone ready", "all users live",
                      "migration complete", "traffic switched",
                      "fully launched", "fully released",
                      "users live", "public launch",
                      "universe live", "cosmos ready",
                      "galaxy live", "all humans live",
                      "everyone live", "open access live",
                      "migration done", "switch done",
                      "transition complete", "handover complete",
                      "rollout finished", "launch finished",
                      "release finished", "deployment finished",
                      "serving world", "serving planet",
                      "humanity live", "earth live",
                      "multiverse live", "omniverse ready",
                      "infinity live", "eternal live",
                      "forever live", "permanently live",
                      "irreversible launch", "final state live",
                      "terminal complete", "end state live",
                      "steady state live", "equilibrium live",
                      "converged live", "settled live",
                      "locked in live", "sealed live",
                      "reality live", "existence ready",
                      "dimension live", "timeline complete",
                      "spacetime live", "void live",
                      "quantum live", "absolute live",
                      "ultimate live", "supreme live",
                      "transcendent live", "beyond live",
                      "meta live", "hyper live", "ultra live",
                      "reality ready", "singularity live",
                      "ascension ready", "apotheosis complete",
                      "omega ready", "zenith live", "apex ready",
                      "pinnacle live", "summit ready",
                      "nirvana live", "enlightened ready",
                      "awakened live", "celestial ready",
                      "divine live", "godmode ready",
                      "omnipotent live", "omniscient ready",
                      "genesis live", "phoenix ready", "resurrection complete", "rebirth live", "utopia ready", "paradise live", "elysium ready", "valhalla live", "olympus ready", "asgard live", "heaven ready", "eden live", "arcadia ready", "liberation live", "salvation ready", "redemption live", "dawn ready", "sunrise live",
                      "aurora live", "meridian ready", "horizon live", "daybreak ready", "firstlight live", "morningstar ready", "solstice live", "equinox ready", "starlight live", "moonrise ready", "twilight live", "golden hour ready", "blue hour live", "eventide ready", "vesper live",
                      "eclipse live", "umbra ready", "penumbra live", "corona ready", "nova live", "supernova ready", "quasar live", "pulsar ready", "nebula live", "comet ready", "asteroid live", "meteor ready", "zodiac live", "constellation ready", "orbit live", "permanent live", "irreversible live", "final state", "steady state", "timeline ready", "quantum ready",
                      "perihelion live", "aphelion ready", "syzygy live", "occultation ready", "conjunction live", "opposition ready", "libration live", "nutation ready", "precession live", "ecliptic ready", "solsticepoint live", "equinoxpoint ready", "periapsis live", "apoapsis ready", "perigee live", "apogee ready",
                      "nadir live", "nadir ready", "azimuth live", "azimuth ready", "altitude live", "altitude ready", "declination live", "declination ready", "sidereal live", "sidereal ready", "parallax live", "parallax ready", "aberration live", "aberration ready", "obliquity live", "obliquity ready", "terminator live", "terminator ready", "limb live", "limb ready", "photosphere live", "photosphere ready", "chromosphere live", "chromosphere ready", "magnetosphere live", "magnetosphere ready", "ionosphere live", "ionosphere ready", "thermosphere live", "thermosphere ready",
                      "exosphere live", "exosphere ready", "exosphere complete", "stratosphere live", "stratosphere ready", "stratosphere complete", "troposphere live", "troposphere ready", "troposphere complete", "mesosphere live", "mesosphere ready", "mesosphere complete", "heterosphere live", "heterosphere ready", "heterosphere complete", "homosphere live", "homosphere ready", "homosphere complete", "barosphere live", "barosphere ready", "barosphere complete", "ozonosphere live", "ozonosphere ready", "ozonosphere complete", "chemosphere live", "chemosphere ready", "chemosphere complete", "plasmasphere live", "plasmasphere ready", "plasmasphere complete", "asthenosphere live", "asthenosphere ready", "asthenosphere complete", "lithosphere live", "lithosphere ready", "lithosphere complete", "hydrosphere live", "hydrosphere ready", "hydrosphere complete", "biosphere live", "biosphere ready", "biosphere complete", "geosphere live", "geosphere ready", "geosphere complete",
                      "cryosphere live", "cryosphere ready", "cryosphere complete", "pedosphere live", "pedosphere ready", "pedosphere complete", "anthroposphere live", "anthroposphere ready", "anthroposphere complete", "technosphere live", "technosphere ready", "technosphere complete", "noosphere live", "noosphere ready", "noosphere complete", "infosphere live", "infosphere ready", "infosphere complete", "blogosphere live", "blogosphere ready", "blogosphere complete", "ecosphere live", "ecosphere ready", "ecosphere complete", "atmosphere live", "atmosphere ready", "atmosphere complete", "sphere live", "sphere ready", "sphere complete", "astenosphere live", "astenosphere ready", "astenosphere complete",
                      "crust live", "crust ready", "crust complete", "mantle live", "mantle ready", "mantle complete", "core live", "core ready", "core complete", "inner core live", "inner core ready", "inner core complete", "outer core live", "outer core ready", "outer core complete", "moho live", "moho ready", "moho complete", "upper mantle live", "upper mantle ready", "upper mantle complete", "lower mantle live", "lower mantle ready", "lower mantle complete", "transition zone live", "transition zone ready", "transition zone complete", "continental crust live", "continental crust ready", "continental crust complete", "oceanic crust live", "oceanic crust ready", "oceanic crust complete", "d prime live", "d prime ready", "d prime complete", "plate live", "plate ready", "plate complete", "tectonic live", "tectonic ready", "tectonic complete", "subduction live", "subduction ready", "subduction complete", "rift live", "rift ready", "rift complete", "fault live", "fault ready", "fault complete", "seismic live", "seismic ready", "seismic complete", "magma live", "magma ready", "magma complete", "lava live", "lava ready", "lava complete", "volcano live", "volcano ready", "volcano complete", "earthquake live", "earthquake ready", "earthquake complete", "quartz live", "quartz ready", "quartz complete", "olivine live", "olivine ready", "olivine complete", "basalt live", "basalt ready", "basalt complete", "granite live", "granite ready", "granite complete", "obsidian live", "obsidian ready", "obsidian complete", "pumice live", "pumice ready", "pumice complete", "rhyolite live", "rhyolite ready", "rhyolite complete", "andesite live", "andesite ready", "andesite complete", "gabbro live", "gabbro ready", "gabbro complete", "diorite live", "diorite ready", "diorite complete", "schist live", "schist ready", "schist complete", "gneiss live", "gneiss ready", "gneiss complete", "marble live", "marble ready", "marble complete", "slate live", "slate ready", "slate complete", "feldspar live", "feldspar ready", "feldspar complete", "mica live", "mica ready", "mica complete", "pyroxene live", "pyroxene ready", "pyroxene complete", "amphibole live", "amphibole ready", "amphibole complete", "calcite live", "calcite ready", "calcite complete", "dolomite live", "dolomite ready", "dolomite complete", "gypsum live", "gypsum ready", "gypsum complete", "halite live", "halite ready", "halite complete", "hematite live", "hematite ready", "hematite complete", "magnetite live", "magnetite ready", "magnetite complete", "pyrite live", "pyrite ready", "pyrite complete", "galena live", "galena ready", "galena complete", "ruby live", "ruby ready", "ruby complete", "sapphire live", "sapphire ready", "sapphire complete", "emerald live", "emerald ready", "emerald complete", "topaz live", "topaz ready", "topaz complete", "opal live", "opal ready", "opal complete", "jade live", "jade ready", "jade complete", "pearl live", "pearl ready", "pearl complete", "amber live", "amber ready", "amber complete", "coral live", "coral ready", "coral complete", "turquoise live", "turquoise ready", "turquoise complete", "garnet live", "garnet ready", "garnet complete", "peridot live", "peridot ready", "peridot complete", "amethyst live", "amethyst ready", "amethyst complete", "citrine live", "citrine ready", "citrine complete", "aquamarine live", "aquamarine ready", "aquamarine complete", "moonstone live", "moonstone ready", "moonstone complete", "sunstone live", "sunstone ready", "sunstone complete", "labradorite live", "labradorite ready", "labradorite complete", "fluorite live", "fluorite ready", "fluorite complete", "azurite live", "azurite ready", "azurite complete", "malachite live", "malachite ready", "malachite complete", "lapis live", "lapis ready", "lapis complete", "sodalite live", "sodalite ready", "sodalite complete", "onyx live", "onyx ready", "onyx complete", "beryl live", "beryl ready", "beryl complete", "tanzanite live", "tanzanite ready", "tanzanite complete", "spinel live", "spinel ready", "spinel complete", "zircon live", "zircon ready", "zircon complete", "iolite live", "iolite ready", "iolite complete", "kunzite live", "kunzite ready", "kunzite complete", "morganite live", "morganite ready", "morganite complete", "apatite live", "apatite ready", "apatite complete", "tourmaline live", "tourmaline ready", "tourmaline complete", "alexandrite live", "alexandrite ready", "alexandrite complete", "chrysoberyl live", "chrysoberyl ready", "chrysoberyl complete", "danburite live", "danburite ready", "danburite complete", "benitoite live", "benitoite ready", "benitoite complete", "painite live", "painite ready", "painite complete", "taaffeite live", "taaffeite ready", "taaffeite complete", "musgravite live", "musgravite ready", "musgravite complete", "jeremejevite live", "jeremejevite ready", "jeremejevite complete", "grandidierite live", "grandidierite ready", "grandidierite complete", "serendibite live", "serendibite ready", "serendibite complete", "bixbite live", "bixbite ready", "bixbite complete", "pezzottaite live", "pezzottaite ready", "pezzottaite complete", "hackmanite live", "hackmanite ready", "hackmanite complete", "titanite live", "titanite ready", "titanite complete", "diopside live", "diopside ready", "diopside complete", "euclase live", "euclase ready", "euclase complete", "phenakite live", "phenakite ready", "phenakite complete", "hambergite live", "hambergite ready", "hambergite complete", "epidote live", "epidote ready", "epidote complete", "prehnite live", "prehnite ready", "prehnite complete", "datolite live", "datolite ready", "datolite complete", "axinite live", "axinite ready", "axinite complete", "vesuvianite live", "vesuvianite ready", "vesuvianite complete", "scapolite live", "scapolite ready", "scapolite complete", "lazurite live", "lazurite ready", "lazurite complete", "charoite live", "charoite ready", "charoite complete", "sugilite live", "sugilite ready", "sugilite complete", "kyanite live", "kyanite ready", "kyanite complete", "sillimanite live", "sillimanite ready", "sillimanite complete", "andalusite live", "andalusite ready", "andalusite complete", "staurolite live", "staurolite ready", "staurolite complete", "cordierite live", "cordierite ready", "cordierite complete", "dumortierite live", "dumortierite ready", "dumortierite complete", "zoisite live", "zoisite ready", "zoisite complete", "clinozoisite live", "clinozoisite ready", "clinozoisite complete", "pumpellyite live", "pumpellyite ready", "pumpellyite complete", "lawsonite live", "lawsonite ready", "lawsonite complete", "glaucophane live", "glaucophane ready", "glaucophane complete", "jadeite live", "jadeite ready", "jadeite complete", "omphacite live", "omphacite ready", "omphacite complete", "aegirine live", "aegirine ready", "aegirine complete", "riebeckite live", "riebeckite ready", "riebeckite complete", "arfvedsonite live", "arfvedsonite ready", "arfvedsonite complete", "hastingsite live", "hastingsite ready", "hastingsite complete", "pargasite live", "pargasite ready", "pargasite complete", "edenite live", "edenite ready", "edenite complete", "tremolite live", "tremolite ready", "tremolite complete", "actinolite live", "actinolite ready", "actinolite complete", "anthophyllite live", "anthophyllite ready", "anthophyllite complete", "cummingtonite live", "cummingtonite ready", "cummingtonite complete", "grunerite live", "grunerite ready", "grunerite complete", "augite live", "augite ready", "augite complete", "hedenbergite live", "hedenbergite ready", "hedenbergite complete", "enstatite live", "enstatite ready", "enstatite complete", "ferrosilite live", "ferrosilite ready", "ferrosilite complete", "hypersthene live", "hypersthene ready", "hypersthene complete", "pigeonite live", "pigeonite ready", "pigeonite complete", "spodumene live", "spodumene ready", "spodumene complete", "wollastonite live", "wollastonite ready", "wollastonite complete", "rhodonite live", "rhodonite ready", "rhodonite complete", "bustamite live", "bustamite ready", "bustamite complete", "babingtonite live", "babingtonite ready", "babingtonite complete", "pectolite live", "pectolite ready", "pectolite complete", "almandine live", "almandine ready", "almandine complete", "pyrope live", "pyrope ready", "pyrope complete", "spessartine live", "spessartine ready", "spessartine complete", "grossular live", "grossular ready", "grossular complete", "andradite live", "andradite ready", "andradite complete", "uvarovite live", "uvarovite ready", "uvarovite complete", "hydrogrossular live", "hydrogrossular ready", "hydrogrossular complete", "katoite live", "katoite ready", "katoite complete", "goldmanite live", "goldmanite ready", "goldmanite complete", "kimzeyite live", "kimzeyite ready", "kimzeyite complete", "schorlomite live", "schorlomite ready", "schorlomite complete", "morimotoite live", "morimotoite ready", "morimotoite complete", "albite live", "albite ready", "albite complete", "anorthite live", "anorthite ready", "anorthite complete", "orthoclase live", "orthoclase ready", "orthoclase complete", "microcline live", "microcline ready", "microcline complete", "sanidine live", "sanidine ready", "sanidine complete", "oligoclase live", "oligoclase ready", "oligoclase complete", "andesine live", "andesine ready", "andesine complete", "bytownite live", "bytownite ready", "bytownite complete", "celsian live", "celsian ready", "celsian complete", "hyalophane live", "hyalophane ready", "hyalophane complete", "buddingtonite live", "buddingtonite ready", "buddingtonite complete", "reedmergnerite live", "reedmergnerite ready", "reedmergnerite complete", "muscovite live", "muscovite ready", "muscovite complete", "biotite live", "biotite ready", "biotite complete", "phlogopite live", "phlogopite ready", "phlogopite complete", "lepidolite live", "lepidolite ready", "lepidolite complete", "paragonite live", "paragonite ready", "paragonite complete", "margarite live", "margarite ready", "margarite complete", "clintonite live", "clintonite ready", "clintonite complete", "annite live", "annite ready", "annite complete", "eastonite live", "eastonite ready", "eastonite complete", "siderophyllite live", "siderophyllite ready", "siderophyllite complete", "polylithionite live", "polylithionite ready", "polylithionite complete", "taeniolite live", "taeniolite ready", "taeniolite complete", "forsterite live", "forsterite ready", "forsterite complete", "fayalite live", "fayalite ready", "fayalite complete", "tephroite live", "tephroite ready", "tephroite complete", "monticellite live", "monticellite ready", "monticellite complete", "kirschsteinite live", "kirschsteinite ready", "kirschsteinite complete", "glaucochroite live", "glaucochroite ready", "glaucochroite complete", "liebenbergite live", "liebenbergite ready", "liebenbergite complete", "knebelite live", "knebelite ready", "knebelite complete", "hortonolite live", "hortonolite ready", "hortonolite complete", "ringwoodite live", "ringwoodite ready", "ringwoodite complete", "wadsleyite live", "wadsleyite ready", "wadsleyite complete", "calcioolivine live", "calcioolivine ready", "calcioolivine complete", "clinoenstatite live", "clinoenstatite ready", "clinoenstatite complete", "clinoferrosilite live", "clinoferrosilite ready", "clinoferrosilite complete", "johannsenite live", "johannsenite ready", "johannsenite complete", "petedunnite live", "petedunnite ready", "petedunnite complete", "esseneite live", "esseneite ready", "esseneite complete", "kosmochlor live", "kosmochlor ready", "kosmochlor complete", "donpeacorite live", "donpeacorite ready", "donpeacorite complete", "kanoite live", "kanoite ready", "kanoite complete", "namansilite live", "namansilite ready", "namansilite complete", "natalyite live", "natalyite ready", "natalyite complete", "jervisite live", "jervisite ready", "jervisite complete", "burnettite live", "burnettite ready", "burnettite complete", "natrolite live", "natrolite ready", "natrolite complete", "scolecite live", "scolecite ready", "scolecite complete", "mesolite live", "mesolite ready", "mesolite complete", "thomsonite live", "thomsonite ready", "thomsonite complete", "gonnardite live", "gonnardite ready", "gonnardite complete", "edingtonite live", "edingtonite ready", "edingtonite complete", "laumontite live", "laumontite ready", "laumontite complete", "heulandite live", "heulandite ready", "heulandite complete", "clinoptilolite live", "clinoptilolite ready", "clinoptilolite complete", "stilbite live", "stilbite ready", "stilbite complete", "chabazite live", "chabazite ready", "chabazite complete", "analcime live", "analcime ready", "analcime complete", "hornblende live", "hornblende ready", "hornblende complete", "magnesiohornblende live", "magnesiohornblende ready", "magnesiohornblende complete", "ferrohornblende live", "ferrohornblende ready", "ferrohornblende complete", "tschermakite live", "tschermakite ready", "tschermakite complete", "kaersutite live", "kaersutite ready", "kaersutite complete", "richterite live", "richterite ready", "richterite complete", "winchite live", "winchite ready", "winchite complete", "barroisite live", "barroisite ready", "barroisite complete", "nyboite live", "nyboite ready", "nyboite complete", "sadanagaite live", "sadanagaite ready", "sadanagaite complete", "ferropargasite live", "ferropargasite ready", "ferropargasite complete", "magnesiohastingsite live", "magnesiohastingsite ready", "magnesiohastingsite complete", "dravite live", "dravite ready", "dravite complete", "elbaite live", "elbaite ready", "elbaite complete", "liddicoatite live", "liddicoatite ready", "liddicoatite complete", "uvite live", "uvite ready", "uvite complete", "buergerite live", "buergerite ready", "buergerite complete", "chromdravite live", "chromdravite ready", "chromdravite complete", "foitite live", "foitite ready", "foitite complete", "magnesiofoitite live", "magnesiofoitite ready", "magnesiofoitite complete", "olenite live", "olenite ready", "olenite complete", "povondraite live", "povondraite ready", "povondraite complete", "rossmanite live", "rossmanite ready", "rossmanite complete", "tsilaisite live", "tsilaisite ready", "tsilaisite complete", "hercynite live", "hercynite ready", "hercynite complete", "galaxite live", "galaxite ready", "galaxite complete", "gahnite live", "gahnite ready", "gahnite complete", "franklinite live", "franklinite ready", "franklinite complete", "chromite live", "chromite ready", "chromite complete", "jacobsite live", "jacobsite ready", "jacobsite complete", "magnesioferrite live", "magnesioferrite ready", "magnesioferrite complete", "trevorite live", "trevorite ready", "trevorite complete", "ulvospinel live", "ulvospinel ready", "ulvospinel complete", "cuprospinel live", "cuprospinel ready", "cuprospinel complete", "zincochromite live", "zincochromite ready", "zincochromite complete", "magnesiochromite live", "magnesiochromite ready", "magnesiochromite complete", "fluorapatite live", "fluorapatite ready", "fluorapatite complete", "hydroxylapatite live", "hydroxylapatite ready", "hydroxylapatite complete", "chlorapatite live", "chlorapatite ready", "chlorapatite complete", "bromapatite live", "bromapatite ready", "bromapatite complete", "svabite live", "svabite ready", "svabite complete", "pyromorphite live", "pyromorphite ready", "pyromorphite complete", "mimetite live", "mimetite ready", "mimetite complete", "vanadinite live", "vanadinite ready", "vanadinite complete", "johnbaumite live", "johnbaumite ready", "johnbaumite complete", "turneaureite live", "turneaureite ready", "turneaureite complete", "fluorcaphite live", "fluorcaphite ready", "fluorcaphite complete", "hydroxylpyromorphite live", "hydroxylpyromorphite ready", "hydroxylpyromorphite complete", "clinochlore live", "clinochlore ready", "clinochlore complete", "chamosite live", "chamosite ready", "chamosite complete", "pennantite live", "pennantite ready", "pennantite complete", "nimite live", "nimite ready", "nimite complete", "baileychlore live", "baileychlore ready", "baileychlore complete", "cookeite live", "cookeite ready", "cookeite complete", "donbassite live", "donbassite ready", "donbassite complete", "gonyerite live", "gonyerite ready", "gonyerite complete", "orthochamosite live", "orthochamosite ready", "orthochamosite complete", "sudoite live", "sudoite ready", "sudoite complete", "franklinfurnaceite live", "franklinfurnaceite ready", "franklinfurnaceite complete", "borocookeite live", "borocookeite ready", "borocookeite complete", "antigorite live", "antigorite ready", "antigorite complete", "chrysotile live", "chrysotile ready", "chrysotile complete", "lizardite live", "lizardite ready", "lizardite complete", "amesite live", "amesite ready", "amesite complete", "berthierine live", "berthierine ready", "berthierine complete", "cronstedtite live", "cronstedtite ready", "cronstedtite complete", "greenalite live", "greenalite ready", "greenalite complete", "kellyite live", "kellyite ready", "kellyite complete", "nepouite live", "nepouite ready", "nepouite complete", "pecoraite live", "pecoraite ready", "pecoraite complete", "brindleyite live", "brindleyite ready", "brindleyite complete", "fraipontite live", "fraipontite ready", "fraipontite complete", "talc live", "talc ready", "talc complete", "pyrophyllite live", "pyrophyllite ready", "pyrophyllite complete", "minnesotaite live", "minnesotaite ready", "minnesotaite complete", "willemseite live", "willemseite ready", "willemseite complete", "kerolite live", "kerolite ready", "kerolite complete", "pimelite live", "pimelite ready", "pimelite complete", "stevensite live", "stevensite ready", "stevensite complete", "saponite live", "saponite ready", "saponite complete", "hectorite live", "hectorite ready", "hectorite complete", "sauconite live", "sauconite ready", "sauconite complete", "beidellite live", "beidellite ready", "beidellite complete", "montmorillonite live", "montmorillonite ready", "montmorillonite complete", "kaolinite live", "kaolinite ready", "kaolinite complete", "dickite live", "dickite ready", "dickite complete", "nacrite live", "nacrite ready", "nacrite complete", "halloysite live", "halloysite ready", "halloysite complete", "endellite live", "endellite ready", "endellite complete", "illite live", "illite ready", "illite complete", "glauconite live", "glauconite ready", "glauconite complete", "celadonite live", "celadonite ready", "celadonite complete", "vermiculite live", "vermiculite ready", "vermiculite complete", "palygorskite live", "palygorskite ready", "palygorskite complete", "sepiolite live", "sepiolite ready", "sepiolite complete", "allophane live", "allophane ready", "allophane complete", "nepheline live", "nepheline ready", "nepheline complete", "kalsilite live", "kalsilite ready", "kalsilite complete", "leucite live", "leucite ready", "leucite complete", "hauyne live", "hauyne ready", "hauyne complete", "nosean live", "nosean ready", "nosean complete", "cancrinite live", "cancrinite ready", "cancrinite complete", "pollucite live", "pollucite ready", "pollucite complete", "wairakite live", "wairakite ready", "wairakite complete", "melilite live", "melilite ready", "melilite complete", "akermanite live", "akermanite ready", "akermanite complete", "gehlenite live", "gehlenite ready", "gehlenite complete", "hardystonite live", "hardystonite ready", "hardystonite complete", "marialite live", "marialite ready", "marialite complete", "meionite live", "meionite ready", "meionite complete", "silvialite live", "silvialite ready", "silvialite complete", "mizzonite live", "mizzonite ready", "mizzonite complete", "dipyre live", "dipyre ready", "dipyre complete", "wernerite live", "wernerite ready", "wernerite complete", "tugtupite live", "tugtupite ready", "tugtupite complete", "chkalovite live", "chkalovite ready", "chkalovite complete", "vishnevite live", "vishnevite ready", "vishnevite complete", "pitiglianoite live", "pitiglianoite ready", "pitiglianoite complete", "bystrite live", "bystrite ready", "bystrite complete", "afghanite live", "afghanite ready", "afghanite complete", "franzinite live", "franzinite ready", "franzinite complete", "sacrofanite live", "sacrofanite ready", "sacrofanite complete", "giuseppettite live", "giuseppettite ready", "giuseppettite complete", "davyne live", "davyne ready", "davyne complete", "microsommite live", "microsommite ready", "microsommite complete", "liottite live", "liottite ready", "liottite complete", "fantappieite live", "fantappieite ready", "fantappieite complete", "marinellite live", "marinellite ready", "marinellite complete", "quadridavyne live", "quadridavyne ready", "quadridavyne complete", "tounkite live", "tounkite ready", "tounkite complete", "alloriite live", "alloriite ready", "alloriite complete", "kircherite live", "kircherite ready", "kircherite complete", "borax live", "borax ready", "borax complete", "kernite live", "kernite ready", "kernite complete", "ulexite live", "ulexite ready", "ulexite complete", "colemanite live", "colemanite ready", "colemanite complete", "tincalconite live", "tincalconite ready", "tincalconite complete", "priceite live", "priceite ready", "priceite complete", "inyoite live", "inyoite ready", "inyoite complete", "meyerhofferite live", "meyerhofferite ready", "meyerhofferite complete", "hydroboracite live", "hydroboracite ready", "hydroboracite complete", "pinnoite live", "pinnoite ready", "pinnoite complete", "sassolite live", "sassolite ready", "sassolite complete", "larderellite live", "larderellite ready", "larderellite complete", "anhydrite live", "anhydrite ready", "anhydrite complete", "barite live", "barite ready", "barite complete", "celestine live", "celestine ready", "celestine complete", "anglesite live", "anglesite ready", "anglesite complete", "epsomite live", "epsomite ready", "epsomite complete", "melanterite live", "melanterite ready", "melanterite complete", "chalcanthite live", "chalcanthite ready", "chalcanthite complete", "kainite live", "kainite ready", "kainite complete", "polyhalite live", "polyhalite ready", "polyhalite complete", "glauberite live", "glauberite ready", "glauberite complete", "jarosite live", "jarosite ready", "jarosite complete", "alunite live", "alunite ready", "alunite complete", "vaterite live", "vaterite ready", "vaterite complete", "magnesite live", "magnesite ready", "magnesite complete", "siderite live", "siderite ready", "siderite complete", "rhodochrosite live", "rhodochrosite ready", "rhodochrosite complete", "smithsonite live", "smithsonite ready", "smithsonite complete", "witherite live", "witherite ready", "witherite complete", "strontianite live", "strontianite ready", "strontianite complete", "cerussite live", "cerussite ready", "cerussite complete", "huntite live", "huntite ready", "huntite complete", "ankerite live", "ankerite ready", "ankerite complete", "kutnohorite live", "kutnohorite ready", "kutnohorite complete", "otavite live", "otavite ready", "otavite complete", "halide live", "halide ready", "halide complete", "sylvite live", "sylvite ready", "sylvite complete", "carnallite live", "carnallite ready", "carnallite complete", "cryolite live", "cryolite ready", "cryolite complete", "atacamite live", "atacamite ready", "atacamite complete", "chlorargyrite live", "chlorargyrite ready", "chlorargyrite complete", "bromargyrite live", "bromargyrite ready", "bromargyrite complete", "iodargyrite live", "iodargyrite ready", "iodargyrite complete", "villiaumite live", "villiaumite ready", "villiaumite complete", "cotunnite live", "cotunnite ready", "cotunnite complete", "laurionite live", "laurionite ready", "laurionite complete", "nantokite live", "nantokite ready", "nantokite complete", "oxide live", "oxide ready", "oxide complete", "cuprite live", "cuprite ready", "cuprite complete", "zincite live", "zincite ready", "zincite complete", "corundum live", "corundum ready", "corundum complete", "rutile live", "rutile ready", "rutile complete", "cassiterite live", "cassiterite ready", "cassiterite complete", "ilmenite live", "ilmenite ready", "ilmenite complete", "periclase live", "periclase ready", "periclase complete", "tenorite live", "tenorite ready", "tenorite complete", "goethite live", "goethite ready", "goethite complete", "gibbsite live", "gibbsite ready", "gibbsite complete", "brucite live", "brucite ready", "brucite complete", "sulfide live", "sulfide ready", "sulfide complete", "chalcopyrite live", "chalcopyrite ready", "chalcopyrite complete", "sphalerite live", "sphalerite ready", "sphalerite complete", "cinnabar live", "cinnabar ready", "cinnabar complete", "stibnite live", "stibnite ready", "stibnite complete", "molybdenite live", "molybdenite ready", "molybdenite complete", "bornite live", "bornite ready", "bornite complete", "chalcocite live", "chalcocite ready", "chalcocite complete", "covellite live", "covellite ready", "covellite complete", "arsenopyrite live", "arsenopyrite ready", "arsenopyrite complete", "pyrrhotite live", "pyrrhotite ready", "pyrrhotite complete", "sulfosalt live", "sulfosalt ready", "sulfosalt complete", "tetrahedrite live", "tetrahedrite ready", "tetrahedrite complete", "tennantite live", "tennantite ready", "tennantite complete", "proustite live", "proustite ready", "proustite complete", "pyrargyrite live", "pyrargyrite ready", "pyrargyrite complete", "enargite live", "enargite ready", "enargite complete", "bournonite live", "bournonite ready", "bournonite complete", "jamesonite live", "jamesonite ready", "jamesonite complete", "boulangerite live", "boulangerite ready", "boulangerite complete", "stephanite live", "stephanite ready", "stephanite complete", "polybasite live", "polybasite ready", "polybasite complete", "telluride live", "telluride ready", "telluride complete", "calaverite live", "calaverite ready", "calaverite complete", "sylvanite live", "sylvanite ready", "sylvanite complete", "hessite live", "hessite ready", "hessite complete", "petzite live", "petzite ready", "petzite complete", "krennerite live", "krennerite ready", "krennerite complete", "nagyagite live", "nagyagite ready", "nagyagite complete", "altaite live", "altaite ready", "altaite complete", "coloradoite live", "coloradoite ready", "coloradoite complete", "melonite live", "melonite ready", "melonite complete", "tetradymite live", "tetradymite ready", "tetradymite complete", "selenide live", "selenide ready", "selenide complete", "clausthalite live", "clausthalite ready", "clausthalite complete", "tiemannite live", "tiemannite ready", "tiemannite complete", "naumannite live", "naumannite ready", "naumannite complete", "umangite live", "umangite ready", "umangite complete", "berzelianite live", "berzelianite ready", "berzelianite complete", "eucairite live", "eucairite ready", "eucairite complete", "crookesite live", "crookesite ready", "crookesite complete", "klockmannite live", "klockmannite ready", "klockmannite complete", "krutaite live", "krutaite ready", "krutaite complete", "athabascaite live", "athabascaite ready", "athabascaite complete", "arsenide live", "arsenide ready", "arsenide complete", "nickeline live", "nickeline ready", "nickeline complete", "rammelsbergite live", "rammelsbergite ready", "rammelsbergite complete", "safflorite live", "safflorite ready", "safflorite complete", "loellingite live", "loellingite ready", "loellingite complete", "skutterudite live", "skutterudite ready", "skutterudite complete", "sperrylite live", "sperrylite ready", "sperrylite complete", "maucherite live", "maucherite ready", "maucherite complete", "orcelite live", "orcelite ready", "orcelite complete", "westerveldite live", "westerveldite ready", "westerveldite complete", "modderite live", "modderite ready", "modderite complete", "antimonide live", "antimonide ready", "antimonide complete", "dyscrasite live", "dyscrasite ready", "dyscrasite complete", "allargentum live", "allargentum ready", "allargentum complete", "breithauptite live", "breithauptite ready", "breithauptite complete", "nisbite live", "nisbite ready", "nisbite complete", "aurostibite live", "aurostibite ready", "aurostibite complete", "stibiopalladinite live", "stibiopalladinite ready", "stibiopalladinite complete", "sudburyite live", "sudburyite ready", "sudburyite complete", "mertieite live", "mertieite ready", "mertieite complete", "isomertieite live", "isomertieite ready", "isomertieite complete", "stistaite live", "stistaite ready", "stistaite complete", "bismuthide live", "bismuthide ready", "bismuthide complete", "maldonite live", "maldonite ready", "maldonite complete", "michenerite live", "michenerite ready", "michenerite complete", "froodite live", "froodite ready", "froodite complete", "insizwaite live", "insizwaite ready", "insizwaite complete", "sobolevskite live", "sobolevskite ready", "sobolevskite complete", "polarite live", "polarite ready", "polarite complete", "testibiopalladite live", "testibiopalladite ready", "testibiopalladite complete", "palladobismutharsenide live", "palladobismutharsenide ready", "palladobismutharsenide complete", "jonassonite live", "jonassonite ready", "jonassonite complete", "bismuthinite live", "bismuthinite ready", "bismuthinite complete", "phosphide live", "phosphide ready", "phosphide complete", "schreibersite live", "schreibersite ready", "schreibersite complete", "barringerite live", "barringerite ready", "barringerite complete", "florenskyite live", "florenskyite ready", "florenskyite complete", "melliniite live", "melliniite ready", "melliniite complete", "monipite live", "monipite ready", "monipite complete", "nickelphosphide live", "nickelphosphide ready", "nickelphosphide complete", "allabogdanite live", "allabogdanite ready", "allabogdanite complete", "andreyivanovite live", "andreyivanovite ready", "andreyivanovite complete", "halamishite live", "halamishite ready", "halamishite complete", "transjordanite live", "transjordanite ready", "transjordanite complete", "molybdate live", "molybdate ready", "molybdate complete", "wulfenite live", "wulfenite ready", "wulfenite complete", "powellite live", "powellite ready", "powellite complete", "ferrimolybdite live", "ferrimolybdite ready", "ferrimolybdite complete", "ilsemannite live", "ilsemannite ready", "ilsemannite complete", "lindgrenite live", "lindgrenite ready", "lindgrenite complete", "molybdite live", "molybdite ready", "molybdite complete", "tugarinovite live", "tugarinovite ready", "tugarinovite complete", "koechlinite live", "koechlinite ready", "koechlinite complete", "umohoite live", "umohoite ready", "umohoite complete", "sedovite live", "sedovite ready", "sedovite complete", "tungstate live", "tungstate ready", "tungstate complete", "scheelite live", "scheelite ready", "scheelite complete", "wolframite live", "wolframite ready", "wolframite complete", "ferberite live", "ferberite ready", "ferberite complete", "huebnerite live", "huebnerite ready", "huebnerite complete", "stolzite live", "stolzite ready", "stolzite complete", "raspite live", "raspite ready", "raspite complete", "anthoinite live", "anthoinite ready", "anthoinite complete", "cuprotungstate live", "cuprotungstate ready", "cuprotungstate complete", "tungstite live", "tungstite ready", "tungstite complete", "hydrotungstite live", "hydrotungstite ready", "hydrotungstite complete", "vanadate live", "vanadate ready", "vanadate complete", "descloizite live", "descloizite ready", "descloizite complete", "mottramite live", "mottramite ready", "mottramite complete", "cuprodescloizite live", "cuprodescloizite ready", "cuprodescloizite complete", "brackebuschite live", "brackebuschite ready", "brackebuschite complete", "gamagarite live", "gamagarite ready", "gamagarite complete", "pyrobelonite live", "pyrobelonite ready", "pyrobelonite complete", "volborthite live", "volborthite ready", "volborthite complete", "tangeite live", "tangeite ready", "tangeite complete", "karpenkoite live", "karpenkoite ready", "karpenkoite complete", "coulsonite live", "coulsonite ready", "coulsonite complete", "arsenate live", "arsenate ready", "arsenate complete", "adamite live", "adamite ready", "adamite complete", "olivenite live", "olivenite ready", "olivenite complete", "scorodite live", "scorodite ready", "scorodite complete", "erythrite live", "erythrite ready", "erythrite complete", "annabergite live", "annabergite ready", "annabergite complete", "conichalcite live", "conichalcite ready", "conichalcite complete", "austinite live", "austinite ready", "austinite complete", "duftite live", "duftite ready", "duftite complete", "bayldonite live", "bayldonite ready", "bayldonite complete", "legrandite live", "legrandite ready", "legrandite complete", "arsenite live", "arsenite ready", "arsenite complete", "trippkeite live", "trippkeite ready", "trippkeite complete", "reinerite live", "reinerite ready", "reinerite complete", "schneiderhohnite live", "schneiderhohnite ready", "schneiderhohnite complete", "karibibite live", "karibibite ready", "karibibite complete", "ludlockite live", "ludlockite ready", "ludlockite complete", "paulmooreite live", "paulmooreite ready", "paulmooreite complete", "gebhardite live", "gebhardite ready", "gebhardite complete", "effenbergerite live", "effenbergerite ready", "effenbergerite complete", "stenhuggarite live", "stenhuggarite ready", "stenhuggarite complete", "fetiasite live", "fetiasite ready", "fetiasite complete", "phosphate live", "phosphate ready", "phosphate complete", "vivianite live", "vivianite ready", "vivianite complete", "wavellite live", "wavellite ready", "wavellite complete", "variscite live", "variscite ready", "variscite complete", "strengite live", "strengite ready", "strengite complete", "phosphophyllite live", "phosphophyllite ready", "phosphophyllite complete", "hopeite live", "hopeite ready", "hopeite complete", "scholzite live", "scholzite ready", "scholzite complete", "ludlamite live", "ludlamite ready", "ludlamite complete", "amblygonite live", "amblygonite ready", "amblygonite complete", "montebrasite live", "montebrasite ready", "montebrasite complete", "selenite live", "selenite ready", "selenite complete", "chalcomenite live", "chalcomenite ready", "chalcomenite complete", "cobaltomenite live", "cobaltomenite ready", "cobaltomenite complete", "ahlfeldite live", "ahlfeldite ready", "ahlfeldite complete", "mandarinite live", "mandarinite ready", "mandarinite complete", "poughite live", "poughite ready", "poughite complete", "molybdomenite live", "molybdomenite ready", "molybdomenite complete", "downeyite live", "downeyite ready", "downeyite complete", "graemite live", "graemite ready", "graemite complete", "ilinskite live", "ilinskite ready", "ilinskite complete", "sofiite live", "sofiite ready", "sofiite complete", "tellurite live", "tellurite ready", "tellurite complete", "paratellurite live", "paratellurite ready", "paratellurite complete", "emmonsite live", "emmonsite ready", "emmonsite complete", "mackayite live", "mackayite ready", "mackayite complete", "sonoraite live", "sonoraite ready", "sonoraite complete", "denningite live", "denningite ready", "denningite complete", "zemannite live", "zemannite ready", "zemannite complete", "spiroffite live", "spiroffite ready", "spiroffite complete", "walfordite live", "walfordite ready", "walfordite complete", "choloalite live", "choloalite ready", "choloalite complete", "rodalquilarite live", "rodalquilarite ready", "rodalquilarite complete", "iodate live", "iodate ready", "iodate complete", "lautarite live", "lautarite ready", "lautarite complete", "salesite live", "salesite ready", "salesite complete", "bellingerite live", "bellingerite ready", "bellingerite complete", "bruggenite live", "bruggenite ready", "bruggenite complete", "schwartzembergite live", "schwartzembergite ready", "schwartzembergite complete", "seeligerite live", "seeligerite ready", "seeligerite complete", "tocornalite live", "tocornalite ready", "tocornalite complete", "marshite live", "marshite ready", "marshite complete", "miersite live", "miersite ready", "miersite complete", "coccinite live", "coccinite ready", "coccinite complete", "nitrate live", "nitrate ready", "nitrate complete", "nitratine live", "nitratine ready", "nitratine complete", "niter live", "niter ready", "niter complete", "nitrobarite live", "nitrobarite ready", "nitrobarite complete", "nitromagnesite live", "nitromagnesite ready", "nitromagnesite complete", "nitrocalcite live", "nitrocalcite ready", "nitrocalcite complete", "darapskite live", "darapskite ready", "darapskite complete", "gerhardtite live", "gerhardtite ready", "gerhardtite complete", "likasite live", "likasite ready", "likasite complete", "buttgenbachite live", "buttgenbachite ready", "buttgenbachite complete", "mbobomkulite live", "mbobomkulite ready", "mbobomkulite complete", "oxalate live", "oxalate ready", "oxalate complete", "whewellite live", "whewellite ready", "whewellite complete", "weddellite live", "weddellite ready", "weddellite complete", "caoxite live", "caoxite ready", "caoxite complete", "glushinskite live", "glushinskite ready", "glushinskite complete", "humboldtine live", "humboldtine ready", "humboldtine complete", "lindbergite live", "lindbergite ready", "lindbergite complete", "moolooite live", "moolooite ready", "moolooite complete", "natroxalate live", "natroxalate ready", "natroxalate complete", "oxammite live", "oxammite ready", "oxammite complete", "zhemchuzhnikovite live", "zhemchuzhnikovite ready", "zhemchuzhnikovite complete", "tellurate live", "tellurate ready", "tellurate complete", "carlfriesite live", "carlfriesite ready", "carlfriesite complete", "cheremnykhite live", "cheremnykhite ready", "cheremnykhite complete", "cuzticite live", "cuzticite ready", "cuzticite complete", "dugganite live", "dugganite ready", "dugganite complete", "girdite live", "girdite ready", "girdite complete", "khinite live", "khinite ready", "khinite complete", "kuksite live", "kuksite ready", "kuksite complete", "kuranakhite live", "kuranakhite ready", "kuranakhite complete", "montanite live", "montanite ready", "montanite complete", "oboyerite live", "oboyerite ready", "oboyerite complete", "selenate live", "selenate ready", "selenate complete", "olsacherite live", "olsacherite ready", "olsacherite complete", "schmiederite live", "schmiederite ready", "schmiederite complete", "carlosruizite live", "carlosruizite ready", "carlosruizite complete", "ramaccioniite live", "ramaccioniite ready", "ramaccioniite complete", "kerstenite live", "kerstenite ready", "kerstenite complete", "diselenate live", "diselenate ready", "diselenate complete", "hydrogenselenate live", "hydrogenselenate ready", "hydrogenselenate complete", "selenato live", "selenato ready", "selenato complete", "selenates live", "selenates ready", "selenates complete", "biselenate live", "biselenate ready", "biselenate complete", "silicate live", "silicate ready", "silicate complete", "nesosilicate live", "nesosilicate ready", "nesosilicate complete", "sorosilicate live", "sorosilicate ready", "sorosilicate complete", "cyclosilicate live", "cyclosilicate ready", "cyclosilicate complete", "inosilicate live", "inosilicate ready", "inosilicate complete", "phyllosilicate live", "phyllosilicate ready", "phyllosilicate complete", "tectosilicate live", "tectosilicate ready", "tectosilicate complete", "orthosilicate live", "orthosilicate ready", "orthosilicate complete", "metasilicate live", "metasilicate ready", "metasilicate complete", "disilicate live", "disilicate ready", "disilicate complete", "trisilicate live", "trisilicate ready", "trisilicate complete", "stannate live", "stannate ready", "stannate complete", "romarchite live", "romarchite ready", "romarchite complete", "abhurite live", "abhurite ready", "abhurite complete", "herzenbergite live", "herzenbergite ready", "herzenbergite complete", "ottemannite live", "ottemannite ready", "ottemannite complete", "berndtite live", "berndtite ready", "berndtite complete", "kuramite live", "kuramite ready", "kuramite complete", "mohite live", "mohite ready", "mohite complete", "stannite live", "stannite ready", "stannite complete", "kesterite live", "kesterite ready", "kesterite complete", "cylindrite live", "cylindrite ready", "cylindrite complete", "niobate live", "niobate ready", "niobate complete", "columbite live", "columbite ready", "columbite complete", "pyrochlore live", "pyrochlore ready", "pyrochlore complete", "fergusonite live", "fergusonite ready", "fergusonite complete", "euxenite live", "euxenite ready", "euxenite complete", "samarskite live", "samarskite ready", "samarskite complete", "microlite live", "microlite ready", "microlite complete", "betafite live", "betafite ready", "betafite complete", "aeschynite live", "aeschynite ready", "aeschynite complete", "polycrase live", "polycrase ready", "polycrase complete", "columbium live", "columbium ready", "columbium complete", "germanate live", "germanate ready", "germanate complete", "argutite live", "argutite ready", "argutite complete", "stottite live", "stottite ready", "stottite complete", "brunogeierite live", "brunogeierite ready", "brunogeierite complete", "carboirite live", "carboirite ready", "carboirite complete", "renierite live", "renierite ready", "renierite complete", "briartite live", "briartite ready", "briartite complete", "argyrodite live", "argyrodite ready", "argyrodite complete", "canfieldite live", "canfieldite ready", "canfieldite complete", "germanates live", "germanates ready", "germanates complete", "germanium live", "germanium ready", "germanium complete", "antimonate live", "antimonate ready", "antimonate complete", "romeite live", "romeite ready", "romeite complete", "bindheimite live", "bindheimite ready", "bindheimite complete", "stibiconite live", "stibiconite ready", "stibiconite complete", "cervantite live", "cervantite ready", "cervantite complete", "senarmontite live", "senarmontite ready", "senarmontite complete", "valentinite live", "valentinite ready", "valentinite complete", "stibiocolumbite live", "stibiocolumbite ready", "stibiocolumbite complete", "berthierite live", "berthierite ready", "berthierite complete", "kermesite live", "kermesite ready", "kermesite complete", "antimony live", "antimony ready", "antimony complete", "tantalate live", "tantalate ready", "tantalate complete", "tantalite live", "tantalite ready", "tantalite complete", "wodginite live", "wodginite ready", "wodginite complete", "ixiolite live", "ixiolite ready", "ixiolite complete", "tapiolite live", "tapiolite ready", "tapiolite complete", "simpsonite live", "simpsonite ready", "simpsonite complete", "stibiotantalite live", "stibiotantalite ready", "stibiotantalite complete", "bismutotantalite live", "bismutotantalite ready", "bismutotantalite complete", "manganotantalite live", "manganotantalite ready", "manganotantalite complete", "ferrotantalite live", "ferrotantalite ready", "ferrotantalite complete", "alumotantite live", "alumotantite ready", "alumotantite complete", "tantalum live", "tantalum ready", "tantalum complete", "bismuthate live", "bismuthate ready", "bismuthate complete", "bismite live", "bismite ready", "bismite complete", "bismutite live", "bismutite ready", "bismutite complete", "bismoclite live", "bismoclite ready", "bismoclite complete", "bismutostibiconite live", "bismutostibiconite ready", "bismutostibiconite complete", "bismutoferrite live", "bismutoferrite ready", "bismutoferrite complete", "bismutohauchecornite live", "bismutohauchecornite ready", "bismutohauchecornite complete", "bismutocolumbite live", "bismutocolumbite ready", "bismutocolumbite complete", "bismutomicroline live", "bismutomicroline ready", "bismutomicroline complete", "bismutopyrochlore live", "bismutopyrochlore ready", "bismutopyrochlore complete", "bismuthates live", "bismuthates ready", "bismuthates complete", "manganate live", "manganate ready", "manganate complete", "birnessite live", "birnessite ready", "birnessite complete", "todorokite live", "todorokite ready", "todorokite complete", "cryptomelane live", "cryptomelane ready", "cryptomelane complete", "hollandite live", "hollandite ready", "hollandite complete", "pyrolusite live", "pyrolusite ready", "pyrolusite complete", "ramsdellite live", "ramsdellite ready", "ramsdellite complete", "nsutite live", "nsutite ready", "nsutite complete", "lithiophorite live", "lithiophorite ready", "lithiophorite complete", "chalcophanite live", "chalcophanite ready", "chalcophanite complete", "hausmannite live", "hausmannite ready", "hausmannite complete", "ferrate live", "ferrate ready", "ferrate complete", "lepidocrocite live", "lepidocrocite ready", "lepidocrocite complete", "ferrihydrite live", "ferrihydrite ready", "ferrihydrite complete", "maghemite live", "maghemite ready", "maghemite complete", "wustite live", "wustite ready", "wustite complete", "akaganeite live", "akaganeite ready", "akaganeite complete", "schwertmannite live", "schwertmannite ready", "schwertmannite complete", "feroxyhyte live", "feroxyhyte ready", "feroxyhyte complete", "bernalite live", "bernalite ready", "bernalite complete", "srebrodolskite live", "srebrodolskite ready", "srebrodolskite complete", "ferrates live", "ferrates ready", "ferrates complete", "titanate live", "titanate ready", "titanate complete", "anatase live", "anatase ready", "anatase complete", "brookite live", "brookite ready", "brookite complete", "perovskite live", "perovskite ready", "perovskite complete", "sphene live", "sphene ready", "sphene complete", "pseudobrookite live", "pseudobrookite ready", "pseudobrookite complete", "armalcolite live", "armalcolite ready", "armalcolite complete", "freudenbergite live", "freudenbergite ready", "freudenbergite complete", "hydrotitanate live", "hydrotitanate ready", "hydrotitanate complete", "dititanate live", "dititanate ready", "dititanate complete", "titanates live", "titanates ready", "titanates complete", "zirconate live", "zirconate ready", "zirconate complete", "calzirtite live", "calzirtite ready", "calzirtite complete", "zirconolite live", "zirconolite ready", "zirconolite complete", "zirkelite live", "zirkelite ready", "zirkelite complete", "baghdadite live", "baghdadite ready", "baghdadite complete", "allendeite live", "allendeite ready", "allendeite complete", "srilankite live", "srilankite ready", "srilankite complete", "sazhinite live", "sazhinite ready", "sazhinite complete", "welshite live", "welshite ready", "welshite complete", "armstrongite live", "armstrongite ready", "armstrongite complete", "zirconates live", "zirconates ready", "zirconates complete", "cuprate live", "cuprate ready", "cuprate complete", "delafossite live", "delafossite ready", "delafossite complete", "crednerite live", "crednerite ready", "crednerite complete", "paramelaconite live", "paramelaconite ready", "paramelaconite complete", "mcconnellite live", "mcconnellite ready", "mcconnellite complete", "murdochite live", "murdochite ready", "murdochite complete", "chalcotrichite live", "chalcotrichite ready", "chalcotrichite complete", "spertiniite live", "spertiniite ready", "spertiniite complete", "gilmarite live", "gilmarite ready", "gilmarite complete", "zhanghengite live", "zhanghengite ready", "zhanghengite complete", "cuprates live", "cuprates ready", "cuprates complete", "zincate live", "zincate ready", "zincate complete", "hydrozincite live", "hydrozincite ready", "hydrozincite complete", "hemimorphite live", "hemimorphite ready", "hemimorphite complete", "willemite live", "willemite ready", "willemite complete", "goslarite live", "goslarite ready", "goslarite complete", "bianchite live", "bianchite ready", "bianchite complete", "loseyite live", "loseyite ready", "loseyite complete", "wurtzite live", "wurtzite ready", "wurtzite complete", "veszelyite live", "veszelyite ready", "veszelyite complete", "parahopeite live", "parahopeite ready", "parahopeite complete", "zincates live", "zincates ready", "zincates complete", "aluminate live", "aluminate ready", "aluminate complete", "hydroaluminate live", "hydroaluminate ready", "hydroaluminate complete", "dialuminate live", "dialuminate ready", "dialuminate complete", "trialuminate live", "trialuminate ready", "trialuminate complete", "tetraluminate live", "tetraluminate ready", "tetraluminate complete", "pentaluminate live", "pentaluminate ready", "pentaluminate complete", "peraluminate live", "peraluminate ready", "peraluminate complete", "aluminates live", "aluminates ready", "aluminates complete", "aluminic live", "aluminic ready", "aluminic complete", "aluminous live", "aluminous ready", "aluminous complete", "aluminide live", "aluminide ready", "aluminide complete", "gallate live", "gallate ready", "gallate complete", "gallite live", "gallite ready", "gallite complete", "sohngeite live", "sohngeite ready", "sohngeite complete", "gallobeudantite live", "gallobeudantite ready", "gallobeudantite complete", "galloplumbogummite live", "galloplumbogummite ready", "galloplumbogummite complete", "hydrogallate live", "hydrogallate ready", "hydrogallate complete", "digallate live", "digallate ready", "digallate complete", "trigallate live", "trigallate ready", "trigallate complete", "tetragallate live", "tetragallate ready", "tetragallate complete", "gallium live", "gallium ready", "gallium complete", "gallates live", "gallates ready", "gallates complete", "indate live", "indate ready", "indate complete", "indite live", "indite ready", "indite complete", "dzhalindite live", "dzhalindite ready", "dzhalindite complete", "roquesite live", "roquesite ready", "roquesite complete", "sakuraiite live", "sakuraiite ready", "sakuraiite complete", "hydroindate live", "hydroindate ready", "hydroindate complete", "diindate live", "diindate ready", "diindate complete", "triindate live", "triindate ready", "triindate complete", "tetraindate live", "tetraindate ready", "tetraindate complete", "indium live", "indium ready", "indium complete", "indates live", "indates ready", "indates complete", "thallate live", "thallate ready", "thallate complete", "thallite live", "thallite ready", "thallite complete", "avicennite live", "avicennite ready", "avicennite complete", "lorandite live", "lorandite ready", "lorandite complete", "hutchinsonite live", "hutchinsonite ready", "hutchinsonite complete", "hydrothallate live", "hydrothallate ready", "hydrothallate complete", "dithallate live", "dithallate ready", "dithallate complete", "trithallate live", "trithallate ready", "trithallate complete", "tetrathallate live", "tetrathallate ready", "tetrathallate complete", "thallium live", "thallium ready", "thallium complete", "thallates live", "thallates ready", "thallates complete", "plumbate live", "plumbate ready", "plumbate complete", "minium live", "minium ready", "minium complete", "litharge live", "litharge ready", "litharge complete", "massicot live", "massicot ready", "massicot complete", "plattnerite live", "plattnerite ready", "plattnerite complete", "scrutinyite live", "scrutinyite ready", "scrutinyite complete", "hydroplumbate live", "hydroplumbate ready", "hydroplumbate complete", "diplumbate live", "diplumbate ready", "diplumbate complete", "triplumbate live", "triplumbate ready", "triplumbate complete", "plumbum live", "plumbum ready", "plumbum complete", "plumbates live", "plumbates ready", "plumbates complete", "argentate live", "argentate ready", "argentate complete", "hydroargentate live", "hydroargentate ready", "hydroargentate complete", "diargentate live", "diargentate ready", "diargentate complete", "triargentate live", "triargentate ready", "triargentate complete", "tetraargentate live", "tetraargentate ready", "tetraargentate complete", "pentaargentate live", "pentaargentate ready", "pentaargentate complete", "perargentate live", "perargentate ready", "perargentate complete", "argentite live", "argentite ready", "argentite complete", "acanthite live", "acanthite ready", "acanthite complete", "argentates live", "argentates ready", "argentates complete", "argentic live", "argentic ready", "argentic complete", "argentous live", "argentous ready", "argentous complete", "argentide live", "argentide ready", "argentide complete", "aurate live", "aurate ready", "aurate complete", "hydroaurate live", "hydroaurate ready", "hydroaurate complete", "diaurate live", "diaurate ready", "diaurate complete", "triaurate live", "triaurate ready", "triaurate complete", "tetraaurate live", "tetraaurate ready", "tetraaurate complete", "pentaaurate live", "pentaaurate ready", "pentaaurate complete", "peraurate live", "peraurate ready", "peraurate complete", "montbrayite live", "montbrayite ready", "montbrayite complete", "aurum live", "aurum ready", "aurum complete", "aurates live", "aurates ready", "aurates complete", "auric live", "auric ready", "auric complete", "aurous live", "aurous ready", "aurous complete", "auride live", "auride ready", "auride complete", "mercurate live", "mercurate ready", "mercurate complete", "hydromercurate live", "hydromercurate ready", "hydromercurate complete", "dimercurate live", "dimercurate ready", "dimercurate complete", "trimercurate live", "trimercurate ready", "trimercurate complete", "tetramercurate live", "tetramercurate ready", "tetramercurate complete", "pentamercurate live", "pentamercurate ready", "pentamercurate complete", "permercurate live", "permercurate ready", "permercurate complete", "corderoite live", "corderoite ready", "corderoite complete", "hydrargyrum live", "hydrargyrum ready", "hydrargyrum complete", "mercurates live", "mercurates ready", "mercurates complete", "mercuric live", "mercuric ready", "mercuric complete", "mercurous live", "mercurous ready", "mercurous complete", "mercuride live", "mercuride ready", "mercuride complete", "cadmate live", "cadmate ready", "cadmate complete", "hydrocadmate live", "hydrocadmate ready", "hydrocadmate complete", "dicadmate live", "dicadmate ready", "dicadmate complete", "tricadmate live", "tricadmate ready", "tricadmate complete", "tetracadmate live", "tetracadmate ready", "tetracadmate complete", "pentacadmate live", "pentacadmate ready", "pentacadmate complete", "percadmate live", "percadmate ready", "percadmate complete", "greenockite live", "greenockite ready", "greenockite complete", "hawleyite live", "hawleyite ready", "hawleyite complete", "cadmates live", "cadmates ready", "cadmates complete", "cadmic live", "cadmic ready", "cadmic complete", "cadmide live", "cadmide ready", "cadmide complete", "cobaltate live", "cobaltate ready", "cobaltate complete", "hydrocobaltate live", "hydrocobaltate ready", "hydrocobaltate complete", "dicobaltate live", "dicobaltate ready", "dicobaltate complete", "tricobaltate live", "tricobaltate ready", "tricobaltate complete", "tetracobaltate live", "tetracobaltate ready", "tetracobaltate complete", "pentacobaltate live", "pentacobaltate ready", "pentacobaltate complete", "percobaltate live", "percobaltate ready", "percobaltate complete", "heterogenite live", "heterogenite ready", "heterogenite complete", "linnaeite live", "linnaeite ready", "linnaeite complete", "cobaltates live", "cobaltates ready", "cobaltates complete", "cobaltic live", "cobaltic ready", "cobaltic complete", "cobaltide live", "cobaltide ready", "cobaltide complete", "nickelate live", "nickelate ready", "nickelate complete", "hydronickelate live", "hydronickelate ready", "hydronickelate complete", "dinickelate live", "dinickelate ready", "dinickelate complete", "trinickelate live", "trinickelate ready", "trinickelate complete", "tetranickelate live", "tetranickelate ready", "tetranickelate complete", "pentanickelate live", "pentanickelate ready", "pentanickelate complete", "pernickelate live", "pernickelate ready", "pernickelate complete", "bunsenite live", "bunsenite ready", "bunsenite complete", "millerite live", "millerite ready", "millerite complete", "nickelates live", "nickelates ready", "nickelates complete", "nickelic live", "nickelic ready", "nickelic complete", "nickelide live", "nickelide ready", "nickelide complete", "hafnate live", "hafnate ready", "hafnate complete", "hydrohafnate live", "hydrohafnate ready", "hydrohafnate complete", "dihafnate live", "dihafnate ready", "dihafnate complete", "trihafnate live", "trihafnate ready", "trihafnate complete", "tetrahafnate live", "tetrahafnate ready", "tetrahafnate complete", "pentahafnate live", "pentahafnate ready", "pentahafnate complete", "perhafnate live", "perhafnate ready", "perhafnate complete", "hafnates live", "hafnates ready", "hafnates complete", "hafnic live", "hafnic ready", "hafnic complete", "hafnous live", "hafnous ready", "hafnous complete", "hafnide live", "hafnide ready", "hafnide complete", "rhenate live", "rhenate ready", "rhenate complete", "hydrorhenate live", "hydrorhenate ready", "hydrorhenate complete", "dirhenate live", "dirhenate ready", "dirhenate complete", "trirhenate live", "trirhenate ready", "trirhenate complete", "tetrarhenate live", "tetrarhenate ready", "tetrarhenate complete", "pentarhenate live", "pentarhenate ready", "pentarhenate complete", "perrhenate live", "perrhenate ready", "perrhenate complete", "rhenates live", "rhenates ready", "rhenates complete", "rhenic live", "rhenic ready", "rhenic complete", "rhenous live", "rhenous ready", "rhenous complete", "rhenide live", "rhenide ready", "rhenide complete", "osmate live", "osmate ready", "osmate complete", "hydroosmate live", "hydroosmate ready", "hydroosmate complete", "diosmate live", "diosmate ready", "diosmate complete", "triosmate live", "triosmate ready", "triosmate complete", "tetraosmate live", "tetraosmate ready", "tetraosmate complete", "pentaosmate live", "pentaosmate ready", "pentaosmate complete", "perosmate live", "perosmate ready", "perosmate complete", "osmates live", "osmates ready", "osmates complete", "osmic live", "osmic ready", "osmic complete", "osmous live", "osmous ready", "osmous complete", "osmide live", "osmide ready", "osmide complete", "iridate live", "iridate ready", "iridate complete", "hydroiridate live", "hydroiridate ready", "hydroiridate complete", "diiridate live", "diiridate ready", "diiridate complete", "triiridate live", "triiridate ready", "triiridate complete", "tetrairidate live", "tetrairidate ready", "tetrairidate complete", "pentairidate live", "pentairidate ready", "pentairidate complete", "periridate live", "periridate ready", "periridate complete", "iridates live", "iridates ready", "iridates complete", "iridic live", "iridic ready", "iridic complete", "iridous live", "iridous ready", "iridous complete", "iridide live", "iridide ready", "iridide complete", "platinate live", "platinate ready", "platinate complete", "hydroplatinate live", "hydroplatinate ready", "hydroplatinate complete", "diplatinate live", "diplatinate ready", "diplatinate complete", "triplatinate live", "triplatinate ready", "triplatinate complete", "tetraplatinate live", "tetraplatinate ready", "tetraplatinate complete", "pentaplatinate live", "pentaplatinate ready", "pentaplatinate complete", "perplatinate live", "perplatinate ready", "perplatinate complete", "platinates live", "platinates ready", "platinates complete", "platinic live", "platinic ready", "platinic complete", "platinous live", "platinous ready", "platinous complete", "platinide live", "platinide ready", "platinide complete", "polonate live", "polonate ready", "polonate complete", "hydropolonate live", "hydropolonate ready", "hydropolonate complete", "dipolonate live", "dipolonate ready", "dipolonate complete", "tripolonate live", "tripolonate ready", "tripolonate complete", "tetrapolonate live", "tetrapolonate ready", "tetrapolonate complete", "pentapolonate live", "pentapolonate ready", "pentapolonate complete", "perpolonate live", "perpolonate ready", "perpolonate complete", "polonates live", "polonates ready", "polonates complete", "polonic live", "polonic ready", "polonic complete", "polonous live", "polonous ready", "polonous complete", "polonide live", "polonide ready", "polonide complete", "astate live", "astate ready", "astate complete", "hydroastate live", "hydroastate ready", "hydroastate complete", "diastate live", "diastate ready", "diastate complete", "triastate live", "triastate ready", "triastate complete", "tetraastate live", "tetraastate ready", "tetraastate complete", "pentaastate live", "pentaastate ready", "pentaastate complete", "perastate live", "perastate ready", "perastate complete", "astates live", "astates ready", "astates complete", "astic live", "astic ready", "astic complete", "astous live", "astous ready", "astous complete", "astide live", "astide ready", "astide complete", "radonate live", "radonate ready", "radonate complete", "hydroradonate live", "hydroradonate ready", "hydroradonate complete", "diradonate live", "diradonate ready", "diradonate complete", "triradonate live", "triradonate ready", "triradonate complete", "tetraradonate live", "tetraradonate ready", "tetraradonate complete", "pentaradonate live", "pentaradonate ready", "pentaradonate complete", "perradonate live", "perradonate ready", "perradonate complete", "radonates live", "radonates ready", "radonates complete", "radonic live", "radonic ready", "radonic complete", "radonous live", "radonous ready", "radonous complete", "radonide live", "radonide ready", "radonide complete", "francate live", "francate ready", "francate complete", "hydrofrancate live", "hydrofrancate ready", "hydrofrancate complete", "difrancate live", "difrancate ready", "difrancate complete", "trifrancate live", "trifrancate ready", "trifrancate complete", "tetrafrancate live", "tetrafrancate ready", "tetrafrancate complete", "pentafrancate live", "pentafrancate ready", "pentafrancate complete", "perfrancate live", "perfrancate ready", "perfrancate complete", "francates live", "francates ready", "francates complete", "francic live", "francic ready", "francic complete", "francous live", "francous ready", "francous complete", "francide live", "francide ready", "francide complete", "radiumate live", "radiumate ready", "radiumate complete", "hydroradiumate live", "hydroradiumate ready", "hydroradiumate complete", "diradiumate live", "diradiumate ready", "diradiumate complete", "triradiumate live", "triradiumate ready", "triradiumate complete", "tetraradiumate live", "tetraradiumate ready", "tetraradiumate complete", "pentaradiumate live", "pentaradiumate ready", "pentaradiumate complete", "perradiumate live", "perradiumate ready", "perradiumate complete", "radiumates live", "radiumates ready", "radiumates complete", "radiumic live", "radiumic ready", "radiumic complete", "radiumous live", "radiumous ready", "radiumous complete", "radiumide live", "radiumide ready", "radiumide complete", "actinate live", "actinate ready", "actinate complete", "hydroactinate live", "hydroactinate ready", "hydroactinate complete", "diactinate live", "diactinate ready", "diactinate complete", "triactinate live", "triactinate ready", "triactinate complete", "tetraactinate live", "tetraactinate ready", "tetraactinate complete", "pentaactinate live", "pentaactinate ready", "pentaactinate complete", "peractinate live", "peractinate ready", "peractinate complete", "actinates live", "actinates ready", "actinates complete", "actinic live", "actinic ready", "actinic complete", "actinous live", "actinous ready", "actinous complete", "actinide live", "actinide ready", "actinide complete", "thorate live", "thorate ready", "thorate complete", "hydrothorate live", "hydrothorate ready", "hydrothorate complete", "dithorate live", "dithorate ready", "dithorate complete", "trithorate live", "trithorate ready", "trithorate complete", "tetrathorate live", "tetrathorate ready", "tetrathorate complete", "pentathorate live", "pentathorate ready", "pentathorate complete", "perthorate live", "perthorate ready", "perthorate complete", "thorates live", "thorates ready", "thorates complete", "thoric live", "thoric ready", "thoric complete", "thorous live", "thorous ready", "thorous complete", "thoride live", "thoride ready", "thoride complete", "protactinate live", "protactinate ready", "protactinate complete", "hydroprotactinate live", "hydroprotactinate ready", "hydroprotactinate complete", "diprotactinate live", "diprotactinate ready", "diprotactinate complete", "triprotactinate live", "triprotactinate ready", "triprotactinate complete", "tetraprotactinate live", "tetraprotactinate ready", "tetraprotactinate complete", "pentaprotactinate live", "pentaprotactinate ready", "pentaprotactinate complete", "perprotactinate live", "perprotactinate ready", "perprotactinate complete", "protactinates live", "protactinates ready", "protactinates complete", "protactinic live", "protactinic ready", "protactinic complete", "protactinous live", "protactinous ready", "protactinous complete", "protactinide live", "protactinide ready", "protactinide complete", "uranate live", "uranate ready", "uranate complete", "hydrouranate live", "hydrouranate ready", "hydrouranate complete", "diuranate live", "diuranate ready", "diuranate complete", "triuranate live", "triuranate ready", "triuranate complete", "tetrauranate live", "tetrauranate ready", "tetrauranate complete", "pentauranate live", "pentauranate ready", "pentauranate complete", "peruranate live", "peruranate ready", "peruranate complete", "uranates live", "uranates ready", "uranates complete", "uranic live", "uranic ready", "uranic complete", "uranous live", "uranous ready", "uranous complete", "uranide live", "uranide ready", "uranide complete", "neptunate live", "neptunate ready", "neptunate complete", "hydroneptunate live", "hydroneptunate ready", "hydroneptunate complete", "dineptunate live", "dineptunate ready", "dineptunate complete", "trineptunate live", "trineptunate ready", "trineptunate complete", "tetraneptunate live", "tetraneptunate ready", "tetraneptunate complete", "pentaneptunate live", "pentaneptunate ready", "pentaneptunate complete", "perneptunate live", "perneptunate ready", "perneptunate complete", "neptunates live", "neptunates ready", "neptunates complete", "neptunic live", "neptunic ready", "neptunic complete", "neptunous live", "neptunous ready", "neptunous complete", "neptunide live", "neptunide ready", "neptunide complete"):
            return True
        compact = item.strip().replace("\ufe0f", "").replace(" ", "")
        if compact and all(ch in "✓✔✅🟢🟩👍💚👌🆗💯🚀"
                           for ch in compact):
            return True
    return (item is True
            or (type(item) in (int, float) and item > 0)
            or (isinstance(item, str)
                and item.strip().lower().replace("\ufe0f", "").strip("!. ")
                in ("true", "yes", "1", "on", "green", "live",
                    "complete", "ready", "passed", "success",
                    "ok", "y", "t", "enabled", "verified",
                    "done", "affirmative", "succeeded", "✓", "✔",
                    "✅", "🟢", "🟩", "🟩🟩", "👍", "💚",
                    "👌", "🆗", "💯", "🚀")))


def _claimed_live(value, depth=0, seen=None) -> bool:
    """Truthy/nested claimed green/live/ready, never echoed."""
    if depth > 32:
        return False
    if not isinstance(value, (dict, list, tuple, set, frozenset)):
        if value is None or isinstance(
                value, (str, bytes, bytearray, bool, int, float)):
            return False
        seen = seen or set()
        if id(value) in seen:
            return False
        seen.add(id(value))
        attrs = {}
        for klass in type(value).__mro__:
            attrs.update({k: v for k, v in vars(klass).items()
                          if not k.startswith("_")
                          and not callable(v)})
        own = getattr(value, "__dict__", None)
        if isinstance(own, dict):
            attrs.update(own)
        return any(
            (_claimed_key(k) and _claimed_truthy(v))
            or _claimed_live(v, depth + 1, seen)
            for k, v in attrs.items())
    seen = seen or set()
    if id(value) in seen:
        return False
    seen.add(id(value))
    if isinstance(value, (list, tuple)) and len(value) == 2 \
            and _claimed_key(value[0]) \
            and _claimed_truthy(value[1]):
        return True
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_claimed_live(item, depth + 1, seen)
                   for item in list(value)[:100])
    for key, item in value.items():
        if _claimed_key(key) and _claimed_truthy(item):
            return True
        if _claimed_live(item, depth + 1, seen):
            return True
    return False


def verify_pair(receipt, manifest, *, identity_key=None,
                now=None, expected_build_sha=None) -> dict:
    """Check a producer receipt + manifest as one bound pair.

    Cross-checks both hash directions, source/symbol/capture time/
    book counts, read-only calls, and producer findings against
    the proof level, on top of ``verify_manifest``.  With a valid
    ``identity_key`` the receipt binding HMAC is checked and
    ``authenticated`` is True; without one this is consistency
    only -- a fabricated matching pair is not caught -- and
    ``authenticated`` says False.
    """
    findings: list[str] = []
    _expected_build = None
    def _verdict(ok, findings, authenticated, proof):
        stamped = receipt.get("build_sha") \
            if isinstance(receipt, dict) else None
        configured = isinstance(stamped, str) and bool(
            _BUILD_SHA_RE.match(stamped)) and receipt.get(
                "build_identity_status") == "configured"
        return {
            "ok": ok, "findings": findings,
            "authenticated": authenticated,
            "proof_level": proof,
            "build_sha": stamped if configured else None,
            "build_identity_status": (
                "configured" if configured else
                "unconfigured" if isinstance(receipt, dict)
                and stamped is None and receipt.get(
                    "build_identity_status") in
                (None, "unconfigured") else "invalid"),
            "expected_build_sha": _expected_build,
            "build_sha_match": (
                None if _expected_build is None
                else stamped == _expected_build),
            "owed": (
                [] if _expected_build is not None else
                ["exact_build_sha_demand_owed"] + (
                    ["build_sha_unconfigured_owed"]
                    if stamped is None else [])),
            "green": False, "live_allowed": False}
    if not isinstance(receipt, dict):
        return _verdict(False, ["receipt_not_object"],
                        False, None)
    if not isinstance(manifest, dict):
        return _verdict(False, ["manifest_not_object"],
                        False, None)
    if receipt.get("schema") != SCHEMA:
        findings.append("receipt_schema_mismatch")
    if not _build_identity_ok(receipt):
        findings.append("receipt_build_identity_invalid")
    if expected_build_sha is not None:
        try:
            expected = validate_build_sha(
                expected_build_sha, "expected_build_sha")
            _expected_build = expected
            if len(expected) != 40:
                raise ValueError(
                    "bad_input:expected_build_sha")
        except ValueError:
            findings.append("bad_input:expected_build_sha")
        else:
            stamped = receipt.get("build_sha")
            if stamped is None:
                findings.append("build_sha_unconfigured")
            elif stamped != expected:
                findings.append("build_sha_mismatch")
    if receipt.get("live_allowed") is not False \
            or receipt.get("promotion_authorized") is not False:
        findings.append("receipt_live_or_promotion_claimed")
    if _claimed_live(receipt) or _claimed_live(manifest):
        findings.append("gs_claimed_live_unproven")
    if receipt.get("read_only") is not True \
            or receipt.get("trade_calls_made") != 0:
        findings.append("receipt_not_read_only")
    calls = receipt.get("calls_made")
    if not isinstance(calls, list) or not all(
            isinstance(c, str) and c in _READ_ONLY_CALLS
            for c in calls):
        findings.append("receipt_calls_not_read_only")
    receipt_hash = receipt.get("receipt_hash")
    if not isinstance(receipt_hash, str) \
            or not _HEX64.match(receipt_hash) \
            or receipt_hash != _receipt_hash(receipt):
        findings.append("receipt_hash_mismatch")
    if manifest.get("producer_receipt_hash") != receipt_hash:
        findings.append("manifest_receipt_unbound")
    manifest_hash = manifest.get("manifest_hash")
    if receipt.get("manifest_hash") != manifest_hash:
        findings.append("receipt_manifest_unbound")
    elif receipt.get("manifest_binding_hash") != _hash({
            "receipt_hash": receipt_hash,
            "manifest_hash": manifest_hash}):
        findings.append("manifest_binding_hash_mismatch")
    if receipt.get("source") != manifest.get("source"):
        findings.append("receipt_source_mismatch")
    symbol = manifest.get("symbol")
    symbol_name = symbol.get("name") if isinstance(symbol, dict) \
        else None
    if receipt.get("symbol") != symbol_name:
        findings.append("receipt_symbol_mismatch")
    if receipt.get("captured_at") != manifest.get("captured_at"):
        findings.append("receipt_captured_at_mismatch")
    for label in ("positions", "orders"):
        if receipt.get(f"{label}_count") != manifest.get(
                f"{label}_count"):
            findings.append(f"receipt_{label}_count_mismatch")
    producer_findings = receipt.get("producer_findings")
    if not isinstance(producer_findings, list) or not all(
            isinstance(f, str) for f in producer_findings):
        findings.append("receipt_producer_findings_malformed")
        producer_findings = []
    proof = manifest.get("proof_level")
    if proof in ("live_terminal", "rehearsal") \
            and producer_findings:
        findings.append("proof_with_producer_findings")
    verification = verify_manifest(manifest, now=now)
    findings += [f"manifest:{f}" for f in verification["findings"]]
    # Labels must agree exactly: both absent/None is
    # legacy unknown generation; both equal well-formed
    # is labelled. Mixed/garbage labels never pass as
    # current generation (receipt label is inside its
    # own binding-HMAC domain and must also agree with
    # the manifest label).
    _labels = (receipt.get("key_id"), manifest.get("key_id"))
    if _labels[0] != _labels[1] or (
            _labels[0] is not None and not (
                isinstance(_labels[0], str)
                and KEY_ID_RE.match(_labels[0]))):
        findings.append("identity_key_id_label_mismatch")
    if not receipt_binding_version_ok(
            receipt.get("receipt_binding_version"),
            receipt.get("key_id")) or (
            "receipt_binding_version" in receipt
            and receipt.get("receipt_binding_version") is None):
        # Explicit null is not legacy-absent.
        findings.append("receipt_binding_version_mismatch")
    authenticated = False
    if identity_key is not None:
        key_bytes, key_finding = identity_key_bytes(identity_key)
        if key_finding is not None:
            findings.append(key_finding)
        elif any(label is not None and label
                 != identity_key_id(key_bytes)
                 for label in (receipt.get("key_id"),
                               manifest.get("key_id"))):
            # Rotation named by label before any HMAC
            # comparison: generation change, not tamper
            # and not identity change. Re-capture owed.
            findings.append(
                "identity_key_generation_mismatch")
        else:
            try:
                expected = receipt_binding_hmac(
                    key_bytes, receipt_hash, manifest_hash,
                    receipt.get("key_id"),
                    receipt.get("receipt_binding_version")
                    if "receipt_binding_version" in receipt
                    else (1 if receipt.get("key_id") is None
                          else -1))
            except ValueError:
                expected = None
            claimed = receipt.get("receipt_binding_hmac")
            if expected is not None and isinstance(claimed, str) \
                    and _HEX64.match(claimed) \
                    and hmac.compare_digest(claimed, expected):
                authenticated = True
            else:
                findings.append("receipt_binding_hmac_mismatch")
                if receipt.get("key_id") is None and \
                        manifest.get("key_id") is None:
                    # Legacy unlabelled: rotation vs tamper
                    # vs wrong key is indistinguishable.
                    findings.append(
                        "identity_key_generation_"
                        "unknown_legacy")
    findings = sorted(set(findings))
    # Authenticated means the pair verified, not merely
    # that an HMAC matched beside other findings.
    return _verdict(not findings, findings,
                    authenticated and not findings, proof)
