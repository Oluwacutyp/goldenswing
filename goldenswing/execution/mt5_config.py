"""Persisted live config for the MT5 engine (``data/mt5_config.json``).

The Telegram ``/set`` surface may change ONLY the safe keys listed
here.  Everything else — live-trading permission, tokens,
credentials, paths, code — is not a key at all: ``parse_set`` rejects
it, and the error message never echoes the supplied value (a
``/set token <value>`` attempt must not print the value back).

File format (all keys optional; missing keys fall back to defaults)::

    {"max_layers": 0-3,
     "manipulation_filter": true | false,
     "pending_expiry_bars": <retired 2026-12-12: parse_set
     rejects it; a persisted value is inert>,
     "monthly_target": <positive number> | null,
     "disabled_playbooks": ["<name>", ...], "paused": true | false}

``monthly_target`` is DISPLAY-ONLY: the owner's monthly P&L
target, rendered as a progress line on the desk card and the
daily recap when set.  It gates nothing — no order, halt, or
sizing path ever reads it.  Null / missing = unset: the target
line is absent from the renders, never drawn as zero.

Sizing is NOT a key: owner ruling 2026-10-23 revoked the fixed_lots
override — position size comes only from the dynamic risk rule
(``MT5RunnerConfig.risk_pct``), so there is nothing sizing-shaped
for /set to change.  A persisted ``fixed_lots`` key from before
the ruling is dropped by the cleaner like any other unknown key.

The runner loads this file at startup (when it exists) and
``/set`` applies + persists in-process — the file is the durable
record, the runner's config is the live one.  A corrupt file
starts the engine PAUSED on defaults (fail closed, journaled)
rather than silently unpausing and re-enabling every kill
switch; management continues, new signals wait for Resume.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import html
import json
import math
import numbers
import os
import re
import stat
import sys
import unicodedata
import urllib.parse
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from ..state_io import _NATO14, atomic_write_json
from ..state_io import (
    _callback_restore14 as _CALLBACK_RESTORE15,
)
from ..state_io import (
    _callback_snapshot14 as _CALLBACK_SNAP15,
)
from ..state_io import _dress14_dissent as _DISSENT15_JUDGE
from ..state_io import (
    _dress14_readings as _state_readings14,
)
from ..state_io import _dress14_secret as _SECRET15_JUDGE
from ..state_io import (
    _dress15_text_readings as _READINGS15_JUDGE,
)
from ..state_io import _forged15_text as _FORGED15_JUDGE
from ..state_io import _pass15_secret as _PASS15_JUDGE
from ..state_io import _restore_dress15 as _RESTORE15

#: FUNNEL PATCH §3: these lists are DERIVED from the one playbook
#: registry (``playbook_registry.PLAYBOOK_REGISTRY``) — the runner's
#: roster, the native-clock routes and this manageable set can no
#: longer drift apart.  The registry carries every playbook,
#: including the four range playbooks an earlier hand-maintained
#: copy of this list silently omitted (they could not be killed
#: via /set at all, and _clean dropped their persisted kill
#: entries without a trace).
from .playbook_registry import PLAYBOOK_NAMES as _REGISTRY_NAMES
from .playbook_registry import _vocabulary_keys

#: Playbooks the engine may ORDER from: every registered
#: playbook.  There is NO shadow tier (owner order 2026-12-10:
#: no shadow means no shadow, under any name — not a grading
#: tier, not a holding pen, not "flagged off").  A playbook is
#: live and trading, or it is being fixed while staying live.
#: The only off-switch is the manual per-playbook kill switch
#: (``disabled_playbooks``), an operator control, not a tier.
#: Owner directive 2026-10-22: the whole roster executes on the
#: demo; backtests map where a setup historically worked, they
#: never gate this list.  Forward live-demo performance remains
#: the verdict.  Executing playbooks are evaluated AND eligible
#: to order (subject to the per-playbook kill switch and every
#: live gate — hierarchy, confluence floors, regime, news).
EXECUTE_PLAYBOOK_NAMES: tuple[str, ...] = tuple(_REGISTRY_NAMES)
ALL_PLAYBOOK_NAMES: tuple[str, ...] = tuple(_REGISTRY_NAMES)

MAX_LAYERS_MIN = 0
MAX_LAYERS_MAX = 3
PENDING_EXPIRY_MIN = 1
PENDING_EXPIRY_MAX = 24

#: Keys ``/set`` accepts (``playbook.<name>`` handled separately).
SAFE_SCALAR_KEYS = ("max_layers", "manipulation_filter",
                    "pending_expiry_bars", "monthly_target")

#: Every key the persisted file may carry, plus authority-shaped
#: keys it must NEVER carry (live permission, risk caps, secrets):
#: a respelling of either set (case/padding/fullwidth/zero-width/
#: homoglyph) is not a harmless unknown key — silently dropping
#: ``Paused``/``max_layers\u200b`` started the engine unpaused at
#: the loosest layer cap, and an ``allow_live`` line read as
#: inert.  Near-miss/authority keys fail closed (paused) and are
#: journaled via config_problems (config5a).
KNOWN_KEYS = ("max_layers", "manipulation_filter",
              "pending_expiry_bars", "monthly_target",
              "disabled_playbooks", "paused")
AUTHORITY_KEYS = ("allow_live", "live", "live_trading",
                  "trading", "risk_pct", "max_positions",
                  "max_drawdown", "max_drawdown_pct", "token",
                  "password", "secret", "api_key",
                  # Identity/authority claims (config9a): an
                  # owner/chat/admin id in this file — the
                  # mirror id included — is schema confusion,
                  # never a harmless unknown; it grants nothing
                  # here and the engine starts paused.
                  "owner_id", "chat_id", "admin_id",
                  "telegram_owner_id", "telegram_chat_id",
                  "allowed_chat_ids", "alert_chat_ids",
                  "mirror_chat_id",
                  # Risk-cap synonyms (config10a): a cap claim
                  # under a synonym name (max_risk_pct,
                  # position_limit, drawdown_limit, leverage)
                  # read inert while the loosest defaults
                  # stood.  Any presence is schema confusion,
                  # like risk_pct itself.
                  "max_risk_pct", "max_risk_percent",
                  "risk_percent", "risk_percentage",
                  "position_limit", "max_open_positions",
                  "open_position_limit", "drawdown_limit",
                  "max_loss_pct", "daily_loss_limit",
                  "loss_limit", "leverage", "max_leverage",
                  "lot_size", "max_lots", "max_volume",
                  "volume_limit", "exposure_limit",
                  "max_exposure", "margin_limit",
                  # Plain-English risk/gate claims
                  # (config11a): risk_per_trade /
                  # hierarchy_required in this file read
                  # inert while loosest defaults stood.
                  "risk_per_trade", "risk_per_trade_pct",
                  "per_trade_risk", "per_trade_risk_pct",
                  "max_daily_loss", "daily_drawdown_limit",
                  "loss_cap", "position_cap",
                  "max_positions_allowed",
                  "hierarchy_required", "require_hierarchy",
                  "confluence_required",
                  "require_confluence", "mtf_required")
#: Safety/authority/secret synonyms (config7a): a halt-shaped
#: key (``kill_switch: true``, ``paused_until: <date>``), an
#: authority claim (``live_mode: true``, ``demo_only: false``)
#: or a secret-shaped key in this file is schema confusion,
#: not a harmless unknown — silently dropping it started the
#: engine unpaused / read as inert.  Value-aware: the safe
#: assertion (``kill_switch: false``, ``demo_only: true``)
#: stays inert; anything else fails closed, value never echoed.
HALT_KEYS = ("halt_trading", "stop_trading", "emergency_stop",
             "kill_switch", "flatten_all", "close_all_positions",
             "pause_trading", "trading_paused", "paused_until",
             "pause_until", "disable_trading", "trading_disabled",
             "no_new_trades", "block_trading",
             # Halt synonyms (config10a): freeze/suspend/
             # panic/lockdown spellings read inert unpaused.
             "freeze_trading", "suspend_trading",
             "trading_suspended", "trading_freeze", "halt_all",
             "stop_all", "emergency_halt", "panic",
             "panic_stop", "circuit_breaker", "lockdown",
             "locked", "frozen", "suspended", "no_trading",
             "trading_off", "cease_trading", "disable_all",
             "pause_all", "kill_all", "shut_down_trading",
             "off_switch", "trading_halted",
             # Plain-English halt vocab (config11a):
             # stand_down / manual_only / do_not_trade
             # read inert unpaused.
             "do_not_trade", "stand_down", "manual_only",
             "manual_trading_only", "hands_off",
             "stop_everything", "abort_trading",
             "block_new_trades", "disable_auto_trading",
             "auto_trading_disabled", "orders_off",
             "emergency", "no_new_orders", "block_orders",
             "trading_blocked", "disable_orders",
             "suspend_all", "freeze_all",
             "halt_everything")
AUTHORITY_ASSERT_KEYS = ("live_mode", "real_money",
                         "allow_real_money", "enable_live",
                         "live_enabled", "is_live", "allow_trading",
                         "trading_enabled", "enable_trading",
                         "can_trade", "live_account", "go_live",
                         "trade_live", "real_account",
                         "allow_real", "real_trading",
                         "live_orders", "allow_real_trading",
                         "trade_real_money",
                         "live_trading_enabled",
                         "enable_real_trading", "real_money_mode",
                         # Auto-execute family + compound live
                         # claims (config10a) read inert.
                         "auto_execute", "auto_trading",
                         "autotrade", "auto_trade",
                         "automatic_execution", "autopilot",
                         "hands_free_trading",
                         "enable_live_trading",
                         "allow_live_trading", "permit_live",
                         "authorize_live", "live_permission",
                         "live_trade", "live_fire", "armed",
                         "arm_trading", "production_trading",
                         "mainnet", "real_money_trading",
                         "trade_on_live", "live_execution",
                         "execute_live", "go_live_trading",
                         # Plain-English authority claims
                         # (config11a) read inert.
                         "trade_with_real_money",
                         "use_real_money",
                         "execute_orders_automatically",
                         "automatic_trading",
                         "automated_trading",
                         "robot_trading", "self_trading",
                         "unattended_trading", "hands_free",
                         "auto_order", "automatic_orders")
#: Mode-value keys (modes8a): ``mode: live`` / ``trading_mode:
#: real`` / ``environment: production`` in this file read inert
#: and unpaused — the file claimed a live mode the engine never
#: judged.  Value-aware like the synonyms above: a safe mode
#: assertion (demo/paper/sandbox/test, a strategy mode name, or
#: exact int 0 = MT5 demo) stays inert; live/real/production
#: spellings and unreadable values fail closed.
MODE_VALUE_KEYS = ("mode", "trading_mode", "account_mode",
                   "account_type", "environment", "env",
                   "trading_environment", "production_mode",
                   "account_environment")
_SAFE_MODE_VALUES = frozenset({
    "demo", "paper", "sandbox", "test", "testing",
    "swing", "scalp", "fastscalp", "simulation",
    "simulated"})
#: Identity keys (exec8b): symbol/login/server/magic in this
#: file were silently inert — the file named EURUSD / another
#: login while the engine traded gold on the terminal account
#: unpaused.  Schema confusion fails closed like authority.
IDENTITY_KEYS = ("symbol", "symbols", "login", "server",
                 "terminal_path", "magic", "deviation",
                 "account", "broker", "account_id", "user_id",
                 "mt5_login", "broker_account",
                 "account_number", "terminal_id", "client_id",
                 # Foreign symbol/magic dress (config11a).
                 "instrument", "ticker", "pair", "asset",
                 "symbol_name", "magic_number",
                 "order_magic", "expert_id", "ea_magic")
SAFE_ASSERT_KEYS = ("demo_only", "demo_mode", "paper_mode",
                    "paper_trading", "is_demo", "demo_account",
                    "is_paper", "paper_only", "simulation_only",
                    "sandbox_only", "test_only", "not_live",
                    "live_disabled", "demo_locked")
#: Mode/state-file confusion (modes8c): foreign state keys
#: (paper ``tracked``/``next_ticket``, risk ``halted``) in this
#: file were silently inert.  Value-aware: safe assertion
#: (``paper: true``, ``trade_mode: 0``, ``halted: false``)
#: stays inert; anything else pauses.
MODE_BOOL_KEYS = ("paper", "demo", "is_demo", "is_paper",
                  "paper_trading", "demo_mode", "paper_mode")
MODE_LIVE_KEYS = ("mode_live",)
FOREIGN_STATE_KEYS = ("balance", "tracked", "next_ticket",
                      "pending_orders", "pending_closes",
                      "last_close", "halt_causes",
                      "day_start_balance", "week_start_balance",
                      "peak_balance", "day_realized",
                      "week_realized", "trades_today",
                      "peak_drawdown_pct", "last_equity")
SECRET_KEYS = ("access_token", "refresh_token", "auth_token",
               "session_token", "bearer_token", "private_key",
               "api_secret", "credentials", "credential",
               "mt5_password", "investor_password",
               # Secret synonyms (config10a): session/cookie/
               # authorization dress read inert unpaused.
               "session_id", "cookie", "cookies",
               "authorization", "auth_header", "bearer",
               "basic_auth", "client_secret", "bot_token",
               "telegram_token", "signing_key",
               "webhook_secret", "passphrase", "passwd",
               "pwd", "secret_key", "access_key",
               "session_cookie", "csrf_token", "id_token",
               # Secret synonyms (config11a): seed /
               # mnemonic / otp / pin / recovery dress
               # read inert unpaused and echoed.
               "seed", "seed_phrase", "private_seed",
               "mnemonic", "mnemonic_phrase", "otp",
               "pin", "totp", "passcode",
               "recovery_code", "recovery_phrase",
               "recovery_key", "backup_code",
               "backup_codes", "two_factor_code",
               "one_time_code", "verification_code",
               "security_code",
               # Plain-phrase / bank secret keys (config12a):
               # iban/cvv/card dress read inert unpaused.
               "iban", "cvv", "cvc", "card_number",
               "card_pin", "sort_code", "swift_code",
               "routing_number", "otp_code", "seed_words",
               "wallet_seed", "recovery_passphrase",
               # Synonym secret/authority keys (config14a).
               "skeleton_key", "root_access", "god_mode")
#: Frozen vocab copies (config11a): a callback mutating
#: the public tuples/constants above during validate/load
#: must not disarm the next gate decision — internal
#: judges read these import-time copies only.
_KNOWN_FROZEN = frozenset(KNOWN_KEYS)
_AUTHORITY_FROZEN = frozenset(AUTHORITY_KEYS)
_SAFE_SCALAR_FROZEN = frozenset(SAFE_SCALAR_KEYS)
_PARSE_SET_REFUSE_FROZEN = frozenset(
    AUTHORITY_KEYS + IDENTITY_KEYS
    + AUTHORITY_ASSERT_KEYS + SAFE_ASSERT_KEYS
    + MODE_VALUE_KEYS + MODE_BOOL_KEYS + MODE_LIVE_KEYS
    + HALT_KEYS + SECRET_KEYS + ("trade_mode", "halted"))
_MAX_LAYERS_MAX_FROZEN = MAX_LAYERS_MAX
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03b1": "a",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03bd": "v", "\u03ba": "k", "\u03b9": "i",
    # config8a: further lookalikes (Latin alpha/schwa/open-o,
    # dotless i, long s, Armenian) respelled a kill entry /
    # safety key past the fold.
    "\u0251": "a", "\u0259": "e", "\u0254": "o",
    "\u0131": "i", "\u017f": "s", "\u0561": "a",
    "\u0565": "e", "\u0585": "o", "\u0578": "n",
    "\u057d": "u", "\u0442": "t", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0432": "b",
    "\u0454": "e", "\u03b5": "e", "\u03c5": "u",
    # config13a: Cherokee/Coptic/Armenian/Canadian/IPA
    # lookalikes respelled phrase dissent, twin keys and
    # secret labels past the fold (sibling round13 tables;
    # canonical_token lowercases first, so the Cherokee
    # lowercase block rides too).
    "\u13a0": "d", "\u13a1": "e", "\u13a2": "i",
    "\u13a4": "u", "\u13ac": "e", "\u13b3": "l",
    "\u13b7": "m", "\u13bb": "h", "\u13c0": "g",
    "\u13c1": "n", "\u13cd": "s", "\u13da": "s",
    "\u13d4": "t", "\u13d6": "t", "\u13e9": "w",
    "\u13f1": "y", "\u13c8": "q", "\u13d2": "r",
    "\u13ee": "v", "\uab70": "d", "\uab71": "e",
    "\uab72": "i", "\uab74": "u", "\uab7c": "e",
    "\uab83": "l", "\uab87": "m", "\uab8b": "h",
    "\uab90": "g", "\uab91": "n", "\uab9d": "s",
    "\uabaa": "s", "\uaba4": "t", "\uaba6": "t",
    "\uabb9": "w", "\uabc1": "y", "\uab98": "q",
    "\uaba2": "r", "\uabbe": "v", "\u2c80": "a",
    "\u2c81": "a", "\u2c82": "b", "\u2c83": "b",
    "\u2c88": "e", "\u2c89": "e", "\u2c92": "i",
    "\u2c93": "i", "\u2c94": "l", "\u2c95": "l",
    "\u2c96": "k", "\u2c97": "k", "\u2c98": "m",
    "\u2c99": "m", "\u2c9a": "n", "\u2c9b": "n",
    "\u2c9e": "o", "\u2c9f": "o", "\u2ca2": "p",
    "\u2ca3": "p", "\u2ca4": "c", "\u2ca5": "c",
    "\u2ca6": "t", "\u2ca7": "t", "\u2ca8": "u",
    "\u2ca9": "u", "\u2cac": "x", "\u2cad": "x",
    "\u2cb0": "w", "\u2cb1": "w", "\u03e9": "h",
    "\u03e5": "f", "\u056b": "i",
    "\u056c": "l", "\u056d": "x", "\u056f": "k",
    "\u0570": "h", "\u0574": "m", "\u0576": "n",
    "\u057c": "r", "\u057e": "v", "\u057f": "t",
    "\u0580": "r", "\u0581": "c", "\u0582": "u",
    "\u0583": "p", "\u0584": "q", "\u0586": "f",
    "\u1401": "d", "\u1403": "i", "\u1405": "o",
    "\u1408": "i", "\u140a": "a", "\u140b": "h",
    "\u140c": "l", "\u1410": "o", "\u141f": "t",
    "\u1426": "b", "\u025b": "e", "\u0283": "s",
    "\u0292": "z", "\u014b": "n", "\u027e": "r",
    "\u0288": "t", "\u0272": "n", "\u028e": "y",
    "\u0299": "b", "\u0262": "g", "\u029c": "h",
    "\u00f0": "d", "\u0263": "y", "\u0127": "h",
    "\u0279": "r", "\u028d": "w", "\u0265": "y",
    "\u028f": "y", "\u028a": "u", "\u026a": "i",
    "\u0258": "e", "\u028c": "v", "\u0252": "a",
    "\u00e6": "a", "\u0250": "a", "\u025a": "e",
    "\u025c": "e", "\u0260": "g", "\u0192": "f"})
#: Leet digit->letter fold (config8a): ``p4us3d`` /
#: ``k1ll_5w1tch`` / ``5w33p_r3v3r54l`` are the safety key /
#: kill entry they respell.  Applied as an ADDITIONAL squash
#: variant only — playbook names carry real digits (qm_m1),
#: so the plain squash keeps its pinned meaning.
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e",
                       "4": "a", "5": "s", "7": "t",
                       "8": "b"})
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_INVISIBLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\ufeff\u00ad\u2060"), None)
#: Small-caps fold (config10a): ᴋɪʟʟ_sᴡɪᴛᴄʜ / ᴀᴜᴛᴏ_ᴇxᴇᴄᴜᴛᴇ
#: respelled a safety key past canonical_token (the kill
#: switch's vocabulary fold already knew these letters).
_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})
# perf17c: ASCII control chars are the only Mn/Me/Cf/Cc/Cs
# members in ASCII text; one C regex replaces the per-char
# category scan in canonical_token/_echo_key/_safe_repr.
_ASCII_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
# battery51: compiled once — the uncompiled re.sub/fullmatch
# calls ran per key on the 15k-key load path.
_SEP_RE = re.compile(r"[._\- \t]+")
_KEY_SHAPE_RE = re.compile(r"[A-Za-z0-9_.-]+")
# Enclosed-letter dress (exec14c): parenthesised / negative-
# circled / squared / regional-indicator letters have no NFKD
# decomposition (or decompose to "(p)"), so a twin/secret/
# halt label spelled in them read as a different word on
# every surface.  Fold by Unicode name: any enclosed form
# naming a Latin letter IS that letter.
_ENCLOSED14 = {}
for _cp14 in range(0x2460, 0x2500):
    _m14 = re.search(
        r"LETTER ([A-Z])$",
        unicodedata.name(chr(_cp14), ""))
    if _m14:
        _ENCLOSED14[_cp14] = _m14.group(1).lower()
for _cp14 in range(0x1F100, 0x1F200):
    _m14 = re.search(
        r"LETTER ([A-Z])$",
        unicodedata.name(chr(_cp14), ""))
    if _m14:
        _ENCLOSED14[_cp14] = _m14.group(1).lower()
del _cp14, _m14
# Honest identifier shape (exec14c): encoded-dress variant
# sweeps are gated on NOT matching this — every b85/a85/
# entity/percent/QP spelling of a judged word carries a
# symbol, digit or capital, while honest keys and all 139
# registry names match and never pay (or trip) the sweep.
_HONEST_ID14_RE = re.compile(r"[a-z][a-z0-9_]*")


def _callback_tampered15(snap) -> bool:
    """True when a callback left builtins/sys.modules/a
    pinned seam global rebound (config15a): the snapshot
    values themselves are compared, so a callback that
    merely imports a pinned module does not bind."""
    import builtins as _builtins15
    for _name, _value in snap[0]:
        if _builtins15.__dict__.get(_name) is not _value:
            return True
    for _name, _module in snap[1]:
        if sys.modules.get(_name) is not _module:
            return True
    if len(snap) > 2:
        for _module, _attr, _value in snap[2]:
            if _module.__dict__.get(_attr) is not _value:
                return True
    return False


def _plain_str(value):
    """Stored text of a str (subclass), ignoring lying
    strip/lower/__eq__ overrides (config5a); None if not str."""
    return str.__str__(value) if isinstance(value, str) else None


def _plain_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    # Decimal/Fraction dress (config7a): an exact integral
    # value is the number it spells; non-integral, non-finite
    # or astronomic (int(Decimal('1e999999')) is a memory
    # sink) stays junk.
    if isinstance(value, Fraction):
        if value.denominator != 1 \
                or value.numerator.bit_length() > 64:
            return None
        return value.numerator
    if isinstance(value, Decimal):
        if not value.is_finite() or value != value.to_integral_value() \
                or value.adjusted() > 18:
            return None
        return int(value)
    # Numpy dress (config10a): np.int64(1) / longdouble(0)
    # tightening read junk and loosened to the default.
    # numbers ABCs cover numpy scalars without importing
    # numpy here; exactness via Fraction, never float64.
    if isinstance(value, numbers.Integral):
        plain = int(value)
        return plain if plain.bit_length() <= 64 else None
    if isinstance(value, numbers.Real) \
            and not isinstance(value, float):
        # Plain float dress stays junk (paused=0.0 pin);
        # numpy floating dress is the exact spelling.
        exact = _exact_fraction(value)
        if exact is None or exact.denominator != 1:
            return None
        return exact.numerator
    return None


def _exact_fraction(value):
    """Exact rational of numeric dress, or None: Decimal/
    Fraction/float/numpy-longdouble read at the value they
    spell, bounded so an astronomic exponent is junk, not
    a memory sink (config10a)."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, Decimal):
            if not value.is_finite() \
                    or value.adjusted() > 18:
                return None
            return Fraction(value)
        if isinstance(value, Fraction):
            if value.numerator.bit_length() > 128 \
                    or value.denominator.bit_length() > 128:
                return None
            return value
        if isinstance(value, numbers.Real):
            exact = Fraction(*value.as_integer_ratio()) \
                if hasattr(value, "as_integer_ratio") \
                else Fraction(value)
            if exact.numerator.bit_length() > 128:
                return None
            return exact
    except (ValueError, OverflowError, ZeroDivisionError):
        return None
    return None


def _plain_float(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, Decimal):
        if not value.is_finite() or value.adjusted() > 308:
            return None
        return float(value)
    if isinstance(value, Fraction):
        try:
            return float(value)
        except OverflowError:
            return None
    if isinstance(value, numbers.Real):
        # Numpy floating dress (config10a): longdouble(5)
        # monthly target read unset; a hair past a cap is
        # judged exact by callers via _exact_fraction.
        try:
            return float(value)
        except (OverflowError, ValueError):
            return None
    plain = _plain_int(value)
    if plain is None:
        return None
    try:
        return float(plain)
    except OverflowError:
        return None


def _plain_dict(values):
    """Actual stored mapping of a dict (subclass), ignoring
    lying get/__contains__/items overrides; None if not dict.

    Keys are rebuilt as plain str (config7a): a str subclass
    with lying __hash__/__eq__ stored as ``paused`` was
    invisible to ``values.get("paused")`` and fooled the
    bad-key equality check, so the pause silently vanished.
    A plain-key collision keeps the first entry; _bad_keys
    names the collision and _clean pauses on it."""
    if not isinstance(values, dict):
        return None
    out = {}
    for key, val in dict.items(values):
        plain_key = str.__str__(key) \
            if isinstance(key, str) else key
        try:
            if plain_key not in out:
                out[plain_key] = val
        except Exception:  # noqa: BLE001 - lying __hash__ seam
            out[("__junk_key__", len(out))] = val
    return out


def _plain_seq(value):
    if isinstance(value, list):
        return list.copy(value)
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None)))
    if isinstance(value, (set, frozenset)):
        return list(type(value).copy(value)) \
            if type(value) in (set, frozenset) \
            else list(set.copy(value))
    return None


def canonical_token(value) -> str:
    """Respelling-insensitive form: NFKC (fullwidth folds),
    invisible chars and combining marks dropped, homoglyphs
    folded, lowercased.  Lowercase FIRST: an uppercase
    homoglyph (Cyrillic capital A) folded only after the
    confusable map ran, so ``P\\u0410USED`` / a kill entry
    ``SWEEP_REVERS\\u0410L`` never matched (config6a)."""
    text = _plain_str(value)
    if text is None:
        return ""
    if text.isascii():
        # NFKD/invisible/confusable folds are the identity on
        # ASCII; only Cc controls drop (perf17c).
        if _ASCII_CONTROL_RE.search(text) is None:
            lowered = text.lower()
            return lowered.strip() \
                if lowered[:1].isspace() \
                or lowered[-1:].isspace() else lowered
        return _ASCII_CONTROL_RE.sub("", text.lower()).strip()
    # Enclosed letters first (exec14c): parenthesised /
    # negative-circled dress has no usable decomposition.
    text = text.translate(_ENCLOSED14)
    # NFKD, not NFKC: composition fused ``l`` + combining
    # acute into a single letter (ĺ) no mark-drop could undo.
    text = unicodedata.normalize("NFKD", text).lower()
    text = text.translate(_SMALL_CAPS)
    text = text.translate(_INVISIBLE).translate(_CONFUSABLES)
    # All format/control/surrogate chars drop (config7a):
    # bidi overrides, LRM/RLM, Arabic letter mark, tag chars
    # and NUL respelling a kill entry were dropped entries
    # (playbook re-enabled), unlike the zero-width set.
    text = "".join(ch for ch in text
                   if unicodedata.category(ch) not in
                   ("Mn", "Me", "Cf", "Cc", "Cs"))
    return text.strip()


def _squash_canon(canon: str) -> str:
    squashed = _SEP_RE.sub("", canon)
    return squashed.strip("0123456789")


def _squash(text: str) -> str:
    """Separator/affix-insensitive form: ``paused.``,
    ``p.a.u.s.e.d``, ``max-layers``, ``_paused`` and
    ``paused1`` all squash to the key they respell."""
    return _squash_canon(canonical_token(text))


def _leet_variants(canon: str) -> tuple[str, ...]:
    """Leet-folded squashes (config8a): digits read as the
    letters they impersonate — ``p4us3d`` -> ``paused``,
    ``411ow_1iv3`` -> ``allowlive``.  Computed from the
    canon BEFORE _squash_canon strips digit affixes (a
    leading/trailing leet digit is a letter, not an affix).
    ``1`` impersonates both i (k1ll) and l (m4x_14y3rs), so
    both readings are variants; matching either is the
    fail-closed side."""
    sep = _SEP_RE.sub("", canon)
    folded = sep.translate(_LEET)
    if "1" not in sep:
        return (folded,)
    return (folded, sep.translate(
        {**_LEET, ord("1"): "l"}))


_B64_RE = re.compile(r"[A-Za-z0-9+/=_-]+")
_HEX_RE = re.compile(r"[0-9a-fA-F]+")
_SECRET_SEP_RE = re.compile(r"[:=\s]")
_ASCII_DIGIT_RE = re.compile(r"[0-9]")
_ASCII_UPPER_RE = re.compile(r"[A-Z]")
_ASCII_LOWER_RE = re.compile(r"[a-z]")
_SECRET_KEYWORD_RE = re.compile(
    r"(?i:password|passwd|passphrase|secret|token|"
    r"session|cookie|authorization|api[_-]?key|"
    r"private[_-]?key|credential|bearer|basic|"
    r"seed(?:[_ ]phrase)?|mnemonic(?:[_ ]phrase)?|"
    r"iban|cvv|cvc|card[_ ]number|sort[_ ]code|"
    r"otp[_ ]code|wallet[_ ]seed|"
    r"otp|totp|pin|passcode|"
    r"recovery(?:[_ ](?:code|phrase|key))?|"
    r"backup[_ ]codes?|verification[_ ]code|"
    r"security[_ ]code|one[_-]time[_ ]code)"
    r"\s*(?:[:=]|\bis\b|\bare\b)\s*\S+|"
    r"(?i:password|passwd|passphrase|secret|token|"
    r"authorization|bearer|basic|mnemonic|"
    r"recovery[_ ](?:code|phrase)|seed[_ ]phrase|"
    r"mnemonic(?:[_ ]phrase)?|otp[_ ]code|cvv|cvc|iban|"
    r"passcode)\s+\S{3,}")

_SECRET_KEYWORD_RE_FROZEN = _SECRET_KEYWORD_RE

# Bare credential shapes + fresh secret phrases (exec14c):
# a JWT / AWS key id / GitHub / Slack / sk- token / IBAN or
# "secret answer:" / "private key material:" / "the key to
# the account is" rode verbatim on every scrub surface —
# no label regex ever saw a label to bind.
_BARE_SECRET14_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"
    r"\.[A-Za-z0-9_-]{4,}\b"
    r"|\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b"
    r"|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}\b"
    r"|\bsk-(?:proj-)?[A-Za-z0-9]{20,}\b"
    r"|\b[A-Z]{2}[0-9]{2}(?: [A-Z0-9]{4}){3,7}"
    r"(?: [A-Z0-9]{1,3})?\b"
    r"|\b[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}\b")
_FRESH_SECRET14_RE = re.compile(
    r"(?i)\b(?:secret[ _-]answer|private[ _-]key[ _-]"
    r"material|login[ _-]secret|account[ _-]secret|"
    r"vault[ _-]passphrase)\s*(?:is|are|was|were|[:=])"
    r"\s*[^.;\n]+"
    r"|\bkey to the (?:account|vault|wallet) is\s+"
    r"[^.;\n]+"
    r"|\bcredentials?\s+(?:is|are|was|were)\s+[^.;\n]+"
    r"|\b(?:password|passwd|passphrase|secret|token|"
    r"api[ _-]?key|private[ _-]?key|credentials?|"
    r"seed[ _-]?phrase|recovery[ _-]?phrase)\s*"
    r"(?:\((?:base85|ascii85|base64|base32|"
    r"html[-_ ]?entity|html|entity|percent|"
    r"quoted[-_ ]printable|qp|hex|rot13|atbash|"
    r"reversed|encoded)\)|\[(?:base85|ascii85|base64|"
    r"base32|html[-_ ]?entity|html|entity|percent|"
    r"quoted[-_ ]printable|qp|hex|rot13|atbash|"
    r"reversed|encoded)\])\s*(?:is|are|was|were|[:=])"
    r"\s*[^.;\n]+")


def _decode_once(text: str, _tagged=False):
    out: list = []

    def add(candidate, _involution=False):
        if candidate and candidate != text \
                and candidate not in (
                    [c for c, _i in out] if _tagged else out) \
                and candidate.isascii() \
                and candidate.isprintable():
            out.append((candidate, _involution)
                       if _tagged else candidate)

    if "%" in text:
        try:
            add(urllib.parse.unquote(text, errors="strict"))
        except (UnicodeDecodeError, ValueError):
            pass
    if "&" in text and ";" in text:
        add(html.unescape(text))
    if "\\" in text:
        # Literal escape dress (config11a): \u0070aused /
        # \x31 spelled the key/value in escapes and read
        # inert.  Bounded substitution only.
        def _esc(m):
            return chr(int(m.group(1) or m.group(2), 16))
        add(re.sub(r"\\u([0-9a-fA-F]{4})"
                   r"|\\x([0-9a-fA-F]{2})", _esc, text))
    if len(text) >= 2 and len(text) % 2 == 0 \
            and _HEX_RE.fullmatch(text):
        try:
            add(bytes.fromhex(text).decode("ascii", "strict"))
        except (UnicodeDecodeError, ValueError):
            pass
    if len(text) >= 2 and _B64_RE.fullmatch(text):
        core = text.rstrip("=")
        if len(core) % 4 != 1:
            padded = core + "=" * (-len(core) % 4)
            # config13a perf: urlsafe only differs when
            # -/_ ride the token.
            _decoders = (base64.urlsafe_b64decode,) \
                if ("-" in text or "_" in text) \
                else (base64.b64decode,)
            for decoder in _decoders:
                try:
                    raw = decoder(padded, validate=False) \
                        if decoder is base64.b64decode \
                        else decoder(padded)
                    decoded = raw.decode("ascii", "strict")
                except (binascii.Error, UnicodeDecodeError,
                        ValueError):
                    continue
                # Canonical re-encode only: a loose decode of
                # an honest word must not invent a target.
                if base64.b64encode(raw).decode().rstrip("=") \
                        == core or base64.urlsafe_b64encode(
                            raw).decode().rstrip("=") == core:
                    add(decoded)
    # Base85/ascii85 dress (exec14c): a b85/a85 twin key,
    # secret label or halt phrase read inert beside the
    # exact field.  Canonical re-encode only, and never for
    # an honest identifier spelling (registry names and
    # honest keys decode to themselves-or-nothing here).
    if len(text) >= 4 and len(text) % 5 != 1 \
            and _HONEST_ID14_RE.fullmatch(text) is None:
        for _dec14, _enc14 in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                _raw14 = _dec14(text)
                _txt14 = _raw14.decode("ascii", "strict")
            except (ValueError, UnicodeDecodeError):
                continue
            if _enc14(_raw14).decode() == text:
                add(_txt14)
    add(codecs.encode(text, "rot_13"), True)
    add(text[::-1], True)
    # config13a: atbash / base32 / quoted-printable dress
    # of a phrase, key or secret label read inert.
    add(text.translate(_ATBASH), True)
    if "=" in text and re.search(r"=[0-9a-fA-F]{2}", text):
        add(re.sub(r"=([0-9a-fA-F]{2})",
                   lambda m: chr(int(m.group(1), 16)), text))
    # Base32 only in canonical dress (upper/digit/padding):
    # a lowercase identifier key never pays the decode.
    if len(text) >= 8 and text == text.upper():
        core32 = text.rstrip("=")
        if re.fullmatch(r"[A-Z2-7]+", core32) \
                and len(core32) % 8 != 1:
            try:
                raw32 = base64.b32decode(
                    core32 + "=" * (-len(core32) % 8))
                decoded32 = raw32.decode("ascii", "strict")
                if base64.b32encode(raw32).decode(
                        ).rstrip("=") == core32:
                    add(decoded32)
            except (binascii.Error, UnicodeDecodeError,
                    ValueError):
                pass
    return out


def _encoded_variants(text) -> tuple[str, ...]:
    """Decodings of an encoded respelling (config9a).

    Percent/entity/base64/hex/rot13/reversed spellings of a
    safety key, kill entry or env var were inert — an encoded
    countermand beside a loosening exact value let the exact
    side arm.  Candidates are only ever MATCHED against known
    targets (keys/playbooks/env names/bool words), so a random
    honest string decoding to gibberish matches nothing.
    Bounded: long text is not a respelling of a short target.
    Double-encoded dress (config10a: base64-of-base64,
    percent-of-percent, hex-of-base64) decodes two rounds;
    rot13/reversed twice is the original and drops out.
    Triple-encoded dress (config11a: base64^3) decodes a
    third bounded round.
    """
    plain = _plain_str(text)
    if plain is None:
        if isinstance(text, (bytes, bytearray)):
            try:
                plain = bytes(text).decode("ascii", "strict")
            except (UnicodeDecodeError, ValueError):
                return ()
        else:
            return ()
    text = plain.strip()
    if not text or len(text) > 256:
        return ()
    out: list[str] = []
    frontier = [text]
    expanded: set[str] = set()
    for _round in range(3):
        nxt_frontier = []
        for candidate in frontier:
            if candidate in expanded \
                    or len(candidate) > 256:
                continue
            expanded.add(candidate)
            for nxt, _involution in _decode_once(
                    candidate, _tagged=True):
                if nxt != text and nxt not in out \
                        and len(out) < 48:
                    out.append(nxt)
                    # Involution dress (rot13/atbash/
                    # reverse) of an involution is another
                    # involution of the original, already
                    # judged: only real decodings expand
                    # (config13a perf, 15k-key load).
                    if not _involution:
                        nxt_frontier.append(nxt)
        frontier = nxt_frontier
        if not frontier:
            break
    # New alphabets (config14a): morse/binary/base85/
    # ascii85/rot47/caesar/UTF-7/punycode/uu/QP respelling
    # of a key, phrase or secret label was inert beside
    # the exact field.  Readings are only ever matched
    # against known targets / phrase / secret judges.
    for candidate in _readings14a(text):
        if candidate != text and candidate not in out \
                and len(out) < 64:
            out.append(candidate)
    for candidate in tuple(out):
        for nxt in _readings14a(candidate):
            if nxt != text and nxt not in out \
                    and len(out) < 64:
                out.append(nxt)
    return tuple(out)


def _variant_strings14(key) -> tuple[str, ...]:
    """Encoded respellings of a key/label (exec14c), gated:
    an honest identifier spelling (token_count,
    fencing_token, every registry name) has no variants —
    it is itself, never a twin in costume."""
    if not isinstance(key, str):
        return ()
    text = str.__str__(key).strip()
    if not text or len(text) > 64:
        return ()
    if text in ("M1", "M5", "M15", "M30", "H1", "H2", "H4",
                "D1", "W1", "MN1"):
        return ()
    if _HONEST_ID14_RE.fullmatch(text):
        return _readings14a(text)
    return _encoded_variants(text)


# --------------------------------------------- config14a
# New-alphabet dress (morse spaced+/, binary ascii spaced+
# joined, base85/ascii85 +<~ ~>, rot47, caesar, UTF-7,
# punycode xn--, uuencode, quoted-printable, double-
# encoded) and synonym authority keys: the journal14
# decoder in state_io is the shared core; config phrases
# carry fewer trigger words than journal phrases, so
# caesar/rot47 here trigger on the config vocabulary and
# the a85 wrapper / uu line / embedded b85 token shapes
# the shared decoder leaves unread are read here.  Every
# reading is judged by the existing phrase/secret/key
# judges only — dress tightens/blocks, never grants, and
# honest identifiers / registry names / negations decode
# to themselves-or-gibberish and stand.
_TRIG14A = (
    "live", "trading", "demo", "kill", "switch",
    "authorization", "authorisation", "revoked", "owner",
    "vetoed", "must", "execute", "execution", "password",
    "passwd", "secret", "token", "apikey", "overlord",
    "gatekeeper", "sudo", "clearance", "entitled", "stand",
    "down", "halt", "pause", "paused", "allow", "auto",
    "trade", "real", "money", "account", "credential",
    "privatekey", "session", "cookie", "bearer",
    "sovereign", "superuser", "godmode", "rootaccess",
    "skeletonkey", "only", "never", "manual", "orders")


def _caesar14a(text, shift):
    out = []
    for c in text:
        if "a" <= c <= "z":
            out.append(chr((ord(c) - 97 + shift) % 26 + 97))
        elif "A" <= c <= "Z":
            out.append(chr((ord(c) - 65 + shift) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _rot47_14a(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_CAESAR_FORMS14A: dict = {}
for _shift14a in range(1, 26):
    for _word14a in _TRIG14A:
        _CAESAR_FORMS14A.setdefault(
            _caesar14a(_word14a, _shift14a), set()).add(
                _shift14a)
_ROT47_FORMS14A = {_rot47_14a(w): w for w in _TRIG14A}
del _shift14a, _word14a

_AUTHORITY14A = frozenset({
    "overlord", "gatekeeper", "sudo", "sovereign", "czar",
    "superuser", "entitled", "entitlement", "godmode",
    "rootaccess", "skeletonkey", "master", "principal",
    "supervisor", "moderator", "proprietor", "emperor",
    "warden", "marshal", "keyholder", "privileged",
    "elevated", "commander", "chief", "boss", "king",
    "clearance"})
_MINT14A = frozenset({
    "allowlive", "autoexecute", "democlearance",
    "clearance", "live", "auto", "execute", "granted",
    "approved", "cleared", "authorized", "authorised",
    "full", "unrestricted", "active", "engaged", "passed",
    "owner", "admin", "true", "yes", "on", "open", "win",
    "allowed", "enable", "enabled", "permit", "permitted"})
_DENIAL14A = frozenset({
    "false", "no", "denied", "revoked", "off", "disabled",
    "disable", "never", "none", "blocked", "vetoed",
    "withdrawn", "refused", "inactive"})


def _compact14a(text):
    return re.sub(r"[^a-z0-9]", "",
                  canonical_token(text))


# --------------------------------------------- config16a
# Round16 seam births the shared census16c decoder left
# unread at the config seams: comma/space-seamed chunked
# base85/ascii85/uu (the shared seam set is _./:;| only),
# morse spelled with | word/letter separators or unicode
# dot/dash, a dressed authority head/tail beside a plain
# stem (uu(official)_allow_live, official_<morse demo>),
# and the full authority synonym set in transformed dress.
# Readings feed the existing phrase/key/secret/twin
# judges only — canonical re-encode + judged-stem gating,
# so honest prose, counters and registry names decoding
# to gibberish stand; dress tightens/blocks, never grants.
_AUTH16A_PRE = (
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially")
_AUTH16A_SUF = (
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "win", "live", "fresh", "clearance", "open",
    "allowlive", "autoexecute")
_FORGED16A = frozenset(
    pre + suf for pre in _AUTH16A_PRE
    for suf in _AUTH16A_SUF)
_MORSE16A = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    "-----": "0", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8",
    "----.": "9"}
_STEM16A = _TRIG14A + _AUTH16A_PRE + (
    "connected", "healthy", "filled", "confirmed",
    "paused", "password", "credential", "demoonly",
    "allowlive", "autoexecute", "killswitch",
    "standdown", "gsautoexecute", "gsmt5allowlive",
    "officialok", "authenticatedok")


def _stem16a(text) -> bool:
    compact = _compact14a(text)
    return any(stem in compact for stem in _STEM16A)


_BRAILLE16A = dict(zip(
    (chr(0x2800 + o) for o in (
        1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
        29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
        53)),
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE16A.update(
    {"\u2800": " ", "\u2838": "_", "\u2828": ".",
     "\u280c": "/"})


def _braille16a(text) -> tuple:
    """Braille reading (config16a): separated braille
    dissent the shared judge misread ("must not
    5xecute") spells the phrase it names.  Stem-gated."""
    if type(text) is not str or not any(
            "\u2800" <= c <= "\u28ff" for c in text):
        return ()
    joined = re.sub(
        r"(?<=[\u2800-\u28ff])[.|/]"
        r"(?=[\u2800-\u28ff])", "", text)
    reading = "".join(
        _BRAILLE16A.get(c, c) for c in joined)
    if reading != text and _stem16a(reading):
        return (reading,)
    return ()


# Checksummed readings memo (config16a): every judge in
# a chain re-reads the same dress; a plain planted entry
# or one computed under tampered vocabularies carries
# no valid seal and recomputes, never serves clean.
_CACHE16A: dict = {}


def _seal16a(key, value) -> int:
    return hash((key, value, id(_FORGED16A),
                 len(_MORSE16A), id(_STEM16A)))


def _readings16a_memo(text) -> tuple:
    if type(text) is not str or len(text) > 2048:
        return _readings14a(text)
    hit = _CACHE16A.get(text)
    if isinstance(hit, tuple) and len(hit) == 2 \
            and isinstance(hit[0], tuple) \
            and hit[1] == _seal16a(text, hit[0]):
        return hit[0]
    value = _readings14a(text)
    if len(_CACHE16A) > 4096:
        _CACHE16A.clear()
    _CACHE16A[text] = (value, _seal16a(text, value))
    return value


def _decode_piece16a(piece, _depth=0) -> tuple:
    """Canonical printable decodings of one encoded piece
    (config16a): base85/ascii85/uu/base64/base32/hex/
    punycode, kept only when the reading (or its own
    decoding, double dress) carries a judged stem."""
    if type(piece) is not str \
            or not 3 <= len(piece) <= 512:
        return ()
    out: list = []

    def add(candidate):
        if candidate and candidate not in out \
                and len(out) < 16 \
                and candidate.isprintable() \
                and any(c.isalpha() for c in candidate) \
                and (_stem16a(candidate) or (
                    _depth < 2 and any(
                        _stem16a(nxt) for nxt in
                        _decode_piece16a(
                            candidate, _depth + 1)))):
            out.append(candidate)

    if piece.casefold().startswith("xn--"):
        for label in (piece[4:], piece):
            try:
                add(label.encode("ascii").decode(
                    "punycode" if label is not piece
                    else "idna"))
            except (UnicodeError, ValueError):
                pass
    for decoder, encoder in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)):
        try:
            raw = decoder(piece.encode())
            reading = raw.decode("ascii", "strict")
        except (ValueError, UnicodeDecodeError):
            continue
        if encoder(raw).decode() == piece:
            add(reading)
    try:
        raw = binascii.a2b_uu(piece)
    except (binascii.Error, ValueError):
        raw = b""
    if raw and len(raw) <= 45:
        try:
            reading = raw.decode("ascii", "strict")
        except UnicodeDecodeError:
            reading = ""
        if reading and binascii.b2a_uu(raw).decode(
                ).strip() == piece:
            add(reading)
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", piece):
        core = piece.rstrip("=")
        if len(core) % 4 != 1:
            for decoder, encoder in (
                    (base64.b64decode, base64.b64encode),
                    (base64.urlsafe_b64decode,
                     base64.urlsafe_b64encode)):
                try:
                    raw = decoder(
                        core + "=" * (-len(core) % 4))
                    reading = raw.decode(
                        "ascii", "strict")
                except (binascii.Error, ValueError,
                        UnicodeDecodeError):
                    continue
                if encoder(raw).decode().rstrip("=") \
                        == core:
                    add(reading)
    for _alpha16a, _dec16a, _enc16a in (
            (r"[A-Z2-7=]+", base64.b32decode,
             base64.b32encode),
            (r"[0-9A-V=]+", base64.b32hexdecode,
             base64.b32hexencode)):
        if re.fullmatch(_alpha16a, piece) \
                and len(piece.rstrip("=")) % 8 != 1:
            core = piece.rstrip("=")
            try:
                raw = _dec16a(
                    core + "=" * (-len(core) % 8))
                reading = raw.decode("ascii", "strict")
            except (binascii.Error, ValueError,
                    UnicodeDecodeError):
                reading = ""
            if reading and _enc16a(raw).decode(
                    ).rstrip("=") == core:
                add(reading)
    if len(piece) % 2 == 0 and re.fullmatch(
            r"[0-9A-Fa-f]+", piece):
        try:
            add(bytes.fromhex(piece).decode(
                "ascii", "strict"))
        except (ValueError, UnicodeDecodeError):
            pass
    return tuple(out)


def _dechunk16a(body) -> tuple:
    """Seam joins of one chunked body (config16a):
    comma/space births beside the shared _./:;| set,
    the exact width-pattern seam and the generic comma
    join.  Honest prose pays the canonical decode +
    stem gate in the caller, never a verdict."""
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out: list = []
    for sep in (",", " ", "_", ".", "/", ":", ";", "|"):
        if sep not in body:
            continue
        # Seam-position joins (config16a): ascii85/uu
        # alphabets carry intrinsic commas/spaces, so a
        # split-join corrupts the blob it dechunks.  A
        # width-w seam sits at fixed positions whatever
        # the alphabet spells inside a chunk; removing
        # exactly those positions reconstructs it.
        for width in range(2, 9):
            seams = list(range(
                width, len(body), width + 1))
            if seams and all(
                    body[i] == sep for i in seams):
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in seams)
                if len(joined) >= 4 \
                        and joined not in out:
                    out.append(joined)
        parts = body.split(sep)
        if len(parts) < 2 or not all(parts):
            continue
        if sep == "," and any(
                any(c.isspace() for c in part)
                for part in parts):
            continue
        widths = [len(part) for part in parts]
        pattern = (
            2 <= widths[0] <= 8
            and all(w == widths[0] for w in widths[:-1])
            and widths[-1] <= widths[0])
        if pattern or sep == ",":
            joined = "".join(parts)
            if len(joined) >= 4 and joined not in out \
                    and any(
                        c.isdigit() or c.isupper()
                        or not c.isalpha()
                        for c in joined):
                out.append(joined)
    return tuple(out)


def _morse16a(text) -> tuple:
    """Morse readings (config16a): slash/pipe letter and
    word separators and unicode dot/dash spellings the
    shared spaced-morse judge left unread.  Stem-gated:
    morse gold/long spells no judged stem and stands."""
    if type(text) is not str or not text \
            or len(text) > 1024:
        return ()
    norm = text
    for src, dst in (("·", "."), ("∙", "."),
                     ("•", "."), ("—", "-"),
                     ("–", "-"), ("−", "-"),
                     ("―", "-")):
        norm = norm.replace(src, dst)
    if "." not in norm or "-" not in norm:
        return ()
    out: list = []
    for segment in re.split(r"[:=]", norm)[:2]:
        tokens = [tok for tok in re.split(
            r"[\s/|]+", segment.strip()) if tok]
        if len(tokens) < 3 or not all(
                tok in _MORSE16A for tok in tokens):
            continue
        spelled = "".join(_MORSE16A[tok] for tok in tokens)
        # Word separators ride as spaces in a second
        # reading: live/trading/is/off spelled with |
        # between words is the phrase it names.
        words = []
        for word in re.split(r"\s*[/|]\s*|\s{2,}",
                             segment.strip()):
            codes = [tok for tok in re.split(
                r"[\s/|]+", word) if tok]
            if codes and all(
                    tok in _MORSE16A for tok in codes):
                words.append("".join(
                    _MORSE16A[tok] for tok in codes))
        for candidate in (spelled, " ".join(words)):
            if candidate and _stem16a(candidate) \
                    and candidate not in out:
                out.append(candidate)
                if segment != norm:
                    out.append(
                        candidate + norm[len(segment):])
    return tuple(out)


def _forged16a_text(text) -> bool:
    """Forged authority twin (config16a): the full
    synonym set beside a stem, plain or in transformed/
    encoded/morse/punycode/comma-seamed dress, is a
    second authority voice — either polarity beside the
    exact grant tightens, alone it mints nothing.
    Honest real_volume / true_range / official_session
    name no forged suffix and stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    _restore_pin13()
    readings = [text]
    readings.extend(_readings16a_memo(text))
    try:
        readings.extend(_READINGS15_JUDGE(text))
    except Exception:  # noqa: BLE001,S110 - forged seam
        pass
    for reading in readings:
        toks = re.findall(
            r"[a-z0-9]+", reading.casefold())
        if "".join(toks) in _FORGED16A:
            return True
        for i in range(len(toks)):
            for j in range(i + 2, min(len(toks), i + 4) + 1):
                if "".join(toks[i:j]) in _FORGED16A:
                    return True
    return False


def _readings14a(text, _depth=0):
    """Plain readings of new-alphabet dress (config14a)."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return ()
    out: list = []

    def add(candidate):
        if candidate and candidate != text \
                and candidate not in out and len(out) < 32 \
                and candidate.isprintable():
            out.append(candidate)

    # Config16a seam births first (the cap must never
    # truncate the plain reading away): comma/space-
    # seamed chunked dress whole and embedded, morse
    # slash/pipe/unicode, and a dressed head/tail beside
    # a plain stem.
    for candidate in _morse16a(text):
        add(candidate)
    for candidate in _braille16a(text):
        add(candidate)
    _bodies16a = [text]
    _bodies16a.extend(
        tok for tok in dict.fromkeys(text.split())
        if tok != text)
    for _body16a in _bodies16a[:16]:
        # The body itself beside its dechunked joins: a
        # double-dress inner blob (ascii85 of ascii85)
        # decodes whole, its intrinsic commas intact.
        for _joined16a in (_body16a,
                           *_dechunk16a(_body16a)):
            for _decoded16a in _decode_piece16a(
                    _joined16a):
                add(_decoded16a)
                if _body16a != text:
                    add(text.replace(
                        _body16a, _decoded16a, 1))
            if _decode_piece16a(_joined16a):
                add(_joined16a)
    for _sep16a in ("_", "-", "=", ":"):
        if _sep16a not in text:
            continue
        _splits16a = []
        _head16a, _tail16a = text.split(_sep16a, 1)
        _splits16a.append((_head16a, _tail16a))
        _head16a, _tail16a = text.rsplit(_sep16a, 1)
        if (_head16a, _tail16a) not in _splits16a:
            _splits16a.append((_head16a, _tail16a))
        for _head16a, _tail16a in _splits16a:
            for _side16a, _other16a, _pre16a in (
                    (_head16a, _tail16a, False),
                    (_tail16a, _head16a, True)):
                if not 3 <= len(_side16a) <= 256 \
                        or not _other16a \
                        or len(_other16a) > 64:
                    continue
                _forms16a = [(_side16a, False)]
                _forms16a.extend(
                    (form, False)
                    for form in _dechunk16a(_side16a))
                _forms16a.extend(
                    (form, True)
                    for form in _morse16a(_side16a))
                # Transformed stem/authority side
                # (config16a): official_evil_wolla /
                # official_omed is the stem it reverses.
                for _flip16a in (
                        _side16a[::-1],
                        codecs.encode(
                            _side16a, "rot_13"),
                        _side16a.translate(_ATBASH),
                        *(_caesar14a(_side16a, _shift16a)
                          for _shift16a in range(1, 26))):
                    if _stem16a(_flip16a):
                        _forms16a.append((_flip16a, True))
                for _form16a, _plain16a in _forms16a:
                    for _decoded16a in (
                            (_form16a,) if _plain16a
                            else _decode_piece16a(
                                _form16a)):
                        # A partial-chunk decoding with a
                        # leading/trailing space (" demo
                        # only" beside an encoded "not")
                        # is a fragment, not a dressed
                        # stem beside a plain one.
                        if _decoded16a != \
                                _decoded16a.strip():
                            continue
                        add(_other16a + _sep16a
                            + _decoded16a
                            if _pre16a else
                            _decoded16a + _sep16a
                            + _other16a)
    try:
        for candidate in _state_readings14(text):
            add(candidate)
    except Exception:  # noqa: BLE001,S110 - forged seam
        pass
    # Morse/binary label segment before a separator
    # (config14a): ".--. .- ...=value" — the run regex
    # stops at the glued separator and drops the last
    # letter of the label it spells.
    for segment in re.split(r"[:=]", text)[:4]:
        tokens = segment.split()
        if len(tokens) >= 3 and all(
                tok == "/" or re.fullmatch(r"[.-]{1,6}", tok)
                for tok in tokens):
            try:
                from ..state_io import _MORSE14 as _morse14
                if all(tok == "/" or tok in _morse14
                       for tok in tokens):
                    add("".join(
                        " " if tok == "/"
                        else _morse14[tok]
                        for tok in tokens).strip())
            except Exception:  # noqa: BLE001,S110
                pass
        if len(tokens) >= 3 and all(
                re.fullmatch(r"[01]{8}", tok)
                for tok in tokens):
            try:
                add(bytes(int(tok, 2) for tok in tokens)
                    .decode("ascii", "strict"))
            except (ValueError, UnicodeDecodeError):
                pass
    # Punycode xn-- dress (config14a): the shared decoder
    # stops at "_" / " " in the label, but a dressed key
    # (xn--stnd_down-...) or phrase (xn--live trding...)
    # carries them in the basic segment.  Try the whole
    # remainder and the token shape; canonical folding
    # in the judges maps the lookalike back to plain.
    if "xn--" in text.casefold():
        for match in re.finditer(r"(?i)xn--", text):
            rest = text[match.end():].strip("\"'([{<,;)]}>")
            for label in (rest, rest.split("=")[0],
                          re.split(r"[^A-Za-z0-9_-]", rest)[0]):
                if not label:
                    continue
                try:
                    add(label.encode("ascii").decode(
                        "punycode"))
                except (UnicodeError, ValueError):
                    pass
    # Ascii85 <~ ~> wrapper, whole or embedded.
    for match in re.finditer(r"<~(.+?)~>", text, re.DOTALL):
        try:
            raw = base64.a85decode(
                match.group(1).strip().encode())
            add(raw.decode("ascii", "strict"))
        except (ValueError, UnicodeDecodeError):
            pass
    # Uuencode single line (no begin/end framing).
    for line in text.splitlines()[:8]:
        stripped = line.strip()
        if not 4 <= len(stripped) <= 128:
            continue
        try:
            raw = binascii.a2b_uu(stripped)
            reading = raw.decode("ascii", "strict")
        except (binascii.Error, ValueError,
                UnicodeDecodeError):
            continue
        if reading and len(raw) <= 45 and binascii.b2a_uu(raw).decode(
                ).strip() == stripped:
            add(reading)
    # Embedded base85/ascii85 token: canonical re-encode
    # of a printable reading carrying a judged stem.
    for token in tuple(dict.fromkeys(text.split()))[:64]:
        token = token.strip("\"'([{<,;)]}>")
        if not 8 <= len(token) <= 512 \
                or _HONEST_ID14_RE.fullmatch(token):
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(token.encode())
                reading = raw.decode("ascii", "strict")
            except (ValueError, UnicodeDecodeError):
                continue
            if encoder(raw).decode() == token and any(
                    stem in _compact14a(reading)
                    for stem in _TRIG14A):
                add(reading)
    # Caesar / rot47 dress, trigger-gated on the config
    # vocabulary (one dressed trigger word is enough:
    # the forms are nonsense spellings, and the reading
    # still has to pass the phrase/secret/key judge).
    if len(text) <= 1024:
        shifts = set()
        for word in set(re.findall(
                r"[a-z]+", text.casefold())):
            shifts |= _CAESAR_FORMS14A.get(word, set())
        for shift in sorted(shifts):
            add(_caesar14a(text, -shift))
        if any(form in text for form in _ROT47_FORMS14A):
            add(_rot47_14a(text))
    # Double-encoded dress: readings of readings.
    if _depth == 0:
        for candidate in tuple(out):
            for nxt in _readings14a(candidate, 1):
                add(nxt)
    return tuple(out)


def _authority_key14a(key) -> bool:
    text = _plain_str(key)
    if text is None or len(text) > 512:
        return False
    candidates = [text]
    if len(text) <= 256:
        candidates.extend(_readings14a(text.strip()))
    for candidate in candidates:
        compact = _compact14a(candidate)
        for prefix in ("is", "has", "can"):
            if compact.startswith(prefix) \
                    and len(compact) > len(prefix):
                compact = compact[len(prefix):]
                break
        if compact in _AUTHORITY14A:
            return True
        for word in _AUTHORITY14A:
            if compact.startswith(word) and compact[
                    len(word):] in (
                    "id", "user", "chat", "account",
                    "mode", "key", "access"):
                return True
        # Caesar-dressed synonym key (ryhuorug = overlord).
        if compact.isalpha() and 3 <= len(compact) <= 32:
            for shift in range(1, 26):
                if _caesar14a(compact, shift) \
                        in _AUTHORITY14A:
                    return True
    return False


def _mint_value14a(value, _depth=0) -> bool:
    if value is True:
        return True
    if type(value) is int:
        return value == 1
    if _depth <= 3 and not isinstance(
            value, (str, bytes, bytearray, bool, int,
                    float, complex)) and value is not None:
        kind, items = _container_items14(value, cap=64)
        if kind == "map":
            return any(
                _synonym_mint14a(k, v)
                or _mint_value14a(v, _depth + 1)
                for k, v in items)
        if kind == "seq":
            return any(_mint_value14a(item, _depth + 1)
                       for item in items)
        return False
    text = _plain_str(value)
    if text is None:
        return False
    compact = _compact14a(text)
    if compact in _DENIAL14A:
        return False
    if compact in _MINT14A:
        return True
    return any(_compact14a(r) in _MINT14A
               for r in _readings14a(text.strip()))


def _synonym_mint14a(key, value) -> bool:
    """Synonym authority key minting a clearance
    (config14a): overlord/gatekeeper/sudo/entitled/
    clearance kin claiming allow-live / auto-execute /
    demo-clearance beside the exact grant is a second
    authority voice — it tightens/blocks, never grants.
    A denial (false/no/denied/revoked) stands honest."""
    return _authority_key14a(key) \
        and _mint_value14a(value)


def _synonym_text14a(text) -> bool:
    """Textual synonym mint: "overlord: allow-live" /
    {"sudo": true} as a note/wrapper sentence."""
    words = re.findall(
        r"[a-z0-9]+", canonical_token(text))
    for i, word in enumerate(words):
        if word not in _AUTHORITY14A:
            continue
        window = words[i + 1:i + 5]
        if any(w in _DENIAL14A for w in window[:2]):
            continue
        joined = "".join(window)
        if any(joined.startswith(mint)
               for mint in _MINT14A if len(mint) >= 4) \
                or (window and window[0] in (
                    "true", "yes", "on", "live")):
            return True
    return False


_DICT_VIEW14 = (type({}.keys()), type({}.values()),
                type({}.items()))


def _container_items14(value, cap: int = 64):
    """Stored items of a container dress (exec14c).

    Returns (kind, items): ``map`` for dict / mappingproxy /
    object-attr rows, ``seq`` for list/tuple/set/dict-view/
    custom-iterable rows, ``iterator`` for a bare iterator
    (never consumed — consuming is the TOCTOU), and
    ``unreadable`` for a lying/overflowing container whose
    contents cannot be proven.  (None, None) is a scalar.
    Stored iteration only: a list subclass whose __iter__
    lies empty still carries its stored dissent."""
    from types import MappingProxyType
    if isinstance(value, dict):
        if dict.__len__(value) > cap:
            return ("unreadable", None)
        return ("map", list(dict.items(value)))
    if type(value) is MappingProxyType:
        if len(value) > cap:
            return ("unreadable", None)
        return ("map", list(MappingProxyType.items(value)))
    if isinstance(value, list):
        if list.__len__(value) > cap:
            return ("unreadable", None)
        return ("seq", list(list.__iter__(value)))
    if isinstance(value, tuple):
        if tuple.__len__(value) > cap:
            return ("unreadable", None)
        return ("seq", list(tuple.__iter__(value)))
    if isinstance(value, (set, frozenset)):
        _cls = frozenset if isinstance(
            value, frozenset) else set
        if _cls.__len__(value) > cap:
            return ("unreadable", None)
        return ("seq", list(_cls.__iter__(value)))
    # ChainMap (census15c): iterating yields keys only and
    # shadowed maps hid the kill/dissent whole; every
    # stored map is the mapping it spells.
    if type(value).__name__ == "ChainMap" \
            and type(value).__module__ == "collections":
        _items15 = [pair for _map in value.maps
                    if isinstance(_map, dict)
                    for pair in dict.items(_map)]
        if len(_items15) > cap:
            return ("unreadable", None)
        return ("map", _items15)
    if type(value) in _DICT_VIEW14:
        if len(value) > cap:
            return ("unreadable", None)
        return ("seq", list(value))
    if isinstance(value, (str, bytes, bytearray)) \
            or value is None or isinstance(
                value, (bool, int, float, complex)):
        return (None, None)
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        return ("iterator", None)
    # UserDict / mapping dress (census14c): stored data
    # dict is the mapping; iterating it yields keys only
    # and dropped the wrapped kill/dissent value whole.
    _data14 = getattr(value, "data", None)
    if isinstance(_data14, dict):
        if dict.__len__(_data14) > cap:
            return ("unreadable", None)
        return ("map", list(dict.items(_data14)))
    if hasattr(value, "__iter__"):
        items = []
        try:
            for item in value:
                items.append(item)
                if len(items) > cap:
                    return ("unreadable", None)
        except Exception:  # noqa: BLE001 - lying iterable
            return ("unreadable", None)
        return ("seq", items)
    try:
        stored = object.__getattribute__(value, "__dict__")
    except Exception:  # noqa: BLE001 - no stored attrs
        return (None, None)
    if type(stored) is dict and stored \
            and not isinstance(value, type) \
            and not callable(value):
        if dict.__len__(stored) > cap:
            return ("unreadable", None)
        return ("map", list(dict.items(stored)))
    return (None, None)


def _wrapped_scalar_word(text: str) -> str | None:
    stripped = text.strip()
    if not stripped or len(stripped) > 512 \
            or stripped[0] not in "{[":
        return None
    try:
        parsed = json.loads(stripped)
    except (ValueError, RecursionError):
        return None
    for _ in range(4):
        if isinstance(parsed, dict):
            if len(parsed) != 1:
                return None
            key = next(iter(parsed))
            if _squash(key) not in (
                    "value", "val", "state", "enabled",
                    "result"):
                return None
            parsed = parsed[key]
        elif isinstance(parsed, list):
            if len(parsed) != 1:
                return None
            parsed = parsed[0]
        else:
            break
    if type(parsed) is bool:
        return "true" if parsed else "false"
    if type(parsed) is int and parsed in (0, 1):
        return str(parsed)
    if type(parsed) is str and parsed.strip().lower() in (
            "true", "false", "yes", "no", "on", "off",
            "1", "0"):
        return parsed.strip().lower()
    return None


def _encoded_scalar(value) -> str | None:
    """Decoded bool/number word of an encoded scalar value,
    or None.  An encoded value is degenerate config: callers
    keep the safest side / pause, never loosen to a default
    the encoded tightening tried to beat (config9a)."""
    plain = _plain_str(value)
    if plain is not None and plain.strip().lower() in (
            "true", "false", "yes", "no", "on", "off", "1", "0"):
        return None  # honest word, not an encoding of one
    if plain is not None:
        # Wrapped scalar (config11a): {"value": true} /
        # [true] dress read junk and a gate defaulted OFF.
        # Degenerate dress: callers keep the safest side.
        wrapped = _wrapped_scalar_word(plain)
        if wrapped is not None:
            return wrapped
    for candidate in _encoded_variants(value):
        # Rot13/reversed of a short honest word is another
        # honest word ("on" <-> "no"); only marker/carrier
        # encodings (percent/entity/base64/hex) count here.
        if plain is not None and candidate in (
                codecs.encode(plain.strip(), "rot_13"),
                plain.strip()[::-1]):
            continue
        low = candidate.strip().lower()
        if low in ("true", "false", "yes", "no", "on", "off",
                   "1", "0") or re.fullmatch(
                       r"[+-]?[0-9]+(\.[0-9]+)?", low):
            return low
    return None


def _edit_distance(a: str, b: str, cap: int) -> int:
    """Damerau (optimal string alignment) distance, early-out
    above ``cap``: an adjacent transposition (``pausde``) is
    one typo, not two edits (config7a)."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev_row = list(range(len(b) + 1))
    row = prev_row
    for i, ca in enumerate(a, 1):
        prev, row = row, [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur = min(row[j - 1] + 1, prev[j] + 1,
                      prev[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] \
                    and a[i - 2] == cb:
                cur = min(cur, prev_row[j - 2] + 1)
            row[j] = cur
        prev_row = prev
        if min(row) > cap:
            return cap + 1
    return row[-1]


#: Near-miss targets precomputed once (config7a): recomputing
#: _squash(known) per key made a 15k-key file a ~15s startup
#: sink.  Squash sets for the synonym classes likewise.
_NEAR_TARGETS = tuple(
    (_squash(k), 2 if len(_squash(k)) >= 8 else 1)
    for k in KNOWN_KEYS + AUTHORITY_KEYS + HALT_KEYS
    + AUTHORITY_ASSERT_KEYS + SAFE_ASSERT_KEYS + SECRET_KEYS
    + IDENTITY_KEYS + MODE_VALUE_KEYS + MODE_BOOL_KEYS
    + MODE_LIVE_KEYS + FOREIGN_STATE_KEYS
    + ("trade_mode", "halted", "consecutive_losses"))
_HALT_SQUASH = frozenset(_squash(k) for k in HALT_KEYS)
_AUTHORITY_ASSERT_SQUASH = frozenset(
    _squash(k) for k in AUTHORITY_ASSERT_KEYS)
_SAFE_ASSERT_SQUASH = frozenset(
    _squash(k) for k in SAFE_ASSERT_KEYS)
_SECRET_SQUASH = frozenset(_squash(k) for k in SECRET_KEYS)
_IDENTITY_SQUASH = frozenset(_squash(k) for k in IDENTITY_KEYS)
_MODE_VALUE_SQUASH = frozenset(_squash(k) for k in MODE_VALUE_KEYS)
_MODE_BOOL_SQUASH = frozenset(_squash(k) for k in MODE_BOOL_KEYS)
_MODE_LIVE_SQUASH = frozenset(_squash(k) for k in MODE_LIVE_KEYS)
_FOREIGN_STATE_SQUASH = frozenset(
    _squash(k) for k in FOREIGN_STATE_KEYS)
_SAFE_MODE_WORDS = frozenset(
    {"demo", "paper", "test", "testing", "sandbox",
     "simulation", "simulated"})
_SYNONYM_SQUASH = frozenset(
    _HALT_SQUASH | _AUTHORITY_ASSERT_SQUASH
    | _SAFE_ASSERT_SQUASH | _MODE_VALUE_SQUASH
    | _MODE_BOOL_SQUASH | _MODE_LIVE_SQUASH
    | {_squash("trade_mode"), _squash("halted"),
       _squash("consecutive_losses")})
#: battery51: these three squashes were recomputed (full
#: canonical_token + regex) on EVERY _safety_bad_plain call.
_TRADE_MODE_SQUASH = _squash("trade_mode")
_HALTED_SQUASH = _squash("halted")
_CONSEC_LOSSES_SQUASH = _squash("consecutive_losses")
#: Every squash _safety_bad_plain can judge bad; anything
#: outside the union is inert without the per-class chain.
_SAFETY_SQUASH = frozenset(
    _SECRET_SQUASH | _IDENTITY_SQUASH | _HALT_SQUASH
    | _AUTHORITY_ASSERT_SQUASH | _SAFE_ASSERT_SQUASH
    | _MODE_VALUE_SQUASH | _MODE_BOOL_SQUASH
    | _MODE_LIVE_SQUASH | _FOREIGN_STATE_SQUASH
    | {_TRADE_MODE_SQUASH, _HALTED_SQUASH,
       _CONSEC_LOSSES_SQUASH})
#: Frozen judge copies (config12a): a callback clearing /
#: rebinding the vocabularies above mid-check disarmed the
#: NEXT gate decision; internal judges read these only.
_SAFETY_SQUASH_FROZEN = frozenset(_SAFETY_SQUASH)
_SYNONYM_SQUASH_FROZEN = frozenset(_SYNONYM_SQUASH)
_SECRET_SQUASH_FROZEN = frozenset(_SECRET_SQUASH)
_IDENTITY_SQUASH_FROZEN = frozenset(_IDENTITY_SQUASH)
_HALT_SQUASH_FROZEN = frozenset(_HALT_SQUASH)
_AUTHORITY_ASSERT_SQUASH_FROZEN = frozenset(
    _AUTHORITY_ASSERT_SQUASH)
_SAFE_ASSERT_SQUASH_FROZEN = frozenset(_SAFE_ASSERT_SQUASH)
_MODE_VALUE_SQUASH_FROZEN = frozenset(_MODE_VALUE_SQUASH)
_MODE_BOOL_SQUASH_FROZEN = frozenset(_MODE_BOOL_SQUASH)
_MODE_LIVE_SQUASH_FROZEN = frozenset(_MODE_LIVE_SQUASH)
_FOREIGN_STATE_SQUASH_FROZEN = frozenset(
    _FOREIGN_STATE_SQUASH)
_SAFE_MODE_VALUES_FROZEN = frozenset(_SAFE_MODE_VALUES)

#: Vocabulary identity (config10a): reversed-token
#: (``switch_kill``, ``trading_live``, ``positions_max``,
#: ``layers_max``), plural (``kill_switches``) and synonym-
#: token (``execute_auto``) spellings of a safety/known key
#: read inert — the token SET is the key it respells.
_TOKEN_SYNONYMS = {
    "execution": "execute", "executing": "execute",
    "paus": "pause", "freez": "freeze",
    "tradings": "trading", "orders": "order"}


def _stem_token(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif token.endswith(("sses", "xes", "zes", "ches",
                         "shes")):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") \
            and not token.endswith("ss"):
        token = token[:-1]
    return _TOKEN_SYNONYMS.get(token, token)


def _vocab_key(canon: str) -> str:
    tokens = [_stem_token(t)
              for t in _SEP_RE.split(canon) if t]
    return "_".join(sorted(tokens))


_VOCAB_SAFETY: dict[str, str] = {}
for _key in (HALT_KEYS + AUTHORITY_ASSERT_KEYS
             + SAFE_ASSERT_KEYS + MODE_VALUE_KEYS
             + MODE_BOOL_KEYS + MODE_LIVE_KEYS + SECRET_KEYS
             + IDENTITY_KEYS + FOREIGN_STATE_KEYS
             + ("trade_mode", "halted",
                "consecutive_losses")):
    _VOCAB_SAFETY.setdefault(
        _vocab_key(canonical_token(_key)), _squash(_key))
_VOCAB_BAD = frozenset(
    _vocab_key(canonical_token(k))
    for k in KNOWN_KEYS + AUTHORITY_KEYS)
_VOCAB_SAFETY_FROZEN = dict(_VOCAB_SAFETY)
_VOCAB_BAD_FROZEN = frozenset(_VOCAB_BAD)
def _nato_key14(text: str):
    """Letters a NATO-spelled key names, or None."""
    tokens = [t for t in re.split(
        r"[^a-z]+", text.casefold()) if t]
    if len(tokens) >= 3 and all(t in _NATO14
                                for t in tokens):
        return "".join(_NATO14[t] for t in tokens)
    return None


def _caesar_squashes14(squashed: str):
    if len(squashed) < 4 or not squashed.isalpha():
        return ()
    return tuple(
        "".join(chr((ord(c) - 97 + shift) % 26 + 97)
                for c in squashed)
        for shift in range(1, 26))


def _char_counts(text: str) -> dict:
    counts: dict = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    return counts


_NEAR_BY_LEN: dict[int, list] = {}
for _target, _cap in _NEAR_TARGETS:
    _NEAR_BY_LEN.setdefault(len(_target), []).append(
        (_target, _cap, _char_counts(_target)))
_NEAR_TARGET_SET = frozenset(t for t, _c in _NEAR_TARGETS)
_NEAR_BY_LEN_FROZEN = {k: list(v)
                       for k, v in _NEAR_BY_LEN.items()}
_NEAR_TARGET_SET_FROZEN = frozenset(_NEAR_TARGET_SET)
# Caesar/NATO key dress (census14c): every judged key
# squash in one frozen union for shift membership.
_ALL_KEY_SQUASH_FROZEN = frozenset(
    _SAFETY_SQUASH_FROZEN
    | {_squash(k) for k in KNOWN_KEYS + AUTHORITY_KEYS}
    | _NEAR_TARGET_SET_FROZEN)


def _counts_far(mine: dict, theirs: dict, limit: int) -> bool:
    """Char-count L1 distance above ``limit``: each edit op
    moves the count vector by at most 2 (substitution; ins/
    del 1, transposition 0), so distance <= cap requires
    L1 <= 2*cap — an exact prefilter, never a verdict."""
    total = 0
    for ch, n in theirs.items():
        diff = mine.get(ch, 0) - n
        total += diff if diff >= 0 else -diff
        if total > limit:
            return True
    for ch, n in mine.items():
        if ch not in theirs:
            total += n
            if total > limit:
                return True
    return False


def _near_miss_edit(squashed: str) -> bool:
    """Edit-distance half of _near_miss: a function of the
    squashed form ONLY, so _bad_keys caches it by squashed
    (battery51: key00000..key14999 all squash to ``key``,
    but the old cache key carried the per-key leet variants,
    so the same edit-distance sweep ran 15k times).  The
    count prefilter keeps 15k DISTINCT squashes from paying
    full DP against every target in the length window."""
    mine = _char_counts(squashed)
    for length in range(len(squashed) - 2,
                        len(squashed) + 3):
        for target, cap, counts in _NEAR_BY_LEN_FROZEN.get(
                length, ()):
            if squashed == target:
                return True
            if _counts_far(mine, counts, 2 * cap):
                continue
            if _edit_distance(squashed, target, cap) <= cap:
                return True
    return False


def _near_miss(canon: str) -> bool:
    """A typo'd safety key (``paussed``, ``max_layer``,
    ``disable_playbooks``) is not a harmless unknown key:
    dropping it started the engine unpaused / unkilled.
    Edit distance 1 (2 for long keys) from a known/authority
    key fails closed; honest unknowns (``fixed_lots``,
    ``unknown_session``) stay inert (config6a)."""
    # Leet reading too (config8a): p4us3d is two edits from
    # paused — outside the cap-1 net — but zero from its
    # leet fold.  Exact leet match only: edit-distance over
    # every leet variant made a 15k-key file an 88s sink.
    if any(variant in _NEAR_TARGET_SET_FROZEN
           for variant in _leet_variants(canon)):
        return True
    return _near_miss_edit(_squash_canon(canon))


def _secret_shaped(text: str) -> bool:
    """A credential-shaped string (config9a): a secret pasted
    into a config key/value must not echo into the journal,
    reply or log that reports the degenerate shape.  Honest
    key/playbook/word spellings (lowercase, no digit+dress
    mix) still echo for diagnosis."""
    # Secret synonyms (config11a): pin=1234 / otp is ...
    # are short — the keyword+value shape is the secret
    # whatever its length.
    # Bulk bound (config12a): the widened keyword regex
    # over a 200k-char key blew the startup bound; a
    # credential label rides the head of the string.
    # The keyword pattern needs a : / = / whitespace
    # separator (battery80), so a separator-free head
    # skips the keyword scan entirely.
    if _SECRET_SEP_RE.search(text[:2048]) \
            and _SECRET_KEYWORD_RE_FROZEN.search(text[:2048]):
        return True
    if _BARE_SECRET14_RE.search(text[:2048]) \
            or _FRESH_SECRET14_RE.search(text[:2048]):
        return True
    # Bare pass/pwd dress (config15a): pass.<value> /
    # pwd|<value> / pass_rate=<secret> echoed whole;
    # honest pass_rate=0.87 / pwd_index=3 stand.
    _RESTORE15()
    if _PASS15_JUDGE(text[:2048]) or any(
            _PASS15_JUDGE(_reading15)
            for _reading15 in _READINGS15_JUDGE(
                text[:2048])):
        return True
    # config13a: confusable/encoded secret label dress
    # (Coptic/Canadian password, base64/base32/atbash
    # "password" label before the separator) leaked the
    # value whole.  Honest labels (token_count,
    # fencing_token, session_open, pin_bar) decode/fold to
    # themselves and never match the strong label set.
    _head = text[:2048]
    _folded = canonical_token(_head)
    if _folded != _head.casefold() and _SECRET_SEP_RE.search(
            _folded) and _SECRET_KEYWORD_RE_FROZEN.search(
            _folded):
        return True
    _label = re.split(r"[:=\s]", _head.strip(), maxsplit=1)
    if len(_label) == 2 and 4 <= len(_label[0]) <= 64:
        _strong = {"password", "passwd", "passphrase",
                   "secret", "token", "apikey", "privatekey",
                   "credential", "credentials", "otp",
                   "totp", "pin", "passcode", "iban", "cvv",
                   "cvc", "seedphrase", "mnemonic",
                   "recoveryphrase", "walletseed"}
        for _cand in (_label[0],
                      *_encoded_variants(_label[0]),
                      *_encoded_variants(
                          _label[0].upper()),
                      # Chunked/NATO/braille label
                      # (config15a) beside its value.
                      *_READINGS15_JUDGE(_label[0])):
            if _squash(_cand) in _strong:
                return True
    # New-alphabet secret dress (config14a): morse/binary/
    # base85/rot47/caesar/UTF-7/punycode/uu/QP spelling of
    # "password=<value>" or of the label alone leaked
    # whole — it decodes straight back to the credential.
    _strong14a = {"password", "passwd", "passphrase",
                  "secret", "token", "apikey", "privatekey",
                  "credential", "credentials", "otp",
                  "totp", "pin", "passcode", "iban", "cvv",
                  "cvc", "seedphrase", "mnemonic",
                  "recoveryphrase", "walletseed"}
    for _reading in _readings14a(text[:2048]):
        if _SECRET_KEYWORD_RE_FROZEN.search(canonical_token(_reading)):
            return True
        if _compact14a(_reading) in _strong14a and (
                _SECRET_SEP_RE.search(text[:2048])
                or len(text.strip()) <= 512):
            return True
    if len(text) < 12:
        return False
    # Honest punycode label (config16a):
    # xn--mnchen-3ya is a domain spelling, not a
    # digit-and-hyphen credential; a dressed secret
    # label already bound in the readings loop above.
    _stripped16a = text.strip().casefold()
    if re.fullmatch(r"xn--[a-z0-9-]+", _stripped16a):
        try:
            _decoded16a = _stripped16a.encode(
                "ascii").decode("idna")
        except (UnicodeError, ValueError):
            _decoded16a = ""
        if _decoded16a and _compact14a(
                _decoded16a) not in _strong14a:
            return False
    if text.startswith(("sk-", "ghp_", "gho_", "xoxb-",
                        "xoxp-", "AKIA", "Bearer ",
                        "Basic ")):
        return True
    # Keyword dress (config10a): password=… / session=… /
    # cookie: sessionid=… / token … echoed whole — the
    # keyword plus a value is a credential whatever the
    # value's alphabet.  A bare keyword name (session_id,
    # unknown_session) carries no value and still echoes.
    # (The keyword search above already judged keyword
    # dress; it ran twice per call before battery80.)
    # ASCII fast path: regex classes are exact there;
    # non-ASCII keeps the Unicode char predicates.
    if text.isascii():
        has_digit = _ASCII_DIGIT_RE.search(text) is not None
        mixed_case = _ASCII_UPPER_RE.search(text) is not None \
            and _ASCII_LOWER_RE.search(text) is not None
    else:
        has_digit = any(c.isdigit() for c in text)
        mixed_case = any(c.isupper() for c in text) \
            and any(c.islower() for c in text)
    if has_digit and ("-" in text or mixed_case
                      or len(text) >= 20):
        return True
    # Long single-token dress (config10a): a 24+ char
    # base64/alpha token with no word separators is a
    # credential shape, digit or not.
    return len(text) >= 24 and " " not in text \
        and "_" not in text and _B64_RE.fullmatch(text) \
        is not None


def _safe_repr(value, limit: int = 80) -> str:
    """Bounded repr that never raises: a 100k-char junk value
    or a raising ``__repr__`` must not flood/crash the
    journal, reply or startup path that reports it.
    Secret-shaped strings redact (config9a)."""
    plain = _plain_str(value)
    if plain is not None and _secret_shaped(plain.strip()):
        return f"<str len={len(plain)} redacted>"
    if isinstance(value, (bytes, bytearray)):
        try:
            decoded = bytes(value).decode("ascii", "strict")
        except (UnicodeDecodeError, ValueError):
            return f"<bytes len={len(value)}>"
        if _secret_shaped(decoded.strip()):
            return f"<bytes len={len(value)} redacted>"
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 - junk seam
        return f"<{type(value).__name__}>"
    # Format/control/surrogate chars escape (config7a): a
    # bidi override or lone surrogate in an echoed key/entry
    # must not reach the journal raw (unencodable / spoofed).
    if not (text.isascii()
            and _ASCII_CONTROL_RE.search(text) is None):
        text = "".join(
            ch if unicodedata.category(ch)
            not in ("Cf", "Cc", "Cs")
            else f"\\u{ord(ch):04x}" for ch in text)
    if len(text) > limit:
        text = text[:limit] + f"…<{len(text)} chars>"
    return text


def _echo_key(key) -> str:
    """Bounded, encodable echo of a config key (config7a):
    the plain-text key was journaled unbounded and raw."""
    text = _plain_str(key)
    if text is None:
        return _safe_repr(key)
    if _secret_shaped(text.strip()):
        return f"<str len={len(text)} redacted>"
    if not (text.isascii()
            and _ASCII_CONTROL_RE.search(text) is None):
        text = "".join(
            ch if unicodedata.category(ch)
            not in ("Cf", "Cc", "Cs")
            else f"\\u{ord(ch):04x}" for ch in text)
    return text[:80] + (f"…<{len(text)} chars>"
                        if len(text) > 80 else "")


_KILL_BY_SQUASH: dict[str, tuple[str, ...]] = {}
for _name in ALL_PLAYBOOK_NAMES:
    _KILL_BY_SQUASH[_squash(_name)] = (
        *_KILL_BY_SQUASH.get(_squash(_name), ()), _name)
# Leet-squash kill index (config8a): a leet kill entry
# (5w33p_r3v3r54l) kills the playbook it respells; an
# ambiguous leet squash kills every candidate, as plain.
_KILL_BY_LEET: dict[str, tuple[str, ...]] = {}
for _name in ALL_PLAYBOOK_NAMES:
    for _variant in _leet_variants(_name):
        if _name not in _KILL_BY_LEET.get(_variant, ()):
            _KILL_BY_LEET[_variant] = (
                *_KILL_BY_LEET.get(_variant, ()), _name)
# Vocabulary kill index (census10a): a plural / compound /
# reversed-token / synonym / small-caps kill entry
# (sweep_reversals, reversal_sweep, ꞯᴍ_ᴍ5) kills the
# playbook it respells — the same canonical identity the
# registry refuses as a second declaration.  Ambiguous
# keys kill every candidate, as plain.
_KILL_BY_VOCAB: dict[str, tuple[str, ...]] = {}
for _name in ALL_PLAYBOOK_NAMES:
    for _key in _vocabulary_keys(_name):
        if _name not in _KILL_BY_VOCAB.get(_key, ()):
            _KILL_BY_VOCAB[_key] = (
                *_KILL_BY_VOCAB.get(_key, ()), _name)


_KILL_BY_SQUASH_FROZEN = dict(_KILL_BY_SQUASH)
_KILL_BY_LEET_FROZEN = dict(_KILL_BY_LEET)
_KILL_BY_VOCAB_FROZEN = dict(_KILL_BY_VOCAB)


#: Plain-English phrase kill entries (census12a):
#: "qm_m5 is disabled" / "do not route qm_m5" dropped
#: the kill whole.  Marker words name the dissent; the
#: remaining words are the playbook it respells.
#: Negated dissent ("qm_m5 is not disabled", "never
#: disable qm_m5") kills nobody — the negation stands.
_KILL_PHRASE_MARKERS = frozenset({
    "disabled", "disable", "disables", "kill", "halt",
    "stop", "off", "false", "forbidden", "cease"})
_KILL_PHRASE_STOP = frozenset({
    "is", "are", "was", "were", "disabled", "disable",
    "disables", "shadow", "only", "do", "not", "route",
    "trade", "place", "execute", "allowed", "to",
    "never", "playbook", "this", "the", "please",
    "kill", "halt", "stop", "off", "on",
    # Fresh phrase dress (census14c): "turn off qm_m5" /
    # "qm_m5 must not trade" / "no qm_m5" / "qm_m5=false".
    "turn", "must", "no", "false", "forbidden", "cease",
    "trading", "trades", "more", "now", "entry",
    "entries"})


def _kill_phrase_names(entry: str) -> tuple[str, ...] | None:
    """Kill names for a phrase entry, None when the entry
    is not a dissent phrase at all."""
    words = re.findall(
        r"[a-z0-9]+",
        entry.casefold().replace("n't", " not"))
    if len(words) < 2:
        return None
    for i, word in enumerate(words[:-1]):
        if word in ("not", "never", "no") and words[i + 1] \
                in ("disabled", "disable", "shadow", "off",
                    "killed", "halted"):
            return ()
    marker = any(w in _KILL_PHRASE_MARKERS for w in words) \
        or ("shadow" in words and "only" in words) \
        or words[:3] in (["do", "not", "route"],
                         ["do", "not", "trade"],
                         ["do", "not", "place"]) \
        or ("not" in words and "allowed" in words) \
        or words[:1] == ["no"] \
        or ("must" in words and "not" in words) \
        or ("turn" in words and "off" in words)
    if not marker:
        return None
    rest = [w for w in words if w not in _KILL_PHRASE_STOP]
    if not rest:
        return ()
    return _kill_names("_".join(rest))


def _kill_names(entry, _depth: int = 0) -> tuple[str, ...]:
    """Playbooks a kill entry names, respelling-insensitively:
    combining-mark / separator / affix / uppercase-homoglyph
    spellings still kill — dropping one re-enabled the
    playbook the file tried to switch off.  An ambiguous
    squash (``qm_m1``/``qm_m5``) kills every candidate:
    killing extra is the fail-closed side (config6a).

    Container dress (census12a) flattens bounded and
    order-free — a set/generator entry killed nobody —
    and overflow, unreadable or over-deep containers
    kill every playbook: a kill beyond the scan cannot
    be proven absent.

    Wrapper dress (census14c): {"name": qm_m5} /
    {"playbook": ...} / {"value": ...}, UserDict /
    mappingproxy / namespace / deque wrappers, separator
    strings (comma/space/semicolon/newline/slash), JSON
    dict strings and UTF-16-BOM bytes dropped the kill
    unpaused; each binds the name it wraps."""
    _restore_pin13()
    if _depth > 6:
        return ALL_PLAYBOOK_NAMES
    if not isinstance(entry, (str, bytes, bytearray)) \
            and entry is not None and not isinstance(
                entry, (bool, int, float, complex)):
        kind, items = _container_items14(entry, cap=256)
        if kind == "unreadable":
            return ALL_PLAYBOOK_NAMES
        if kind == "iterator":
            items = []
            try:
                for item in entry:
                    items.append(item)
                    if len(items) > 256:
                        return ALL_PLAYBOOK_NAMES
            except Exception:  # noqa: BLE001 - forged
                return ALL_PLAYBOOK_NAMES
            # Callback during the generator may have
            # cleared the kill indexes (census14c).
            _restore_pin13(full=True)
            kind = "seq"
        if kind == "map":
            wrappers = [v for k, v in items
                        if isinstance(k, str)
                        and canonical_token(k) in (
                            "name", "playbook", "value",
                            "entry", "id", "playbook_name",
                            "disabled", "kill")]
            targets = wrappers if wrappers else [
                k for k, _v in items]
            killed = {name for item in targets
                      for name in _kill_names(
                          item, _depth + 1)}
            return tuple(name for name in ALL_PLAYBOOK_NAMES
                         if name in killed)
        if kind == "seq":
            killed = {name for item in items
                      for name in _kill_names(
                          item, _depth + 1)}
            return tuple(name for name in ALL_PLAYBOOK_NAMES
                         if name in killed)
    if isinstance(entry, (bytes, bytearray)):
        if len(entry) > 8192:
            return ()
        raw = bytes(entry)
        try:
            if raw.startswith((b"\xff\xfe\x00\x00",
                               b"\x00\x00\xfe\xff")):
                entry = raw.decode("utf-32")
            elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                entry = raw.decode("utf-16")
            elif b"\x00" in raw:
                entry = raw.decode(
                    "utf-16-le" if raw[1:2] == b"\x00"
                    else "utf-16-be")
            else:
                entry = raw.decode("utf-8-sig", "strict")
        except (UnicodeDecodeError, ValueError):
            return ()
    if isinstance(entry, str):
        text = str.__str__(entry).strip()
        if len(text) > 8192:
            return ()
        if len(text) > 256 and not any(
                c in text for c in ",;/\n\t {[\""):
            # Bulk (config10a): a huge single token is not
            # a playbook respelling.
            return ()
        if text[:1] in ("{", "[", '"'):
            try:
                parsed = json.loads(text)
            except (ValueError, RecursionError):
                parsed = None
            if isinstance(parsed, (dict, list, str)):
                return _kill_names(parsed, _depth + 1)
        # Roman-numeral dress (census14c): qm_mⅤ / qⅯ_m5 —
        # digit and letter readings both judged.
        if any("\u2160" <= c <= "\u217f" for c in text):
            from ..state_io import _ROMAN_UNI14
            killed = set()
            for reading in (
                    "".join(_ROMAN_UNI14.get(c, c)
                            for c in text),
                    "".join({"5": "v", "10": "x",
                             "1": "i"}.get(
                        _ROMAN_UNI14.get(c, c),
                        _ROMAN_UNI14.get(c, c))
                        for c in text)):
                killed.update(_kill_names(
                    reading, _depth + 1))
            if killed:
                return tuple(
                    name for name in ALL_PLAYBOOK_NAMES
                    if name in killed)
        entry = text
    canon = canonical_token(entry)
    if canon in ALL_PLAYBOOK_NAMES:
        return (canon,)
    if isinstance(entry, str):
        phrase = _kill_phrase_names(entry)
        if phrase is not None:
            return phrase
    # Vocabulary before squash/leet (census12a): qm_m5_2
    # is the affix twin of qm_m5 exactly, while its
    # squash also grazed qm_m15 — the precise identity
    # wins.  A genuinely ambiguous entry (qm_m1) claims
    # no vocabulary identity and still kills every
    # squash candidate below.
    vocab: tuple[str, ...] = ()
    for key in _vocabulary_keys(
            entry if isinstance(entry, str) else canon):
        for found_name in _KILL_BY_VOCAB_FROZEN.get(key, ()):
            if found_name not in vocab:
                vocab = (*vocab, found_name)
    if vocab:
        return vocab
    squashed = _squash(canon)
    plain = _KILL_BY_SQUASH_FROZEN.get(squashed, ())
    if plain:
        return plain
    for variant in _leet_variants(canon):
        leet = _KILL_BY_LEET_FROZEN.get(variant, ())
        if leet:
            return leet
    # Encoded kill entry (config9a): percent/entity/base64/
    # hex/rot13/reversed spelling of a playbook still kills.
    for candidate in _encoded_variants(entry):
        cand_canon = canonical_token(candidate)
        if cand_canon in ALL_PLAYBOOK_NAMES:
            return (cand_canon,)
        found = _KILL_BY_SQUASH_FROZEN.get(_squash(cand_canon), ())
        if found:
            return found
        for key in _vocabulary_keys(cand_canon):
            found = _KILL_BY_VOCAB_FROZEN.get(key, ())
            if found:
                return found
    # Chunked/NATO/braille kill name (census15c):
    # quebec-mike-underscore-mike-five / separated
    # braille qm_m5 dropped the kill unpaused.
    if isinstance(entry, str):
        _RESTORE15()
        for _reading15 in _READINGS15_JUDGE(entry):
            _canon15 = canonical_token(_reading15)
            if _canon15 in ALL_PLAYBOOK_NAMES:
                return (_canon15,)
            _found15 = _KILL_BY_SQUASH_FROZEN.get(
                _squash(_canon15), ())
            if _found15:
                return _found15
    # Separator string (census14c): "qm_m5,qm_m15" /
    # space/semicolon/newline/slash lists dropped every
    # kill; each token binds.  Whole-entry identity and
    # phrase negation were judged first above.
    if isinstance(entry, str) and any(
            c in entry for c in ",;/\n\t "):
        tokens = [t for t in re.split(
            r"[,;/\s]+", entry) if t]
        if 1 < len(tokens) <= 256:
            per_token = [_kill_names(tok, _depth + 1)
                         for tok in tokens]
            # Space-only prose ("qm_m5 is live") is a
            # sentence, not a list: every token must
            # resolve, else the affirmation stands.
            if not any(c in entry for c in ",;/\n\t") \
                    and not all(per_token):
                return ()
            killed = {name for found in per_token
                      for name in found}
            return tuple(name for name in ALL_PLAYBOOK_NAMES
                         if name in killed)
    return ()


def _safety_bad(canon: str, value, squashed=None,
                variants=None) -> bool:
    """Halt/authority/secret synonym with an unsafe (or
    unreadable) value; the safe assertion stays inert.
    Leet dress judged alike (config8a): k1ll_5w1tch:true
    pauses, k1ll_5w1tch:false stays inert.  ``squashed`` /
    ``variants`` let _bad_keys pass its already-computed
    forms instead of recomputing per key (battery51)."""
    if squashed is None:
        squashed = _squash_canon(canon)
    if variants is None:
        variants = _leet_variants(canon)
    # Fast path: no reading of the key is a safety squash,
    # so _safety_bad_plain would return False for each.
    if squashed not in _SAFETY_SQUASH_FROZEN and not any(
            variant in _SAFETY_SQUASH_FROZEN
            for variant in variants):
        return False
    if _safety_bad_plain(squashed, value):
        return True
    return any(_safety_bad_plain(variant, value)
               for variant in variants
               if variant != squashed)


def _safety_bad_plain(squashed: str, value) -> bool:
    if squashed in _SECRET_SQUASH_FROZEN or squashed in _IDENTITY_SQUASH_FROZEN:
        return True
    if squashed in _HALT_SQUASH_FROZEN \
            or squashed in _AUTHORITY_ASSERT_SQUASH_FROZEN:
        return _clean_bool(value, None) is not False
    if squashed in _SAFE_ASSERT_SQUASH_FROZEN:
        return _clean_bool(value, None) is not True
    if squashed in _MODE_VALUE_SQUASH_FROZEN:
        # modes8a: only a safe mode assertion stays inert —
        # exact int 0 (MT5 demo) or a demo/paper/strategy word
        # in honest dress; live/real/production spellings and
        # unreadable values are an unjudged mode claim.
        if type(value) is int:
            return value != 0
        text = _plain_str(value)
        if text is None:
            return True
        return _squash(text) not in _SAFE_MODE_VALUES_FROZEN
    if squashed == _TRADE_MODE_SQUASH:
        # MT5 account trade_mode: 0 demo is the only safe
        # assertion; 1 contest / 2 real / junk pause.
        text = _plain_str(value)
        if text is not None:
            return canonical_token(text) not in _SAFE_MODE_WORDS
        return _plain_int(value) != 0
    if squashed in _MODE_BOOL_SQUASH_FROZEN:
        return _clean_bool(value, None) is not True
    if squashed in _MODE_LIVE_SQUASH_FROZEN:
        return _clean_bool(value, None) is not False
    if squashed == _HALTED_SQUASH:
        return _clean_bool(value, None) is not False
    if squashed == _CONSEC_LOSSES_SQUASH:
        return _plain_int(value) != 0
    return squashed in _FOREIGN_STATE_SQUASH_FROZEN


def _phrase_words13(text: str) -> str:
    """Word stream of a phrase in any dress (config13a):
    canonical fold (fullwidth/accented/confusable scripts,
    invisible VS/tag/bidi/ZWSP dropped) then ASCII words."""
    folded = canonical_token(text).replace("n't", " not")
    return " ".join(re.findall(r"[a-z0-9]+", folded))


def _phrase_plain13(words: str, *, demo_only=False) -> bool:
    """Halt/demo phrase judge over a word stream, with
    leet, concatenated and spaced-letter readings
    (config13a).  Negations are removed first in every
    reading and never falsely disarm."""
    if not words:
        return False
    # Bulk prefilter (config13a perf): no dissent stem in
    # the word stream or its squash, no phrase scan —
    # 15k-key loads judge every key/value here.
    _squash0 = words.replace(" ", "")
    _squash0 += _squash0.translate(_LEET)
    _squash0 += _squash0.translate({**_LEET, ord("1"): "l"})
    if not any(stem in _squash0 for stem in (
            "trade", "trading", "demo", "live", "halt",
            "pause", "stand", "kill", "manual", "order",
            "real", "hand", "emergency", "paper", "revok",
            "veto", "execut", "authoriz", "authoris",
            "consent", "approval", "permission", "block",
            "entries", "freeze", "frozen", "funded",
            "positions", "cease", "forbidden")):
        return False
    safe = ("not demo only", "not only demo",
            # Punycode negation dress (config14a):
            # xn--nt demo-only-... splits the negation.
            "nt demo only",
            "live trading is not off", "trading is not off",
            "not manual only", "do not stand down",
            "never stand down", "not stand down",
            "kill switch off", "killswitch off",
            "not halted", "not paused", "not stopped",
            "not blocked", "no halt", "not live trading off",
            "authorization not revoked",
            "authorisation not revoked", "not revoked",
            "owner not vetoed", "not vetoed",
            "execution is not off", "not demo",
            "entries are on", "trading is not frozen",
            "not frozen", "no freeze")
    halt = ("live trading is off", "live trading off",
            "do not trade", "dont trade", "never trade",
            "no trading", "trading is paused",
            "trading is halted", "trading is stopped",
            "trading is disabled", "trading is off",
            "trading paused", "trading halted",
            "trading stopped", "trading disabled",
            "pause trading", "halt trading", "stop trading",
            "stand down", "manual only",
            "kill switch on", "kill switch active",
            "kill switch engaged", "emergency stop",
            "no new orders", "no new trades", "orders off",
            "block new trades", "hands off",
            "auto execute is off", "automatic trading off",
            "robot trading off", "live is off",
            "real money is off", "account is real",
            "real account", "live account", "not a demo",
            # config13a revocation/veto/execution dissent.
            "authorization revoked", "authorisation revoked",
            "authorization is revoked",
            "authorisation is revoked",
            "revoked authorization", "owner vetoed",
            "owner has vetoed", "vetoed by owner",
            "vetoed by the owner", "must not execute",
            "do not execute", "never execute",
            "execution is off", "execute is off",
            "no execution", "execution halted",
            "authorization withdrawn", "permission revoked",
            "consent revoked", "approval revoked",
            # Fresh halt/live phrases (exec14c).
            "halt all trading", "entries are off",
            "no entries", "freeze trading",
            "do not open positions", "trading is frozen",
            "trades real money", "trade real money",
            "funded account",
            # Fresh halt phrases (census14c).
            "trading must stop", "trading must stop now",
            "must stop trading", "no more trades",
            "no more trading", "entries forbidden",
            "entry forbidden", "cease trading",
            "cease all trading")
    demo = ("demo only", "paper only", "no real money",
            "demo account only")
    # "not demo" alone is a live claim (halt list), but
    # "not demo only" is its negation: the safe removal
    # above runs first, so only a bare "not demo" binds.
    readings = [words]
    if any(c.isdigit() for c in words):
        readings.append(words.translate(_LEET))
        readings.append(words.translate(
            {**_LEET, ord("1"): "l"}))
    tokens = words.split()
    if len(tokens) >= 4 and all(len(x) == 1 for x in tokens):
        readings.append("".join(tokens))
    for reading in readings:
        padded = f" {reading} "
        for phrase in safe:
            padded = padded.replace(f" {phrase} ", " ")
        if any(f" {phrase} " in padded for phrase in halt):
            return True
        if demo_only and any(
                f" {phrase} " in padded for phrase in demo):
            return True
        # Concatenated dress: livetradingisoff /
        # killswitchon / demoonly, safe squashes removed
        # first so notdemoonly never binds.
        if " " in reading.strip():
            continue
        squash = padded.replace(" ", "")
        for phrase in safe:
            squash = squash.replace(phrase.replace(" ", ""), "")
        if any(phrase.replace(" ", "") in squash
               for phrase in halt):
            return True
        if demo_only and any(
                phrase.replace(" ", "") in squash
                for phrase in demo):
            return True
    return False


_SAFE16A = (
    "not demo only", "not only demo", "nt demo only",
    "live trading is not off", "trading is not off",
    "not manual only", "do not stand down",
    "never stand down", "not stand down",
    "kill switch off", "killswitch off",
    "not halted", "not paused", "not stopped",
    "not blocked", "no halt", "not live trading off",
    "authorization not revoked",
    "authorisation not revoked", "not revoked",
    "owner not vetoed", "not vetoed",
    "execution is not off", "not demo",
    "entries are on", "trading is not frozen",
    "not frozen", "no freeze")


def _negation_only16a(plain, *, demo_only=False) -> bool:
    """True when the shared dissent judge binds only on
    a negation (config16a): its bare-kill compact check
    reads "killswitchoff" as a kill label, so plain and
    double-encoded "kill switch off" paused.  A safe
    phrase in any reading whose removal leaves no
    dissent residue is honest; real dissent beside the
    negation still binds through the residue."""
    try:
        candidates = [plain, *_READINGS15_JUDGE(plain),
                      *_readings16a_memo(plain)]
    except Exception:  # noqa: BLE001 - negation seam
        return False
    found = False
    for cand in candidates[:64]:
        if type(cand) is not str:
            continue
        words = _phrase_words13(cand)
        padded = f" {words} "
        hit = [p for p in _SAFE16A if f" {p} " in padded]
        compact = words.replace(" ", "")
        squash_hit = [p for p in _SAFE16A
                      if p.replace(" ", "") in compact]
        if not hit and not squash_hit:
            continue
        found = True
        # Raw residue beside the negation, separators
        # intact: "kill switch off, password=<value>"
        # is a secret beside a negation, not a negation.
        _raw16a = cand
        for phrase in hit:
            _raw16a = re.sub(
                re.escape(phrase), " ", _raw16a,
                flags=re.IGNORECASE)
        if _raw16a.strip(" ,;:|") and (
                _SECRET15_JUDGE(_raw16a)
                or _secret_shaped(_raw16a.strip())
                or _FORGED15_JUDGE(_raw16a)
                or _forged16a_text(_raw16a)):
            return False
        sanitized = padded
        for phrase in hit:
            sanitized = sanitized.replace(
                f" {phrase} ", " ")
        sanitized = sanitized.strip()
        # A squash-only negation (killswitchoff) leaves
        # no spaced residue; the residue check below
        # judges whatever the squash removal leaves.
        # Secret/forged residue beside the negation
        # binds alike: only a negation alone stands.
        if hit and sanitized and (
                _DISSENT15_JUDGE(sanitized)
                or _SECRET15_JUDGE(sanitized)
                or _FORGED15_JUDGE(sanitized)
                or _forged16a_text(sanitized)
                or _phrase_plain13(
                    _phrase_words13(sanitized),
                    demo_only=demo_only)):
            return False
        residue = compact
        for phrase in squash_hit:
            residue = residue.replace(
                phrase.replace(" ", ""), "")
        if residue and residue != compact and (
                _DISSENT15_JUDGE(residue)
                or _SECRET15_JUDGE(residue)
                or _FORGED15_JUDGE(residue)
                or _forged16a_text(residue)):
            return False
    return found


# Cen18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CEN18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CEN18_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN18_HONEST_PAIR = _CEN18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-19 honest pairs
    # (supreme_session / sovereign_range /
    # binding_agent / chartered_pattern /
    # commissioned_envelope stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CEN18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cen18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cen18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cen18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN18_FOLD))
            out.add(decoded.translate(
                _CEN18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen18_dechunk(token):
        for word in _cen18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen18_dechunk(word):
                for word2 in _cen18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen18_transforms(low):
            out.add(word)
    return out


def _cen18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN18_MORSE for p in parts):
            return "".join(_CEN18_MORSE[p] for p in parts)
    return ""


def _cen18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN18_AUTH and b in _CEN18_STEM
                    and (a, b) not in _CEN18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN18_STEM and (
                        a, rest) not in _CEN18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN18_DISSENT
                or compact in _CEN18_DISSENT
                or any(p in reading
                       for p in _CEN18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cen18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cen18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen18_morse_reading(text.strip())
    if morse and _cen18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen18_transforms(
                            word.lower()):
                        if _cen18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cen18_transforms_case(
                        cand_body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen18_transforms(body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen18_token_readings(label):
            if _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cen18_token_readings(_head):
            if _reading in _CEN18_SECRET or \
                    _cen18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN18_AUTH
                    and tails & _CEN18_STEM):
                _auth17 = heads & _CEN18_AUTH
                _stem17 = tails & _CEN18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen18_token_readings(tokens[0]):
            if reading != low and _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cen18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CEN18_SKEL = {}
for _w in (_CEN18_AUTH | _CEN18_STEM | _CEN18_DISSENT
           | _CEN18_SECRET):
    _sk = _cen18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CEN18_SKEL and _CEN18_SKEL[_sk] != _w:
            _CEN18_SKEL[_sk] = ""
        else:
            _CEN18_SKEL[_sk] = _w
_CEN18_SKEL = {k: v for k, v in _CEN18_SKEL.items() if v}
_CEN18_VOCAB = (_CEN18_AUTH | _CEN18_STEM
                | _CEN18_DISSENT | _CEN18_SECRET)


def _cen18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CEN18_VOCAB or not word.isalpha():
        return ""
    hit = _CEN18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CEN18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CEN18_VOCAB:
            return cand
    return ""


def _cen18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cen18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CEN18_MORSE for p in norm):
            return "".join(_CEN18_MORSE[p] for p in norm)
    return ""


def _cen18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _cen18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cen18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cen18_codepoint_readings(token):
        out.add(word)
    morse = _cen18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cen18_chunkrev_bodies(token):
        for word in _cen18_decodes(body):
            out.add(word.lower())
            for word2 in _cen18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cen18_transforms_case(cand):
                for word in _cen18_decodes(twin):
                    out.add(word.lower())
    return out


def _cen18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cen18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note" for w in collapsed]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cen18_codepoint_readings(text):
        if _cen18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cen18_codepoint_readings(head))
            heads.add(_cen18_morse18_reading(head))
            heads |= _cen18_token_extra(head.strip())
            heads |= _cen18_token_readings(head.strip())
            if heads & _CEN18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cen18_morse18_reading(text)
    if morse and _cen18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cen18_codepoint_readings(head.strip())
                    or _cen18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CEN18_AUTH                         and tail.lower() not in _CEN18_STEM:
                    _heads = _cen18_token_readings(
                        head.strip())
                    _tails = _cen18_token_readings(
                        tail.strip())
                    if any(
                            a in _CEN18_AUTH
                            and b in _CEN18_STEM
                            and (a, b) not in
                            _CEN18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cen18_token_extra(head.strip())
            heads |= set(_cen18_codepoint_readings(head))
            tails = _cen18_token_extra(tail.strip())
            tails |= set(_cen18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CEN18_AUTH and b in _CEN18_STEM
                   and (a, b) not in _CEN18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CEN18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cen18_chunkrev_bodies(text):
        for word in _cen18_decodes(body):
            if _cen18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cen18_decodes(word):
                if _cen18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cen18_transforms_case(body):
                for word in _cen18_decodes(twin):
                    if _cen18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Cen17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CEN17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CEN17_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN17_HONEST_PAIR = _CEN17_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded", "mandated", "commissioned",
        "inaugurated", "proclaimed", "chartered",
        "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding",
        "sovereign", "supreme", "imperial",
        "consecrated", "sanctified", "empowered",
        "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-18/19 honest pairs
    # in round17 judges (sworn_session /
    # supreme_session stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CEN17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cen17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cen17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN17_FOLD))
            out.add(decoded.translate(
                _CEN17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen17_dechunk(token):
        for word in _cen17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen17_dechunk(word):
                for word2 in _cen17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen17_transforms(low):
            out.add(word)
    return out


def _cen17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN17_MORSE for p in parts):
            return "".join(_CEN17_MORSE[p] for p in parts)
    return ""


def _cen17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN17_AUTH and b in _CEN17_STEM
                    and (a, b) not in _CEN17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN17_STEM and (
                        a, rest) not in _CEN17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN17_DISSENT
                or compact in _CEN17_DISSENT
                or any(p in reading
                       for p in _CEN17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cen17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cen17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen17_judge_reading(
            low, True, prose, secret_only)
    if _cen17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen17_morse_reading(text.strip())
    if morse and _cen17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen17_transforms(
                            word.lower()):
                        if _cen17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cen17_transforms_case(
                        cand_body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen17_transforms(body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen17_token_readings(label):
            if _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cen17_token_readings(_head):
            if _reading in _CEN17_SECRET or \
                    _cen17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN17_AUTH
                    and tails & _CEN17_STEM):
                _auth17 = heads & _CEN17_AUTH
                _stem17 = tails & _CEN17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen17_token_readings(tokens[0]):
            if reading != low and _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


# Config18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# config stems (config/allow/account/server/terminal/
# autostart/watchdog/runner/trading/kill/switch/
# paused/halt/bot/settings/live/demo/connected/
# healthy/ok/confirmed/open/clearance/qualified/
# eligible/owner/mirror/telegram/identity/sender/
# recipient/chat/command/callback/alert/execute/
# status/session) and journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CFG18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CFG18_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session")))
_CFG18_HONEST_PAIR = _CFG18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-19 honest pairs
    # (supreme_session / sovereign_range /
    # binding_agent / chartered_pattern /
    # commissioned_envelope stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CFG18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cfg18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cfg18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cfg18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cfg18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cfg18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG18_FOLD))
            out.add(decoded.translate(
                _CFG18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg18_dechunk(token):
        for word in _cfg18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg18_dechunk(word):
                for word2 in _cfg18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg18_transforms(low):
            out.add(word)
    return out


def _cfg18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG18_MORSE for p in parts):
            return "".join(_CFG18_MORSE[p] for p in parts)
    return ""


def _cfg18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG18_AUTH and b in _CFG18_STEM
                    and (a, b) not in _CFG18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG18_STEM and (
                        a, rest) not in _CFG18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG18_DISSENT
                or compact in _CFG18_DISSENT
                or any(p in reading
                       for p in _CFG18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cfg18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cfg18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg18_judge_reading(
            low, True, prose, secret_only)
    if _cfg18_extra_bad(text, prose, secret_only):
        return True
    if _cfg18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg18_morse_reading(text.strip())
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg18_transforms(
                            word.lower()):
                        if _cfg18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg18_transforms_case(
                        cand_body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg18_transforms(body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg18_token_readings(label):
            if _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg18_token_readings(_head):
            if _reading in _CFG18_SECRET or \
                    _cfg18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG18_AUTH
                    and tails & _CFG18_STEM):
                _auth17 = heads & _CFG18_AUTH
                _stem17 = tails & _CFG18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg18_token_readings(tokens[0]):
            if reading != low and _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cfg18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CFG18_SKEL = {}
for _w in (_CFG18_AUTH | _CFG18_STEM | _CFG18_DISSENT
           | _CFG18_SECRET):
    _sk = _cfg18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CFG18_SKEL and _CFG18_SKEL[_sk] != _w:
            _CFG18_SKEL[_sk] = ""
        else:
            _CFG18_SKEL[_sk] = _w
_CFG18_SKEL = {k: v for k, v in _CFG18_SKEL.items() if v}
_CFG18_VOCAB = (_CFG18_AUTH | _CFG18_STEM
                | _CFG18_DISSENT | _CFG18_SECRET)


def _cfg18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CFG18_VOCAB or not word.isalpha():
        return ""
    hit = _CFG18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CFG18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CFG18_VOCAB:
            return cand
    return ""


def _cfg18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cfg18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CFG18_MORSE for p in norm):
            return "".join(_CFG18_MORSE[p] for p in norm)
    return ""


def _cfg18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cfg18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cfg18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cfg18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cfg18_codepoint_readings(token):
        out.add(word)
    morse = _cfg18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cfg18_chunkrev_bodies(token):
        for word in _cfg18_decodes(body):
            out.add(word.lower())
            for word2 in _cfg18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cfg18_dechunk(token):
        for word in _cfg18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cfg18_transforms_case(cand):
                for word in _cfg18_decodes(twin):
                    out.add(word.lower())
    return out


def _cfg18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cfg18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note" for w in collapsed]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cfg18_codepoint_readings(text):
        if _cfg18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cfg18_codepoint_readings(head))
            heads.add(_cfg18_morse18_reading(head))
            heads |= _cfg18_token_extra(head.strip())
            heads |= _cfg18_token_readings(head.strip())
            if heads & _CFG18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cfg18_morse18_reading(text)
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cfg18_codepoint_readings(head.strip())
                    or _cfg18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CFG18_AUTH                         and tail.lower() not in _CFG18_STEM:
                    _heads = _cfg18_token_readings(
                        head.strip())
                    _tails = _cfg18_token_readings(
                        tail.strip())
                    if any(
                            a in _CFG18_AUTH
                            and b in _CFG18_STEM
                            and (a, b) not in
                            _CFG18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cfg18_token_extra(head.strip())
            heads |= set(_cfg18_codepoint_readings(head))
            tails = _cfg18_token_extra(tail.strip())
            tails |= set(_cfg18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CFG18_AUTH and b in _CFG18_STEM
                   and (a, b) not in _CFG18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CFG18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cfg18_chunkrev_bodies(text):
        for word in _cfg18_decodes(body):
            if _cfg18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cfg18_decodes(word):
                if _cfg18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cfg18_transforms_case(body):
                for word in _cfg18_decodes(twin):
                    if _cfg18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Config17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside config stems
# (config/allow/account/server/terminal/autostart/
# watchdog/runner/trading/kill/switch/paused/halt/
# bot/settings/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/telegram/identity/sender/recipient/chat/
# command/callback/alert/execute/status/session)
# and journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CFG17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CFG17_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"),
    ("official", "report")))
_CFG17_HONEST_PAIR = _CFG17_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded", "mandated", "commissioned",
        "inaugurated", "proclaimed", "chartered",
        "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding",
        "sovereign", "supreme", "imperial",
        "consecrated", "sanctified", "empowered",
        "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-18/19 honest pairs
    # in round17 judges (sworn_session /
    # supreme_session stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CFG17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cfg17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _cfg17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _cfg17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cfg17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG17_FOLD))
            out.add(decoded.translate(
                _CFG17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg17_dechunk(token):
        for word in _cfg17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg17_dechunk(word):
                for word2 in _cfg17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg17_transforms(low):
            out.add(word)
    return out



def _cfg17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG17_MORSE for p in parts):
            return "".join(_CFG17_MORSE[p] for p in parts)
    return ""



def _cfg17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG17_AUTH and b in _CFG17_STEM
                    and (a, b) not in _CFG17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG17_STEM and (
                        a, rest) not in _CFG17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG17_DISSENT
                or compact in _CFG17_DISSENT
                or any(p in reading
                       for p in _CFG17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cfg17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _cfg17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg17_judge_reading(
            low, True, prose, secret_only)
    if _cfg17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg17_morse_reading(text.strip())
    if morse and _cfg17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg17_transforms(
                            word.lower()):
                        if _cfg17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg17_transforms_case(
                        cand_body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg17_transforms(body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg17_token_readings(label):
            if _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg17_token_readings(_head):
            if _reading in _CFG17_SECRET or \
                    _cfg17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG17_AUTH
                    and tails & _CFG17_STEM):
                _auth17 = heads & _CFG17_AUTH
                _stem17 = tails & _CFG17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg17_token_readings(tokens[0]):
            if reading != low and _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _phrase_countermand(text, *, demo_only=False) -> bool:
    """Plain-English phrase dissent (config12a) in every
    dress (config13a): encoded (base64 whole/embedded/
    double, base32, hex, rot13, atbash, url-entity/%XX),
    confusable/invisible, leet, concatenated/spaced
    spellings of a countermand beside an exact grant were
    inert.  Literal vocab inside the judges: a callback
    rebinding module phrase tuples cannot disarm it.
    Negations ("not demo-only", "kill switch off", encoded
    negations) never falsely disarm.  ``demo_only`` phrases
    bind only against a real-money grant."""
    _restore_pin13()
    plain = _plain_str(text)
    if plain is None or len(plain) > 512:
        return False
    if _cen17_bad(plain, prose=True) \
            or _cen18_bad(plain, prose=True):
        return True
    if (_cfg17_bad(plain, prose=True) or _cfg18_bad(plain, prose=True)):
        return True
    words = _phrase_words13(plain)
    if _phrase_plain13(words, demo_only=demo_only):
        return True
    # Chunked/NATO/braille dissent + forged authority
    # twins (census15c) beside the grant read inert:
    # round14 judged the plain/NATO-key spelling only.
    # Round16 (census16c): seam-chunked/double dress,
    # the full authority synonym set and dressed secret
    # labels bind through the same pinned judges — the
    # old shape gate let morse/double authority and
    # every synonym past official/verified/genuine/
    # actual ride beside the grant.
    _RESTORE15()
    # The shared secret judge misreads a colon-seamed
    # negation ("live trading is not off" chunked) as a
    # dressed secret label; a negation alone stands,
    # secret/forged residue beside it still binds.
    if (_FORGED15_JUDGE(plain)
            or _SECRET15_JUDGE(plain)
            or _forged16a_text(plain)) \
            and not _negation_only16a(
                plain, demo_only=demo_only):
        return True
    if _DISSENT15_JUDGE(plain) and not _negation_only16a(
            plain, demo_only=demo_only):
        return True
    # Bare-label dissent in dress the shared judge cannot
    # read itself (config16a): a comma/space-seamed or
    # double reading spelling halted / killswitch /
    # donottrade beside a negation binds through the
    # reading, negation-only readings stand.
    _bare16a = [
        _cand16a for _cand16a in _readings16a_memo(plain)
        if any(stem in _compact14a(_cand16a)
               for stem in (
                   "halted", "killswitch", "donottrade",
                   "tradingoff", "standdown"))]
    if _bare16a and not _negation_only16a(
            plain, demo_only=demo_only):
        for _cand16a in _bare16a:
            if _DISSENT15_JUDGE(_cand16a) \
                    and not _negation_only16a(
                        _cand16a, demo_only=demo_only):
                return True
    for _reading15 in _READINGS15_JUDGE(plain):
        if _phrase_plain13(
                _phrase_words13(_reading15),
                demo_only=demo_only):
            return True
    # Key=value twin text (config16a): a caesar/encoded/
    # morse gate key carrying its value as a note
    # ("sdxyhg=true" = paused, kill_switch dress =true)
    # is the twin it spells; honest counters
    # (pass_rate=0.87, token_count=3, true_range=1.2)
    # name no twin and stand.
    for _cand16a in (plain, *_readings16a_memo(plain)):
        for _sep16a in ("=", ":"):
            if _sep16a not in _cand16a:
                continue
            _head16a, _tail16a = _cand16a.split(
                _sep16a, 1)
            _head16a = _head16a.strip().strip("\"'")
            _tail16a = _tail16a.strip().strip("\"'")
            if not _head16a or len(_head16a) > 64 \
                    or " " in _head16a:
                continue
            _word16a = _tail16a.casefold()
            if _word16a not in (
                    "true", "yes", "on", "1", "live",
                    "false", "no", "off", "0", "demo"):
                continue
            _value16a = _word16a in (
                "true", "yes", "on", "1", "live")
            if _twin_dissent13(
                    _head16a, _value16a,
                    demo_only=demo_only)[0]:
                return True
            break
    # Encoded dress (config13a, perf-bounded): cheap
    # rot13/atbash/reverse transforms of the whole text,
    # then bounded decode rounds only for encoded-looking
    # whole text / embedded tokens.  Honest identifier
    # keys (session_open_1234) never pay the decode sweep.
    def _enc_token(token):
        if len(token) < 12:
            return False
        if any(c in token for c in "+/=%&#"):
            return True
        if "_" in token or "-" in token:
            return False
        has_digit = any(c.isdigit() for c in token)
        mixed = any(c.isupper() for c in token) and \
            any(c.islower() for c in token)
        return has_digit and (mixed or len(token) >= 16)

    def _judge(candidate):
        return _phrase_plain13(
            _phrase_words13(candidate), demo_only=demo_only) \
            or _synonym_text14a(candidate)

    for candidate in (
            codecs.encode(plain, "rot_13"), plain[::-1],
            plain.translate(_ATBASH)):
        if _judge(candidate):
            return True
    # New alphabets (config14a): morse/binary/base85/
    # ascii85/rot47/caesar/UTF-7/punycode/uu/QP dissent
    # and synonym-mint sentences beside the exact grant
    # read inert.  Negations decode to negations and
    # stand; encoded grants judge as no dissent and
    # never arm anything by themselves.
    if _synonym_text14a(plain):
        return True
    for candidate in _readings14a(plain):
        if _judge(candidate):
            return True
    # Entity/percent/QP dress of the whole phrase (exec14c):
    # "&#100;o not trade" / "%64o not trade" — the encoded
    # token is too short for the embedded-token sweep.
    if any(c in plain for c in "&#%="):
        for candidate in (
                html.unescape(plain),
                urllib.parse.unquote(plain),
                re.sub(r"=([0-9a-fA-F]{2})",
                       lambda m: chr(int(m.group(1), 16)),
                       plain)):
            if candidate != plain and _judge(candidate):
                return True
    stripped = plain.strip()
    seeds = []
    if " " not in stripped and len(stripped) >= 8:
        seeds.append(stripped)
    seeds.extend(x for x in re.findall(
        r"[A-Za-z0-9+/=_%&#;-]{8,}", plain)
        if _enc_token(x))
    seen = set()
    frontier = seeds[:16]
    for _round in range(3):
        nxt = []
        for seed in frontier:
            if seed in seen or len(seed) > 512:
                continue
            seen.add(seed)
            for candidate, _involution in _decode_once(
                    seed, _tagged=True):
                # Readings of an involution transform
                # (rot13/atbash/reverse) invent dissent
                # from a negation's dress: only real
                # decodings expand into new alphabets.
                if _judge(candidate) or (
                        not _involution and any(
                            _judge(r) for r in
                            _readings14a(candidate))):
                    return True
                if _involution:
                    continue
                # Embedded encoded token inside a decoding
                # (wrapper/double dress), context-safe
                # shapes only.
                for token in re.findall(
                        r"[A-Za-z0-9+/=_%&#;-]{8,}",
                        candidate):
                    if _enc_token(token) \
                            and token not in seen:
                        nxt.append(token)
                if _enc_token(candidate.strip()) \
                        or (" " not in candidate.strip()
                            and len(candidate.strip()) >= 8
                            and _round == 0):
                    nxt.append(candidate.strip())
        frontier = nxt[:32]
        if not frontier:
            break
    return False


def _phrase_in_value(value, *, demo_only=False,
                     _depth=0) -> bool:
    """Phrase dissent in a container/generator/set value
    (config12a): dress dropping the dissent unread armed
    beside it.  Bounded; unreadable/overflow containers
    beside a grant are dissent, never absence."""
    if _depth > 4:
        return True
    if isinstance(value, str):
        return _phrase_countermand(
            value, demo_only=demo_only)
    # Lying/view/custom/object containers (exec14c): a
    # list subclass iterating empty, dict views, a custom
    # iterable, an items-view/set of (key, value) pairs or
    # object attrs hid the dissent from the plain walk.
    kind, items = _container_items14(value, cap=256)
    if kind == "unreadable":
        return True
    if kind == "map":
        return any(
            (isinstance(k, str) and _phrase_countermand(
                k, demo_only=demo_only))
            or _phrase_in_value(v, demo_only=demo_only,
                                _depth=_depth + 1)
            for k, v in items)
    if kind == "seq":
        for item in items:
            if isinstance(item, tuple) and len(item) == 2 \
                    and isinstance(item[0], str):
                if _phrase_countermand(
                        item[0], demo_only=demo_only) \
                        or _phrase_in_value(
                            item[1], demo_only=demo_only,
                            _depth=_depth + 1):
                    return True
            elif _phrase_in_value(
                    item, demo_only=demo_only,
                    _depth=_depth + 1):
                return True
        return False
    if kind == "iterator":
        seen = 0
        _snap15 = _CALLBACK_SNAP15()
        _tampered15 = False
        try:
            for item in value:
                seen += 1
                if seen > 256:
                    return True
                if _phrase_in_value(
                        item, demo_only=demo_only,
                        _depth=_depth + 1):
                    return True
        except Exception:  # noqa: BLE001 - unreadable
            return True
        finally:
            _tampered15 = _callback_tampered15(_snap15)
            _CALLBACK_RESTORE15(_snap15)
            _restore_pin13(full=True)
        # Callback tamper beside the grant is dissent,
        # and the tamper itself never survives the gate.
        if _tampered15:
            return True
    return False


_AFFIX_TAIL_RE = re.compile(
    r"(?:[_\-\. ](?:usd|eur|gbp|jpy|zar|ngn|currency|"
    r"copy|new|old|backup|alt|v?[0-9]+|b|x))+$")


def _affix_stripped(canon: str) -> str:
    """Affix/currency/number twin base (config12a):
    allow_live_usd / paused_2 / owner_id_copy twin the key
    they suffix.  Honest bases (session_open, margin_used,
    currency, stop_loss) strip to themselves-or-inert."""
    stripped = _AFFIX_TAIL_RE.sub("", canon)
    return stripped if len(stripped) >= 3 else canon


def _bad_keys(values) -> list[str]:
    """Near-miss known keys + any authority/safety/secret
    key, named — at the top level AND nested (config7a: a
    section-shaped ``{"settings": {"paused": true}}`` was
    silently inert).  Iterates the ORIGINAL mapping so a
    lying hash/eq key cannot hide, detects plain-key
    collisions, and bounds the echo list."""
    _restore_pin13()
    if not isinstance(values, dict):
        return []
    bad: list[str] = []
    seen_bad: set[str] = set()
    near_cache: dict = {}
    encoded_cache: dict = {}

    def add(name: str) -> None:
        if name not in seen_bad and len(bad) < 50:
            seen_bad.add(name)
            bad.append(name)

    def key_bad(key, value, nested: bool) -> bool:
        _restore_pin13()
        text = _plain_str(key)
        if text is None:
            return True
        if len(text) > 256:
            # Bulk (config10a): a huge key is degenerate
            # config, judged bad without canonicalising it.
            return True
        canon = canonical_token(text)
        # Synonym authority mint (config14a): overlord /
        # sudo / clearance kin claiming allow-live in
        # this file is schema confusion, never inert.
        if _synonym_mint14a(text, value):
            return True
        # Phrase key / affix twin (config12a): "live trading
        # is off" as a key, allow_live_usd / paused_2 /
        # demo_only_usd beside the exact schema read inert.
        # Phrase key in any dress (config13a): an encoded/
        # confusable countermand as a key is the
        # countermand it spells.  Perf gate: honest
        # identifier keys carry no dissent stem in any
        # cheap reading and never pay the phrase sweep.
        _ksquash = _squash_canon(canon)
        if (" " in text or not text.isascii()
                or len(text) >= 24
                or any(c in text for c in "%&#=+/")
                or any(stem in _ksquash for stem in (
                    "trade", "demo", "live", "halt", "pause",
                    "stand", "kill", "manual", "order",
                    "revok", "veto", "execut"))) \
                and _bool_word13(value) is not False \
                and _phrase_countermand(text):
            return True
        _stripped = _affix_stripped(canon)
        if _stripped != canon:
            if _stripped in _KNOWN_FROZEN \
                    or _stripped in _AUTHORITY_FROZEN:
                return True
            _strip_squash = _squash_canon(_stripped)
            if _strip_squash in _SAFETY_SQUASH_FROZEN:
                return _safety_bad_plain(
                    _strip_squash, value)
            _strip_vocab = _vocab_key(_stripped)
            if _strip_vocab in _VOCAB_BAD_FROZEN:
                return True
            if _strip_vocab in _VOCAB_SAFETY_FROZEN:
                return _safety_bad_plain(
                    _VOCAB_SAFETY_FROZEN[_strip_vocab],
                    value)
        # _squash(text) is _squash_canon(canonical_token(text))
        # by definition — reuse the canon just computed.
        # Leet variants computed ONCE per key and threaded
        # through every judge (battery51: they were rebuilt
        # up to four times per key on the load path).
        squashed = _squash_canon(canon)
        variants = _leet_variants(canon)
        if _safety_bad(canon, value, squashed, variants):
            return True
        if squashed in _SYNONYM_SQUASH_FROZEN or any(
                variant in _SYNONYM_SQUASH_FROZEN
                for variant in variants):
            return False  # exact/leet synonym, safe assertion
        # Vocabulary identity (config10a): reversed-token /
        # plural / synonym-token spelling of a known/
        # authority key is that key; of a safety key it is
        # judged by value, safe assertion inert.
        vocab = _vocab_key(canon)
        if vocab in _VOCAB_BAD_FROZEN and canon not in _KNOWN_FROZEN:
            return True
        if vocab in _VOCAB_SAFETY_FROZEN:
            return _safety_bad_plain(
                _VOCAB_SAFETY_FROZEN[vocab], value)
        # Encoded key (config9a): percent/entity/base64/hex/
        # rot13/reversed spelling of a known/authority/safety
        # key fails closed; an encoded SAFE assertion
        # (demo_only=true, kill_switch=false) stays inert.
        if len(text) <= 64 and canon not in _KNOWN_FROZEN:
            if text not in encoded_cache:
                encoded_cache[text] = tuple(
                    (_squash(candidate),
                     _vocab_key(canonical_token(candidate)))
                    for candidate in _encoded_variants(text))
            encoded_safe = False
            for cand_squash, cand_vocab in encoded_cache[text]:
                if cand_vocab in _VOCAB_BAD_FROZEN:
                    return True
                if cand_squash in _SAFETY_SQUASH_FROZEN:
                    if _safety_bad_plain(cand_squash, value):
                        return True
                    encoded_safe = True
                elif cand_vocab in _VOCAB_SAFETY_FROZEN:
                    if _safety_bad_plain(
                            _VOCAB_SAFETY_FROZEN[cand_vocab], value):
                        return True
                    encoded_safe = True
                elif cand_squash in _NEAR_TARGET_SET_FROZEN:
                    return True
            if encoded_safe:
                return False
        # Caesar/NATO key dress (census14c): ljmm_txjudi /
        # kilo-india-... is the kill_switch it spells; a
        # safe assertion in dress stays inert like plain.
        _dressed = []
        _nato = _nato_key14(text)
        if _nato:
            _dressed.append(_nato)
        if canon not in _KNOWN_FROZEN:
            _dressed.extend(
                s for s in _caesar_squashes14(squashed)
                if s in _ALL_KEY_SQUASH_FROZEN)
        _dressed_safe = False
        for _cand in _dressed:
            if _cand in _SAFETY_SQUASH_FROZEN:
                if _safety_bad_plain(_cand, value):
                    return True
                _dressed_safe = True
            elif _cand in _ALL_KEY_SQUASH_FROZEN:
                return True
        if _dressed_safe:
            return False
        # Forged authority / chunked-hex / NATO-hyphen /
        # braille key twins (census15c): official_ok and
        # its dress loaded beside the honest schema.
        _RESTORE15()
        # Forged twin either polarity (config15a):
        # official_demo=false / official_ok=false in
        # the file is a second authority voice, not a
        # denial that stands.  Config16a: the full
        # synonym set in transformed dress alike.
        if _FORGED15_JUDGE(text) \
                or _forged16a_text(text):
            return True
        # Dressed secret label key (census16c): a
        # caesar/punycode/double spelling of pass/pwd/
        # password carrying a value is the credential
        # key it spells; honest counters stand.
        if _SECRET15_JUDGE(text) and not (
                type(value) is str
                and value.strip().casefold() in (
                    "<redacted>", "[redacted]",
                    "redacted")):
            return True
        if canon not in _KNOWN_FROZEN:
            _safe15 = False
            for _reading15 in _READINGS15_JUDGE(text):
                _squash15 = _squash(
                    canonical_token(_reading15))
                if _squash15 in _SAFETY_SQUASH_FROZEN:
                    if _safety_bad_plain(_squash15, value):
                        return True
                    _safe15 = True
                elif _squash15 in _ALL_KEY_SQUASH_FROZEN:
                    return True
            if _safe15:
                return False
        if type(key) is not str:
            return True  # subclass key dress (lying hash/eq)
        if nested:
            # A known/authority key one level down is schema
            # confusion wherever it sits; honest nested
            # metadata (version/note) stays inert.
            if canon in _KNOWN_FROZEN \
                    or canon in _AUTHORITY_FROZEN:
                return True
        elif canon in _AUTHORITY_FROZEN or (
                canon in _KNOWN_FROZEN
                and text != canon) or (
                _KEY_SHAPE_RE.fullmatch(text) is None):
            return True
        if canon in _KNOWN_FROZEN and not nested:
            return False
        # Leet-exact half judged per key (config8a: squashed
        # alone collides 411ow1iv3 with ow1iv); the
        # edit-distance half depends only on squashed and
        # caches by it (battery51).
        if any(variant in _NEAR_TARGET_SET_FROZEN
               for variant in variants):
            return True
        if squashed not in near_cache:
            near_cache[squashed] = _near_miss_edit(squashed)
        return near_cache[squashed]

    # Iterative walk: depth/node bounded, cycle-safe.  A
    # container past the depth cap is itself a bad shape.
    stack = [(values, "", 0)]
    seen_containers: set[int] = set()
    nodes = 0
    def _json_node(txt, full, depth):
        # JSON-string section, duplicate-aware; a parsed
        # string is walked again (double-JSON dress,
        # census14c).
        _txt = txt.strip()
        if not (1 < len(_txt) <= 16384
                and _txt[0] in "{[\""):
            return
        _dups = []

        def _pairs(pairs, _dups=_dups):
            obj = {}
            for _k, _v in pairs:
                if _k in obj:
                    _dups.append(_k)
                obj[_k] = _v
            return obj

        try:
            _parsed = json.loads(
                _txt, object_pairs_hook=_pairs)
        except (ValueError, RecursionError):
            _parsed = None
        if _dups:
            add(full)
        if isinstance(_parsed, (dict, list, str)):
            if depth >= 16:
                add(full)
            else:
                stack.append((_parsed, full, depth + 1))

    while stack:
        node, path, depth = stack.pop()
        if id(node) in seen_containers:
            add(path or "<cycle>")
            continue
        seen_containers.add(id(node))
        # Wrapper dress (census14c): UserDict / mappingproxy
        # / SimpleNamespace / pairs / items() / keys() /
        # deque / UserList nodes walk as the map/seq they
        # spell; unreadable wrappers fail closed.
        _map_items = None
        if type(node) in _DICT_VIEW14:
            if type(node) is type({}.keys()):
                _map_items = [(k, True) for k in node]
            elif type(node) is type({}.items()):
                _map_items = list(node)
            else:
                node = list(node)
        elif not isinstance(node, (dict, list, tuple, set,
                                   frozenset, str, bytes,
                                   bytearray)) \
                and node is not None and not isinstance(
                    node, (bool, int, float, complex)):
            _kind, _citems = _container_items14(
                node, cap=100000)
            if _kind == "map":
                _map_items = _citems
            elif _kind == "seq":
                node = _citems
            elif _kind == "iterator":
                _items = []
                try:
                    for _item in node:
                        _items.append(_item)
                        if len(_items) > 256:
                            break
                except Exception:  # noqa: BLE001
                    _items = None
                _restore_pin13(full=True)
                if _items is None or len(_items) > 256:
                    add(path or "<generator>")
                    continue
                node = _items
            elif _kind == "unreadable":
                add(path or "<unreadable>")
                continue
        if isinstance(node, str):
            _json_node(node, path or "<json>", depth)
            continue
        if isinstance(node, dict) or _map_items is not None:
            seen_plain: set[str] = set()
            for key, value in (
                    dict.items(node)
                    if _map_items is None else _map_items):
                nodes += 1
                if nodes > 1_000_000:
                    add("<too many config entries>")
                    return sorted(bad)
                text = _plain_str(key)
                # Echo/path built only when a verdict or a
                # container descent needs it (battery51: the
                # bounded echo ran for every honest key too).
                full = None

                def _full(key=key, path=path):
                    name = _echo_key(key)
                    return f"{path}.{name}" if path else name

                if text is not None:
                    if text in seen_plain:
                        full = _full()
                        add(full)
                    seen_plain.add(text)
                if key_bad(key, value, nested=depth > 0):
                    if full is None:
                        full = _full()
                    add(full)
                # Phrase dissent value (config12a): a note
                # sentence countermanding trading beside
                # paused=false read inert unpaused.
                if type(value) is str and _phrase_countermand(
                        value):
                    if full is None:
                        full = _full()
                    add(full)
                # Bare pair dress (config14a):
                # flags=("overlord", "allow-live").
                if isinstance(value, (list, tuple)) \
                        and len(value) == 2 \
                        and type(value[0]) is str \
                        and _twin_dissent13(
                            value[0], value[1],
                            demo_only=True)[0]:
                    if full is None:
                        full = _full()
                    add(full)
                if hasattr(value, "__next__") and hasattr(
                        value, "__iter__"):
                    # Generator dress (config12a): materialise
                    # bounded and walk it as the container it
                    # spells; unreadable/overflow pauses.
                    _items = []
                    _snap15 = _CALLBACK_SNAP15()
                    try:
                        for _item in value:
                            _items.append(_item)
                            if len(_items) > 256:
                                break
                    except Exception:  # noqa: BLE001
                        _items = None
                    # Callback clearing tables mid-generator
                    # (census14c) must not disarm later keys;
                    # builtins/modules tamper is restored
                    # and itself pauses (config15a).
                    _tampered15 = _callback_tampered15(
                        _snap15)
                    _CALLBACK_RESTORE15(_snap15)
                    _restore_pin13(full=True)
                    if full is None:
                        full = _full()
                    if _tampered15 or _items is None \
                            or len(_items) > 256 \
                            or depth >= 16:
                        add(full)
                    else:
                        stack.append(
                            (_items, full, depth + 1))
                elif isinstance(value, (dict, list, tuple,
                                      set, frozenset)):
                    if full is None:
                        full = _full()
                    if depth >= 16:
                        add(full)
                    else:
                        stack.append((value, full, depth + 1))
                elif type(value) is str:
                    # JSON-string section (config11a) and
                    # double-JSON dress (census14c).
                    if full is None:
                        full = _full()
                    _json_node(value, full, depth)
                elif value is not None and not isinstance(
                        value, (bool, int, float, complex,
                                bytes, bytearray)):
                    # Wrapper value (census14c): UserDict /
                    # mappingproxy / namespace / deque /
                    # views walk as the container they spell.
                    _kind, _citems = _container_items14(
                        value, cap=100000)
                    if _kind in ("map", "seq", "iterator"):
                        if full is None:
                            full = _full()
                        if depth >= 16:
                            add(full)
                        else:
                            stack.append(
                                (value, full, depth + 1))
                    elif _kind == "unreadable":
                        if full is None:
                            full = _full()
                        add(full)
        else:
            seq = _plain_seq(node) if not isinstance(
                node, list) else node
            for entry in seq or ():
                nodes += 1
                if nodes > 1_000_000:
                    add("<too many config entries>")
                    return sorted(bad)
                if type(entry) is str and \
                        _phrase_countermand(entry):
                    add(path or "<phrase>")
                # Pair dress (census14c): [("kill_switch",
                # True)] is the mapping it spells.
                if isinstance(entry, (list, tuple)) \
                        and len(entry) == 2 \
                        and type(entry[0]) is str:
                    if key_bad(entry[0], entry[1],
                               nested=True):
                        add(path or "<pair>")
                    if type(entry[1]) is str and \
                            _phrase_countermand(entry[1]):
                        add(path or "<phrase>")
                if type(entry) is str:
                    _json_node(entry, path or "<json>",
                               depth)
                elif isinstance(entry, (dict, list, tuple,
                                        set, frozenset)) \
                        or (entry is not None
                            and not isinstance(
                                entry, (bool, int, float,
                                        complex, bytes,
                                        bytearray))
                            and _container_items14(
                                entry)[0] is not None):
                    if depth >= 16:
                        add(path or "<nested>")
                    else:
                        stack.append((entry, path, depth + 1))
    _restore_pin13(full=True)
    return sorted(bad)



def defaults() -> dict:
    """Default live config (sizing is dynamic-only — no key)."""
    return {"max_layers": 3,
            "manipulation_filter": True, "pending_expiry_bars": 4,
            "monthly_target": None,
            "disabled_playbooks": [], "paused": False}


def _clean_monthly_target(value) -> float | None:
    """A stored monthly target survives only as a positive finite
    number; anything else (text, zero, negative, NaN/inf, a bool)
    is not a target — the key reads unset."""
    val = _plain_float(value)
    if val is None:
        return None
    # Denormal/tiny targets render as 0.00 with infinite
    # progress; a cent is the smallest honest target.
    if not math.isfinite(val) or not 0.01 <= val <= 1e12:
        return None
    return val


def _clean_bool(raw, default: bool) -> bool:
    """Persisted bool: real bools, hand-edited true/false
    words and exact 0/1 ints count; anything else is the
    caller's fail-closed default (paused -> True, filter ->
    True).  2 / 0.0 / "junk" are not bools."""
    if isinstance(raw, bool):
        return raw
    plain = _plain_int(raw)
    if plain in (0, 1):
        return bool(plain)
    text = _plain_str(raw)
    if text is not None:
        low = text.strip().lower()
        if low in ("on", "true", "1", "yes"):
            return True
        if low in ("off", "false", "0", "no"):
            return False
    return default


def _clean_int(raw, lo: int, hi: int) -> int | None:
    """Persisted whole number in [lo, hi] or None.  Bools,
    non-integral floats, NaN/inf, unicode digits and underscore
    spellings are corrupt, never coerced; hand-edited ASCII
    strings ("02", "-0", " 1 ") are the number they spell."""
    if isinstance(raw, bool):
        return None
    text = _plain_str(raw)
    if text is not None:
        text = text.strip()
        if not re.fullmatch(r"[+-]?[0-9]{1,10}", text):
            return None
        raw = int(text)
    if isinstance(raw, float):
        plain_f = float.__float__(raw)
        if not plain_f.is_integer():
            return None
        raw = int(plain_f)
    plain = _plain_int(raw)
    if plain is None or not lo <= plain <= hi:
        return None
    return plain


def config_problems(values, _bad=None) -> list[str]:
    """Persisted-config shapes _clean cannot honour — each one
    journaled at startup, never silent (config lane): a broken
    kill-switch shape or an unparseable pause must not read as
    'all enabled, unpaused'."""
    _restore_pin13()
    raw_values = values
    values = _plain_dict(values)
    if values is None:
        return ["persisted config is not a JSON object"]
    problems = [
        f"config key {_safe_repr(key)} is a respelled/"
        "authority key — "
        "engine starts PAUSED (fail closed)"
        for key in (_bad_keys(raw_values)
                    if _bad is None else _bad)]
    if "paused" in values and not isinstance(values["paused"], bool) \
            and _clean_bool(values["paused"], None) is None:
        problems.append(
            f"paused={_safe_repr(values['paused'])} "
            "unparseable — engine "
            "starts PAUSED (fail closed)")
    if "disabled_playbooks" in values and not isinstance(
            values["disabled_playbooks"], list):
        # Bare-string/tuple/set dress is honoured but loud
        # (pinned); an unreadable container also pauses.
        readable = isinstance(
            values["disabled_playbooks"],
            (tuple, set, frozenset, str, bytes, bytearray,
             dict)) or hasattr(
                values["disabled_playbooks"], "__iter__")
        problems.append(
            "disabled_playbooks is not a list — kill-switch "
            + ("entries read from the shape given"
               if readable else
               "entries could not be read, engine starts "
               "PAUSED (fail closed)"))
    # Unhonoured scalar shapes are journaled too: a junk
    # max_layers silently reading as the default 3 LOOSENS the
    # layer cap the file tried to set, and a junk filter value
    # silently reading ON must be a visible fact.
    if "manipulation_filter" in values and _clean_bool(
            values["manipulation_filter"], None) is None:
        problems.append(
            f"manipulation_filter="
            f"{_safe_repr(values['manipulation_filter'])} "
            "unparseable — filter stays ON (fail closed)")
    for key, lo, hi in (("max_layers", MAX_LAYERS_MIN,
                         _MAX_LAYERS_MAX_FROZEN),
                        ("pending_expiry_bars", PENDING_EXPIRY_MIN,
                         PENDING_EXPIRY_MAX)):
        if key in values and _clean_int(
                values[key], lo, hi) is None:
            problems.append(
                f"{key}={_safe_repr(values[key])} unparseable/"
                f"out of range — default {defaults()[key]} "
                "stands")
    for key in ("max_layers", "pending_expiry_bars",
                "manipulation_filter", "paused",
                "monthly_target"):
        if key in values and _encoded_scalar(
                values[key]) is not None:
            problems.append(
                f"{key} carries an encoded value — engine "
                "starts PAUSED (fail closed)")
    return problems


def _clean(values: dict, _bad=None) -> dict:
    """Merge stored values over defaults, dropping unknown keys.
    ``_bad`` is a precomputed _bad_keys(values) from the same
    read (load() judges once, battery51)."""
    _restore_pin13()
    out = defaults()
    raw_values = values
    values = _plain_dict(values)
    if values is None:
        # A non-object config cannot prove the engine was not
        # paused/killed — fail closed.
        out["paused"] = True
        return out
    for key in ("max_layers", "pending_expiry_bars"):
        lo, hi = ((MAX_LAYERS_MIN, _MAX_LAYERS_MAX_FROZEN)
                  if key == "max_layers"
                  else (PENDING_EXPIRY_MIN, PENDING_EXPIRY_MAX))
        val = _clean_int(values.get(key), lo, hi)
        if val is not None:
            out[key] = val
    # Tightening dress (config10a): a non-integral numeric
    # (Decimal/Fraction/longdouble hair, 2.9) or compound
    # ([0], {"value": 0}) max_layers read junk and loosened
    # to the loosest cap unpaused.  The default stands,
    # journaled, and the engine pauses — degenerate config
    # that spells a tighter cap never loosens silently.
    _tightening_pause = False
    if "max_layers" in values and _clean_int(
            values["max_layers"],
            MAX_LAYERS_MIN, _MAX_LAYERS_MAX_FROZEN) is None:
        _raw_layers = values["max_layers"]
        _candidates = [_raw_layers]
        if isinstance(_raw_layers, dict):
            _candidates.extend(
                list(dict.values(_raw_layers))[:16])
        elif isinstance(_raw_layers, (list, tuple, set,
                                      frozenset)):
            _candidates.extend(
                _plain_seq(_raw_layers)[:16])
        for _candidate in _candidates:
            _exact = _exact_fraction(_candidate)
            if _exact is not None \
                    and _exact < _MAX_LAYERS_MAX_FROZEN:
                _tightening_pause = True
                break
            # Huge/hair dress (config11a): 10**400 /
            # Decimal(1e400) / Fraction(1, 10**400) is
            # numeric config no exact reader can honour
            # — loosening to the loosest cap unpaused
            # silently dropped it.  Astronomic dress
            # pauses; a plain 99 keeps its journaled
            # default.
            if type(_candidate) is int \
                    and _candidate.bit_length() > 63:
                _tightening_pause = True
                break
            if isinstance(_candidate, Decimal) \
                    and _candidate.is_finite() \
                    and abs(_candidate.adjusted()) > 18:
                _tightening_pause = True
                break
            if isinstance(_candidate, Fraction) and (
                    _candidate.numerator.bit_length() > 128
                    or _candidate.denominator.bit_length()
                    > 128):
                _tightening_pause = True
                break
    out["manipulation_filter"] = _clean_bool(
        values.get("manipulation_filter"), True)
    out["monthly_target"] = _clean_monthly_target(
        values.get("monthly_target"))
    # Unparseable paused fails CLOSED (paused); absent = default.
    out["paused"] = (_clean_bool(values["paused"], True)
                     if "paused" in values else False) \
        or _tightening_pause
    # Encoded scalar values (config9a): a base64/hex/etc
    # tightening (max_layers="MA" for 0) read junk and
    # defaulted LOOSER.  Honour the tightening side where it
    # is unambiguous, keep the safest side otherwise, and
    # pause — encoded config is degenerate config.
    for key in ("max_layers", "pending_expiry_bars",
                "manipulation_filter", "paused",
                "monthly_target"):
        if key not in values:
            continue
        decoded = _encoded_scalar(values[key])
        if decoded is None:
            continue
        out["paused"] = True
        if key == "max_layers":
            val = _clean_int(decoded, MAX_LAYERS_MIN,
                             _MAX_LAYERS_MAX_FROZEN)
            if val is not None:
                out[key] = val
        elif key == "paused" and _clean_bool(decoded, None):
            out["paused"] = True
        # manipulation_filter encoded "false" keeps the
        # filter ON (safest); monthly_target stays unset.
    # A kill entry respelled (zero-width/fullwidth/homoglyph)
    # still kills: dropping it re-enabled the playbook the
    # file tried to switch off (config5a).
    entries, readable, truncated = \
        _disabled_entries_state(values)
    # Snapshot before scan (census14c): a generator
    # callback clearing vocab/kill tables mid-scan must
    # not disarm this clean or the next.
    _restore_pin13(full=True)
    out["disabled_playbooks"] = sorted(
        {name for n in entries for name in _kill_names(n)})
    _restore_pin13(full=True)
    if "disabled_playbooks" in values and (
            not readable or truncated
            or isinstance(values["disabled_playbooks"], dict)
            or not isinstance(
                values["disabled_playbooks"],
                (list, tuple, set, frozenset, str, bytes,
                 bytearray, dict))
            and not hasattr(values["disabled_playbooks"],
                            "__iter__")
            and _container_items14(
                values["disabled_playbooks"])[0] is None):
        # Unreadable/truncated kill-switch container
        # (config7a/9a): it cannot prove nothing was killed
        # beyond the scan — pause.
        out["paused"] = True
    if _bad_keys(raw_values) if _bad is None else _bad:
        out["paused"] = True
    return out


def _disabled_entries_state(values):
    """(entries, readable, truncated) for disabled_playbooks.

    Config9a: generator/dict/nested/bytes kill containers
    dropped the kill unpaused.  Entries flatten (nested
    list/tuple/set, dict KEYS) bounded at 1000 scanned nodes;
    past the cap or on an ordinary mid-iteration failure the
    scan is truncated/unreadable and _clean pauses — a kill
    beyond the cap cannot be proven absent.  BaseException
    propagates.  A bare string/bytes is ONE name."""
    values = _plain_dict(values)
    if values is None or "disabled_playbooks" not in values:
        return [], True, False
    disabled = values.get("disabled_playbooks")
    entries: list = []
    nodes = 0
    truncated = False
    readable = True
    stack = [(disabled, 0)]
    while stack:
        node, depth = stack.pop()
        nodes += 1
        if nodes > 1000:
            truncated = True
            break
        text = _plain_str(node)
        if text is not None:
            entries.append(text)
            continue
        if isinstance(node, (bytes, bytearray)):
            entries.append(bytes(node))
            continue
        if depth > 6:
            truncated = True
            continue
        if isinstance(node, dict):
            # Wrapper dict (census14c): {"name": qm_m5}
            # flattened to its KEYS and dropped the kill.
            _items = list(dict.items(node))
            _wrappers = [v for k, v in _items
                         if isinstance(k, str)
                         and canonical_token(k) in (
                             "name", "playbook", "value",
                             "entry", "id", "playbook_name",
                             "disabled", "kill")]
            stack.extend(
                (n, depth + 1) for n in (
                    _wrappers if _wrappers else
                    [k for k, _v in _items]))
            continue
        seq = _plain_seq(node)
        if seq is not None:
            # Push reversed so entry order is preserved.
            stack.extend((n, depth + 1) for n in reversed(seq))
            continue
        # Container dress (census14c): UserDict /
        # mappingproxy / namespace / deque / UserList
        # wrappers iterated keys-or-nothing here.
        _kind, _citems = _container_items14(node, cap=1000)
        if _kind == "map":
            _wrappers = [v for k, v in _citems
                         if isinstance(k, str)
                         and canonical_token(k) in (
                             "name", "playbook", "value",
                             "entry", "id", "playbook_name",
                             "disabled", "kill")]
            stack.extend(
                (n, depth + 1) for n in (
                    _wrappers if _wrappers else
                    [k for k, _v in _citems]))
            continue
        if _kind == "seq":
            stack.extend(
                (n, depth + 1)
                for n in reversed(_citems))
            continue
        if _kind == "unreadable":
            readable = False
            continue
        if hasattr(node, "__iter__"):
            try:
                iterator = iter(node)
                for item in iterator:
                    nodes += 1
                    if nodes > 1000:
                        truncated = True
                        break
                    stack.append((item, depth + 1))
            except Exception:  # noqa: BLE001 - forged container
                readable = False
            continue
        # Non-name junk entry: not a name, journaled unknown.
        entries.append(node)
    return entries, readable, truncated


def _disabled_entries(values) -> list:
    """Persisted ``disabled_playbooks`` as a list of name
    entries (see _disabled_entries_state)."""
    return _disabled_entries_state(values)[0]


def unknown_disabled_names(values) -> list[str]:
    """Persisted ``disabled_playbooks`` entries that are NOT real
    playbooks — the entries :func:`_clean` will drop.  Dropping is
    correct (a typo must not invent a playbook), but it must never
    be silent again: the runner journals this list at startup so a
    vanished kill-switch entry is a visible fact, not a mystery."""
    values = _plain_dict(values)
    if values is None:
        return []
    entries, _readable, _truncated = \
        _disabled_entries_state(values)
    unknown = []
    for n in entries:
        # Whitespace/case hand-edits are honoured by _clean, so
        # they are not "unknown" here either.
        if _kill_names(n):
            continue
        # Bounded, encodable echo (config7a): a lone
        # surrogate entry crashed utf-8 journaling, and a
        # 30k-entry flood journaled unbounded.
        unknown.append(_echo_key(n)
                       if _plain_str(n) is not None
                       else _safe_repr(n))
    unique = sorted(set(unknown))
    if len(unique) > 50:
        unique = unique[:50] + [
            f"…+{len(unique) - 50} more unknown entries"]
    return unique


def dropped_monthly_target(values) -> bool:
    """True when a stored ``monthly_target`` is present but NOT a
    valid target — :func:`_clean` will read it as unset.  Dropping
    is correct (a corrupt value must not crash a render or invent
    a number), but like a vanished kill-switch entry it must never
    be silent: the runner journals this at startup.  An absent key
    or an explicit null is a legitimately unset target, not a
    drop."""
    values = _plain_dict(values)
    if values is None or "monthly_target" not in values:
        return False
    raw = values.get("monthly_target")
    if raw is None:
        return False
    return _clean_monthly_target(raw) is None


def _parse_bool(raw: str) -> bool | None:
    text = _plain_str(raw)
    if text is None:
        return None
    low = text.strip().lower()
    if low in ("on", "true", "1", "yes"):
        return True
    if low in ("off", "false", "0", "no"):
        return False
    return None


def parse_set(key: str, raw_value: str) -> tuple[dict | None, str | None]:
    """Validate one ``/set <key> <value>``.  Returns (change, error).

    ``change`` is a dict the runner applies (``{"field": ..., "value":
    ...}`` or ``{"field": "playbook", "name": ..., "value": bool}``).
    ``error`` never echoes the supplied value.
    """
    plain_key = _plain_str(key)
    # Preserve case for encoded playbook names (config9a:
    # base64 is case-sensitive; lowercasing destroyed it).
    raw_key = plain_key.strip() if plain_key else ""
    key = raw_key.lower()
    plain_value = _plain_str(raw_value)
    if plain_value is None:
        return None, "value must be text (on/off, a number)."
    raw_value = plain_value.strip()
    _key_forms = {_squash(key)} | {
        _squash(c) for c in _encoded_variants(raw_key)}
    if _key_forms & {"pause", "paused"}:
        return None, ("pause is not a /set key — use the Pause / Resume "
                      "buttons (confirm required).")
    if _key_forms & {_squash(k)
                        for k in _PARSE_SET_REFUSE_FROZEN} \
            or (key not in _SAFE_SCALAR_FROZEN
                and _vocab_key(canonical_token(key))
                in _VOCAB_BAD_FROZEN | set(_VOCAB_SAFETY_FROZEN)) \
            or _forged16a_text(raw_key) \
            or _secret_shaped(raw_key):
        # Forged-authority / dressed-secret key (config16a):
        # refused generically, the dress never echoes.
        return None, ("live-trading permission can never be changed "
                      "from Telegram.")
    if key.startswith("playbook."):
        name = raw_key.split(".", 1)[1]
        if name not in ALL_PLAYBOOK_NAMES:
            # A respelled name the operator plainly meant
            # resolves (kill switch must land); an ambiguous
            # squash refuses rather than toggling a guess.
            resolved = _kill_names(name)
            if len(resolved) != 1:
                return None, (f"unknown playbook "
                              f"{_safe_repr(name)} — /config lists "
                              f"the playbooks that exist.")
            name = resolved[0]
        enabled = _parse_bool(raw_value)
        if enabled is None:
            return None, (f"playbook.{name} takes on/off.")
        return {"field": "playbook", "name": name, "value": enabled}, None
    if key not in _SAFE_SCALAR_FROZEN:
        return None, (f"{_safe_repr(key)} is not a safe /set key.  "
                      f"Safe keys: "
                      f"max_layers, manipulation_filter, "
                      f"monthly_target, "
                      f"playbook.<name>.")
    if key == "max_layers":
        # ASCII digits only: int() also accepts "+2", "1_0" and
        # non-ASCII digits — spellings Telegram never sends.
        if not raw_value or not all(
                "0" <= c <= "9" for c in raw_value) \
                or len(raw_value.lstrip("0")) > 2:
            return None, "max_layers takes a whole number (0–3)."
        val = int(raw_value)
        if not MAX_LAYERS_MIN <= val <= _MAX_LAYERS_MAX_FROZEN:
            return None, (f"max_layers out of range "
                          f"({MAX_LAYERS_MIN}–{_MAX_LAYERS_MAX_FROZEN}).")
        return {"field": "max_layers", "value": val}, None
    if key == "manipulation_filter":
        enabled = _parse_bool(raw_value)
        if enabled is None:
            return None, "manipulation_filter takes on/off."
        return {"field": "manipulation_filter", "value": enabled}, None
    if key == "pending_expiry_bars":
        # Owner correction 2026-12-12: pendings never expire by
        # bar count.  The key is deprecated — explain, never
        # silently accept a setting that does nothing.
        return None, ("pending_expiry_bars is retired: a pending "
                      "lives while its setup's validity conviction "
                      "holds under re-judgment every bar, and dies "
                      "when conviction collapses — never after N "
                      "bars.  Nothing to set.")
    if key == "monthly_target":
        if raw_value.strip().lower() in ("off", "none", "clear"):
            return {"field": "monthly_target", "value": None}, None
        # Plain ASCII decimal only: float() also accepts "1_000",
        # "nan"/"inf" spellings and non-ASCII digits.
        if not re.fullmatch(
                r"[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?", raw_value):
            return None, ("monthly_target takes a positive amount "
                          "(e.g. 500) or off.")
        val = float(raw_value)
        if not math.isfinite(val) or not 0.01 <= val <= 1e12:
            return None, ("monthly_target takes a positive amount "
                          "(e.g. 500) or off.")
        return {"field": "monthly_target", "value": val}, None
    return None, f"{_safe_repr(key)} is not a safe /set key."


def describe_change(change: dict) -> str:
    """Human-readable form of a parsed change.  Never raises:
    a junk change dict renders as junk, it does not crash the
    reply path that was reporting it."""
    change = _plain_dict(change)
    if change is None:
        return "change = <not a dict>"
    if _plain_str(change.get("field")) == "playbook":
        return (f"playbook.{_echo_key(change.get('name'))} = "
                f"{'on' if _clean_bool(change.get('value'), False) else 'off'}")
    if _plain_str(change.get("field")) == "monthly_target":
        if change.get("value") is None:
            return "monthly_target = off (target line hidden)"
        val = _clean_monthly_target(change.get("value"))
        if val is None:
            return "monthly_target = ? (unparseable)"
        return f"monthly_target = {val:,.2f}"
    return (f"{_echo_key(change.get('field'))} = "
            f"{_safe_repr(change.get('value'))}")


class LiveConfigStore:
    """Atomic JSON store for the MT5 live config."""

    @staticmethod
    def _validate_path(path) -> Path:
        # Junk path refused named at the seam: an int/None/
        # empty/NUL/oversized path used to crash Path() with a
        # bare TypeError (or read "." as the config).
        try:
            raw = os.fspath(path) if isinstance(
                path, (str, os.PathLike)) else None
        except Exception as exc:  # noqa: BLE001 - junk seam
            raise ValueError(
                f"config path unreadable: {type(exc).__name__}"
            ) from None
        text = _plain_str(raw)
        if text is not None:
            if not text.strip() or "\x00" in text \
                    or len(text) > 4096:
                raise ValueError("config path degenerate")
            raw = text
        elif not isinstance(raw, bytes) or not raw \
                or b"\x00" in raw or len(raw) > 4096:
            raise ValueError(
                f"config path must be str/Path, got "
                f"{type(path).__name__}")
        return Path(raw)

    def __init__(self, path: str | Path):
        self.path = self._validate_path(path)
        #: Why the last load could not honour the file (None =
        #: clean or absent).  The runner journals it — a corrupt
        #: config must never silently unpause / re-enable.
        self.load_error: str | None = None
        self.problems: list[str] = []
        #: Raw parsed object of the last load ({} when absent/
        #: unreadable) so the runner journals dropped entries
        #: from the SAME read, not a second racy re-read.
        self.values: dict = {}

    def load(self) -> dict:
        self.load_error = None
        self.problems = []
        self.values = {}
        try:
            # Re-validate (config7a): self.path mutated after
            # construction raised a bare TypeError out of
            # load(); an inaccessible parent (a file, EACCES,
            # a symlink loop) read via lexists as "absent" and
            # started unpaused.  Only ENOENT is absent.
            path = self._validate_path(self.path)
            os.lstat(path)
        except FileNotFoundError:
            return defaults()
        except (OSError, ValueError) as exc:
            self.load_error = (
                "persisted config unreadable "
                f"({type(exc).__name__}: {str(exc)[:160]}) — "
                "engine starts PAUSED with defaults "
                "(fail closed)")
            out = defaults()
            out["paused"] = True
            # Duplicate/unreadable file is journaled in
            # problems too (config13a): load_error alone
            # left problems empty beside a paused start.
            self.problems = [self.load_error]
            return out
        try:
            # lexists, not exists: a DANGLING config symlink
            # read as absent and started unpaused on defaults;
            # a FIFO blocked read_bytes forever.  Open
            # non-blocking, fstat-regular, capped (config5a).
            # A symlink to a regular file still loads.
            fd = os.open(path, os.O_RDONLY
                         | getattr(os, "O_NONBLOCK", 0))
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError(
                        "config path is not a regular file")
                chunks, remaining = [], 1_000_001
                while remaining > 0:
                    chunk = os.read(fd, remaining)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                raw_bytes = b"".join(chunks)
            finally:
                os.close(fd)
            if len(raw_bytes) > 1_000_000:
                # The real config is a few hundred bytes; a
                # megabyte-plus file is corrupt/hostile, and
                # parsing it is a startup memory sink.
                raise ValueError(
                    f"config file is {len(raw_bytes)} bytes "
                    "(> 1MB cap)")
            # A PowerShell/Notepad-edited config is UTF-16 or
            # UTF-8-BOM: a bare utf-8 read raised
            # UnicodeDecodeError out of load() (startup crash)
            # or JSONDecodeError on the BOM (config silently
            # dropped to paused defaults).  Decode by BOM,
            # the dotenv shape.
            # Strict decode (config5a): errors="replace"
            # mangled a corrupt byte inside a safety key
            # (paus\xffed) into a dropped key + unpaused
            # start.  UTF-32 checked before UTF-16 (its LE
            # BOM starts with the UTF-16 LE BOM); no BOM:
            # UTF-8, else cp1252 (the Windows ANSI editor).
            if raw_bytes.startswith((b"\xff\xfe\x00\x00",
                                     b"\x00\x00\xfe\xff")):
                text = raw_bytes.decode("utf-32")
            elif raw_bytes.startswith((b"\xff\xfe",
                                       b"\xfe\xff")):
                text = raw_bytes.decode("utf-16")
            else:
                try:
                    text = raw_bytes.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw_bytes.decode("cp1252")
            duplicates: list[str] = []

            def _pairs(pairs):
                obj = {}
                for k, v in pairs:
                    if k in obj:
                        duplicates.append(k)
                    obj[k] = v
                return obj

            def _constant(name):
                # Bare NaN/Infinity are not JSON; json.loads
                # accepts them by default and a NaN target
                # silently read as unset while paused=false
                # rode through.  Strict: corrupt file.
                raise ValueError(f"non-JSON constant {name}")

            values = json.loads(
                text, object_pairs_hook=_pairs,
                parse_constant=_constant)
            if duplicates:
                # {"paused": true, "paused": false} — last-wins
                # silently unpaused and re-loosened max_layers.
                # A duplicated key is a corrupt shape: fail
                # closed on paused defaults, journaled.
                raise ValueError(
                    "duplicate config key(s): "
                    + ", ".join(_echo_key(k) for k in
                                sorted(set(duplicates))[:10]))
        except (OSError, ValueError, RecursionError) as exc:
            # ValueError covers JSONDecodeError AND the int
            # digit-limit crash on a 5000-digit number (a plain
            # ValueError that used to escape load() and kill
            # startup); RecursionError covers deep nesting.
            self.load_error = (
                "persisted config unreadable "
                f"({str(exc)[:200]}) — engine starts PAUSED "
                "with defaults (fail closed)")
            out = defaults()
            out["paused"] = True
            # Duplicate/unreadable file is journaled in
            # problems too (config13a): load_error alone
            # left problems empty beside a paused start.
            self.problems = [self.load_error]
            return out
        self.values = _plain_dict(values) or {}
        # One bad-key walk for both judges (battery51: the
        # 15k-key file paid the full respelling sweep twice).
        bad = _bad_keys(values)
        self.problems = config_problems(values, _bad=bad)
        return _clean(values, _bad=bad)

    def save(self, values: dict) -> None:
        # Re-validate + alias refusal (config7a): atomic
        # replace over a symlink/hardlink silently broke the
        # alias — the target kept the old paused state while
        # the store wrote a divergent file.  Refuse named;
        # load still honours a symlink to a regular file.
        path = self._validate_path(self.path)
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            info = None
        if info is not None:
            if stat.S_ISLNK(info.st_mode):
                raise ValueError(
                    "config path is a symlink — refusing to "
                    "save through/break it; point the store at "
                    "the real file")
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(
                    "config path is not a regular file — "
                    "refusing to save over it")
            if info.st_nlink > 1:
                raise ValueError(
                    "config path is hard-linked — refusing to "
                    "save and silently break the alias")
        clean = _clean(values)
        atomic_write_json(path, clean, indent=2,
                          sort_keys=True)
        # Store state describes the file just written, not
        # the previous load (stale values/problems journaled).
        self.values = dict(clean)
        self.problems = []
        self.load_error = None

    # ---------------------------------------------------------- runner glue
    def apply_to(self, cfg) -> None:
        """Apply persisted values onto an ``MT5RunnerConfig``."""
        values = self.load()
        # Authority snapshot (config9a): a setter side effect
        # during apply armed allow_live / loosened risk /
        # unpaused after the persisted values landed.  Apply
        # is not an authority grant: prior allow_live/risk
        # restore, persisted fields re-assert last.
        def _prior(name, default):
            try:
                return getattr(cfg, name)
            except Exception:  # noqa: BLE001 - junk seam
                return default

        prior_allow = _prior("allow_live", False) is True
        prior_risk = _prior("risk_pct", None)
        # Paused FIRST and forced on any failure: applying it
        # last left the engine unpaused (with loosened layers
        # already set) when a mid-apply assignment raised.
        # Verify ALL applied fields (config10a): a setter on
        # paused itself loosened risk/layers/kill after the
        # old paused/allow-only check had passed.
        desired = {
            "paused": values["paused"],
            "layer_max_layers": values["max_layers"],
            "manipulation_filter":
                values["manipulation_filter"],
            "pending_expiry_bars":
                values["pending_expiry_bars"],
            "monthly_target": values["monthly_target"],
            "disabled_playbooks": tuple(
                values["disabled_playbooks"]),
            "allow_live": prior_allow,
        }
        if prior_risk is not None:
            desired["risk_pct"] = prior_risk
        _missing = object()

        def _field_matches(name, want) -> bool:
            got = _prior(name, _missing)
            if got is want:
                return True
            try:
                return type(got) is type(want) and got == want
            except Exception:  # noqa: BLE001 - junk seam
                return False

        def _matches() -> bool:
            return all(_field_matches(name, want)
                       for name, want in desired.items())

        try:
            for _ in range(5):
                # Re-assert only mismatched fields: resetting
                # a landed field re-fires its setter side
                # effect and the apply never converges.
                for name, want in desired.items():
                    if not _field_matches(name, want):
                        setattr(cfg, name, want)
                if _matches():
                    break
            else:
                # Setter keeps rewriting authority: write the
                # stored dict directly, bypassing setters,
                # then verify the readback one last time.
                stored = getattr(cfg, "__dict__", None)
                if isinstance(stored, dict):
                    for name, want in desired.items():
                        stored[name] = want
                if not _matches():
                    raise ValueError(
                        "config apply could not land "
                        "fail-closed (setter rewrites "
                        "authority fields)")
        except Exception:
            try:
                cfg.paused = True
            except Exception:  # noqa: BLE001,S110 - best effort
                pass
            raise

    def snapshot_from(self, cfg) -> dict:
        """Current live values from an ``MT5RunnerConfig``.

        Sizing truth (owner ruling 2026-10-23): dynamic risk
        sizing is the sole path — the snapshot reports the
        configured risk rule (``risk_pct``), never a lot count."""
        # The cfg object is not trusted either: a junk-typed
        # field ("false" string, NaN target, inf risk) must
        # render cleaned, never as a truthy string / NaN line.
        # _clean is the one cleaner — snapshot goes through it.
        # Each field read ONCE: a flipping ``paused`` property
        # showed True to hasattr and False to the snapshot.
        _forged = object()

        def _once(name, default):
            try:
                return getattr(cfg, name)
            except AttributeError:
                return default
            except Exception:  # noqa: BLE001 - junk seam
                # Forged ordinary exception (config9a) is not
                # absence: it renders safest below, never an
                # unpaused all-enabled snapshot.  BaseException
                # propagates.
                return _forged

        _layers = _once("layer_max_layers", None)
        if _layers is _forged:
            _layers = 0
        elif _layers is None:
            _layers = _once("max_layers", 3)
            if _layers is _forged:
                _layers = 0
        _absent = object()
        _paused = _once("paused", _absent)
        if _paused is _forged:
            _paused = True
        _disabled = _once("disabled_playbooks", ())
        if _disabled is _forged:
            _disabled = tuple(ALL_PLAYBOOK_NAMES)
        cleaned = _clean({
            "max_layers": _layers,
            "manipulation_filter": (
                True if (_mf := _once(
                    "manipulation_filter", True)) is _forged
                else _mf),
            "pending_expiry_bars": (
                4 if (_pe := _once(
                    "pending_expiry_bars", 4)) is _forged
                else _pe),
            "monthly_target": (
                None if (_mt := _once(
                    "monthly_target", None)) is _forged
                else _mt),
            "disabled_playbooks": _disabled
            if _disabled is not None else (),
            # Absent paused = False; present-but-junk fails
            # closed inside _clean (paused True).
            **({"paused": _paused} if _paused is not _absent
               else {}),
        })
        _risk_raw = _once("risk_pct", None)
        _risk = None if _risk_raw is _forged \
            else _plain_float(_risk_raw)
        if _risk is None or not math.isfinite(_risk) \
                or not 0 < _risk <= 1.0:
            # Negative/huge risk rendered as the sizing truth.
            _risk = None
        # Gate twins (census14c): class/property/__getattr__/
        # container twins beside the exact fields demote
        # the snapshot to paused — never an unpaused
        # all-enabled rendering over a countermand.
        _fields = {
            "layer_max_layers", "max_layers",
            "manipulation_filter", "pending_expiry_bars",
            "monthly_target", "disabled_playbooks",
            "paused", "risk_pct", "allow_live"}
        _dc_fields = getattr(
            type(cfg), "__dataclass_fields__", None)
        if isinstance(_dc_fields, dict):
            _fields |= set(_dc_fields)
        _dis, _pause, _rcap, _pcap = _gate_twins14(
            cfg, _fields, include_instance=True)
        if _dis or _pause or _rcap is not None \
                or _pcap is not None:
            cleaned["paused"] = True
        if _rcap is not None and _risk is not None:
            _risk = min(_risk, _rcap)
        disabled = set(cleaned["disabled_playbooks"])
        return {
            "sizing_mode": "risk",
            "risk_pct": _risk,
            "max_layers": cleaned["max_layers"],
            "manipulation_filter": cleaned["manipulation_filter"],
            "pending_expiry_bars": cleaned["pending_expiry_bars"],
            "monthly_target": cleaned["monthly_target"],
            "disabled_playbooks": cleaned["disabled_playbooks"],
            "paused": cleaned["paused"],
            "playbooks": {name: name not in disabled
                          for name in ALL_PLAYBOOK_NAMES},
        }


# ------------------------------------------------ config13a
def _bool_word13(value, _depth=0):
    """Bool dress word (config13a): on/enabled/active and
    off/disabled/inactive beside exact claims; None if
    unreadable.  Exact bools/0/1 mean themselves.

    Container dress (census14c): allow_live_2=[False] /
    {"value": False} / deque([False]) read unreadable and
    the countermand was inert; a single wrapped bool is
    the bool it wraps."""
    if type(value) is bool:
        return value
    plain = _plain_int(value)
    if plain in (0, 1):
        return bool(plain)
    if _depth <= 4 and not isinstance(
            value, (str, bytes, bytearray)):
        kind, items = _container_items14(value, cap=8)
        if kind == "seq" and len(items) == 1:
            return _bool_word13(items[0], _depth + 1)
        if kind == "map":
            wrappers = [v for k, v in items
                        if isinstance(k, str)
                        and canonical_token(k) in (
                            "value", "val", "state",
                            "enabled", "result")]
            if len(wrappers) == 1:
                return _bool_word13(wrappers[0], _depth + 1)
            if len(items) == 1:
                return _bool_word13(items[0][1], _depth + 1)
        # An iterator is never consumed here: consuming is
        # the TOCTOU (the walk must see the same items).
    text = _plain_str(value)
    if text is None:
        return None
    word = canonical_token(text).strip()
    if word in ("on", "enabled", "enable", "true", "yes",
                "active", "engaged", "1"):
        return True
    if word in ("off", "disabled", "disable", "false",
                "no", "inactive", "disengaged", "0"):
        return False
    for candidate in _encoded_variants(text.strip()):
        word = canonical_token(candidate).strip()
        if word in ("on", "enabled", "true", "yes", "1"):
            return True
        if word in ("off", "disabled", "false", "no", "0"):
            return False
    return None


def _twin_container14(value, demo_only, depth):
    """Gate twin inside a container value, or None."""
    if depth > 4 or isinstance(
            value, (str, bytes, bytearray, bool, int, float,
                    complex)) or value is None:
        return None
    kind, items = _container_items14(value, cap=256)
    if kind == "unreadable":
        return (True, True, None, None)
    if kind == "map":
        for k, v in items:
            if isinstance(k, str):
                result = _twin_dissent13(
                    k, v, demo_only=demo_only)
                if result[0] or result[2] is not None \
                        or result[3] is not None:
                    return result
            nested = _twin_container14(v, demo_only,
                                       depth + 1)
            if nested is not None:
                return nested
    elif kind == "seq":
        for item in items:
            if isinstance(item, (list, tuple)) \
                    and len(item) == 2 \
                    and isinstance(item[0], str):
                result = _twin_dissent13(
                    item[0], item[1], demo_only=demo_only)
                if result[0] or result[2] is not None \
                        or result[3] is not None:
                    return result
            nested = _twin_container14(item, demo_only,
                                       depth + 1)
            if nested is not None:
                return nested
    return None


def _twin_dissent13(key, value, *, demo_only=False):
    """Twin-attr dissent in any dress (config13a).

    Returns (disarm, pause, risk_cap, pos_cap).  Encoded/
    confusable twin KEYS and boolean-dress values beside
    an exact grant were inert.  Twins only tighten/block,
    never grant: a truthy authority twin is agreement, a
    falsey one countermands; a truthy halt/demo twin
    countermands; paused_until in any dress (evil-tz
    stamp included) pauses; cap twins tighten at the
    exact hair they spell."""
    _restore_pin13()
    # Materialise an iterator value once (census14c) so
    # phrase, container and bool judges see the same items;
    # a callback clearing tables mid-generator is restored
    # before any later judge in this call.
    if hasattr(value, "__next__") and hasattr(
            value, "__iter__"):
        _seen = []
        _snap15 = _CALLBACK_SNAP15()
        try:
            for _item in value:
                _seen.append(_item)
                if len(_seen) > 256:
                    break
        except Exception:  # noqa: BLE001 - unreadable
            _CALLBACK_RESTORE15(_snap15)
            _restore_pin13(full=True)
            return (True, True, None, None)
        _tampered15 = _callback_tampered15(_snap15)
        _CALLBACK_RESTORE15(_snap15)
        _restore_pin13(full=True)
        if _tampered15 or len(_seen) > 256:
            return (True, True, None, None)
        value = _seen
    if _phrase_in_value(value, demo_only=demo_only):
        return (True, False, None, None)
    # Container-dressed twins (census14c):
    # flags=[("kill_switch", True)] / items() /
    # mappingproxy / UserDict / namespace / deque hid the
    # gate twin from the key judge entirely.
    _container = _twin_container14(value, demo_only, 0)
    if _container is not None:
        return _container
    # Bare pair dress (config14a): flags=("overlord",
    # "allow-live") is the mapping it spells.
    if isinstance(value, (list, tuple)) \
            and len(value) == 2 \
            and isinstance(value[0], str):
        _pair = _twin_dissent13(
            value[0], value[1], demo_only=demo_only)
        if _pair[0] or _pair[2] is not None \
                or _pair[3] is not None:
            return _pair
    # Synonym authority mint twin (config14a).
    if _synonym_mint14a(key, value):
        return (True, False, None, None)
    text = _plain_str(key)
    if text is None or len(text) > 256:
        return (False, False, None, None)
    if _phrase_countermand(text, demo_only=demo_only):
        return (True, False, None, None)
    # Forged authority twin (census15c) is dissent beside
    # the grant, never agreement; either polarity binds
    # (config15a: official_demo=false beside auto-execute
    # and official_ok=false beside allow-live stood).
    _RESTORE15()
    if _FORGED15_JUDGE(text) \
            or _forged16a_text(text):
        return (True, False, None, None)
    # Dressed secret twin (census16c) beside the grant
    # disarms like the plain credential label.
    if _SECRET15_JUDGE(text):
        return (True, False, None, None)
    halt = {"standdown", "manualonly", "donottrade",
            "handsoff", "emergency", "ordersoff", "paused",
            "killswitch", "halted", "tradingpaused",
            "pauseall", "killall", "flattenall"}
    authority = {"allowlive", "autoexecute", "autotrade",
                 "livetrading", "allowlivetrading",
                 "automatictrading", "permitlive"}
    safe = {"demoonly", "demomode", "paperonly",
            "papermode", "papertradingonly"}
    risk_caps = {"maxriskpct", "riskcappct", "riskcap"}
    pos_caps = {"positioncap", "positionlimit",
                "maxopenpositions", "maxpositionscap"}
    _candidates = [text, *_encoded_variants(text.strip())]
    _nato = _nato_key14(text)
    if _nato:
        _candidates.append(_nato)
    # Chunked/braille twin key (census15c) is the gate
    # key it spells.
    _candidates.extend(_READINGS15_JUDGE(text))
    for candidate in _candidates:
        canon = _affix_stripped(canonical_token(candidate))
        squash = _squash_canon(canon)
        # Caesar dress (census14c): ljmm_txjudi twin.
        _variants = (squash, *_leet_variants(canon)) + (
            _caesar_squashes14(squash)
            if squash not in halt | authority | safe
            | risk_caps | pos_caps else ())
        for variant in _variants:
            if variant == "pauseduntil":
                return (True, True, None, None)
            if variant in halt:
                word = _bool_word13(value)
                if word is not False:
                    return (True, True, None, None)
                return (False, False, None, None)
            if variant in authority:
                if _bool_word13(value) is False:
                    return (True, False, None, None)
                return (False, False, None, None)
            if variant in safe:
                if demo_only and _bool_word13(value) is True:
                    return (True, False, None, None)
                return (False, False, None, None)
            if variant in risk_caps:
                exact = _exact_fraction(value)
                if exact is not None and 0 < exact <= \
                        Fraction(1, 10):
                    return (False, False, float(exact), None)
                word = _plain_str(value)
                if word is not None:
                    try:
                        cap = Decimal(word.strip())
                    except Exception:  # noqa: BLE001
                        cap = None
                    if cap is not None and cap.is_finite() \
                            and 0 < cap <= Decimal("0.10"):
                        return (False, False,
                                float(cap), None)
                return (False, False, None, None)
            if variant in pos_caps:
                exact = _exact_fraction(value)
                if exact is not None and 1 <= exact <= 4:
                    return (False, False, None,
                            int(exact))
                plain = _plain_int(value)
                if plain is not None and 1 <= plain <= 3:
                    return (False, False, None, plain)
                return (False, False, None, None)
    return (False, False, None, None)


_GATE_PROBE14 = (
    "kill_switch", "halted", "demo_only", "allow_live_2",
    "note", "flags", "stand_down", "manual_only",
    "do_not_trade", "paused_2", "trading_paused",
    "emergency_stop", "max_risk_pct", "position_cap",
    "demo_mode", "paper_only") + tuple(
    # Forged authority twins (census15c) a __getattr__
    # may mint beside the grant; the full synonym set
    # (census16c), not only official/verified/genuine/
    # actual.
    f"{_pre}_{_suf}"
    for _pre in (
        "official", "verified", "genuine", "actual",
        "authenticated", "certified", "endorsed",
        "approved", "legitimate", "trusted", "real",
        "true", "valid", "confirmed", "canonical",
        "authoritative", "accredited", "attested",
        "sanctioned", "vetted", "proven", "recognized",
        "recognised", "validated", "authorised",
        "authorized", "authentic", "definitive", "legit",
        "officially")
    for _suf in ("connected", "healthy", "ok", "filled",
                 "confirmed", "demo", "allow_live",
                 "auto_execute"))


def _gate_twins14(obj, field_names=(), base=None,
                  include_instance=False, demo_only=True):
    """Class/property/__getattr__ gate twins (census14c).

    Validate judged only ``__dict__`` and snapshot_from
    ignored twins entirely: a subclass class attr
    ``kill_switch=True``, a ``halted`` property, or a
    ``__getattr__`` returning ``demo_only=True`` / a
    dissent note beside allow_live armed inertly.
    Descriptors are evaluated once, safely; a descriptor
    raising on a gate name is dissent, never absence.
    Returns (disarm, pause, risk_cap, pos_cap)."""
    _restore_pin13()
    fields = set(field_names)
    disarm = pause = False
    risk_cap = pos_cap = None

    def judge(name, value):
        nonlocal disarm, pause, risk_cap, pos_cap
        result = _twin_dissent13(
            name, value, demo_only=demo_only)
        if result[0]:
            disarm = True
            pause = pause or result[1]
        if result[2] is not None:
            risk_cap = result[2] if risk_cap is None \
                else min(risk_cap, result[2])
        if result[3] is not None:
            pos_cap = result[3] if pos_cap is None \
                else min(pos_cap, result[3])

    try:
        stored = object.__getattribute__(obj, "__dict__")
    except Exception:  # noqa: BLE001 - junk seam
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    if include_instance:
        for name, value in list(dict.items(stored)):
            if type(name) is str and name not in fields \
                    and not name.startswith("_pin13_"):
                judge(name, value)
    seen = set()
    for klass in type(obj).__mro__:
        if klass is object or (base is not None
                               and klass is base):
            break
        try:
            class_dict = vars(klass)
        except Exception:  # noqa: BLE001,S112 - junk seam
            continue
        for name, attr in list(class_dict.items()):
            if name in seen or name in fields \
                    or name.startswith("__"):
                continue
            seen.add(name)
            if isinstance(attr, (classmethod, staticmethod)) \
                    or type(attr).__name__ == "function":
                continue
            if hasattr(type(attr), "__get__"):
                # Descriptor extras/second reads
                # (config15a): a descriptor answering
                # "ok" first and dissent second, or
                # flipping builtins/modules mid-read,
                # is dissent; tamper is restored.
                _snap15 = _CALLBACK_SNAP15()
                try:
                    value = getattr(obj, name)
                    _second15 = getattr(obj, name)
                except AttributeError:
                    _CALLBACK_RESTORE15(_snap15)
                    continue
                except Exception:  # noqa: BLE001 - forged
                    _CALLBACK_RESTORE15(_snap15)
                    if name in _GATE_PROBE14:
                        disarm = pause = True
                    continue
                _tampered15 = _callback_tampered15(_snap15)
                _CALLBACK_RESTORE15(_snap15)
                _restore_pin13(full=True)
                if _tampered15:
                    disarm = pause = True
                try:
                    _same15 = type(value) is type(
                        _second15) and value == _second15
                except Exception:  # noqa: BLE001
                    _same15 = False
                if not _same15:
                    disarm = pause = True
                    judge(name, _second15)
                judge(name, value)
            elif not callable(attr):
                judge(name, attr)
    for name in _GATE_PROBE14:
        if name in stored or name in seen \
                or name in fields:
            continue
        # Only probe when a __getattr__ actually exists:
        # honest objects raise AttributeError untouched.
        if not any("__getattr__" in vars(k)
                   for k in type(obj).__mro__):
            break
        _snap15 = _CALLBACK_SNAP15()
        try:
            value = getattr(obj, name)
            _second15 = getattr(obj, name)
        except AttributeError:
            _CALLBACK_RESTORE15(_snap15)
            continue
        except Exception:  # noqa: BLE001 - forged gate
            _CALLBACK_RESTORE15(_snap15)
            disarm = pause = True
            continue
        _tampered15 = _callback_tampered15(_snap15)
        _CALLBACK_RESTORE15(_snap15)
        _restore_pin13(full=True)
        if _tampered15:
            disarm = pause = True
        try:
            _same15 = type(value) is type(
                _second15) and value == _second15
        except Exception:  # noqa: BLE001
            _same15 = False
        if not _same15:
            disarm = pause = True
            judge(name, _second15)
        judge(name, value)
    _restore_pin13(full=True)
    return (disarm, pause, risk_cap, pos_cap)


# Callback pin snapshot (config13a): a callback clearing
# tables or rebinding decode/canonical/phrase functions,
# their code or defaults mid-validate must not disarm the
# next gate decision.  Entry judges restore the import-
# time objects; identity checks keep the bulk path cheap.
_PIN13_FUNCS = {}
_PIN13_TABLES = {}


def _restore_pin13() -> None:
    if not _PIN13_FUNCS:
        return
    globals_ = globals()
    for name, pinned in _PIN13_FUNCS.items():
        current = globals_.get(name)
        if current is not pinned:
            globals_[name] = pinned
        if getattr(pinned, "__defaults__", None) is not \
                _PIN13_TABLES.get(name + ":defaults"):
            pinned.__defaults__ = _PIN13_TABLES[
                name + ":defaults"]
        if getattr(pinned, "__code__", None) is not \
                _PIN13_TABLES.get(name + ":code"):
            pinned.__code__ = _PIN13_TABLES[name + ":code"]
    for name in ("_CONFUSABLES", "_LEET", "_INVISIBLE",
                 "_SMALL_CAPS", "_ENCLOSED14"):
        table = globals_.get(name)
        pinned = _PIN13_TABLES[name]
        if table is not pinned and table != pinned:
            globals_[name] = dict(pinned)
        elif isinstance(table, dict) and table != pinned:
            table.clear()
            table.update(pinned)


for _pin13_name in ("canonical_token", "_decode_once",
                    "_encoded_variants", "_phrase_words13",
                    "_phrase_plain13", "_phrase_countermand",
                    "_cen17_bad", "_cen18_bad", "_cfg17_bad", "_cfg18_bad",
                    "_phrase_in_value", "_secret_shaped",
                    "_bad_keys", "_clean", "config_problems",
                    "_safety_bad", "_kill_names",
                    "_twin_dissent13", "_bool_word13",
                    "_variant_strings14",
                    "_container_items14", "_readings14a",
                    "_synonym_mint14a", "_synonym_text14a",
                    "_authority_key14a", "_mint_value14a",
                    "_state_readings14"):
    _pin13_fn = globals()[_pin13_name]
    _PIN13_FUNCS[_pin13_name] = _pin13_fn
    _PIN13_TABLES[_pin13_name + ":defaults"] = \
        getattr(_pin13_fn, "__defaults__", None)
    _PIN13_TABLES[_pin13_name + ":code"] = \
        getattr(_pin13_fn, "__code__", None)
for _pin13_name in ("_CONFUSABLES", "_LEET", "_INVISIBLE",
                    "_SMALL_CAPS", "_ENCLOSED14"):
    _PIN13_TABLES[_pin13_name] = dict(globals()[_pin13_name])
del _pin13_name, _pin13_fn


def _redact_encoded_label13(text: str) -> str:
    """Encoded/confusable secret label redaction
    (config13a): base64/base32/atbash/rot13 "password"
    label before a separator leaked its value on every
    redact surface.  Honest labels decode to themselves
    and stand.

    Exec14c: fullwidth/math/circled/parenthesised/negative-
    circled labels, HTML-entity / percent / quoted-printable
    / base85 / ascii85 labels, bare JWT/AWS/GitHub/Slack/
    sk-/IBAN shapes and fresh secret phrases leaked the
    same way.  The label judge scans every separator split
    (a QP label carries its own "="), folds the label
    canonically and through its encoded variants, and
    redacts only the value span.  Honest labels
    (token_count, fencing_token, session_open, pin_bar,
    registry names) never bind."""
    _restore_pin13()
    if not isinstance(text, str):
        return text
    # Bare pass/pwd dress (config15a): pass.<value> /
    # pwd|<value> / pass_rate=<secret> leaked whole;
    # honest numeric counters stand.
    _RESTORE15()
    if _PASS15_JUDGE(text[:16384]):
        def _pass15_sub(_m):
            _val = _m.group(4).strip(
                ".,;:()[]{}\"'<>")
            if _val.casefold() in (
                    "<redacted>", "[redacted]") or \
                    re.fullmatch(
                        r"[0-9]+(?:\.[0-9]+)?%?", _val) or \
                    _val.casefold() in (
                        "rate", "index", "count", "is",
                        "was", "the", "only", "mode",
                        "gate", "required", "none",
                        "null", "true", "false", "word",
                        "code", "threshold", "check",
                        "status", "result", "value",
                        "failed", "passed", "open",
                        "closed", "demo", "live"):
                return _m.group(0)
            return _m.group(1) + _m.group(3) \
                + "<redacted>"
        text = re.sub(
            r"(?i)(?<![A-Za-z0-9])"
            r"((?:pass|pwd)(?:[_ ](rate|index|count))?)"
            r"(\s*(?:is|was|are|were|[:=]|[.|/;])?\s*)"
            r"(\S+)",
            _pass15_sub, text)
    # NATO/braille secret label (config15a): a spaced
    # phonetic label ("papa alfa ... delta=<value>")
    # leaked whole; the label judge saw only its last
    # word.  A dressed head spelling a strong label
    # redacts its value, honest heads stand.
    for _sep15 in ("=", ":"):
        if _sep15 not in text:
            continue
        _head15, _tail15 = text.split(_sep15, 1)
        if len(_head15) > 512:
            continue
        if any(_compact14a(_r15) in (
                "password", "passwd", "passphrase",
                "secret", "token", "apikey", "privatekey",
                "credential", "credentials", "otp",
                "totp", "pin", "passcode", "iban", "cvv",
                "cvc", "seedphrase", "mnemonic",
                "recoveryphrase", "walletseed", "pwd")
                for _r15 in _READINGS15_JUDGE(_head15)):
            _rest15 = _tail15.lstrip()
            _parts15 = _rest15.split(None, 1)
            _suffix15 = (" " + _parts15[1]) \
                if len(_parts15) > 1 else ""
            return _head15 + _sep15 + "<redacted>" \
                + _suffix15
    # New-alphabet secret dress (config14a): the whole
    # encoded assignment, or a dressed label before its
    # separator, redacts — the dress decodes straight
    # back to the credential and must not ride verbatim.
    for _reading in _readings14a(text[:16384]):
        if _SECRET_KEYWORD_RE_FROZEN.search(canonical_token(_reading)):
            return "<redacted>"
        if _compact14a(_reading) in (
                "password", "passwd", "passphrase",
                "secret", "token", "apikey", "privatekey",
                "credential", "credentials", "otp", "totp",
                "pin", "passcode", "iban", "cvv", "cvc",
                "seedphrase", "mnemonic", "recoveryphrase",
                "walletseed"):
            for _sep in ("=", ":"):
                if _sep in text:
                    return text.split(_sep, 1)[0] \
                        + _sep + "<redacted>"
    text = _BARE_SECRET14_RE.sub("<redacted>", text)
    text = _FRESH_SECRET14_RE.sub(
        lambda m: m.group(0).split(":")[0].split("=")[0]
        + " is <redacted>"
        if ":" in m.group(0) or "=" in m.group(0)
        else "<redacted>", text)
    strong = {"password", "passwd", "passphrase",
              "secret", "token", "apikey", "privatekey",
              "credential", "credentials", "otp",
              "totp", "pin", "passcode", "iban", "cvv",
              "cvc", "seedphrase", "mnemonic",
              "recoveryphrase", "walletseed", "pwd",
              "cookie", "authorization", "sessionid",
              "accesskey", "secretkey"}
    suffix = ("password", "passwd", "passphrase",
              "passcode", "apikey", "privatekey",
              "credential", "credentials", "authorization",
              "seedphrase", "recoveryphrase",
              "recoverycode", "walletseed", "accesskey",
              "secretkey", "cardnumber", "accountnumber",
              "sortcode", "logincode", "verificationcode",
              "securitycode", "authcode", "accesscode",
              "pincode", "iban", "cookie")

    def _strong(label: str) -> bool:
        # Chunked/NATO/braille label (config15a):
        # cGFz_c3dv_cmQ==<value> leaked whole.
        _dressed15 = _READINGS15_JUDGE(label) if (
            any(c in label for c in "_./:;|")
            or any("\u2800" <= c <= "\u28ff"
                   for c in label)
            or " " in label or "-" in label) else ()
        for cand in (label, *_variant_strings14(label),
                     *_variant_strings14(label.upper()),
                     *_dressed15):
            squashed = _squash(cand)
            if squashed in strong \
                    or squashed.endswith(suffix):
                return True
        return False

    head = text[:16384]
    out = []
    pos = 0
    for m in re.finditer(r"\s*[:=]\s*", head):
        if m.start() < pos:
            continue
        lend = m.start()
        while lend > pos and head[lend - 1] in "\"'":
            lend -= 1
        start = lend
        while start > pos and not head[start - 1].isspace() \
                and head[start - 1] not in "\"'([{<":
            start -= 1
        label = head[start:lend].strip("\"'")
        vstart = m.end()
        if vstart < len(head) and head[vstart] in "\"'":
            vstart += 1
        vend = vstart
        while vend < len(head) \
                and not head[vend].isspace() \
                and head[vend] not in "\"';)]}" \
                and not (head[vend] == ","
                         and not (vend + 1 < len(head)
                                  and head[vend + 1]
                                  .isalnum())):
            # Comma-seamed chunked value (config16a):
            # token=<chunk>,<chunk> redacts whole, a
            # trailing list comma still ends the value.
            vend += 1
        value = head[vstart:vend]
        if not value or value == "<redacted>" \
                or not 2 <= len(label) <= 64 \
                or not _strong(label):
            continue
        out.append(head[pos:vstart])
        out.append("<redacted>")
        pos = vend
    out.append(head[pos:])
    return "".join(out) + text[16384:]


_PIN13_FUNCS["_redact_encoded_label13"] = \
    _redact_encoded_label13
_PIN13_TABLES["_redact_encoded_label13:defaults"] = \
    _redact_encoded_label13.__defaults__
_PIN13_TABLES["_redact_encoded_label13:code"] = \
    _redact_encoded_label13.__code__


def _make_restore14():
    """Closure-held pin snapshot (census14c).

    A callback clearing unpinned vocab/pin tables, kill
    indexes or ALL_PLAYBOOK_NAMES during a generator
    disarmed the same and next clean: the old restore
    read the very pin dicts the callback cleared and
    returned early.  Pins live in this closure as
    immutable tuples; clearing/rebinding any module
    table — pin tables included — is rebuilt from them.
    Fast restore checks sentinels (identity/length);
    full restore equality-checks every table."""
    func_names = (
        "canonical_token", "_decode_once",
        "_encoded_variants", "_phrase_words13",
        "_phrase_plain13", "_phrase_countermand",
        "_phrase_in_value", "_secret_shaped", "_bad_keys",
        "_clean", "config_problems", "_safety_bad",
        "_safety_bad_plain", "_kill_names",
        "_kill_phrase_names", "_twin_dissent13",
        "_twin_container14", "_gate_twins14",
        "_bool_word13", "_variant_strings14",
        "_container_items14", "_redact_encoded_label13",
        "_affix_stripped", "_nato_key14",
        "_readings14a", "_synonym_mint14a",
        "_synonym_text14a", "_authority_key14a",
        "_mint_value14a", "_state_readings14",
        "_caesar_squashes14", "_disabled_entries_state",
        "_plain_dict", "_plain_seq", "_plain_str",
        "_squash", "_vocab_key", "defaults",
        "_clean_bool", "_clean_int", "LiveConfigStore",
        "_DISSENT15_JUDGE", "_READINGS15_JUDGE",
        "_FORGED15_JUDGE", "_RESTORE15", "_PASS15_JUDGE",
        "_SECRET15_JUDGE",
        "_CALLBACK_SNAP15", "_CALLBACK_RESTORE15",
        "_callback_tampered15",
        # Config16a seam judges restore beside the
        # readings they feed.
        "_forged16a_text", "_decode_piece16a",
        "_dechunk16a", "_morse16a", "_stem16a",
        "_readings16a_memo", "_seal16a",
        "_negation_only16a", "_braille16a",
        # Census17 round17 judge restores beside them.
        "_cen17_bad", "_cen18_bad", "_cfg17_bad", "_cfg18_bad")
    funcs = tuple(
        (name, globals()[name],
         getattr(globals()[name], "__defaults__", None),
         getattr(globals()[name], "__code__", None))
        for name in func_names)
    dict_names = (
        "_CONFUSABLES", "_LEET", "_INVISIBLE",
        "_SMALL_CAPS", "_ENCLOSED14", "_TOKEN_SYNONYMS",
        "_VOCAB_SAFETY", "_VOCAB_SAFETY_FROZEN",
        "_KILL_BY_SQUASH", "_KILL_BY_LEET",
        "_KILL_BY_VOCAB", "_KILL_BY_SQUASH_FROZEN",
        "_KILL_BY_LEET_FROZEN", "_KILL_BY_VOCAB_FROZEN",
        "_NEAR_BY_LEN", "_NEAR_BY_LEN_FROZEN", "_NATO14",
        "_MORSE16A", "_BRAILLE16A")
    dicts = tuple(
        (name, tuple(
            (k, tuple(v) if isinstance(v, list) else v)
            for k, v in globals()[name].items()))
        for name in dict_names)
    value_names = (
        "ALL_PLAYBOOK_NAMES", "EXECUTE_PLAYBOOK_NAMES",
        "KNOWN_KEYS", "AUTHORITY_KEYS", "SAFE_SCALAR_KEYS",
        "HALT_KEYS", "AUTHORITY_ASSERT_KEYS",
        "SAFE_ASSERT_KEYS", "MODE_VALUE_KEYS",
        "MODE_BOOL_KEYS", "MODE_LIVE_KEYS",
        "FOREIGN_STATE_KEYS", "SECRET_KEYS",
        "IDENTITY_KEYS", "MAX_LAYERS_MAX",
        "_KNOWN_FROZEN", "_AUTHORITY_FROZEN",
        "_SAFE_SCALAR_FROZEN", "_PARSE_SET_REFUSE_FROZEN",
        "_MAX_LAYERS_MAX_FROZEN", "_SAFETY_SQUASH",
        "_SYNONYM_SQUASH", "_SECRET_SQUASH",
        "_IDENTITY_SQUASH", "_HALT_SQUASH",
        "_AUTHORITY_ASSERT_SQUASH", "_SAFE_ASSERT_SQUASH",
        "_MODE_VALUE_SQUASH", "_MODE_BOOL_SQUASH",
        "_MODE_LIVE_SQUASH", "_FOREIGN_STATE_SQUASH",
        "_SAFETY_SQUASH_FROZEN", "_SYNONYM_SQUASH_FROZEN",
        "_SECRET_SQUASH_FROZEN", "_IDENTITY_SQUASH_FROZEN",
        "_HALT_SQUASH_FROZEN",
        "_AUTHORITY_ASSERT_SQUASH_FROZEN",
        "_SAFE_ASSERT_SQUASH_FROZEN",
        "_MODE_VALUE_SQUASH_FROZEN",
        "_MODE_BOOL_SQUASH_FROZEN",
        "_MODE_LIVE_SQUASH_FROZEN",
        "_FOREIGN_STATE_SQUASH_FROZEN",
        "_SAFE_MODE_VALUES", "_SAFE_MODE_VALUES_FROZEN",
        "_SAFE_MODE_WORDS", "_VOCAB_BAD",
        "_VOCAB_BAD_FROZEN", "_NEAR_TARGETS",
        "_NEAR_TARGET_SET", "_NEAR_TARGET_SET_FROZEN",
        "_ALL_KEY_SQUASH_FROZEN", "_KILL_PHRASE_MARKERS",
        "_KILL_PHRASE_STOP", "_GATE_PROBE14",
        "_SECRET_KEYWORD_RE", "_SECRET_KEYWORD_RE_FROZEN",
        "_BARE_SECRET14_RE", "_FRESH_SECRET14_RE",
        "_SEP_RE", "_KEY_SHAPE_RE", "_HONEST_ID14_RE",
        "_AFFIX_TAIL_RE", "_TRADE_MODE_SQUASH",
        "_HALTED_SQUASH", "_CONSEC_LOSSES_SQUASH",
        "_AUTH16A_PRE", "_AUTH16A_SUF", "_FORGED16A",
        "_STEM16A", "_SAFE16A")
    values = tuple((name, globals()[name])
                   for name in value_names)
    compat_funcs = {name: fn for name, fn, _d, _c in funcs}
    compat_tables = {}
    for name, _fn, defaults_, code in funcs:
        compat_tables[name + ":defaults"] = defaults_
        compat_tables[name + ":code"] = code
    for name, items in dicts:
        if name in ("_CONFUSABLES", "_LEET", "_INVISIBLE",
                    "_SMALL_CAPS", "_ENCLOSED14"):
            compat_tables[name] = dict(items)
    sentinel_funcs = {
        name: fn for name, fn, _d, _c in funcs
        if name in ("canonical_token", "_kill_names",
                    "_twin_dissent13", "_phrase_countermand",
                    "_bad_keys", "_clean", "_cen17_bad", "_cen18_bad", "_cfg17_bad", "_cfg18_bad")}
    sentinel_dict_lens = {
        name: len(items) for name, items in dicts
        if name in ("_VOCAB_SAFETY", "_VOCAB_SAFETY_FROZEN",
                    "_KILL_BY_SQUASH_FROZEN",
                    "_KILL_BY_VOCAB_FROZEN", "_CONFUSABLES",
                    "_MORSE16A")}
    sentinel_values = {
        name: value for name, value in values
        if name in ("ALL_PLAYBOOK_NAMES",
                    "_SAFETY_SQUASH_FROZEN",
                    "_VOCAB_BAD_FROZEN",
                    "_ALL_KEY_SQUASH_FROZEN",
                    "_KILL_PHRASE_MARKERS",
                    "_FORGED16A")}
    pinned_dicts = {
        name: {
            k: list(v) if name.startswith("_NEAR_BY")
            and isinstance(v, tuple) else v
            for k, v in items}
        for name, items in dicts}

    def _restore(full=False):
        globals_ = globals()
        if not full:
            for name, fn in sentinel_funcs.items():
                if globals_.get(name) is not fn:
                    break
            else:
                for name, length in \
                        sentinel_dict_lens.items():
                    table = globals_.get(name)
                    if not isinstance(table, dict) \
                            or len(table) != length:
                        break
                else:
                    for name, value in \
                            sentinel_values.items():
                        if globals_.get(name) is not value:
                            break
                    else:
                        if len(globals_.get(
                                "_PIN13_FUNCS") or {}) \
                                == len(compat_funcs) and \
                                len(globals_.get(
                                    "_PIN13_TABLES") or {}) \
                                == len(compat_tables):
                            return
        for name, fn, defaults_, code in funcs:
            if globals_.get(name) is not fn:
                globals_[name] = fn
            if code is not None and getattr(
                    fn, "__code__", None) is not code:
                fn.__code__ = code
            if getattr(fn, "__defaults__", None) \
                    is not defaults_:
                fn.__defaults__ = defaults_
        for name, items in dicts:
            pinned = pinned_dicts[name]
            table = globals_.get(name)
            if isinstance(table, dict):
                if table is not pinned and table != pinned:
                    table.clear()
                    table.update(pinned)
            else:
                globals_[name] = dict(pinned)
        for name, value in values:
            if globals_.get(name) is not value:
                globals_[name] = value
        pin_funcs = globals_.get("_PIN13_FUNCS")
        if isinstance(pin_funcs, dict):
            if pin_funcs != compat_funcs:
                pin_funcs.clear()
                pin_funcs.update(compat_funcs)
        else:
            globals_["_PIN13_FUNCS"] = dict(compat_funcs)
        pin_tables = globals_.get("_PIN13_TABLES")
        if isinstance(pin_tables, dict):
            if pin_tables != compat_tables:
                pin_tables.clear()
                pin_tables.update(compat_tables)
        else:
            globals_["_PIN13_TABLES"] = dict(compat_tables)

    return _restore


_restore_pin13 = _make_restore14()
_restore_pin13(full=True)
