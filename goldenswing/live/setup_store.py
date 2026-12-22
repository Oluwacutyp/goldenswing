"""SQLite-backed setup identity and atomic trigger claims.

The database is a shared state file for processes on the same EC2 host. It
uses SQLite transactions and a UNIQUE setup_id; in-memory caches are never the
source of truth. A claimed trigger is not automatically released on timeout:
callers must reconcile broker state first, or a crash after order submission
could cause a duplicate order.

Order11c: every write and every restored row is validated
fail-closed.  Identity/direction/timestamps are exact (never
str()/int() coerced), encoded duplicate identities refuse,
incoherent geometry/times refuse, secret dress is redacted
before it persists, a divergent re-arm or event replay under a
used id is named corruption (never an idempotent no-op), and a
restored synonym-status / corrupt-payload row raises instead
of hiding from ``active()``.
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import stat
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..state_io import loads_state_json
from .preflight import _canon, _key_canon, _redact, _respelled_keys


class SetupStoreError(RuntimeError):
    """Setup state cannot be safely read or changed."""


_STATUSES = frozenset({
    "armed", "touched", "claimed", "invalidated", "blocked",
    "order_reconciled"})
_CORE_KEYS = ("setup_id", "symbol", "strategy", "direction",
              "formation_ts", "armed_ts", "expires_at", "level",
              "zone_low", "zone_high", "stop", "structure_ts",
              "context_direction", "atr_m5", "description",
              "parent_setup_id", "zone", "cost_viability",
              "target_hierarchy", "updated_at")

_NUMBER_WORDS = {
    "zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3,
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90}


def _plain_number_canon(text: str) -> str:
    """Identity with plain-English numbers folded (order12c:
    "hs-one" and "hs-1" armed twice; "fill one"/"fill 1"
    adopted twice).  Whole tokens only — registry names
    carrying "one" as a substring never fold."""
    tokens = re.findall(r"[a-z]+|[0-9]+", text)
    out, i = [], 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in _NUMBER_WORDS:
            value = _NUMBER_WORDS[tok]
            if value >= 20 and i + 1 < len(tokens) \
                    and _NUMBER_WORDS.get(tokens[i + 1], 99) < 10:
                value += _NUMBER_WORDS[tokens[i + 1]]
                i += 1
            out.append(str(value))
        elif tok.isdigit():
            out.append(str(int(tok)))
        else:
            out.append(tok)
        i += 1
    return "".join(out)

_HONEST_KEYS = frozenset({
    "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "pinbar"})
_STRONG_SECRET_PARTS = (
    "password", "passwd", "passphrase", "apikey",
    "accesstoken", "authtoken", "bottoken", "privatekey",
    "authorization", "credential", "secret", "cookie",
    "sessionid", "chatid", "ownerid", "mirrorid",
    "accountid")
_WEAK_SECRET_SEGMENTS = frozenset({
    "pwd", "auth", "bearer", "token", "session", "passwd"})


def _is_secret_key(key: str) -> bool:
    """Secret key dress without eating honest names
    (order12c: pass_phrase/pwd/auth/bearer persisted
    verbatim while token_count/fencing_token/session_*
    registry names were redacted/dropped)."""
    canon = re.sub(r"[^a-z0-9]", "", key.lower())
    if canon in _HONEST_KEYS:
        return False
    segments = [s for s in re.split(
        r"[^a-z0-9]+|(?<=[a-z])(?=[A-Z])", key) if s]
    segments = [s.lower() for s in segments]
    if segments and segments[0] == "session" and not (
            set(segments[1:]) & _WEAK_SECRET_SEGMENTS
            or any(part in canon
                   for part in _STRONG_SECRET_PARTS)):
        return False  # session_london / session_range names
    if any(part in canon for part in _STRONG_SECRET_PARTS):
        return True
    if canon in _WEAK_SECRET_SEGMENTS:
        return True
    if set(segments) & _WEAK_SECRET_SEGMENTS:
        return True
    return canon.startswith(("pwd", "bearer")) or canon.endswith(
        ("token", "secret", "password", "passwd", "cookie"))


_HONEST_PHRASES = re.compile(
    r"(?i)\b(token count|fencing token|pin bar|sweep index|"
    r"planned targets|session (?:london|new york|asia|"
    r"tokyo|open|range|drive|scope|opening))\b")


def _protect_honest(text, redact):
    """Redact secret dress, keep honest bigrams (order12c:
    "token count 5" / "session london" read as credentials)."""
    if "\ue000" in text:
        return redact(text)
    held = []

    def _hold(m):
        held.append(m.group(0))
        return f"\ue000{len(held) - 1}\ue001"

    out = redact(_HONEST_PHRASES.sub(_hold, text))
    for i, phrase in enumerate(held):
        out = out.replace(f"\ue000{i}\ue001", phrase)
    return out


def _identity_canon(value: str) -> str:
    return _plain_number_canon(_canon(value))


def _redact_honest(value: str) -> str:
    return _protect_honest(value, _redact)


def _clean_identity(value, what="setup_id") -> str:
    if type(value) is not str or not value \
            or value != value.strip() or len(value) > 128 \
            or any(unicodedata.category(c) in ("Cc", "Cf")
                   for c in value) \
            or _redact_honest(value) != value:
        raise ValueError(f"{what} is not an identity")
    return value


def _clean_name(value, what) -> str:
    if type(value) is not str or not value \
            or value != value.strip() or len(value) > 64 \
            or any(unicodedata.category(c) in ("Cc", "Cf")
                   for c in value) \
            or _redact_honest(value) != value:
        raise ValueError(f"{what} is not a name")
    return value


def _parse_ts(value, what="timestamp") -> datetime:
    if hasattr(value, "to_pydatetime"):
        try:
            value = value.to_pydatetime()
        except Exception as exc:  # corrupt time
            raise ValueError(f"{what} is corrupt") from exc
    if isinstance(value, datetime):
        dt = value
    elif type(value) is str and value.strip() \
            and _redact_honest(value) == value:
        try:
            dt = datetime.fromisoformat(
                value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{what} is corrupt") from exc
    else:
        raise ValueError(f"{what} is corrupt")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _scrub(value, depth=0, budget=None):
    """Plain-data copy with secret dress redacted (order11c).

    Non-finite/huge/deep/hostile payloads refuse; secret keys
    and secret-shaped string values never persist verbatim."""
    if budget is None:
        budget = [10000]
    budget[0] -= 1
    if budget[0] < 0 or depth > 12:
        raise ValueError("payload is too deep or too large")
    if value is None or type(value) is bool:
        return value
    if isinstance(value, int) and type(value) is not bool:
        # Plain int stored: numpy/Decimal-dress scalars from
        # the live builders convert once, here, never via
        # default=str into a string fact (order11c).
        value = int(value)
        if abs(value) > 10 ** 15:
            raise ValueError("payload integer is foreign-scale")
        return value
    if isinstance(value, float):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("payload number is not finite")
        return value
    if type(value) is str:
        if len(value) > 10000:
            raise ValueError("payload string is oversized")
        return _redact_honest(value)
    if isinstance(value, datetime):
        return _parse_ts(value).isoformat()
    if type(value) in (list, tuple):
        if len(value) > 1000:
            raise ValueError("payload list is oversized")
        return [_scrub(v, depth + 1, budget) for v in value]
    if type(value) is dict:
        if len(value) > 1000:
            raise ValueError("payload mapping is oversized")
        out = {}
        seen = set()
        for key, item in value.items():
            if type(key) is not str or not key or len(key) > 128:
                raise ValueError("payload key is corrupt")
            canon = _key_canon(key)
            if canon in seen:
                raise ValueError(
                    "payload has respelled duplicate keys")
            seen.add(canon)
            if _is_secret_key(key):
                out[key] = "<redacted>"
            else:
                out[key] = _scrub(item, depth + 1, budget)
        return out
    raise ValueError(
        f"payload value is not plain data: {type(value).__name__}")


def _price(value, what) -> float:
    if type(value) not in (int, float) \
            or not math.isfinite(float(value)) \
            or not 1e-4 <= float(value) <= 1e7:
        raise ValueError(f"{what} is not a price")
    return float(value)


_TERMINAL_WORDS = frozenset({
    "filled", "invalidated", "blocked", "order_reconciled",
    "rejected", "expired", "cancelled", "canceled", "closed",
    "claimed", "touched"})


def _nested_status_refusal(setup: dict) -> None:
    """A nested/synonym terminal status must not resurrect
    as armed (order12c: payload status/stage/state=filled,
    zone.state=filled and setup.status=filled all hid
    behind an armed row in active()).  The honest zone
    object carries state="armed"; anything terminal — or a
    top-level status disagreeing with armed — refuses."""
    for key in ("status", "stage", "state"):
        value = setup.get(key)
        if value is not None and not (
                type(value) is str
                and value.strip().lower() == "armed"):
            raise ValueError(
                f"setup {key} disagrees with an armed setup")
    zone = setup.get("zone")
    if type(zone) is dict:
        for key in ("status", "stage", "state"):
            value = zone.get(key)
            if value is not None and not (
                    type(value) is str
                    and value.strip().lower() == "armed"):
                raise ValueError(
                    "setup zone state disagrees with armed")
    nested = setup.get("setup")
    if type(nested) is dict:
        _nested_status_refusal(nested)


def _validate_geometry(setup: dict, direction: int) -> None:
    level = stop = None
    if setup.get("level") is not None:
        level = _price(setup["level"], "level")
    if setup.get("stop") is not None:
        stop = _price(setup["stop"], "stop")
    zlo = zhi = None
    if setup.get("zone_low") is not None:
        zlo = _price(setup["zone_low"], "zone_low")
    if setup.get("zone_high") is not None:
        zhi = _price(setup["zone_high"], "zone_high")
    if (zlo is None) != (zhi is None) or (
            zlo is not None and zlo > zhi):
        raise ValueError("setup zone is incoherent")
    if level is not None and zlo is not None and not (
            zlo - 1e-9 <= level <= zhi + 1e-9):
        raise ValueError("setup level is outside its zone")
    if level is not None and stop is not None and (
            (level - stop) * direction <= 0
            or not 0.2 <= stop / level <= 5.0):
        raise ValueError(
            "setup stop is wrong-side or foreign-scale")
    if setup.get("atr_m5") is not None:
        atr = setup["atr_m5"]
        if type(atr) not in (int, float) \
                or not math.isfinite(float(atr)) \
                or not 0 <= float(atr) <= 1e7:
            raise ValueError("setup atr_m5 is corrupt")
    if setup.get("context_direction") is not None and (
            type(setup["context_direction"]) is not int
            or setup["context_direction"] not in (1, -1)):
        raise ValueError("setup context_direction is corrupt")
    zone = setup.get("zone")
    if zone is not None:
        if type(zone) is not dict:
            raise ValueError("setup zone object is corrupt")
        for key in ("low", "high", "level"):
            if zone.get(key) is not None:
                _price(zone[key], f"zone.{key}")
        if zone.get("low") is not None \
                and zone.get("high") is not None \
                and float(zone["low"]) > float(zone["high"]):
            raise ValueError("setup zone object is incoherent")


class SetupStore:
    def __init__(self, path: str | Path, *, timeout_s: float = 10.0):
        if not isinstance(path, (str, Path)) \
                or not str(path).strip():
            raise SetupStoreError("setup store path is corrupt")
        self.path = Path(path)
        if type(timeout_s) not in (int, float) \
                or not math.isfinite(float(timeout_s)) \
                or not 0 < float(timeout_s) <= 3600:
            raise SetupStoreError("setup store timeout is corrupt")
        self.timeout_s = max(0.1, float(timeout_s))
        if os.path.lexists(self.path):
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise SetupStoreError(
                    "setup store path is not a regular file")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connect() as con:
                con.execute("""CREATE TABLE IF NOT EXISTS hot_scalp_setups (
                    setup_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    direction INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    fencing_token INTEGER NOT NULL DEFAULT 0,
                    claimed_by TEXT,
                    formed_at TEXT NOT NULL,
                    armed_at TEXT NOT NULL,
                    touched_at TEXT,
                    triggered_at TEXT,
                    invalidated_at TEXT,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    terminal_reason TEXT
                )""")
                con.execute("""CREATE TABLE IF NOT EXISTS hot_scalp_events (
                    event_id TEXT PRIMARY KEY,
                    setup_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )""")
                con.execute("CREATE INDEX IF NOT EXISTS idx_hot_scalp_active ON hot_scalp_setups(status, expires_at)")
        except sqlite3.Error as exc:
            raise SetupStoreError(f"setup store initialization failed: {exc}") from exc

    def _connect(self):
        con = sqlite3.connect(str(self.path), timeout=self.timeout_s,
                              isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout = 10000")
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = FULL")
        return con

    @staticmethod
    def _now_text(now: Any = None) -> str:
        if now is None:
            return datetime.now(timezone.utc).isoformat()
        return _parse_ts(now, "now").isoformat()

    # -- restored-row validation ----------------------------------
    def _validate_row(self, item: dict) -> dict:
        try:
            _clean_identity(item.get("setup_id"))
            _clean_name(item.get("symbol"), "symbol")
            _clean_name(item.get("strategy"), "strategy")
            if type(item.get("direction")) is not int \
                    or item["direction"] not in (1, -1):
                raise ValueError("direction is corrupt")
            if item.get("status") not in _STATUSES:
                raise ValueError(
                    f"status is unknown: {item.get('status')!r}")
            if type(item.get("version")) is not int \
                    or item["version"] < 1 \
                    or type(item.get("fencing_token")) is not int \
                    or item["fencing_token"] < 0:
                raise ValueError("version/fencing is corrupt")
            formed = _parse_ts(item.get("formed_at"), "formed_at")
            armed = _parse_ts(item.get("armed_at"), "armed_at")
            expires = _parse_ts(item.get("expires_at"), "expires_at")
            _parse_ts(item.get("updated_at"), "updated_at")
            if formed > armed or formed > expires:
                raise ValueError("setup times are incoherent")
            for key in ("touched_at", "triggered_at",
                        "invalidated_at"):
                if item.get(key) is not None:
                    _parse_ts(item[key], key)
            if item["status"] == "claimed" and (
                    not item.get("claimed_by")
                    or item["fencing_token"] < 1):
                raise ValueError("claimed row has no claimant/token")
            payload = loads_state_json(item.pop("payload_json"))
            if type(payload) is not dict:
                raise ValueError("payload is not an object")
            payload = _scrub(payload)
            for key, column in (
                    ("setup_id", item["setup_id"]),
                    ("symbol", item["symbol"]),
                    ("strategy", item["strategy"]),
                    ("direction", item["direction"])):
                if payload.get(key) != column or (
                        key == "direction"
                        and type(payload.get(key)) is not int):
                    raise ValueError(
                        f"payload {key} disagrees with its row")
            _validate_geometry(payload, item["direction"])
            if item["status"] in ("armed", "touched"):
                _nested_status_refusal(payload)
        except (ValueError, TypeError) as exc:
            raise SetupStoreError(
                f"restored setup row is corrupt: {exc}") from exc
        item["payload"] = payload
        for key in ("claimed_by", "terminal_reason"):
            if type(item.get(key)) is str:
                item[key] = _redact_honest(item[key])[:2000]
        return item

    def arm(self, setup: dict) -> dict:
        if type(setup) is not dict:
            raise ValueError("setup is not a mapping")
        required = ("setup_id", "symbol", "strategy", "direction",
                    "formation_ts", "armed_ts", "expires_at")
        if any(k not in setup for k in required):
            raise ValueError(f"setup missing required fields: {required}")
        if _respelled_keys(setup, _CORE_KEYS):
            raise ValueError("setup has respelled duplicate fields")
        setup_id = _clean_identity(setup["setup_id"])
        symbol = _clean_name(setup["symbol"], "symbol")
        strategy = _clean_name(setup["strategy"], "strategy")
        if type(setup["direction"]) is not int \
                or setup["direction"] not in (1, -1):
            raise ValueError("setup direction is not +1/-1")
        direction = setup["direction"]
        formed = _parse_ts(setup["formation_ts"], "formation_ts")
        armed = _parse_ts(setup["armed_ts"], "armed_ts")
        expires = _parse_ts(setup["expires_at"], "expires_at")
        if formed > armed or formed > expires:
            raise ValueError("setup times are incoherent")
        _validate_geometry(setup, direction)
        _nested_status_refusal(setup)
        payload = _scrub(setup)
        payload.update({
            "setup_id": setup_id, "symbol": symbol,
            "strategy": strategy, "direction": direction,
            "formation_ts": formed.isoformat(),
            "armed_ts": armed.isoformat(),
            "expires_at": expires.isoformat()})
        payload_json = json.dumps(
            payload, sort_keys=True, separators=(",", ":"),
            allow_nan=False)
        now = self._now_text(setup.get("updated_at") or armed)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                rows = con.execute(
                    "SELECT setup_id FROM hot_scalp_setups"
                ).fetchall()
                canon = _identity_canon(setup_id)
                for row in rows:
                    other = row["setup_id"]
                    if other != setup_id and type(other) is str \
                            and _identity_canon(other) == canon:
                        raise SetupStoreError(
                            "setup_id is an encoded duplicate of "
                            "an existing setup")
                existing = con.execute(
                    "SELECT * FROM hot_scalp_setups "
                    "WHERE setup_id=?", (setup_id,)).fetchone()
                if existing is not None:
                    item = self._validate_row(dict(existing))
                    old = item["payload"]
                    core_old = (
                        item["symbol"], item["strategy"],
                        item["direction"], item["formed_at"],
                        item["expires_at"])
                    core_new = (
                        symbol, strategy, direction,
                        formed.isoformat(), expires.isoformat())
                    # Order12c: omitting the geometry /
                    # parent / structure first armed is a
                    # divergent re-arm, not the honest rescan
                    # (which may freshen clock/atr/description
                    # /cost estimate only).
                    geometry_diverges = any(
                        old.get(key) != payload.get(key)
                        for key in ("level", "stop", "zone_low",
                                    "zone_high",
                                    "parent_setup_id",
                                    "structure_ts",
                                    "context_direction"))
                    if core_old != core_new or geometry_diverges:
                        raise SetupStoreError(
                            "setup_id already armed for a "
                            "different setup")
                    con.execute("COMMIT")
                    return {"inserted": False,
                            "status": item["status"],
                            "version": item["version"]}
                con.execute("""INSERT INTO hot_scalp_setups
                    (setup_id, symbol, strategy, direction, status,
                     version, formed_at, armed_at, expires_at,
                     updated_at, payload_json)
                    VALUES (?, ?, ?, ?, 'armed', 1, ?, ?, ?, ?, ?)""",
                    (setup_id, symbol, strategy, direction,
                     formed.isoformat(), armed.isoformat(),
                     expires.isoformat(), now, payload_json))
                con.execute("COMMIT")
            return {"inserted": True, "status": "armed",
                    "version": 1}
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not arm setup: {exc}") from exc

    def active(self) -> list[dict]:
        try:
            with self._connect() as con:
                rows = con.execute("""SELECT setup_id, symbol, strategy,
                    direction, status, version, fencing_token, claimed_by,
                    formed_at, armed_at, touched_at, triggered_at,
                    invalidated_at, expires_at, updated_at, payload_json,
                    terminal_reason
                    FROM hot_scalp_setups
                    WHERE status IN ('armed','touched')
                       OR status NOT IN ('armed','touched','claimed',
                           'invalidated','blocked','order_reconciled')
                    ORDER BY formed_at, setup_id""").fetchall()
            out = []
            seen = set()
            for row in rows:
                item = self._validate_row(dict(row))
                canon = _identity_canon(item["setup_id"])
                if canon in seen:
                    raise SetupStoreError(
                        "active setups carry encoded duplicate ids")
                seen.add(canon)
                if item["status"] in ("armed", "touched"):
                    out.append(item)
            return out
        except SetupStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise SetupStoreError(f"could not read active setups: {exc}") from exc

    def get(self, setup_id: str) -> dict | None:
        setup_id = _clean_identity(setup_id)
        try:
            with self._connect() as con:
                row = con.execute("""SELECT setup_id, symbol, strategy,
                    direction, status, version, fencing_token, claimed_by,
                    formed_at, armed_at, touched_at, triggered_at,
                    invalidated_at, expires_at, updated_at, terminal_reason,
                    payload_json
                    FROM hot_scalp_setups WHERE setup_id=?""",
                    (setup_id,)).fetchone()
            if row is None:
                return None
            return self._validate_row(dict(row))
        except SetupStoreError:
            raise
        except (sqlite3.Error, ValueError) as exc:
            raise SetupStoreError(f"could not read setup: {exc}") from exc

    def _row_or_none(self, con, setup_id):
        row = con.execute(
            "SELECT * FROM hot_scalp_setups WHERE setup_id=?",
            (setup_id,)).fetchone()
        return None if row is None else self._validate_row(dict(row))

    def mark_touched(self, setup_id: str, now: Any) -> bool:
        setup_id = _clean_identity(setup_id)
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                self._row_or_none(con, setup_id)
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status='touched', touched_at=COALESCE(touched_at, ?),
                        updated_at=?, version=version+1
                    WHERE setup_id=? AND status='armed'""",
                    (now_text, now_text, setup_id))
                con.execute("COMMIT")
            return cur.rowcount == 1
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not mark setup touched: {exc}") from exc

    def terminate(self, setup_id: str, status: str, reason: str, now: Any) -> bool:
        # A clock kill is not a terminal status (survey finding
        # 1.6): a level lives until price invalidates it, so there
        # is no "expired" status any more and the store never sets
        # it.  The horizon lives on only as the setup's expires_at
        # staleness marker.
        allowed = {"invalidated", "blocked", "order_reconciled"}
        if status not in allowed:
            raise ValueError(f"invalid terminal status: {status}")
        setup_id = _clean_identity(setup_id)
        if type(reason) is not str or len(reason) > 2000:
            raise ValueError("terminal reason is corrupt")
        reason = _redact_honest(reason)
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                self._row_or_none(con, setup_id)
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status=?, terminal_reason=?, updated_at=?, version=version+1,
                        invalidated_at=CASE WHEN ?='invalidated' THEN ? ELSE invalidated_at END
                    WHERE setup_id=? AND status IN ('armed','touched','claimed')""",
                    (status, reason, now_text, status,
                     now_text, setup_id))
                con.execute("COMMIT")
            return cur.rowcount == 1
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not terminate setup: {exc}") from exc

    def claim_trigger(self, setup_id: str, claimant: str, now: Any) -> dict | None:
        """Atomically claim a touched setup once; return its fencing token.

        A claim is judged on STATUS (touched), never on the clock
        (survey finding 1.6): a level lives until price invalidates
        it, so a setup past its nominal horizon still claims.
        """
        setup_id = _clean_identity(setup_id)
        claimant = _clean_name(claimant, "claimant")
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                item = self._row_or_none(con, setup_id)
                if item is None or item["status"] != "touched":
                    con.execute("ROLLBACK")
                    return None
                token = item["fencing_token"] + 1
                if token > 10 ** 9:
                    raise SetupStoreError("fencing token exhausted")
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status='claimed', claimed_by=?, fencing_token=?,
                        triggered_at=?, updated_at=?, version=version+1
                    WHERE setup_id=? AND status='touched' AND version=?""",
                    (claimant, token, now_text, now_text,
                     setup_id, item["version"]))
                if cur.rowcount != 1:
                    con.execute("ROLLBACK")
                    return None
                con.execute("COMMIT")
            return {"setup_id": setup_id, "claimant": claimant,
                    "fencing_token": token}
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not claim trigger: {exc}") from exc

    def write_event_once(self, *, event_id: str, setup_id: str,
                         event_type: str, now: Any, payload: dict) -> bool:
        event_id = _clean_identity(event_id, "event_id")
        setup_id = _clean_identity(setup_id)
        event_type = _clean_name(event_type, "event_type")
        if type(payload) is not dict:
            raise ValueError("event payload is not a mapping")
        payload_json = json.dumps(
            _scrub(payload), sort_keys=True,
            separators=(",", ":"), allow_nan=False)
        now_text = self._now_text(now)
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                existing = con.execute(
                    "SELECT setup_id, event_type, payload_json "
                    "FROM hot_scalp_events WHERE event_id=?",
                    (event_id,)).fetchone()
                if existing is not None:
                    try:
                        old_payload = loads_state_json(
                            existing["payload_json"])
                    except ValueError as exc:
                        raise SetupStoreError(
                            "restored event payload is corrupt"
                        ) from exc
                    if existing["setup_id"] != setup_id \
                            or existing["event_type"] != event_type \
                            or json.dumps(
                                _scrub(old_payload),
                                sort_keys=True,
                                separators=(",", ":"),
                                allow_nan=False) != payload_json:
                        raise SetupStoreError(
                            "event_id already recorded for a "
                            "different event")
                    con.execute("COMMIT")
                    return False
                con.execute("""INSERT INTO hot_scalp_events
                    (event_id, setup_id, event_type, created_at, payload_json)
                    VALUES (?, ?, ?, ?, ?)""",
                    (event_id, setup_id, event_type, now_text,
                     payload_json))
                con.execute("COMMIT")
            return True
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not persist event: {exc}") from exc

    def resolve_claim_after_broker_reconciliation(self, *, setup_id: str,
                                                  fencing_token: int,
                                                  broker_order_exists: bool,
                                                  now: Any) -> bool:
        """Resolve a crashed execution claim only after an authoritative broker lookup.

        ``broker_order_exists=False`` means an order lookup was completed and
        positively found no matching order, not that the lookup failed.
        Ambiguous/unknown results are deliberately rejected.
        """
        if type(broker_order_exists) is not bool:
            raise ValueError("broker_order_exists must be an authoritative bool")
        setup_id = _clean_identity(setup_id)
        if type(fencing_token) is not int or fencing_token < 1:
            raise ValueError("fencing_token is not a token")
        now_text = self._now_text(now)
        target = "order_reconciled" if broker_order_exists else "touched"
        try:
            with self._connect() as con:
                con.execute("BEGIN IMMEDIATE")
                self._row_or_none(con, setup_id)
                cur = con.execute("""UPDATE hot_scalp_setups
                    SET status=?, claimed_by=NULL, updated_at=?, version=version+1,
                        terminal_reason=CASE WHEN ?='order_reconciled'
                            THEN 'broker_confirmed_order_exists' ELSE NULL END
                    WHERE setup_id=? AND status='claimed' AND fencing_token=?""",
                    (target, now_text, target, setup_id,
                     fencing_token))
                con.execute("COMMIT")
            return cur.rowcount == 1
        except SetupStoreError:
            raise
        except sqlite3.Error as exc:
            raise SetupStoreError(f"could not resolve claim: {exc}") from exc
