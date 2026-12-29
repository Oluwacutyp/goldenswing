"""Playbook interface (Phase 9).

A playbook is a self-contained entry system: it scans chart state for
its setup, fires its trigger, and simulates its outcome with the EXACT
machinery it was validated with.  The confluence engine never
re-simulates and never edits a playbook's outcome — it only ranks
pre-simulated candidates and decides which (if any) enters the book.
"""
from __future__ import annotations

import abc
import base64 as _b64
import binascii as _binascii
import copy
import datetime
import functools
import hashlib
import inspect
import math
import re
import sys
import unicodedata as _unicodedata
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..reader.state import (
    FairValueGap,
    LiquidityPool,
    MarketState,
    OrderBlock,
    StructureEvent,
    SweepEvent,
    SwingPoint,
)
from . import signal_sanity as _ss
from .signal_sanity import (
    clean_text,
    duplicate_json_keys,
    facts_keys_ok,
    format_text_ok,
    frame_scale_ok,
    geometry_fact_twins_ok,
    lying_dunders,
    normalize_key,
    secret_fact_key,
    secret_free_facts,
    secret_shaped,
    stamp_in_frame,
)
from .signal_sanity import (
    safe_error_text as _safe_error_text_ss,
)

#: Exact numeric scalar types a producer may legitimately emit
#: (plain int/float, or a numpy scalar read off a frame/array).
#: A SUBCLASS of int/float is never exact: one overriding
#: __eq__/__float__ fabricates a direction/price the trigger
#: never declared (EvilInt(2) == 1 read as a long, direction 2
#: leaked downstream) while reading identically in the journal.
_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)
_INAT = np.iinfo(np.int64).min  # NaT in asi8 units

#: C0/DEL control text except newline/tab (perf20b: the
#: per-char genexpr ran over every fact string at emission;
#: this search is the identical verdict).
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

#: Shared vocabularies a callback may never rebind
#: (round12): a scan/check body setting
#: signal_sanity._SECRET_KEYS = frozenset() poisoned every
#: later gate in the process while its own emission still
#: dropped — the next playbook's credential facts then
#: minted clean.  Snapshot identity, restore, and drop the
#: emission/verdict minted under the mutation.
_VOCAB_ATTRS = ("_SECRET_KEYS", "_SECRET_RE", "_CONFUSABLES",
                "_LEET", "_SMALL_CAPS", "_EXACT_NUMBERS",
                "_EXACT_INTS", "_SIGNAL_ATTRS",
                "_GEOMETRY_SYNONYMS", "_WRAPPER_KEYS",
                # Round13: the plain-secret/blob/geometry-canon
                # vocabularies and the gate functions
                # themselves — rebinding S.fin or clearing
                # _PLAIN_SECRET_RE poisoned every later gate
                # exactly as _SECRET_KEYS did in round12.
                "_PLAIN_SECRET_RE", "_BLOB_RE",
                "_GEOMETRY_CANON", "_REDACTED_RE",
                "_SIGNAL_DEFAULTS", "_LYING_DUNDERS",
                "secret_shaped", "secret_fact_key",
                "secret_free_facts", "normalize_key", "fin",
                "fin_pos", "direction_of", "bar_index",
                "exact_int", "clean_text", "format_text_ok",
                "duplicate_json_keys", "snapshot_signal",
                "signal_sane", "geometry_fact_twins_ok",
                "facts_keys_ok", "plain_stamp",
                "stamp_in_frame", "safe_error_text",
                "MAX_ENTRY_ATR", "MAX_RISK_ATR",
                "MAX_TARGET_ATR", "_KIND_RE",
                "live_band_ok", "facts_secret_free",
                "kind_ok", "secret_text",
                "TARGET_R", "STOP_BUFFER_ATR",
                "MAX_HOLD_BARS", "MIN_PF", "MIN_TRADES",
                "SPREAD", "FLOOR_MIN_INVALIDATION_ATR",
                "FLOOR_MIN_TARGET_ATR",
                "STRUCTURAL_INVALIDATION_CAP_ATR",
                "promotion_verdict", "summarize",
                "simulate_exit", "simulate_exit_stamped",
                "floor_aware_invalidation",
                # Round14: common's own gate helpers — a
                # callback rebinding _plain_num/_float_array/
                # _scale_ok minted foreign fills in every
                # later simulate_exit while simulate_exit
                # itself read clean.
                "_plain_num", "_float_array", "_scale_ok",
                # Round15: the encoded-dissent decoder
                # vocabularies/helpers in base and common.
                "_key_dissent15", "_per17_bad", "_per18_bad", "_pla18_bad",
                "_pla18_identity", "_pla19_bad",
                "_pla19_identity", "_secret_dress15",
                "_summary_key_dissent15", "_NATO15",
                "_BRAILLE15", "_AUTHORITY15",
                "_DRESS_STEMS15", "_readings15", "_per17_bad", "_per18_bad",
                "_PLA18_AUTH", "_PLA18_STEM", "_PLA18_SECRET",
                "_PLA18_DISSENT", "_pla18_dressed_identity",
                "_PLA19_AUTH", "_PLA19_STEM", "_PLA19_SECRET",
                "_PLA19_DISSENT", "_pla19_dressed_identity",
                # Round16: uu/punycode/morse/transform
                # vocabularies and the dressed-authority
                # spellings map, wherever a sibling organ
                # carries them.
                "_AUTHORITY_SPELLINGS16", "_MORSE16",
                "_CONF16", "_uu_reading16",
                "_puny_readings16", "_morse_runs16",
                "_nato_runs16", "_authority_spellings16",
                "atr", "avg_body", "confirmed_swings",
                "TF_MIN", "_TF_MIN", "SCAN_BARS", "_TIMEOUT")


#: Registry / kill-switch / contextmap vocabularies a
#: callback may never clear or rebind mid-seam
#: (census12a): a check body clearing the kill index and
#: DIMENSIONS approved its own signal and left every
#: later playbook unkillable and ungated, while identity
#: read clean.  "exact" entries restore identity and
#: contents wholesale; "additive" indexes (declared
#: specs/pins, which legitimately grow) restore removals
#: and rewrites, and refuse planted entries for the
#: caller's own identity.
_REGISTRY_VOCAB_EXACT = (
    "_SYNONYM_TOKENS", "_SEQUENCE_TOKENS", "_WRAPPER_TOKENS",
    "_AFFIX_TOKENS", "_CLOCK_TOKENS", "_SMALL_CAPS", "_LEET",
    "_RESERVED_VOCAB", "_RESERVED_SQUASH",
    "RESERVED_PLAYBOOK_NAMES", "ROUTES", "KNOWN_TFS",
    "CLOCK_ROLES", "CHART_STUDIES", "_ROUTE_CLOCKS",
    "_TF_INDEX", "_NAME_RE", "_LEVEL_RE",
    "_vocabulary_keys", "_canonical_tokens", "_stem_token",
    "_known_stems",
    "_leet_variants", "_leet_squash", "_clean_text",
    "_phrase_dissent", "_pla18_bad", "_pla18_identity",
    "_pla19_bad", "_pla19_identity",
    "_phrase_dissent_inner",
    "_phrase_dissent_words", "_clean_text_cached",
    "_clean_text_uncached", "_fold_text_cached",
    "_fold_text_uncached", "_decoded_texts_cached",
    "_decoded_texts_uncached", "_validate_gate_attrs",
    "_exact_name", "secret_shaped", "_pin_ok_class",
    "_seam_is_wrapped", "_BY_NAME", "PLAYBOOK_REGISTRY",
    "PLAYBOOK_NAMES", "MANAGEABLE_NAMES", "ROSTER_SPECS",
    "NATIVE_SPECS", "VOL_SPECS", "TREND_SPECS",
    "AUCTION_SPECS", "REVERSION_SPECS", "SESSION_SPECS",
    "FLOOR_AUTHORITY", "CONNECTED_ORDER_ROUTES",
    "MANAGEMENT_POLICIES", "POLICY_PARAMS",
    "MANAGEMENT_HORIZONS", "_DECAY_EXEMPT_ROUTES",
    "spec_for", "order_route_for", "decay_exempt")
_REGISTRY_VOCAB_ADDITIVE = (
    "_DECLARED_VOCAB", "_DECLARED_SQUASH", "_SPEC_PINS",
    "_VALIDATING_SPECS")
_KILL_VOCAB_EXACT = (
    "_KILL_BY_VOCAB", "_KILL_BY_SQUASH", "_KILL_BY_LEET",
    "ALL_PLAYBOOK_NAMES", "EXECUTE_PLAYBOOK_NAMES",
    "_kill_names", "_vocabulary_keys", "canonical_token")
_CONTEXTMAP_VOCAB_EXACT = (
    "DIMENSIONS", "MIN_CELL_N", "EXCLUDE_MAX_AVG_R",
    "PROVEN_EDGE_R", "BONUS_TIER_1", "BONUS_TIER_2",
    "PROVEN_TIER2_EDGE_R")


def _module_vocab_snapshot(specs):
    """Snapshot (module, attr, mode) vocabularies.

    Absence is snapshotted too: planting a forged
    ``_BY_NAME`` during registry construction is the
    same mint as rebinding the real one."""
    snap = []
    for module, attr, mode in specs:
        if module is None:
            continue
        present = attr in vars(module)
        value = vars(module).get(attr)
        # In-place mutation is the same poison as
        # rebinding (a cleared _CONFUSABLES dict, a
        # kill index emptied): snapshot the contents
        # of mutable vocabularies too.
        contents = dict(value) if type(value) is dict \
            else set(value) if type(value) is set else None
        snap.append((module, attr, present, value,
                     contents, mode))
    return snap


def _module_vocab_restore(snap, own_keys=(),
                          own_name=None) -> bool:
    changed = False
    for module, attr, present, want, contents, mode in snap:
        try:
            namespace = vars(module)
            if not present:
                if attr in namespace:
                    changed = True
                    del namespace[attr]
                continue
            if namespace.get(attr) is not want:
                changed = True
                namespace[attr] = want
            if contents is None:
                continue
            if mode == "additive" and type(want) is dict:
                # perf23a identity fast path: same keys in
                # the same order holding the identical
                # values is exactly the unchanged verdict
                # the loops below reach (tuple/map are
                # C-speed over the declared-vocab indexes,
                # re-judged per seam call).  Any growth,
                # removal, rewrite or reorder falls through
                # to the loops verbatim.
                if len(want) == len(contents) \
                        and tuple(want) == tuple(contents) \
                        and tuple(map(id, want.values())) \
                        == tuple(map(id, contents.values())):
                    continue
                for key, value in contents.items():
                    if key not in want \
                            or want[key] is not value:
                        changed = True
                        want[key] = value
                for key in list(want):
                    if key not in contents and (
                            key in own_keys
                            or (own_name is not None
                                and want[key] == own_name)):
                        changed = True
                        del want[key]
            elif want != contents:
                changed = True
                if type(want) in (dict, set):
                    want.clear()
                    want.update(contents)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - restore best effort
            changed = True
    return changed


def _vocab_snapshot():
    specs = []
    modules = [_ss]
    try:
        from . import live_band as _lb
        modules.append(_lb)
    except BaseException:  # noqa: BLE001,S110 - vocab absent
        pass
    for _name in ("goldenswing.playbooks.common",
                  "goldenswing.playbooks.hierarchy",
                  "goldenswing.playbooks.registered_earners"):
        _mod = sys.modules.get(_name)
        if _mod is not None:
            modules.append(_mod)
    for module in modules:
        specs.extend((module, attr, "exact")
                     for attr in _VOCAB_ATTRS
                     if hasattr(module, attr))
    specs.extend(
        (sys.modules[__name__], attr, "exact")
        for attr in ("_EXACT_NUMBERS", "_EXACT_INTS",
                     "_TRIGGER_KNOWN_KEYS", "_TRIGGER_TEXT_KEYS",
                     "_PINNED_IDENTITY", "_VOCAB_ATTRS",
                     "_CONTROL_RE", "_BARS_UNREADABLE",
                     "_sound_candidate", "_sound_signal",
                     "_bounded_facts", "_facts_match_signal",
                     "snapshot_trigger_context",
                     "canonical_instrument", "sound_spread",
                     # Round14: base's own gate helpers,
                     # classes and from-imported gate names.
                     # Rebinding Candidate/_filter_emitted/
                     # _sound_verdict/clean_text in a callback
                     # persisted past the seam and minted or
                     # bricked every later emission.
                     "Candidate", "EngineContext", "Playbook",
                     "PlaybookVerdict", "Outcome",
                     "_filter_emitted", "_snapshot_candidate",
                     "_candidate_identity", "_signal_identity",
                     "_identity_repr", "_sound_verdict",
                     "_plain_copy", "_safe_deepcopy",
                     "_bounded_plain", "_copy_bars",
                     "_trigger_zone", "_sanitize_trigger_facts",
                     "_state_facts_ok", "_exact_direction",
                     "_finite_number", "_positive_price",
                     "_exact_bar_index", "sound_ohlc_frame",
                     "without_junk_aux", "evaluate_all_playbooks",
                     "_text_dissent", "_facts_dissent_ok",
                     "_FACT_WRAPPER_KEYS", "_FACT_SPELLINGS",
                     "_attr_dress15", "_key_texts15",
                     "_fact_canon", "_decoded_text_variants",
                     "_stamp_value", "_FACT_SPELLINGS",
                     "_FACT_NORM_CANON", "_FACT_CONFUSABLES",
                     "_TEXT_GEOMETRY_RE", "_TEXT_ASSIGN_RE",
                     "_SECRET_SQUASH", "_key_dissent15", "_per17_bad", "_per18_bad",
                     "_pla18_bad", "_pla18_identity",
                     "_pla18_dressed_identity", "_PLA18_AUTH",
                     "_PLA18_STEM", "_PLA18_SECRET",
                     "_PLA18_DISSENT", "_pla19_bad",
                     "_pla19_identity",
                     "_pla19_dressed_identity", "_PLA19_AUTH",
                     "_PLA19_STEM", "_PLA19_SECRET",
                     "_PLA19_DISSENT",
                     "_secret_dress15", "_readings15", "_per17_bad", "_per18_bad",
                     "_NATO15", "_BRAILLE15", "_AUTHORITY15",
                     "_DRESS_STEMS15", "_b64", "_binascii",
                     "_unicodedata", "_AUTHORITY_SPELLINGS16",
                     "_MORSE16", "_CONF16", "_ATBASH16",
                     "_CAESAR16", "_MORSE16_RE",
                     "_uu_reading16", "_puny_readings16",
                     "_morse_runs16", "_nato_runs16",
                     "_authority_spellings16", "_caesar16",
                     "_dechunk16", "_inner16",
                     "_safe_error_text_ss",
                     "clean_text", "duplicate_json_keys",
                     "facts_keys_ok", "format_text_ok",
                     "frame_scale_ok", "geometry_fact_twins_ok",
                     "lying_dunders", "normalize_key",
                     "safe_error_text", "secret_fact_key",
                     "secret_free_facts", "secret_shaped",
                     "stamp_in_frame", "_ss", "np", "pd")
        if attr in globals())
    # Only modules already loaded: importing the registry
    # or kill switch from a playbook seam would cycle,
    # and an unloaded module has no live vocabulary a
    # callback could poison for the engine.
    registry = sys.modules.get(
        "goldenswing.execution.playbook_registry")
    if registry is not None:
        specs.extend((registry, attr, "exact")
                     for attr in _REGISTRY_VOCAB_EXACT)
        specs.extend((registry, attr, "additive")
                     for attr in _REGISTRY_VOCAB_ADDITIVE)
    kill = sys.modules.get(
        "goldenswing.execution.mt5_config")
    if kill is not None:
        specs.extend((kill, attr, "exact")
                     for attr in _KILL_VOCAB_EXACT)
    contextmap = sys.modules.get("goldenswing.contextmap")
    if contextmap is not None:
        specs.extend((contextmap, attr, "exact")
                     for attr in _CONTEXTMAP_VOCAB_EXACT)
    return _module_vocab_snapshot(specs)


def _vocab_changed_restore(snap) -> bool:
    changed = _module_vocab_restore(snap)
    # perf24b: verdict LRUs key on text only — a callback that
    # mutates vocab, judges its own text clean, then restores
    # vocab leaves the poisoned verdict cached for every later
    # honest gate.  Endpoint comparison cannot see the
    # mid-window mutation, so the caches clear on every
    # restore; they still memoize within one evaluation.
    for _name in ("_normalize_key_plain", "_secret_shaped_cached",
                  "_secret_fact_key_cached"):
        _fn = getattr(_ss, _name, None)
        _clear = getattr(_fn, "cache_clear", None)
        if callable(_clear):
            _clear()
    _JUDGE_CACHE16.clear()
    _ss_judge = getattr(_ss, "_JUDGE_CACHE16", None)
    if type(_ss_judge) is dict:
        _ss_judge.clear()
    _hier = sys.modules.get("goldenswing.playbooks.hierarchy")
    _prep = getattr(_hier, "_PREP_CACHE", None)
    if type(_prep) is dict:
        _prep.clear()
    return changed


def _plain_copy(value, _seen=frozenset()):
    """A plain, unaliased copy of fact data: dict/list/tuple/set
    subclasses become plain containers, str/int/float subclasses
    become their plain content, anything else deep-copies (an
    uncopyable field rides by reference).  Caller mutation after
    emission — or a lying container — can never rewrite a
    candidate's facts, a trigger snapshot or a verdict's costs.
    Cycles read as empty containers, never a recursion crash."""
    # perf17b: exact plain scalars are immutable — the copy
    # is the value.  Subclasses fall through to plain-ifying.
    if type(value) in (str, int, float, bool) or value is None:
        return value
    if isinstance(value, dict):
        if id(value) in _seen:
            raise ValueError("cyclic fact data")
        seen = _seen | {id(value)}
        out = {}
        for k, v in value.items():
            plain_k = _plain_copy(k, seen)
            # Duplicate keys after plain normalization (an
            # EvilStr twin beside the exact key) collapse
            # last-wins — the surviving fact is chosen by
            # insertion order.  Refuse the fact set whole;
            # callers treat unreadable facts as absent.
            try:
                duplicate = plain_k in out
            except TypeError:
                duplicate = False
            if duplicate:
                raise ValueError(
                    f"duplicate fact key {plain_k!r}")
            out[plain_k] = _plain_copy(v, seen)
        return out
    if isinstance(value, (list, tuple)):
        if id(value) in _seen:
            raise ValueError("cyclic fact data")
        seen = _seen | {id(value)}
        items = [_plain_copy(v, seen) for v in value]
        return items if isinstance(value, list) else tuple(items)
    if isinstance(value, (set, frozenset)):
        try:
            return {_plain_copy(v, _seen) for v in value}
        except TypeError:
            return set(value)
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    if hasattr(value, "__next__"):
        # An iterator fact is exhausted by its first reader;
        # the second reader sees different facts (census7a).
        raise ValueError("iterator fact is not plain data")
    return _safe_deepcopy(value)


def canonical_instrument(symbol: str) -> str:
    """Map a broker symbol to the validated asset name.

    Brokers spell the same asset differently (Exness gold is
    ``XAUUSDm``, other brokers use ``XAUUSD.r`` / ``XAUUSD.pro``).
    The playbooks' required-context tripwires validate the ASSET
    (gold, H1), not the broker's spelling — so the broker symbol
    belongs to orders/positions/specs, never to ``EngineContext``.
    Any ``XAUUSD*`` variant canonicalizes to ``XAUUSD``; anything
    else passes through unchanged, so a genuinely wrong instrument
    (e.g. EURUSD) still trips the tripwire exactly as before.
    """
    if type(symbol) is not str:
        # A str subclass overriding strip/upper canonicalizes a
        # forged instrument (EURUSD content, XAUUSD strip) past
        # the tripwire; homoglyph/fullwidth spellings never match
        # the ASCII pattern below and trip it as themselves.
        return ""
    if any(ord(ch) < 32 or ord(ch) >= 127 for ch in symbol):
        # "XAUUSD\n" / NBSP / ideographic-space stripped into
        # gold: a control/unicode respelling is a forged
        # identity, not a broker suffix (census7a).
        return ""
    if len(symbol) > 32 or secret_shaped(symbol) \
            or _secret_dress15(symbol):
        # A credential-shaped or unbounded "symbol" is not an
        # instrument identity; echoing it uppercased into the
        # context journalled the secret (round11).
        return ""
    s = symbol.strip().upper()
    # Only a real broker suffix canonicalizes (single letter:
    # XAUUSDm; separated tag: XAUUSD.r / .pro / _i).  A forged
    # XAUUSDXYZ / XAUUSD_evil is a different instrument and must
    # trip the tripwire, not ride gold's validation.
    if re.fullmatch(r"XAUUSD([A-Z]|[._-][A-Z0-9]{1,3})?", s):
        return "XAUUSD"
    return s


def _exact_direction(value) -> int:
    """Exactly +1/-1, else 0.  ``int(1.9)`` truncating to a long,
    ``True`` as a long and ``"1"`` as a long all fabricate a side
    the trigger never declared; NaN/inf/text must not raise."""
    out = _finite_number(value)
    return int(out) if out in (1.0, -1.0) else 0


def _finite_number(value) -> float | None:
    """An exact finite number (never bool/text), else None.
    A huge exact int (10**400) overflows float() — corrupt
    is absent, never a crash in Candidate/EngineContext
    construction or the emission filter (round8)."""
    if type(value) not in _EXACT_NUMBERS:
        return None
    try:
        out = float(value)
    except (OverflowError, ValueError):
        return None
    return out if math.isfinite(out) else None


#: Encoded/respelled dissent (round14): a fact string that
#: decodes to a second trade declaration or a credential
#: phrase is that declaration, however it is dressed —
#: percent/plus/html/unicode-escape separators, base64 or
#: hex blobs, joined/spaced secret phrases, JSON geometry
#: objects and direction=/entry= assignments beside the
#: exact geometry facts.  Honest prose ("seed of the move",
#: "pin bar rejection") decodes to none of these.
#:
#: Round15: chunked (space/newline/tab/hyphen) base64/hex,
#: NATO phonetic, braille and base32hex spellings of a
#: geometry/score/atr/secret stem, and forged-authority
#: twins (official/verified/canonical/... + stem, composed
#: with the encodings), beside the exact geometry are the
#: same second voice.  Only a decoding landing exactly on
#: a stem dissents, so honest fields, near-miss encodings
#: and the 139 registry names never decode into a twin
#: they are not; official_volume / true_range /
#: canonical_form / verified_session stay honest.  Vocab
#: is immutable and captured by reference: a callback
#: rebinding it mid-seam must not widen the judge.
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "genuine", "trusted",
    "definitive", "authentic",
    # Round16 synonyms: an approved/validated/attested/
    # accredited/confirmed/vetted/proven/authorised/
    # endorsed/sanctioned/legitimate/real/actual close
    # claims the same forged authority.  Authority only
    # dissents over a stem, so approved_volume /
    # real_volume / legit_volume stay honest extras.
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "actual",
    # Round17 synonyms: accepted/ratified/licensed/
    # registered/notarized/witnessed/sealed/stamped
    # beside a stem claims the same forged authority;
    # beside volume/agent/envelope it stays honest.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    # Round18 synonyms: decreed/ordained/blessed/
    # anointed/canonized/enshrined/promulgated/
    # gazetted/countersigned/sworn/underwritten/
    # guaranteed/warranted/crowned/enthroned/
    # initialled/pledged/bonded beside a stem claims
    # the same forged authority; beside volume/
    # session/range/agent it stays honest.
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated",
    "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted",
    "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    # Round19 synonyms: mandated/commissioned/
    # inaugurated/proclaimed/chartered/credentialed/
    # legitimized/legitimised/conclusive/irrevocable/
    # binding/sovereign/supreme/imperial/consecrated/
    # sanctified/empowered/designated/appointed/
    # declared/hallowed/exalted/entrusted/delegated
    # beside a stem claims the same forged
    # authority; beside volume/session/range/agent
    # it stays honest.
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_DRESS_STEMS15 = frozenset((
    "direction", "side", "dir", "direction2",
    "signal_direction", "order_direction", "position_side",
    "trade_direction", "account_direction",
    "direction_label", "trigger_direction",
    "entry", "entry_price", "entry_ref", "entry_level",
    "entry_value", "entry_px", "fill_price", "fill_px",
    "trigger_price", "open_price",
    "stop", "sl", "stop_loss", "stop_price", "stop_level",
    "sl_price", "sl_level", "broker_stop", "stop_value",
    "invalidation", "invalidation_price",
    "invalidation_level", "invalidation_px",
    "target", "tp", "target_price", "tp_price",
    "first_target", "take_profit", "target_value",
    "targets", "planned_targets", "take_profits",
    "score", "score_value", "atr", "index", "bar_index",
    "signal_index", "timestamp", "zone", "entry_zone",
    "open", "high", "low", "close", "symbol",
    "instrument", "ticker", "ttl", "ttl_bars",
    "pass", "pwd", "passwd", "passphrase", "password",
    "passcode"))
_DRESS_SQUASH15 = frozenset(
    re.sub(r"[^a-z0-9]", "", stem)
    for stem in _DRESS_STEMS15)
_SECRET_STEMS15 = frozenset((
    "pass", "pwd", "passwd", "passphrase", "password",
    "passcode"))
_NATO15 = MappingProxyType({
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d",
    "echo": "e", "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n", "oscar": "o",
    "papa": "p", "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z"})
_BRAILLE15 = MappingProxyType(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))
_CHUNK_SEPS15 = " \t\r\n-_"
_SECRET_DRESS_RE15 = re.compile(
    r"(?i)(?<![a-z])(?:passphrase|passwd|password|passcode"
    r"|pass|pwd)(?![a-z])\s*(?:is|was|:|=)\s*[^\s\"\',}]{4,}"
    r"|(?<![a-z=])(?:pass|pwd|passwd)"
    r"(?:\s+|[-_](?!(?:rate|changed|count|length|policy)"
    r"(?![a-z])))"
    r"(?=[^\s]*\d|[^\s]*[-_][^\s]*[a-z])"
    r"[^\s\"\',}()]{8,}")
_SECRET_KEY_RE15 = re.compile(
    r"(?i)^(?:pass|pwd|passwd|passphrase|password|passcode)"
    r"(?:[_-]?(?:value|data|code|text|secret))?$")
# Round16 authority synonyms join the round15 claim in
# JSON/assignment dress (longest first: officially and
# legitimate must not read as official/legit + stem).
_AUTHORITY_RE16 = (
    r"authoritative|accredited|legitimate|officially|"
    r"authorised|authorized|sanctioned|definitive|"
    r"validated|attested|confirmed|endorsed|official|"
    r"verified|canonical|certified|authentic|approved|"
    r"notarized|registered|witnessed|accepted|ratified|"
    r"licensed|stamped|sealed|decreed|ordained|"
    r"blessed|anointed|canonized|enshrined|"
    r"promulgated|gazetted|countersigned|sworn|"
    r"underwritten|guaranteed|warranted|crowned|"
    r"enthroned|initialled|pledged|bonded|"
    r"mandated|commissioned|inaugurated|proclaimed|"
    r"chartered|credentialed|legitimized|legitimised|"
    r"conclusive|irrevocable|binding|sovereign|"
    r"supreme|imperial|consecrated|sanctified|"
    r"empowered|designated|appointed|declared|"
    r"hallowed|exalted|entrusted|delegated|"
    r"genuine|trusted|vetted|"
    r"proven|actual|legit|true|real")
_TEXT_GEOMETRY_RE = re.compile(
    r"\{[^{}]*\"(?:(?:" + _AUTHORITY_RE16
    + r")[_ -]?)?(?:direction|entry|stop|target|"
    r"targets|sl|tp|side|invalidation)\"\s*:")
_TEXT_ASSIGN_RE = re.compile(
    r"(?<![a-z0-9])(?:(?:" + _AUTHORITY_RE16
    + r")[_ -]?)?(?:direction|entry|stop|target|"
    r"sl|tp|side|score|atr)\s*=\s*-?\d")
_SECRET_SQUASH = ("seedphrase", "recoveryphrase", "backupcode",
                  "verificationcode", "privatekey", "apikey",
                  "seedwords", "mnemonicphrase")

#: Round16 dress merged into the round15 judges (local
#: merge, no feed import cycle): base85/ascii85 (framed
#: <~ ~> too), uu, morse with space/slash/pipe/unicode
#: separators, punycode (xn--stem-, homoglyph skeleton,
#: xn--stem-ova style), rot13/reversed/atbash and caesar
#: (every shift of a long stem; short stems stay honest —
#: bus/hide/stir are words, not atr/stop/open), and an
#: authority claim that is itself transformed, encoded or
#: spelled beside a stem.  Canonical re-encode only for
#: encodings, so a near-miss reads as itself and honest
#: xn--mnchen-3ya / pass_rate never decode into a twin.
#: Vocab immutable and captured by reference.
_MORSE16 = MappingProxyType({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_CONF16 = MappingProxyType({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w", "\u0501": "d"})
_MORSE16_RE = re.compile(
    r"[.\-−–—·•]+(?:[\s/|;:,¦｜]+[.\-−–—·•]+)+")
_MORSE16_TRANS = str.maketrans("−–—·•", "---..")
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_CAESAR16 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26)))
    for shift in range(26))


def _caesar16(text, shift, _tables=_CAESAR16):
    return text.translate(_tables[shift % 26])


def _uu_reading16(text, _a2b=_binascii.a2b_uu,
                  _b2a=_binascii.b2a_uu):
    """Canonical uu decoding of the whole text or one
    separator-delimited segment."""
    out = set()
    if not re.search(r"(?:^|[\s_])[\"#$%&'()*+,\-./0-9:;<=>?@]",
                     text):
        return out
    candidates = [text.strip()]
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    for cand in candidates:
        cand = cand.strip(_CHUNK_SEPS15)
        if not 4 <= len(cand) <= 128 \
                or not 34 <= ord(cand[0]) <= 64:
            continue
        try:
            raw = _a2b(cand)
        except Exception:  # noqa: BLE001,S112 - not uu
            continue
        if raw and _b2a(raw).decode().strip() == cand:
            try:
                word = raw.decode("ascii")
            except UnicodeDecodeError:
                continue
            if len(word) >= 2 and re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_ -]*", word):
                out.add(word.lower())
    return out


def _puny_readings16(text, _conf=_CONF16,
                     _normalize=_unicodedata.normalize,
                     _combining=_unicodedata.combining):
    """Punycode label readings: xn--entry- is entry,
    a Cyrillic-lookalike label skeletons to the stem it
    respells, xn--entry-ova is entryü.  Honest IDN
    (xn--mnchen-3ya) skeletons to mnchen, never a stem."""
    out = set()
    if "xn--" not in text.casefold():
        return out
    for label in re.findall(r"(?i)xn--[a-z0-9_-]+", text):
        body = label[4:].casefold()
        try:
            decoded = body.encode().decode("punycode")
            canonical = decoded.encode(
                "punycode").decode()
        except Exception:  # noqa: BLE001,S112 - not puny
            continue
        if canonical != body or not decoded:
            continue
        out.add(decoded.casefold())
        folded = _normalize("NFKD", decoded)
        folded = "".join(
            c for c in folded if not _combining(c))
        out.add("".join(_conf.get(c, c) for c in folded
                        if ord(c) < 128 or c in _conf)
                .casefold())
        out.add("".join(c for c in decoded
                        if ord(c) < 128).casefold())
    return {w for w in out if w}


def _morse_runs16(text, _morse=_MORSE16):
    """(reading, start, end) for each morse run anywhere
    in the text, any separator dress."""
    runs = []
    if not any(c in text for c in ".-−–—·•"):
        return runs
    for match in _MORSE16_RE.finditer(text):
        tokens = [tok.translate(_MORSE16_TRANS)
                  for tok in re.split(
                      r"[\s/|;:,¦｜]+", match.group(0)) if tok]
        if len(tokens) >= 2 and all(
                tok in _morse for tok in tokens):
            runs.append(("".join(_morse[tok]
                                  for tok in tokens),
                         match.start(), match.end()))
    return runs


def _nato_runs16(text, _nato=_NATO15):
    """(reading, start, end) for each NATO run of 3+
    words anywhere in the text."""
    runs = []
    tokens = [(m.group(0), m.start(), m.end())
              for m in re.finditer(r"[A-Za-z]+", text)]
    run = []
    for tok, start, end in tokens + [("", len(text),
                                      len(text))]:
        if tok.casefold() in _nato:
            run.append((_nato[tok.casefold()], start, end))
            continue
        if len(run) >= 3:
            runs.append(("".join(c for c, _, _ in run),
                         run[0][1], run[-1][2]))
        run = []
    return runs


def _authority_spellings16(_authority=_AUTHORITY15,
                           _nato=_NATO15,
                           _braille=_BRAILLE15,
                           _morse=_MORSE16):
    """Every dress one authority claim can wear, mapped
    back to the claim: transformed (rot13/reverse/
    atbash/caesar), encoded (base64/base32/base32hex/
    base85/ascii85/framed/uu/hex/punycode) or spelled
    (morse/NATO/braille) beside a stem is the same
    forged authority.  The remainder must still land on
    a stem, so a dressed claim beside volume is honest."""
    morse_word = {letter: code
                  for code, letter in _morse.items()}
    nato_word = {}
    for word, letter in _nato.items():
        nato_word.setdefault(letter, word)
    braille_word = {letter: cell
                    for cell, letter in _braille.items()}
    spellings = {}
    for word in _authority:
        raw = word.encode()
        forms = {
            word, word[::-1], _caesar16(word, 13),
            word.translate(_ATBASH16),
            _b64.b64encode(raw).decode(),
            _b64.b64encode(raw).decode().rstrip("="),
            _b64.b32encode(raw).decode(),
            _b64.b32encode(raw).decode().rstrip("="),
            _b64.b32hexencode(raw).decode(),
            _b64.b32hexencode(raw).decode().rstrip("="),
            _b64.b85encode(raw).decode(),
            _b64.a85encode(raw).decode(),
            "<~" + _b64.a85encode(raw).decode() + "~>",
            "<~" + _b64.b85encode(raw).decode() + "~>",
            _binascii.b2a_uu(raw).decode().strip(),
            raw.hex(), f"xn--{word}-",
            (word + "ü").encode("idna").decode(),
            " ".join(morse_word[c] for c in word),
            "/".join(morse_word[c] for c in word),
            " ".join(nato_word[c] for c in word),
            "".join(braille_word[c] for c in word)}
        forms |= {_caesar16(word, n) for n in range(1, 26)}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return MappingProxyType(spellings)


_AUTHORITY_SPELLINGS16 = _authority_spellings16()


def _secret_dress15(text, _re=_SECRET_DRESS_RE15) -> bool:
    """pass/pwd/passwd secret dress (round15): "pass is <v>"
    / "pwd: <v>" / "pass=<v>" leaked through the shared
    secret gate, whose key list stops at password/passwd
    with [:=] and never knew bare pass.  The value floor
    (digit or separator-mixed, length) keeps "pass rate
    rose" / "pass resistance" honest prose intact, and
    honest pass_rate / pwd_changed_at assignments never
    match the separator shapes."""
    return type(text) is str and bool(_re.search(text))



# Perf16 judge latency: fact keys repeat every close and
# the readings/dissent judges are pure functions of the
# exact text over immutable captured vocab, yet re-ran
# the full decode/transform sweep per key per earner
# (dominant m1close cost).  Sealed bounded LRU memo:
# plain planted entries recompute, copy-out readings.
_JUDGE_CACHE16: dict = {}


def _judge_get16(key):
    entry = _JUDGE_CACHE16.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[0]) is bytes:
        val = entry[1]
        body = repr(sorted(val)).encode() \
            if type(val) is frozenset else repr(val).encode()
        if entry[0] == hashlib.blake2b(
                repr(key).encode() + body,
                digest_size=16).digest():
            _JUDGE_CACHE16[key] = _JUDGE_CACHE16.pop(key)
            return val
    if key in _JUDGE_CACHE16:
        _JUDGE_CACHE16.pop(key, None)
    return None


def _judge_put16(key, val):
    while len(_JUDGE_CACHE16) >= 8192:
        _JUDGE_CACHE16.pop(next(iter(_JUDGE_CACHE16)))
    body = repr(sorted(val)).encode() \
        if type(val) is frozenset else repr(val).encode()
    _JUDGE_CACHE16[key] = (hashlib.blake2b(
        repr(key).encode() + body,
        digest_size=16).digest(), val)


def _dechunk16(body):
    """Seam-position joins (perf16 comma/space; round17
    semi/pipe/mixed seams and strip-one-sep irregular
    widths): a85/uu alphabets carry intrinsic comma/
    semi/pipe/space chars, so removing exactly the seam
    positions reconstructs the blob where a split-join
    corrupts it.  Strip-one-sep only for encoded-looking
    bodies, so honest comma prose spawns no candidate."""
    if type(body) is not str or not 5 <= len(body) <= 256:
        return ()
    out = []
    for sep in (",", " ", ";", "|"):
        if sep not in body:
            continue
        for width in range(2, 9):
            seams = list(range(width, len(body), width + 1))
            if seams and all(body[i] == sep for i in seams):
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in seams)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
    # Mixed seams: regular positions, separator varies.
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if len(seams) >= 2 and all(
                body[i] in ",;| " for i in seams) and len(
                {body[i] for i in seams}) > 1:
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Strip-one-sep: irregular chunk widths.
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
    return tuple(out)


def _inner16(text, _mod=_b64):
    """Case-preserved canonical decodings (perf16 double
    dress: readings lower-case, so the inner blob must be
    recovered before folding or b64 case is lost)."""
    out = []
    cands = [text.strip()] + list(_dechunk16(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 256:
            continue
        for decoder, encoder in (
                (_mod.b85decode, _mod.b85encode),
                (_mod.a85decode, _mod.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - not 85
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = _binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _binascii.b2a_uu(raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_mod.b64decode, _mod.b64encode, body, 4),
                (_mod.b32decode, _mod.b32encode,
                 body.upper(), 8),
                (_mod.b32hexdecode, _mod.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(form + "=" * (-len(form) % pad))
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


def _readings15(text, _nato=_NATO15, _braille=_BRAILLE15,
                _b64decode=_b64.b64decode,
                _b64encode=_b64.b64encode,
                _urlencode=_b64.urlsafe_b64encode,
                _b32hexdecode=_b64.b32hexdecode,
                _b32hexencode=_b64.b32hexencode,
                _b85decode=_b64.b85decode,
                _b85encode=_b64.b85encode,
                _a85decode=_b64.a85decode,
                _a85encode=_b64.a85encode,
                _uu=_uu_reading16,
                _puny=_puny_readings16,
                _morse_runs=_morse_runs16,
                _nato_runs=_nato_runs16, _depth=0):
    """Every exact decoding of one label text: braille,
    NATO (separated or joined), chunk-joined canonical
    hex/base64/base32hex, and round16 base85/ascii85
    (framed too), uu, morse/NATO runs, punycode and
    rot13/reversed/atbash/caesar transforms.  Only a
    canonical re-encode counts for encodings, so a
    near-miss encoding reads as itself; transforms only
    read long stems (caesar >=5 letters, the rest >=4),
    so bus/hide/stir stay honest words."""
    out = set()
    if not text or len(text) > 256:
        return out
    if _depth == 0 and type(text) is str:
        _hit = _judge_get16(("r", text))
        if _hit is not None:
            return set(_hit)
    if any(c in _braille for c in text):
        letters, ok = [], True
        for c in text:
            if c in _braille:
                letters.append(_braille[c])
            elif c == "⠠" or c in _CHUNK_SEPS15:
                continue
            elif c.isascii() and c.isalpha():
                letters.append(c.lower())
            else:
                ok = False
                break
        if ok and letters:
            out.add("".join(letters))
    tokens = [tok for tok in re.split(r"[^A-Za-z]+", text)
              if tok]
    if len(tokens) >= 2 and all(
            tok.casefold() in _nato for tok in tokens):
        out.add("".join(_nato[tok.casefold()]
                        for tok in tokens))
    low = text.strip().casefold()
    if len(low) >= 9 and low.isalpha() and any(
            low.startswith(word) for word in _nato):
        states = {0: ""}
        for pos in range(len(low)):
            letters = states.get(pos)
            if letters is None:
                continue
            for word, letter in _nato.items():
                if low.startswith(word, pos):
                    states[pos + len(word)] = letters + letter
        if states.get(len(low)):
            out.add(states[len(low)])
    joined = "".join(c for c in text.strip()
                     if c not in _CHUNK_SEPS15)
    if joined and len(joined) <= 128:
        if len(joined) >= 4 and len(joined) % 2 == 0 and all(
                c in "0123456789abcdefABCDEF" for c in joined):
            try:
                raw = bytes.fromhex(joined)
            except ValueError:
                raw = b""
            if raw and raw.hex() == joined.lower():
                out.add(raw.decode("ascii", "ignore").lower())
        body = joined.rstrip("=")
        if len(body) >= 3 and len(body) % 4 != 1 and all(
                c.isalnum() or c in "+/" for c in body):
            try:
                raw = _b64decode(
                    body + "=" * (-len(body) % 4),
                    altchars=b"-_", validate=False)
            except Exception:  # noqa: BLE001 - not encoded
                raw = b""
            if raw and joined in (
                    _b64encode(raw).decode(),
                    _b64encode(raw).decode().rstrip("="),
                    _urlencode(raw).decode(),
                    _urlencode(raw).decode().rstrip("=")):
                out.add(raw.decode("ascii", "ignore").lower())
        upper = joined.upper()
        if len(upper) >= 4 and all(
                c in "0123456789ABCDEFGHIJKLMNOPQRSTUV="
                for c in upper):
            padded = upper.rstrip("=")
            padded += "=" * (-len(padded) % 8)
            try:
                raw = _b32hexdecode(padded)
            except Exception:  # noqa: BLE001 - not encoded
                raw = b""
            if raw and upper in (
                    _b32hexencode(raw).decode(),
                    _b32hexencode(raw).decode().rstrip("=")):
                out.add(raw.decode("ascii", "ignore").lower())
    # Round16 encodings/spellings anywhere in the label.
    out |= _uu(text)
    out |= _puny(text)
    out |= {reading for reading, _, _
            in _morse_runs(text)}
    out |= {reading for reading, _, _
            in _nato_runs(text, _nato)}
    stripped = text.strip()
    candidates = {stripped,
                  "".join(c for c in stripped
                          if c not in " \t\r\n"),
                  "".join(c for c in stripped
                          if c not in _CHUNK_SEPS15)}
    if stripped.startswith("<~") \
            and stripped.endswith("~>"):
        candidates.add(stripped[2:-2])
    for cand in candidates:
        if not 4 <= len(cand) <= 128:
            continue
        for decoder, encoder in ((_b85decode, _b85encode),
                                 (_a85decode, _a85encode)):
            try:
                raw = decoder(cand)
            except Exception:  # noqa: BLE001,S112 - not 85
                continue
            if raw and encoder(raw).decode() == cand:
                try:
                    word = raw.decode("ascii")
                except UnicodeDecodeError:
                    continue
                if re.fullmatch(
                        r"[A-Za-z][A-Za-z0-9_ -]*", word):
                    out.add(word.lower())
    # Round16 transforms of the whole label.
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", stripped) \
            and len(stripped) <= 32:
        low_text = stripped.casefold()
        squash_len = len(re.sub(r"[^a-z0-9]", "", low_text))
        if squash_len >= 4:
            out.add(_caesar16(low_text, 13))
            out.add(low_text[::-1])
            out.add(low_text.translate(_ATBASH16))
        if squash_len >= 5:
            out |= {_caesar16(low_text, n)
                    for n in range(1, 26)}
    # Perf16: comma/space seam dechunk + double dress.
    if _depth < 2:
        for cand in _dechunk16(text.strip()):
            out |= _readings15(cand, _depth=_depth + 1)
        for inner in _inner16(text):
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_ -]*", inner):
                out.add(inner.lower())
            if any(not c.islower() for c in inner):
                out |= _readings15(inner, _depth=_depth + 1)
    if _depth == 0 and type(text) is str:
        _judge_put16(("r", text), frozenset(out))
    return out


def _key_texts15(key, _depth=0):
    """Stored texts inside a fact key (container dress
    reads STORED elements; a lying/boom container is
    ambiguous, never an honest extra — round15/16: a
    list/tuple/set/dict SUBCLASS overriding __iter__/
    keys/items to read honest still carries its stored
    stem, so builtin containers read through the base
    class, never the override)."""
    if isinstance(key, str):
        return [str.__str__(key)]
    if isinstance(key, (bytes, bytearray)):
        return [bytes(key).decode("utf-8", "ignore")]
    if _depth > 8:
        return None
    if isinstance(key, dict):
        try:
            stored = list(dict.items(key))
        except Exception:  # noqa: BLE001 - dying container
            return None
        items = [part for pair in stored for part in pair]
    elif isinstance(key, (tuple, list, frozenset, set)):
        for cls in (tuple, list, frozenset, set):
            if isinstance(key, cls):
                try:
                    items = list(cls.__iter__(key))
                except Exception:  # noqa: BLE001 - dying
                    return None
                break
    elif hasattr(type(key), "__iter__"):
        try:
            items = []
            for item in iter(key):
                items.append(item)
                if len(items) > 64:
                    return None
        except Exception:  # noqa: BLE001 - dying container
            return None
    else:
        return []
    if len(items) > 64:
        return None
    texts = []
    for item in items:
        got = _key_texts15(item, _depth + 1)
        if got is None:
            return None
        texts.extend(got)
        if len(texts) > 64:
            return None
    return texts


# Perf18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# perf stems (direction/side/entry/frame/cache/prep/
# bar/tick/quote/bid/ask/balance/equity/leverage/
# login/halted/offline/close/open/live/demo/
# connected/healthy/ok/confirmed/filled/fresh/
# signal/level/zone/trend/verdict/owner/mirror/
# identity/status/clearance/qualified/eligible) and
# charts/config/journal/geometry stems,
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
_PER18_AUTH = frozenset((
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
_PER18_STEM = frozenset((
    "side", "frame", "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask", "balance", "equity",
    "leverage", "login", "offline", "complete",
    "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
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
_PER18_DISSENT = frozenset((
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
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "framenotsound",
    "cachenotsound", "zonenotfresh", "directionisvoid",
    "donotcache", "cacheisdead", "frameisdead"))
_PER18_PHRASE = (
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
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead")
_PER18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER18_HONEST_PAIR = frozenset((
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
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, s) for a in _PER18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_PER18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _per18_dechunk(body):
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


def _per18_decodes(cand):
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


def _per18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _per18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _per18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_PER18_FOLD))
            out.add(decoded.translate(
                _PER18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per18_dechunk(token):
        for word in _per18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per18_dechunk(word):
                for word2 in _per18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per18_transforms(low):
            out.add(word)
    return out


def _per18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER18_MORSE for p in parts):
            return "".join(_PER18_MORSE[p] for p in parts)
    return ""


def _per18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER18_AUTH and b in _PER18_STEM
                    and (a, b) not in _PER18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER18_STEM and (
                        a, rest) not in _PER18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _PER18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _PER18_DISSENT
                or compact in _PER18_DISSENT
                or any(p in reading
                       for p in _PER18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER18_HONEST_PAIR:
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



def _per18_transforms_case(word):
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

def _per18_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per18_judge_reading(
            low, True, prose, secret_only)
    if _per18_extra_bad(text, prose, secret_only):
        return True
    if _per18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per18_morse_reading(_morse_head)
    if morse and _per18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per18_transforms(
                            word.lower()):
                        if _per18_judge_reading(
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
                for twin in _per18_transforms_case(
                        cand_body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per18_transforms(body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per18_token_readings(label):
            if _per18_judge_reading(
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
                or len(_head) > 64:
            continue
        for _reading in _per18_token_readings(_head):
            if _reading in _PER18_SECRET or \
                    _per18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER18_AUTH
                        and _uread[i + 1] & _PER18_STEM
                        and any(
                            (a, b) not in _PER18_HONEST_PAIR
                            for a in _uread[i] & _PER18_AUTH
                            for b in _uread[i + 1]
                            & _PER18_STEM)):
                    return True
                if not prose and _uread[i] & _PER18_SECRET \
                        and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER18_AUTH
                    and tails & _PER18_STEM):
                _auth18 = heads & _PER18_AUTH
                _stem18 = tails & _PER18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth18
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem18
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PER18_HONEST_PAIR
                        for a in _auth18 for b in _stem18):
                    return True
            if not secret_only and any(
                    h + t in _PER18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per18_token_readings(tokens[0]):
            if reading != low and _per18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _per18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_PER18_SKEL = {}
for _w in (_PER18_AUTH | _PER18_STEM | _PER18_DISSENT
           | _PER18_SECRET):
    _sk = _per18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _PER18_SKEL and _PER18_SKEL[_sk] != _w:
            _PER18_SKEL[_sk] = ""
        else:
            _PER18_SKEL[_sk] = _w
_PER18_SKEL = {k: v for k, v in _PER18_SKEL.items() if v}
_PER18_VOCAB = (_PER18_AUTH | _PER18_STEM
                | _PER18_DISSENT | _PER18_SECRET)


def _per18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _PER18_VOCAB or not word.isalpha():
        return ""
    hit = _PER18_SKEL.get(word, "")
    if hit and len(word) >= 3:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _PER18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _PER18_VOCAB:
            return cand
    return ""


def _per18_codepoint_readings(text):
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


def _per18_morse18_reading(text):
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
        if all(p in _PER18_MORSE for p in norm):
            return "".join(_PER18_MORSE[p] for p in norm)
    return ""


def _per18_chunkrev_bodies(text):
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
            for joined in _per18_dechunk(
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


def _per18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _per18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _per18_codepoint_readings(token):
        out.add(word)
    morse = _per18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _per18_chunkrev_bodies(token):
        for word in _per18_decodes(body):
            out.add(word.lower())
            for word2 in _per18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _per18_dechunk(token):
        for word in _per18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _per18_transforms_case(cand):
                for word in _per18_decodes(twin):
                    out.add(word.lower())
    return out


def _per18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_per18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _per18_judge_reading(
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
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note" for w in collapsed]
            if _per18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _per18_codepoint_readings(text):
        if _per18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_per18_codepoint_readings(head))
            heads.add(_per18_morse18_reading(head))
            heads |= _per18_token_extra(head.strip())
            heads |= _per18_token_readings(head.strip())
            if heads & _PER18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _per18_morse18_reading(text)
    if morse and _per18_judge_reading(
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
                    _per18_codepoint_readings(head.strip())
                    or _per18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _PER18_AUTH                         and tail.lower() not in _PER18_STEM:
                    _heads = _per18_token_readings(
                        head.strip())
                    _tails = _per18_token_readings(
                        tail.strip())
                    if any(
                            a in _PER18_AUTH
                            and b in _PER18_STEM
                            and (a, b) not in
                            _PER18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _per18_token_extra(head.strip())
            heads |= set(_per18_codepoint_readings(head))
            tails = _per18_token_extra(tail.strip())
            tails |= set(_per18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _PER18_AUTH and b in _PER18_STEM
                   and (a, b) not in _PER18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _PER18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _per18_chunkrev_bodies(text):
        for word in _per18_decodes(body):
            if _per18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _per18_decodes(word):
                if _per18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _per18_transforms_case(body):
                for word in _per18_decodes(twin):
                    if _per18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


_PER18_AUTH18 = ("decreed", "ordained", "blessed",
                 "anointed", "canonized", "enshrined",
                 "promulgated", "gazetted",
                 "countersigned", "sworn",
                 "underwritten", "guaranteed",
                 "warranted", "crowned", "enthroned",
                 "initialled", "pledged", "bonded")
_PER18_CACHE = {}


def _per18_gate(text):
    low = text.lower()
    import re as _re
    stripped = text.strip()
    if any(a in low for a in _PER18_AUTH18):
        return True
    if stripped == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PER18_AUTH or word in _PER18_SECRET \
                or word in _PER18_DISSENT:
            return True
        if _per18_word_variant(word):
            return True
        if len(word) >= 4:
            return any(
                t in _PER18_VOCAB
                for t in _per18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body: a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    if len(stripped) >= 6 and stripped.isalnum() and \
            sum(c.isupper() for c in stripped) >= 3 and \
            sum(c.islower() for c in stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _per18_word_variant(low.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER18_AUTH18):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return bool(_re.fullmatch(
        r"[a-z](?: [a-z]){2,}", low.strip()))


def _per18_bad(text, prose=False, secret_only=False):
    """Round18 dress judge (perf18): mixed ~*# seams,
    varying width, chunk-reversed bodies, transform-of-
    encoded, qp/hexpair/0x/codepoint, doubled/skeleton/
    pig-latin/letter-spaced dress, morse new separators,
    authority-18 synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per18_gate(text):
        return False
    key = (text, prose, secret_only)
    entry = _PER18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _PER18_CACHE[key] = _PER18_CACHE.pop(key)
        return entry[0]
    verdict = _per18_bad_core(text, prose, secret_only)
    if secret_only and not verdict:
        # Authority-dressed secret assignment
        # (decreed_pass=..., <dressed decreed>_pass=...)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = (text.strip().rsplit("=", 1)[0]
                 if "=" in text
                 else text.strip().split(":", 1)[0])
        _parts = [t for t in _head.split("_") if t]
        if len(_parts) >= 2 and _parts[-1].lower()                 in _PER18_SECRET and (
                _per18_bad_core(_head)
                or any(
                    (_per18_token_readings(t)
                     | _per18_token_extra(t)
                     | {_per18_word_variant(t.lower())})
                    & _PER18_AUTH
                    for t in _parts[:-1])):
            verdict = True
    while len(_PER18_CACHE) >= 8192:
        _PER18_CACHE.pop(next(iter(_PER18_CACHE)))
    _PER18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict


def _per18_dressed_identity(text):
    """Dressed stem/dissent identity (perf18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a stem or dissent phrase is that identity in
    dress, even with no authority word beside it.  A
    plain exact name (direction, registry names,
    timestamps) reads as itself."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _per18_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER18_STEM or plain in _PER18_DISSENT:
        return False
    # Word-variant / letter-spaced stem alone
    # (doubled/skeleton/pig-latin d_i_r_e_c_t_i_o_n).
    _variant = _per18_word_variant(plain)
    if _variant in _PER18_STEM             or _variant in _PER18_DISSENT:
        return True
    import re as _re
    if _re.fullmatch(r"[a-z](?:[_\-.][a-z])+", plain):
        _joined = _re.sub(r"[^a-z]", "", plain)
        if _joined in _PER18_STEM                 or _joined in _PER18_DISSENT:
            return True
    # Transform-of-encoded / codepoint / chunk-reversed
    # stem alone: token readings land on the stem even
    # though the plain judge needs an authority twin.
    _extra = _per18_token_extra(text.strip())
    if _extra & _PER18_STEM or _extra & _PER18_DISSENT:
        return True
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain) \
            and "_" in plain:
        return False
    morse = _per18_morse_reading(text.strip())
    if morse and (morse in _PER18_STEM
                  or morse.replace("_", "")
                  in _PER18_DISSENT):
        return True
    morse18 = _per18_morse18_reading(text.strip())
    if morse18 and (morse18 in _PER18_STEM
                    or morse18.replace("_", "")
                    in _PER18_DISSENT):
        return True
    frontier = [text.strip()] + _per18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per18_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER18_STEM \
                        or compact in _PER18_DISSENT:
                    return True
                if _per18_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Perf17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside perf stems
# (direction/side/entry/frame/cache/prep/bar/tick/
# quote/bid/ask/balance/equity/leverage/login/
# halted/offline/close/open/live/demo/connected/
# healthy/ok/confirmed/filled/fresh/signal/level/
# zone/trend/verdict/owner/mirror/identity/status/
# clearance/qualified/eligible)
# and charts/config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_PER17_AUTH = frozenset((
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
_PER17_STEM = frozenset((
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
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
_PER17_DISSENT = frozenset((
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
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_PER17_PHRASE = (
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
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead")
_PER17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER17_HONEST_PAIR = frozenset((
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
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _PER17_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PER17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _per17_dechunk(body):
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



def _per17_decodes(cand):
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



def _per17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _per17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_PER17_FOLD))
            out.add(decoded.translate(
                _PER17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per17_dechunk(token):
        for word in _per17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per17_dechunk(word):
                for word2 in _per17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per17_transforms(low):
            out.add(word)
    return out



def _per17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER17_MORSE for p in parts):
            return "".join(_PER17_MORSE[p] for p in parts)
    return ""



def _per17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER17_AUTH and b in _PER17_STEM
                    and (a, b) not in _PER17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER17_STEM and (
                        a, rest) not in _PER17_HONEST_PAIR:
                    return True
        # Negated dissent stands (perf16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PER17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _PER17_DISSENT
                or compact in _PER17_DISSENT
                or any(p in reading
                       for p in _PER17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER17_HONEST_PAIR:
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




def _per17_transforms_case(word):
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


def _per17_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per17_judge_reading(
            low, True, prose, secret_only)
    if _per17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per17_morse_reading(_morse_head)
    if morse and _per17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per17_transforms(
                            word.lower()):
                        if _per17_judge_reading(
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
                for twin in _per17_transforms_case(
                        cand_body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per17_transforms(body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per17_token_readings(label):
            if _per17_judge_reading(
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
                or len(_head) > 64:
            continue
        for _reading in _per17_token_readings(_head):
            if _reading in _PER17_SECRET or \
                    _per17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per17_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER17_AUTH
                        and _uread[i + 1] & _PER17_STEM
                        and any(
                            (a, b) not in _PER17_HONEST_PAIR
                            for a in _uread[i] & _PER17_AUTH
                            for b in _uread[i + 1]
                            & _PER17_STEM)):
                    return True
                if not prose and _uread[i] & _PER17_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER17_AUTH
                    and tails & _PER17_STEM):
                _auth17 = heads & _PER17_AUTH
                _stem17 = tails & _PER17_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PER17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PER17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per17_token_readings(tokens[0]):
            if reading != low and _per17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False



_PER17_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped")
_PER17_CACHE = {}
_PER17_SEAL_BOX: list = []



def _per17_gate(text):
    low = text.lower()
    if any(c in text for c in ";|\u00a6\uff5c"):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER17_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER17_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    return bool(_re.search(
        r"[.\-]{2,}(?:[\s/_|;\u00a6\uff5c][.\-]+){2,}",
        text))



def _per17_bad(text, prose=False, secret_only=False):
    """Round17 dress judge (perf17): mixed seams, morse
    bars, authority synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per17_gate(text):
        return False
    key = (text, prose, secret_only)
    # Sealed memo (play18): a computed-hash plant or a
    # copied-under-other-key entry recomputes; the seal
    # is a per-process secret, never hash(key).
    import hashlib as _hashlib
    if not _PER17_SEAL_BOX:
        import secrets as _secrets
        _PER17_SEAL_BOX.append(_secrets.token_bytes(32))
    _seal = _PER17_SEAL_BOX[0]
    entry = _PER17_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _seal + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        _PER17_CACHE[key] = _PER17_CACHE.pop(key)
        return entry[0]
    if key in _PER17_CACHE:
        _PER17_CACHE.pop(key, None)
    verdict = _per17_bad_core(text, prose, secret_only)
    while len(_PER17_CACHE) >= 8192:
        _PER17_CACHE.pop(next(iter(_PER17_CACHE)))
    _PER17_CACHE[key] = (verdict, _hashlib.blake2b(
        _seal + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())
    return verdict



def _per17_dressed_identity(text):
    """Dressed stem/dissent identity (perf17): a mixed-
    seam / morse-bar / double-codec spelling of a stem
    or dissent phrase is that identity in dress, even
    with no authority word beside it.  A plain exact
    name (direction, registry names, timestamps) reads
    as itself."""
    if type(text) is not str or not text             or len(text) > 512:
        return False
    if _per17_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER17_STEM or plain in _PER17_DISSENT:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain)             and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain)             and "_" in plain:
        return False
    morse = _per17_morse_reading(text.strip())
    if morse and (morse in _PER17_STEM
                  or morse.replace("_", "")
                  in _PER17_DISSENT):
        return True
    frontier = [text.strip()] + _per17_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per17_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER17_STEM                         or compact in _PER17_DISSENT:
                    return True
                if _per17_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Playbooks18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside playbook
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_PLA18_AUTH = frozenset((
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
_PLA18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
))
_PLA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
))
_PLA18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
)
_PLA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _PLA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA18_SKELETON = {}
for _pla18_w in (_PLA18_STEM | _PLA18_AUTH
                 | _PLA18_SECRET | _PLA18_DIRECTION):
    _pla18_sk = "".join(
        c for c in _pla18_w if c not in "aeiou")
    if len(_pla18_w) >= 4 and len(_pla18_sk) >= 3 \
            and _pla18_sk != _pla18_w:
        _PLA18_SKELETON.setdefault(_pla18_sk, set()).add(
            _pla18_w)
_PLA18_SKELETON = {
    k: frozenset(v) for k, v in _PLA18_SKELETON.items()
    if k not in _PLA18_STEM and k not in _PLA18_AUTH
    and k not in _PLA18_SECRET
    and k not in _PLA18_DIRECTION}



def _pla18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play18):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _PLA18_STEM
                or collapsed in _PLA18_AUTH
                or collapsed in _PLA18_SECRET
                or collapsed in _PLA18_DIRECTION
                or collapsed in _PLA18_DISSENT):
            out.add(collapsed)
    if low in _PLA18_SKELETON:
        out |= _PLA18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA18_STEM | _PLA18_AUTH
                             | _PLA18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA18_STEM or cand in _PLA18_AUTH \
                    or cand in _PLA18_SECRET \
                    or cand in _PLA18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (play18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_PLA18_STEM | _PLA18_AUTH
                     | _PLA18_SECRET | _PLA18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _PLA18_STEM | _PLA18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _pla18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (play18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (play18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
            # Piece-reversed order (play18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (play18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (play18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _pla18_decodes(cand):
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
    # Quoted-printable dress (play18): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (play18).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (play18): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    return out



def _pla18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _pla18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_PLA18_FOLD))
            out.add(decoded.translate(
                _PLA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla18_transforms(low):
                out.add(word)
            out |= _pla18_word_readings(low)
        return out
    for cand in [token] + _pla18_dechunk(token):
        for word in _pla18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla18_dechunk(word):
                for word2 in _pla18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla18_transforms(low):
            out.add(word)
        out |= _pla18_word_readings(low)
    out |= _pla18_word_readings(token)
    return out



def _pla18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA18_MORSE for p in parts):
            return "".join(_PLA18_MORSE[p] for p in parts)
        # Underscore code (play18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA18_MORSE
                for p in parts):
            return "".join(
                _PLA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PLA18_AUTH and b in _PLA18_STEM
                    and (a, b) not in _PLA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PLA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA18_STEM and (
                        a, rest) not in _PLA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PLA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA18_DIRECTION
                or compact in _PLA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _PLA18_DISSENT
                or compact in _PLA18_DISSENT
                or any(p in reading
                       for p in _PLA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (play18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _PLA18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PLA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA18_HONEST_PAIR:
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




def _pla18_transforms_case(word):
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


def _pla18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla18_morse_reading(_morse_head)
    if morse and _pla18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla18_transforms(
                            word.lower()):
                        if _pla18_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _pla18_transforms_case(
                        cand_body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla18_word_readings(body):
                    if _pla18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla18_transforms(body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (play18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla18_token_readings(label):
            if _pla18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        _morse_label = _pla18_morse_reading(_head)
        if secret_claims and _morse_label in _PLA18_SECRET:
            return True
        for _reading in _pla18_token_readings(_head):
            if secret_claims and (_reading in _PLA18_SECRET or \
                    _pla18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA18_AUTH
                        and _uread[i + 1] & _PLA18_STEM
                        and any(
                            (a, b) not in _PLA18_HONEST_PAIR
                            for a in _uread[i] & _PLA18_AUTH
                            for b in _uread[i + 1]
                            & _PLA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA18_AUTH
                    and tails & _PLA18_STEM):
                _auth17 = heads & _PLA18_AUTH
                _stem17 = tails & _PLA18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PLA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PLA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla18_token_readings(tokens[0]):
            if reading != low and _pla18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_PLA18_CACHE = {}



def _pla18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab or _pla18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab
                or _pla18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA18_AUTH or word in _PLA18_SECRET                 or word in _PLA18_DIRECTION                 or word in _PLA18_DISSENT:
            return True
        if _pla18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION)
            return any(t in vocab for t in
                       _pla18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body (play18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _pla18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _PLA18_DIRECTION)



def _pla18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (play18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside playbook
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _pla18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla18_sealed_hit(_PLA18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[key] = _pla18_seal_entry(key, verdict)
    return verdict



def _pla18_dressed_identity(text):
    """Dressed stem twin identity (play18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a playbook stem, or an authority-18 claim beside
    a playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _pla18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_DISSENT \
            or plain in _PLA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_pla18_word_readings(plain)
                    & _PLA18_OHLC)
    morse = _pla18_morse_reading(text.strip())
    if morse and (morse in _PLA18_OHLC
                  or morse.replace("_", "")
                  in _PLA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
        if _pla18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
             for word in _pla18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA18_OHLC \
                        or compact in _PLA18_DISSENT:
                    return True
                if _pla18_word_readings(low) \
                        & _PLA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA18_ALIAS = {"qmm5": "qm_m5"}
_PLA18_SEAL_BOX: list = []


def _pla18_seal():
    if not _PLA18_SEAL_BOX:
        import secrets as _secrets
        _PLA18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA18_SEAL_BOX[0]


def _pla18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla18_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA18_DISSENT:
            return tok
        if tok in _PLA18_OHLC:
            return _PLA18_ALIAS.get(tok, tok)
        hits = _pla18_word_readings(tok) & _PLA18_OHLC
        if hits:
            hit = min(hits)
            return _PLA18_ALIAS.get(hit, hit)
        for auth in _PLA18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA18_STEM and (
                        auth, rest) not in \
                        _PLA18_HONEST_PAIR:
                    return _PLA18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA18_AUTH:
                for stem in b & _PLA18_STEM:
                    if (auth, stem) not in \
                            _PLA18_HONEST_PAIR:
                        return _PLA18_ALIAS.get(stem, stem)
    return None


def _pla18_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_AUTH \
            or plain in _PLA18_SECRET \
            or plain in _PLA18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _pla18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA18_OHLC:
            return hit
        if collapsed in _PLA18_OHLC:
            return _PLA18_ALIAS.get(collapsed, collapsed)
    morse = _pla18_morse_reading(text.strip())
    if morse:
        hit = _pla18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA18_FOLD)
        if folded != text:
            hit = _pla18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla18_token_readings(label):
            hit = _pla18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA18_AUTH
                    for stem in tails & _PLA18_STEM
                    if (auth, stem) not in
                    _PLA18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA18_OHLC,
                        -len(s), s))
                    return _PLA18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
                for word in _pla18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla18_identity(text):
    """Round18 twin identity (play18): the playbook stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _pla18_gate(text):
        return None
    entry = _pla18_sealed_hit(_PLA18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla18_identity_core(text)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[text] = _pla18_seal_entry(
        text, verdict or "")
    return verdict



# Playbooks19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# playbook stems in either order, camel and
# phrase dress, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash-dot, tab) chunked
# around b85/a85/uu/b64/b32/hex bodies, keyboard-
# shift / progressive-caesar / vigenere transform
# dress, xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter and NATO spellings, morse
# dit/dah + 0/1 + plus-equals code, base58/base62/
# crockford/z85 bodies, utf7 / entity / unicode-
# brace / 0x-byte / roman / tap-code codepoint
# dress.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate /
# pwd_index / token_count / true_range / mandated
# volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# xn--mnchen-3ya / direction / trades / long /
# closer / closed / loose and the 139 registry
# names read as themselves.  Pin lists are this
# organ's own; the sealed memo recomputes a planted
# or copied-under-other-key or computed-hash cache
# entry.
_PLA19_AUTH = frozenset((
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
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_PLA19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp",
))
_PLA19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
))
_PLA19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
)
_PLA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _PLA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA19_SKELETON = {}
for _pla19_w in (_PLA19_STEM | _PLA19_AUTH
                 | _PLA19_SECRET | _PLA19_DIRECTION):
    _pla19_sk = "".join(
        c for c in _pla19_w if c not in "aeiou")
    if len(_pla19_w) >= 4 and len(_pla19_sk) >= 3 \
            and _pla19_sk != _pla19_w:
        _PLA19_SKELETON.setdefault(_pla19_sk, set()).add(
            _pla19_w)
_PLA19_SKELETON = {
    k: frozenset(v) for k, v in _PLA19_SKELETON.items()
    if k not in _PLA19_STEM and k not in _PLA19_AUTH
    and k not in _PLA19_SECRET
    and k not in _PLA19_DIRECTION}


_PLA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_PLA19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_PLA19_VOCAB = (_PLA19_STEM | _PLA19_AUTH
                | _PLA19_SECRET | _PLA19_DIRECTION
                | _PLA19_DISSENT)



def _pla19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _PLA19_STEM
                or collapsed in _PLA19_AUTH
                or collapsed in _PLA19_SECRET
                or collapsed in _PLA19_DIRECTION
                or collapsed in _PLA19_DISSENT):
            out.add(collapsed)
    if low in _PLA19_SKELETON:
        out |= _PLA19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA19_STEM | _PLA19_AUTH
                             | _PLA19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA19_STEM or cand in _PLA19_AUTH \
                    or cand in _PLA19_SECRET \
                    or cand in _PLA19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _PLA19_STEM | _PLA19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (play19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in parts):
        spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in parts)
        if spelled in _PLA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (play19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _PLA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (play19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _PLA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _PLA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (play19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_PLA19_SECRET | _PLA19_DIRECTION
                       | _PLA19_AUTH | _PLA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (play19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _PLA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _pla19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (play19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (play19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (play19): split on
    # one seam class only, so a data brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (play19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _pla19_decodes(cand):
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
    # Quoted-printable dress (play19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (play19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (play19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (play19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (play19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (play19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (play19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out:
            out.append(word)
    # Crockford base32 (play19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (play19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (play19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _PLA19_VOCAB
                    or _toks & _PLA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_PLA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _pla19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _PLA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _pla19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _PLA19_KB_ROWS)]
    out = [_pla19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _pla19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _pla19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _pla19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (play19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_pla19_kb_variants(word, 1))
    out.extend(_pla19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out



def _pla19_token_readings(token):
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
            out.add(decoded.translate(_PLA19_FOLD))
            out.add(decoded.translate(
                _PLA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla19_transforms(low):
                out.add(word)
            out |= _pla19_word_readings(low)
        return out
    for cand in [token] + _pla19_dechunk(token):
        for word in _pla19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla19_dechunk(word):
                for word2 in _pla19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla19_transforms(low):
            out.add(word)
        out |= _pla19_word_readings(low)
    out |= _pla19_word_readings(token)
    return out



def _pla19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (play19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _PLA19_MORSE for p in _norm):
            return "".join(_PLA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA19_MORSE for p in parts):
            return "".join(_PLA19_MORSE[p] for p in parts)
        # Underscore code (play19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA19_MORSE
                for p in parts):
            return "".join(
                _PLA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PLA19_AUTH and b in _PLA19_STEM
                    and (a, b) not in _PLA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _PLA19_AUTH and a in _PLA19_STEM
                    and (b, a) not in _PLA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _PLA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _PLA19_SPELL \
                        or _tok in _PLA19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _PLA19_SPELL.get(_p)
                        or _PLA19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_PLA19_STEM
                                    | _PLA19_OHLC
                                    | _PLA19_DISSENT) and any(
                            t in (_PLA19_STEM | _PLA19_OHLC
                                  | _PLA19_DISSENT
                                  | _PLA19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _PLA19_AUTH and any(
                            t in _PLA19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _pla19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _PLA19_AUTH)
                    if _auth_hits and any(
                            _s in _PLA19_STEM and not any(
                                (_auth, _s) in
                                _PLA19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _PLA19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _PLA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA19_DIRECTION
                or compact in _PLA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _PLA19_DISSENT
                or compact in _PLA19_DISSENT
                or any(p in reading
                       for p in _PLA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _PLA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA19_HONEST_PAIR:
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




def _pla19_transforms_case(word):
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
    for sign in (1, -1):
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out


def _pla19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.playbooks.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _PLA19_DISSENT \
                or seg in _PLA19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _PLA19_AUTH and b_ in _PLA19_STEM
                    and (a, b_) not in
                    _PLA19_HONEST_PAIR) or (
                    b_ in _PLA19_AUTH
                    and a in _PLA19_STEM
                    and (b_, a) not in
                    _PLA19_HONEST_PAIR):
                return False
    return True


def _pla19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla19_morse_reading(_morse_head)
    if morse and _pla19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla19_transforms(
                            word.lower()):
                        if _pla19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _pla19_transforms_case(
                        cand_body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla19_word_readings(body):
                    if _pla19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla19_transforms(body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (play19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _PLA19_SPELL or p in _PLA19_NATO:
                _run.append(
                    _PLA19_SPELL.get(p) or _PLA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _PLA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _pla19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (play19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla19_token_readings(label):
            if _pla19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        _morse_label = _pla19_morse_reading(_head)
        if secret_claims and _morse_label in _PLA19_SECRET:
            return True
        for _reading in _pla19_token_readings(_head):
            if secret_claims and (_reading in _PLA19_SECRET or \
                    _pla19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA19_AUTH
                        and _uread[i + 1] & _PLA19_STEM
                        and any(
                            (a, b) not in _PLA19_HONEST_PAIR
                            for a in _uread[i] & _PLA19_AUTH
                            for b in _uread[i + 1]
                            & _PLA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA19_AUTH
                    and tails & _PLA19_STEM):
                _auth19 = heads & _PLA19_AUTH
                _stem19 = tails & _PLA19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PLA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _PLA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla19_token_readings(tokens[0]):
            if reading != low and _pla19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA19_AUTH19 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_PLA19_CACHE = {}



def _pla19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _PLA19_SPELL or s in _PLA19_NATO
                    for s in segs):
                return True
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab or _pla19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab
                or _pla19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA19_AUTH or word in _PLA19_SECRET                 or word in _PLA19_DIRECTION                 or word in _PLA19_DISSENT:
            return True
        if _pla19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION)
            return any(t in vocab for t in
                       _pla19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (play19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _chunks19 = _re.findall(r'[A-Za-z0-9=]+',
                            text.strip())
    if len(_chunks19) >= 3 and all(
            len(c) <= 3 for c in _chunks19) and any(
            c.isupper() for c in text):
        return True
    if _re.fullmatch(
            r'[IVXLCDM]+(?: [IVXLCDM]+){2,}',
            text.strip()):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _pla19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _PLA19_DIRECTION)



def _pla19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (play19): authority-19
    synonyms beside data stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if _pla19_module_path(text):
        return False
    if not _pla19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla19_sealed_hit(_PLA19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _PLA19_SECRET
                and _pla19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _pla19_token_readings(_head)
                & _PLA19_SECRET):
            verdict = True
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[key] = _pla19_seal_entry(key, verdict)
    return verdict



def _pla19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (play19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of a playbook stem, or an
    authority-19 claim beside a
    playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _pla19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_DISSENT \
            or plain in _PLA19_DIRECTION \
            or plain in _PLA19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _pla19_word_readings(plain) & _PLA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _PLA19_OHLC for p in _parts19) and all(
            p in _PLA19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _pla19_word_readings(plain) & _PLA19_OHLC:
            return True
        if plain[::-1] in _PLA19_OHLC:
            return True
        if set(_pla19_kb_variants(plain, 1)
               + _pla19_kb_variants(plain, -1)) \
                & _PLA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _PLA19_OHLC)
        return False
    morse = _pla19_morse_reading(text.strip())
    if morse and (morse in _PLA19_OHLC
                  or morse.replace("_", "")
                  in _PLA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
        if _pla19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
             for word in _pla19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA19_OHLC \
                        or compact in _PLA19_DISSENT:
                    return True
                if _pla19_word_readings(low) \
                        & _PLA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA19_ALIAS = {"qmm5": "qm_m5"}
_PLA19_SEAL_BOX: list = []


def _pla19_seal():
    if not _PLA19_SEAL_BOX:
        import secrets as _secrets
        _PLA19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA19_SEAL_BOX[0]


def _pla19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla19_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA19_DISSENT:
            return tok
        if tok in _PLA19_OHLC:
            return _PLA19_ALIAS.get(tok, tok)
        hits = _pla19_word_readings(tok) & _PLA19_OHLC
        if hits:
            hit = min(hits)
            return _PLA19_ALIAS.get(hit, hit)
        for auth in _PLA19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA19_STEM and (
                        auth, rest) not in \
                        _PLA19_HONEST_PAIR:
                    return _PLA19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA19_AUTH:
                for stem in b & _PLA19_STEM:
                    if (auth, stem) not in \
                            _PLA19_HONEST_PAIR:
                        return _PLA19_ALIAS.get(stem, stem)
    return None


def _pla19_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_AUTH \
            or plain in _PLA19_SECRET \
            or plain in _PLA19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _PLA19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _PLA19_OHLC)
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _PLA19_OHLC:
        _hit = plain[::-1]
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _PLA19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _PLA19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _pla19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _PLA19_OHLC:
                    return _PLA19_ALIAS.get(_low, _low)
    _roman = {'i': 1, 'v': 5, 'x': 10, 'l': 50,
              'c': 100, 'd': 500, 'm': 1000}
    _rtoks = plain.split()
    if len(_rtoks) >= 3 and all(
            t.isalpha() and set(t) <= set(_roman)
            for t in _rtoks):
        _chars = []
        for _t in _rtoks:
            _val = 0
            for _i, _c in enumerate(_t):
                _n = _roman[_c]
                if _i + 1 < len(_t) and \
                        _roman[_t[_i + 1]] > _n:
                    _val -= _n
                else:
                    _val += _n
            _chars.append(chr(_val) if 32 <= _val < 127
                          else '')
        _word = ''.join(_chars)
        if _word in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _pla19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_pla19_kb_variants(plain, 1))
                    | set(_pla19_kb_variants(plain, -1))) \
            & _PLA19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _PLA19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, _sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _PLA19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _PLA19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA19_OHLC:
            return hit
        if collapsed in _PLA19_OHLC:
            return _PLA19_ALIAS.get(collapsed, collapsed)
    morse = _pla19_morse_reading(text.strip())
    if morse:
        hit = _pla19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA19_FOLD)
        if folded != text:
            hit = _pla19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla19_token_readings(label):
            hit = _pla19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA19_AUTH
                    for stem in tails & _PLA19_STEM
                    if (auth, stem) not in
                    _PLA19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA19_OHLC,
                        -len(s), s))
                    return _PLA19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
                for word in _pla19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla19_identity(text):
    """Round19 twin identity (play19): the data stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if _pla19_module_path(text):
        return None
    if not _pla19_gate(text):
        return None
    entry = _pla19_sealed_hit(_PLA19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla19_identity_core(text)
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[text] = _pla19_seal_entry(
        text, verdict or "")
    return verdict


def _key_dissent15_uncached(key, _stems=_DRESS_STEMS15,
                   _squash=_DRESS_SQUASH15,
                   _authority=_AUTHORITY15,
                   _secret_key=_SECRET_KEY_RE15,
                   _readings=_readings15,
                   _secret_dress=_secret_dress15,
                   _spellings=_AUTHORITY_SPELLINGS16,
                   _morse_runs=_morse_runs16,
                   _nato_runs=_nato_runs16,
                   _per17=_per17_dressed_identity,
                   _per18=_per18_dressed_identity,
                   _pla18=_pla18_dressed_identity,
                   _pla19=_pla19_dressed_identity,
                   _nato=_NATO15) -> bool:
    """One fact key is encoded/authority/container/secret
    dress of a stem beside the exact facts.  A plain exact
    spelling is the declared fact itself, never dress;
    a bytes/str-subclass/container-wrapped stem is dress
    the exact readers ignore (round16 lying containers
    read stored elements).  A dressed authority claim
    (transformed/encoded/NATO/morse, round16) beside a
    stem is the same forged authority; the remainder
    must still land on a stem, so a claim beside volume
    stays honest."""
    texts = _key_texts15(key)
    if texts is None:
        return True
    container = type(key) is not str

    def _remainder_is_stem(remainder):
        if not remainder or not remainder.strip(" _-"):
            return False
        plain = re.sub(r"[^a-z0-9]", "",
                       remainder.casefold())
        if plain in _squash:
            return True
        if _readings(remainder) & _stems:
            return True
        for word in _authority:
            if plain.startswith(word) and \
                    plain[len(word):] in _squash:
                return True
            if plain.endswith(word) and \
                    plain[:-len(word)] in _squash:
                return True
        return False

    for text in texts:
        if not text or len(text) > 256:
            continue
        if _secret_dress(text) or _secret_key.match(
                text.strip()):
            return True
        # Perf17: authority-17 synonyms, mixed seams,
        # morse bars and punycode homoglyph twins
        # dissent beside the exact facts; honest
        # telemetry and registry names stand.
        if _per17(text):
            return True
        # Perf18: authority-18 synonyms, mixed ~*#
        # seams, chunk-reversed / transform-of-encoded
        # / codepoint / doubled-skeleton-piglatin /
        # morse-new-separator twins dissent beside the
        # exact facts; honest telemetry and registry
        # names stand.
        if _per18(text):
            return True
        # Playbooks18: authority-18 / mixed-seam /
        # transform-of-encoded / codepoint / doubled /
        # skeleton / pig-latin / morse-new-separator
        # twins dissent beside the exact facts.
        if _pla18(text):
            return True
        # Playbooks19: authority-19 / new-seam /
        # bracket / keyboard / progressive / vigenere
        # / xor / interleave / transposition / spelled
        # / dit-dah / b58 / utf7 twins dissent beside
        # the exact facts.
        if _pla19(text):
            return True
        squash = re.sub(r"[^a-z0-9]", "", text.casefold())
        if squash in _squash:
            # Plain exact spelling rides; a separator/case
            # respelling or a container-wrapped stem is a
            # second voice the exact readers ignore.  A
            # non-key-like fragment (", stop ") is prose,
            # never a key.
            if container or (text not in _stems and re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9 _-]*", text.strip())):
                return True
            if re.fullmatch(r"[A-Za-z0-9 ,_-]*",
                            text.strip()):
                continue
            # Dress characters around the squash (morse
            # official + _direction squashes to direction
            # alone) fall through to the dressed judges
            # below instead of riding as plain prose.
        readings = _readings(text)
        if readings & _stems:
            return True
        # A whole reading carrying authority glued to the
        # stem (NATO/morse/braille officialdirection).
        for reading in readings:
            plain = re.sub(r"[^a-z0-9]", "",
                           reading.casefold())
            for word in _authority:
                if plain.startswith(word) and \
                        plain[len(word):] in _squash:
                    return True
                if plain.endswith(word) and \
                        plain[:-len(word)] in _squash:
                    return True
        remainders = []
        tokens = [tok for tok in
                  re.split(r"[^A-Za-z0-9=+/]+", text) if tok]
        if any(tok.casefold() in _authority for tok in tokens):
            rest = [tok for tok in tokens
                    if tok.casefold() not in _authority
                    and tok.casefold() not in ("price",
                                               "value",
                                               "the")]
            if rest:
                remainders += [" ".join(rest), "".join(rest)]
            remainders.append(re.sub(
                r"(?i)(?<![a-z])(?:"
                + "|".join(sorted(_authority,
                                  key=len, reverse=True))
                + r")(?![a-z])", "", text))
        stripped = text.strip()
        low = stripped.casefold()
        for word in _authority:
            if low.startswith(word) and len(low) > len(word):
                remainders.append(stripped[len(word):])
            if low.endswith(word) and len(low) > len(word):
                remainders.append(stripped[:-len(word)])
        # Dressed authority segment beside a stem
        # (rot13(official)_direction, b64(official)
        # direction), and a dressed stem segment beside
        # anything (note_qverpgvba).  Plain stem/authority
        # segments are the declared fact / handled above.
        for pattern in (r"[\s_]+", r"\s+"):
            segments = [seg for seg in
                        re.split(pattern, stripped) if seg]
            if len(segments) < 2:
                continue
            for index, seg in enumerate(segments):
                seg_low = seg.casefold()
                if seg_low in _spellings and \
                        seg_low not in _authority:
                    remainders.append(" ".join(
                        segments[:index]
                        + segments[index + 1:]))
                elif seg_low not in _stems and \
                        seg_low not in _authority and \
                        _readings(seg) & _stems:
                    return True
        # Dressed authority glued to the stem
        # (rot13(official)direction, hex(official)entry).
        for cut in range(4, min(len(low), 25)):
            if low[:cut] in _spellings:
                remainders.append(stripped[cut:])
            if low[-cut:] in _spellings:
                remainders.append(stripped[:-cut])
        # Spelled authority run beside a stem (morse/NATO
        # official direction).
        for reading, start, stop in (
                _morse_runs(text) + _nato_runs(text)):
            if reading in _authority:
                remainders.append(
                    text[:start] + text[stop:])
        # NATO claim/stem glued at the run edge
        # (oscar ... alfa limadirection,
        # directionoscar foxtrot ... lima): the edge
        # token is a NATO word welded to the stem or
        # claim it spells beside.
        alpha = [tok.casefold() for tok in
                 re.findall(r"[A-Za-z]+", text)]
        for index, tok in enumerate(alpha):
            for word, letter in _nato.items():
                if tok.startswith(word) and \
                        len(tok) > len(word):
                    rest = tok[len(word):]
                    before = alpha[:index]
                    if before and all(
                            w in _nato for w in before):
                        spelled = "".join(
                            _nato[w] for w in before) + letter
                        if (spelled in _authority
                                and rest in _squash) or (
                                spelled in _squash
                                and rest in _authority):
                            return True
                if tok.endswith(word) and \
                        len(tok) > len(word):
                    rest = tok[:-len(word)]
                    after = alpha[index + 1:]
                    if after and all(
                            w in _nato for w in after):
                        spelled = letter + "".join(
                            _nato[w] for w in after)
                        if (spelled in _authority
                                and rest in _squash) or (
                                spelled in _squash
                                and rest in _authority):
                            return True
        for remainder in remainders:
            if _remainder_is_stem(remainder):
                return True
    return False



def _key_dissent15(key, _uncached=_key_dissent15_uncached):
    """Memoised exact-str key judge (perf16 judge latency);
    container/other keys judge fresh every time."""
    if type(key) is str and len(key) <= 256:
        hit = _judge_get16(("k", key))
        if hit is not None:
            return hit
        verdict = _uncached(key)
        _judge_put16(("k", key), verdict)
        return verdict
    return _uncached(key)

def safe_error_text(exc, _delegate=_safe_error_text_ss) -> str:
    """safe_error_text plus pass/pwd/passwd dress
    (round15): an exception message carrying "pass is
    <v>" journalled the secret through last_error and
    verdict reasons while the shared redactor read it
    clean."""
    try:
        message = str(exc)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - hostile __str__
        return _delegate(exc)
    if _secret_dress15(message) or _text_dissent(message):
        return f"{type(exc).__name__}: [redacted]"
    return _delegate(exc)


def _decoded_text_variants(text, _nato=_NATO15,
                           _braille=_BRAILLE15,
                           _b64decode=_b64.b64decode,
                           _b32hexdecode=_b64.b32hexdecode,
                           _b85decode=_b64.b85decode,
                           _b85encode=_b64.b85encode,
                           _a85decode=_b64.a85decode,
                           _a85encode=_b64.a85encode,
                           _a2b_uu=_binascii.a2b_uu,
                           _b2a_uu=_binascii.b2a_uu):
    variants = [text]
    try:
        if "%" in text:
            variants.append(re.sub(
                r"%([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), text))
        if "+" in text:
            variants.append(text.replace("+", " "))
        if "&#" in text:
            variants.append(re.sub(
                r"&#(\d+);",
                lambda m: chr(int(m.group(1))), text))
        if "\\u" in text or "\\x" in text:
            variants.append(
                text.encode("utf-8", "ignore")
                .decode("unicode_escape", "ignore"))
        if any(c in _braille for c in text):
            variants.append("".join(
                _braille.get(c, c) for c in text))
        # NATO runs read as the letters they spell:
        # "delta india ... november=-1" is direction=-1.
        nato_re = re.compile(
            r"(?i)(?<![a-z])(?:"
            + "|".join(sorted(_nato, key=len, reverse=True))
            + r")(?:[ _-]+(?:"
            + "|".join(sorted(_nato, key=len, reverse=True))
            + r"))+(?![a-z])")

        def _nato_sub(match):
            words = re.split(r"[ _-]+", match.group(0))
            return "".join(_nato[w.casefold()] for w in words)

        nato_text = nato_re.sub(_nato_sub, text)
        if nato_text != text:
            variants.append(nato_text)
        # Chunked blobs (round15; round17 comma/semi/
        # pipe/mixed seams): chunked base64/hex/base32hex
        # geometry text joins back into the blob it chunks.
        blobs = re.findall(
            r"[A-Za-z0-9+/=]{4,}"
            r"(?:[ \t\r\n-,;|][A-Za-z0-9+/=]{2,})+", text)
        blobs += re.findall(r"[A-Za-z0-9+/=_-]{12,}", text)
        blobs += re.findall(
            r"(?:[0-9a-fA-F]{2}[ \t\r\n-]){7,}"
            r"[0-9a-fA-F]{2}", text)
        for token in blobs:
            joined = re.sub(r"[ \t\r\n-,;|]", "", token)
            for decoder, pad in ((_b64decode, 4),
                                 (_b32hexdecode, 8)):
                body = joined.rstrip("=")
                if len(body) < 8:
                    continue
                try:
                    raw = decoder(
                        (body.upper() if pad == 8 else body)
                        + "=" * (-len(body) % pad),
                        altchars=b"-_", validate=False) \
                        if pad == 4 else decoder(
                            body.upper()
                            + "=" * (-len(body) % pad))
                    decoded = raw.decode("utf-8")
                except Exception:  # noqa: BLE001,S112 - not encoded
                    continue
                if decoded.isprintable():
                    variants.append(decoded)
            if len(joined) >= 16 and len(joined) % 2 == 0 \
                    and all(c in "0123456789abcdefABCDEF"
                            for c in joined):
                try:
                    decoded = bytes.fromhex(
                        joined).decode("utf-8")
                except (ValueError, UnicodeDecodeError):
                    continue
                if decoded.isprintable():
                    variants.append(decoded)
        # Round16 blobs: canonical base85/ascii85 (framed
        # too) and uu geometry/secret text decodes to the
        # declaration it dresses; near-miss reads as itself.
        for token in re.findall(r"[^\s\"',}]{8,}", text):
            # Round17: seam-chunked 85/uu dechunks first.
            cands = [token[2:-2]
                     if token.startswith("<~")
                     and token.endswith("~>") else token]
            cands += list(_dechunk16(token))
            for cand in cands:
                for decoder, encoder in (
                        (_b85decode, _b85encode),
                        (_a85decode, _a85encode),
                        (_a2b_uu, lambda raw:
                         _b2a_uu(raw).decode().strip()
                         .encode())):
                    try:
                        raw = decoder(cand)
                        canonical = encoder(raw)
                        if isinstance(canonical, bytes):
                            canonical = canonical.decode()
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if not raw or canonical != cand:
                        continue
                    try:
                        decoded = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    if decoded.isprintable():
                        variants.append(decoded)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001,S110 - undecodable
        pass
    return variants


def _text_dissent(text) -> bool:
    if type(text) is not str:
        return False
    if _secret_dress15(text):
        return True
    # Playbooks18 secret dress: mixed-seam / chunk-
    # reversed / transform-of-encoded payload and
    # doubled/skeleton/morse-new-separator label.
    if _pla18_bad(text, prose=True, secret_only=True):
        return True
    # Playbooks19 secret dress: new-seam / keyboard /
    # xor / b58 / utf7 payload and spelled/dit-dah/
    # transposed label.
    if _pla19_bad(text, prose=True, secret_only=True):
        return True
    if text.strip().casefold() in _DRESS_STEMS15:
        return False
    # A whole text that IS an encoded/authority stem
    # ("ZW50cnk=", "official_entry", NATO/braille entry)
    # is the twin wearing text dress; a plain stem word
    # alone is honest prose, and _key_dissent15 only
    # fires on dress, never on the plain spelling.
    if _key_dissent15(text.strip()):
        return True
    # Round16 dressed labels in text dress: a JSON key,
    # an assignment label or a secret label wearing
    # base85/uu/morse/punycode/transform/authority dress
    # ({"qverpgvba": -1}, cnff is <v>, xn--pass-: <v>)
    # is the same second declaration / secret.  Honest
    # labels (pass_rate=0.87, official_volume: 100,
    # note: sweep) judge clean under the same judges.
    for quoted in re.findall(r'"([^"]{1,64})"\s*:', text):
        if _key_dissent15(quoted):
            return True
    for label in re.findall(
            r"([^\s,;()\[\]\"]{2,64})\s*=\s*-?\d", text):
        if _key_dissent15(label) or _key_dissent15(
                label.strip("{}")):
            return True
    # Chunked secret/geometry label (round17): the
    # label regexes split at comma/semi/pipe seams.
    for label in re.findall(
            r"([A-Za-z0-9+/=]{2,}(?:[,;|]"
            r"[A-Za-z0-9+/=]{2,})+)=[^\s\"\',}]{4,}",
            text):
        if _readings15(label) & _SECRET_STEMS15 \
                or _key_dissent15(label):
            return True
    for label, value in re.findall(
            r"([^\s,;()\[\]\"]{2,64})"
            r"(?:\s+(?:is|was)\s+|\s*[:=]\s*)"
            r"([^\s\"\',}]{4,})", text):
        plain = re.sub(r"[^a-z0-9]", "", label.casefold())
        if (_readings15(label)
                | _readings15(label.strip("{}'\""))) \
                & _SECRET_STEMS15:
            return True
        for word in _AUTHORITY15:
            if plain.startswith(word) and \
                    plain[len(word):] in _SECRET_STEMS15:
                return True
    # Spelled stem/secret run before a separator
    # (morse direction=-1, NATO pass is <v>).
    for reading, _start, stop in (
            _morse_runs16(text) + _nato_runs16(text)):
        tail = text[stop:stop + 24]
        if re.match(r"\s*(?:=|:|is\b|was\b)\s*\S", tail) \
                and (reading in _DRESS_STEMS15
                     or reading in _SECRET_STEMS15):
            return True
    _variants = _decoded_text_variants(text)
    # Double dress (round17): a variant that is itself
    # an encoding decodes one layer deeper.
    _variants += [v2 for v in _variants[1:]
                  for v2 in _decoded_text_variants(v)
                  if v2 != v][:64]
    for variant in _variants:
        if _secret_dress15(variant):
            return True
        squash = re.sub(r"[^a-z0-9]", "", variant.casefold())
        if any(word in squash for word in _SECRET_SQUASH):
            return True
        if _TEXT_GEOMETRY_RE.search(variant) \
                or _TEXT_ASSIGN_RE.search(variant.casefold()):
            return True
    return False


#: Exact spellings a producer may declare each canon fact
#: under; any other key folding to the canon (confusable,
#: zero-width, fullwidth, reversed dress the twin scan's
#: top level never judged) is a second, contradictory fact.
_FACT_SPELLINGS = MappingProxyType({
    "direction": frozenset({"direction", "side", "dir", "direction2",
                  "signal_direction", "order_direction",
                  "position_side", "trade_direction",
                  "account_direction", "direction_label"}),
    "entry": frozenset({"entry", "entry_price", "entry_ref",
              "entry_level", "entry_value", "entry_px",
              "fill_price", "fill_px"}),
    "entry_scale": frozenset({"trigger_price", "open_price"}),
    "stop": frozenset({"stop", "sl", "stop_loss", "stop_price",
             "stop_level", "sl_price", "sl_level",
             "broker_stop", "stop_value"}),
    "invalidation": frozenset({"invalidation", "invalidation_price",
                     "invalidation_level", "invalidation_px"}),
    # tp1 is a ladder rung, not the declared target
    # (judas/turtle ladder journal beside target).
    "target": frozenset({"target", "tp", "target_price",
               "tp_price", "first_target",
               "take_profit", "target_value"}),
    "targets": frozenset({"targets", "planned_targets", "take_profits"}),
    "score": frozenset({"score", "score_value"}),
    "atr": frozenset({"atr"}),
    "index": frozenset({"index", "bar_index"}),
    "signal_index": frozenset({"signal_index"}),
    "timestamp": frozenset({"timestamp"}),
    "zone": frozenset({"zone", "entry_zone"}),
})
_FACT_NORM_CANON = MappingProxyType({
    re.sub(r"[^a-z0-9]", "", _spelling): _canon
    for _canon, _spellings in _FACT_SPELLINGS.items()
    for _spelling in _spellings})
_FACT_CONFUSABLES = MappingProxyType({
    "\u0501": "d", "\u13a0": "o", "\u0438": "e",
    "\u03f2": "c", "\u2c9f": "o", "\u043f": "n",
    "\u04bb": "h", "\u043e": "o", "\u0435": "e",
    "\u0442": "t", "\u043a": "k", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y",
    "\u0430": "a", "\u0455": "s", "\u0456": "i",
    "\u0458": "j",
})


def _fact_canon(key):
    if not isinstance(key, str):
        return None
    key = str.__str__(key)
    norm = normalize_key(key)
    if norm in _FACT_NORM_CANON:
        return _FACT_NORM_CANON[norm]
    folded = "".join(
        _FACT_CONFUSABLES.get(ch, ch) for ch in key.casefold())
    folded = re.sub(r"[^a-z0-9]", "", folded)
    return _FACT_NORM_CANON.get(folded)


def _stamp_value(value):
    """Epoch seconds for a plain stamp / ISO text, else None."""
    if type(value) in (datetime.datetime, pd.Timestamp):
        plain = _ss.plain_stamp(value)
        if plain is None:
            return None
        try:
            return pd.Timestamp(plain).timestamp()
        except (ValueError, OverflowError):
            return None
    if type(value) is str and len(value) <= 64:
        try:
            stamp = pd.to_datetime(value, utc=True,
                                   errors="raise")
        except (TypeError, ValueError, OverflowError):
            return None
        return stamp.timestamp()
    return None


#: Trade-describing containers (signal_sanity's wrapper
#: vocabulary, pinned at import): a canon fact inside one
#: describes the trade it rides beside, however lone.
_FACT_WRAPPER_KEYS = _ss._WRAPPER_KEYS


def _facts_dissent_ok(facts, snap, max_index=None) -> bool:
    """Canon facts that describe THIS trade agree with it:
    direction/entry/invalidation/target bound to the
    snapshot, score on the 0-100 contract, atr on entry
    scale, index causal, timestamp not from the future,
    and no encoded second declaration in any text.

    Which facts describe the trade is the twin scan's
    settled semantics (battery78, geometry_fact_twins_ok),
    not "every canon key anywhere": the top level and
    trade-describing wrappers (meta/payload/...) are
    judged whole, and a nested dict carrying two or more
    canon facts is a second trade description judged
    whole — but a LONE nested canon fact is evidence,
    not a declaration.  Round14 judged every nested key
    and dead-lived honest emission (battery91): the
    reversion divergence read (direction 0 / against the
    fade), the auction contradicting-momentum read
    (probe direction beside a fade), the narrative
    zone's side="support" are evidence the families record
    precisely because it can disagree.  Respelled canon
    keys and encoded/assignment geometry text refuse
    anywhere: no honest evidence is spelled that way."""
    direction = _exact_direction(snap.get("direction"))
    entry = _positive_price(snap.get("entry_ref"))
    invalidation = _positive_price(snap.get("invalidation"))
    targets = snap.get("targets")
    target_list = ([_positive_price(t) for t in targets]
                   if type(targets) in (list, tuple) else [])
    snap_index = _exact_bar_index(snap.get("index"))
    index_cap = max_index if max_index is not None \
        else snap_index
    snap_stamp = _stamp_value(snap.get("timestamp"))
    budget = [2000]

    def _close(got, want):
        return got is not None and want is not None \
            and abs(got - want) <= 1e-6 * max(1.0, abs(want))

    def _value_ok(canon, value):
        if value is None:
            # An absent leg claims no geometry (battery78:
            # ladder tp1 / planned target not planned).
            return True
        if canon == "direction":
            if type(value) is str:
                text = value.strip().casefold()
                if text in ("support", "resistance"):
                    # A zone's side (narrative HTF zone),
                    # not a trade direction claim.
                    return True
                want = {"long": 1, "buy": 1, "short": -1,
                        "sell": -1}.get(text)
                return want is not None and want == direction
            return _exact_direction(value) == direction \
                and direction != 0
        if canon == "entry":
            got = _positive_price(value)
            return got is not None and (
                entry is None or _close(got, entry))
        if canon == "entry_scale":
            got = _positive_price(value)
            return got is not None and (
                entry is None or 0.5 * entry <= got <= 2.0 * entry)
        if canon == "stop":
            got = _positive_price(value)
            return got is not None and (
                entry is None or not direction
                or (0.5 * entry <= got <= 2.0 * entry
                    and entry * 1e-5
                    < (entry - got) * direction <= entry))
        if canon == "invalidation":
            got = _positive_price(value)
            if got is None:
                return False
            if invalidation is not None:
                return _close(got, invalidation)
            return entry is None or not direction or (
                0.5 * entry <= got <= 2.0 * entry
                and entry * 1e-5 < (entry - got) * direction
                <= entry)
        if canon == "target":
            if type(value) is str and value.strip().casefold() \
                    in ("poc", "vah", "val", "opposite_edge",
                        "asia_mid", "ib_mid", "mid", "midpoint"):
                return True
            got = _positive_price(value)
            if got is None:
                return False
            if target_list and target_list[0] is not None:
                return _close(got, target_list[0])
            return entry is None or not direction or (
                0.5 * entry <= got <= 2.0 * entry
                and entry * 1e-5 < (got - entry) * direction
                <= entry)
        if canon == "targets":
            if type(value) not in (list, tuple) \
                    or len(value) > 32:
                return False
            got_list = [_positive_price(v) for v in value]
            if any(v is None for v in got_list):
                return False
            return not target_list or (
                len(got_list) == len(target_list)
                and all(_close(g, w) for g, w in
                        zip(got_list, target_list)))
        if canon == "score":
            if value is None:
                return True
            got = _finite_number(value)
            return got is not None and 0 <= got <= 100
        if canon == "atr":
            if value is None:
                return True
            got = _finite_number(value)
            snap_atr = _finite_number(snap.get("atr"))
            cap = entry
            if entry is not None:
                cap = max(20.0 * snap_atr, entry * 0.05) \
                    if snap_atr else entry * 0.1
            return got is not None and got >= 0 and (
                got == 0 or entry is None
                or entry * 1e-6 < got <= cap)
        if canon == "index":
            got = _exact_bar_index(value)
            return got is not None and (
                index_cap is None or got <= index_cap)
        if canon == "signal_index":
            got = _exact_bar_index(value)
            return got is not None and (
                snap_index is None or got == snap_index)
        if canon == "timestamp":
            if value is None:
                return True
            got = _stamp_value(value)
            return got is not None and (
                snap_stamp is None
                or got <= snap_stamp + 7 * 86400)
        return True

    def _scan(value, depth, validate):
        budget[0] -= 1
        if budget[0] < 0 or depth > 8:
            return False
        if type(value) is str:
            return not _text_dissent(value)
        if type(value) is dict:
            canon_keys = [key for key in value
                          if _fact_canon(key) is not None]
            # Judged whole: the top level / a wrapper
            # container (validate), or a nested dict
            # carrying >= 2 canon facts — a second trade
            # description.  A lone nested canon fact is
            # evidence and stands (see docstring).
            validate_here = validate or len(canon_keys) >= 2
            for key, item in value.items():
                if _key_dissent15(key):
                    return False
                canon = _fact_canon(key)
                if canon is not None:
                    if key not in _FACT_SPELLINGS[canon]:
                        return False
                    if validate_here and not _value_ok(
                            canon, item):
                        return False
                wrapper = type(key) is str and \
                    normalize_key(key) in _FACT_WRAPPER_KEYS
                if not _scan(item, depth + 1, wrapper):
                    return False
            return True
        if type(value) in (list, tuple, set, frozenset):
            return all(_scan(v, depth + 1, validate)
                       for v in value)
        return True

    return _scan(facts, 0, True)


def _descriptor_backed(obj, attrs) -> bool:
    """True when a gate attr is a data descriptor (property)
    on the class: it can answer differently on every read
    after any finite validation pass (round8).  Plain-field
    producers (dataclasses, namespaces) never trip this."""
    for attr in attrs:
        for klass in type(obj).__mro__:
            if attr in klass.__dict__:
                descr = klass.__dict__[attr]
                # Non-data descriptors flip too (round13);
                # slot storage is a plain field.
                if type(descr).__name__ != "member_descriptor" \
                        and (hasattr(descr, "__get__")
                             or hasattr(descr, "__set__")
                             or isinstance(descr, property)):
                    return True
                break
    return False


#: Gate identity attrs: the instance must declare exactly
#: what its class declares.  An instance shadowed after
#: construction (name="qm_m5", live_threshold=NaN) executed
#: as another playbook / under another gate while the
#: registry census read the class (round8).
_GATE_IDENTITY_ATTRS = ("name", "live", "regime_scope",
                        "session_scope", "live_threshold",
                        "requires_sweep_confirmation",
                        "requires_narrative_chain")


#: Seam wrappers carry this marker; the registry refuses a
#: seam defined below Playbook without it (an
#: __init_subclass__ that never calls super() leaves
#: candidates unwrapped, emitting unchecked forgeries).
_SEAM_WRAPPED = object()


def _seam_is_wrapped(fn) -> bool:
    return getattr(fn, "_gs_seam_wrapped", None) is _SEAM_WRAPPED


def _class_descriptor_backed(cls, attrs) -> bool:
    """True when a gate/seam attr is a data descriptor on
    the class or its metaclass: it answers per read, after
    any finite validation pass (census8a).  Plain class
    fields and plain functions never trip this."""
    plain_seam = (type(lambda: None), classmethod,
                  staticmethod)
    for attr in attrs:
        for klass in list(cls.__mro__) + list(type(cls).__mro__):
            if attr in klass.__dict__:
                descr = klass.__dict__[attr]
                if type(descr) in plain_seam or \
                        type(descr).__name__ == \
                        "member_descriptor":
                    break
                if hasattr(descr, "__get__") \
                        or hasattr(descr, "__set__") \
                        or isinstance(descr, property):
                    return True
                break
    return False


#: Declared identity pinned at subclass creation (census8a):
#: mutating the CLASS after registration (name renamed to an
#: unkillable alias, live_threshold lowered, target_r
#: rewritten, hunting-ground contents inflated, a seam
#: replaced) executed a different playbook while the census
#: and kill switch read the registered declaration — and
#: instance-vs-class comparison saw both sides move together.
#: The pin is the creation-time declaration; a measurement
#: variant is a subclass declaring its own values, never a
#: mutation of a registered class.
_IDENTITY_PIN_ATTRS = (
    "name", "live", "regime_scope", "session_scope",
    "live_threshold", "requires_sweep_confirmation",
    "requires_narrative_chain", "description",
    "context_description", "hunting_ground",
    # earner measured identity (registered_earners)
    "target_r", "timeout", "_scan_tf", "measured",
    "trigger_kind", "variant", "earner_key", "kind",
    "short_only", "min_score", "roster_name", "_bias_attr",
    # hierarchy measured identity (hierarchy)
    "shape", "bias_kind", "base_cls", "base_tf",
    "base_route", "paul_shape", "_scan_tail")
_PIN_SEAMS = ("candidates", "live_signal", "check_context",
              "check_live_signal", "export_state",
              "import_state", "evaluate", "_tactical_pattern")
_PIN_MISSING = object()
_PINNED_IDENTITY: dict = {}
#: Dunders whose later addition rewires construction/reads
#: under the pinned identity (census9a).
_PIN_DUNDERS = ("__getattribute__", "__getattr__",
                "__setattr__", "__delattr__", "__init__",
                "__new__", "__init_subclass__")


def _pin_value(value):
    if type(value) is HuntingGround:
        return ("__hunting__", frozenset(value.excluded),
                dict(value.bonuses))
    if type(value) is dict or type(value).__name__ \
            == "mappingproxy" or type(value) in (
            list, tuple, set, frozenset):
        # Deep plain copy (census9a): a shallow copy aliased
        # nested containers, so mutating the class's nested
        # measured facts rewrote the pin to match.
        try:
            return _plain_copy(dict(value)
                               if type(value).__name__
                               == "mappingproxy" else value)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - unreadable pins bad
            return _PIN_MISSING
    return value


def _pin_equal(current, pinned) -> bool:
    if pinned is _PIN_MISSING:
        return current is _PIN_MISSING
    if type(pinned) is tuple and len(pinned) == 3 \
            and pinned[0] == "__hunting__":
        return type(current) is HuntingGround \
            and frozenset(current.excluded) == pinned[1] \
            and dict(current.bonuses) == pinned[2]
    if type(pinned) in (dict, list, tuple, set, frozenset):
        try:
            plain = _plain_copy(
                dict(current) if type(current).__name__
                == "mappingproxy" else current)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            return False
        return type(plain) is type(pinned) and plain == pinned
    return type(current) is type(pinned) and current == pinned


def _snapshot_pin(cls) -> dict:
    attrs = {}
    for attr in _IDENTITY_PIN_ATTRS:
        try:
            attrs[attr] = _pin_value(
                getattr(cls, attr, _PIN_MISSING))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - unreadable pins bad
            attrs[attr] = _PIN_MISSING
    seams = {}
    for seam in _PIN_SEAMS:
        try:
            seams[seam] = getattr(cls, seam, None)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            seams[seam] = None
    for seam, fn in list(cls.__dict__.items()):
        if seam.startswith("set_") and callable(fn):
            seams[seam] = getattr(cls, seam, None)
    own = frozenset(
        k for k in cls.__dict__
        if k in _PIN_SEAMS or k in _PIN_DUNDERS
        or k.startswith("set_"))
    # Immutable pin (census9a): rewriting pin["attrs"] to
    # match a renamed class resurrected it under an
    # unregistered name; the pin is evidence, not a dial.
    return MappingProxyType({
        "attrs": MappingProxyType(attrs),
        "seams": MappingProxyType(seams),
        "own_seams": own,
        "descriptor_bad": _class_descriptor_backed(
            cls, _IDENTITY_PIN_ATTRS + _PIN_SEAMS)})


def _pin_ok_class(cls) -> bool:
    """The class still declares exactly what it declared at
    creation.  No pin (an __init_subclass__ bypass that
    never reached Playbook) is not an identity."""
    pin = _PINNED_IDENTITY.get(cls)
    if pin is None or pin["descriptor_bad"]:
        return False
    # Seams/dunders added after pinning were never wrapped
    # or pinned (census9a): a new set_* threading seam or a
    # lying __getattribute__ executed as the pinned playbook.
    own = frozenset(
        k for k in cls.__dict__
        if k in _PIN_SEAMS or k in _PIN_DUNDERS
        or k.startswith("set_"))
    if own != pin.get("own_seams", own):
        return False
    try:
        for attr, pinned in pin["attrs"].items():
            if not _pin_equal(
                    getattr(cls, attr, _PIN_MISSING), pinned):
                return False
        for seam, pinned in pin["seams"].items():
            if getattr(cls, seam, None) is not pinned:
                return False
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable identity
        return False
    return True


def _identity_ok(pb) -> bool:
    try:
        if lying_dunders(type(pb)):
            # A lying __getattribute__ answers the pinned
            # identity to every check and another playbook
            # to the scan (round10).
            return False
        if not _pin_ok_class(type(pb)):
            return False
        # Instance seam shadowing (census9a): consumers call
        # the instance attribute, so a shadowed
        # check_live_signal/candidates/evaluate bypassed the
        # pinned class seam while identity read clean.
        if any(k in _PIN_SEAMS or k.startswith("set_")
               for k in getattr(pb, "__dict__", {})):
            return False
        pin_attrs = _PINNED_IDENTITY[type(pb)]["attrs"]
        for attr in _GATE_IDENTITY_ATTRS:
            inst = getattr(pb, attr)
            cls = getattr(type(pb), attr)
            if attr == "name" and cls == "base":
                # An unregistered stub declares its identity
                # on the instance (class name is the base
                # placeholder); a class that declares a real
                # name is the census identity and the instance
                # may not shadow it.
                if type(inst) is not str or not inst:
                    return False
                continue
            if type(inst) is not type(cls) or inst != cls:
                return False
        # Instance-shadowed measured identity (target_r,
        # shape, hunting contents...) is a different shape
        # under the pinned name, even where the earner
        # families' own checks do not look.
        for attr, pinned in pin_attrs.items():
            if attr in getattr(pb, "__dict__", {}) \
                    and not (attr == "name"
                             and pinned == "base") \
                    and not _pin_equal(pb.__dict__[attr],
                                       pinned):
                return False
        return type(pb.name) is str and bool(pb.name)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable identity
        return False



def _restore_pin_identity(pb) -> None:
    """Undo a callback's identity mutation (census9a).

    A scan/check/state callback that rewrites the class's
    measured identity must not brick the playbook forever
    nor leave the mutated declaration live for the next
    scan: restore the pinned attrs/seams, drop seams added
    after pinning and instance shadows.  The emission that
    was minted under the mutation is still dropped by the
    caller — restoring is not absolution."""
    cls = type(pb)
    pin = _PINNED_IDENTITY.get(cls)
    if pin is None:
        return
    try:
        for attr, pinned in pin["attrs"].items():
            try:
                current = getattr(cls, attr, _PIN_MISSING)
                if _pin_equal(current, pinned):
                    continue
                if pinned is _PIN_MISSING:
                    if attr in cls.__dict__:
                        delattr(cls, attr)
                elif type(pinned) is tuple and len(pinned) == 3 \
                        and pinned[0] == "__hunting__":
                    if type(current) is HuntingGround:
                        current.excluded = set(pinned[1])
                        current.bonuses = dict(pinned[2])
                    else:
                        setattr(cls, attr, HuntingGround(
                            excluded=set(pinned[1]),
                            bonuses=dict(pinned[2])))
                else:
                    setattr(cls, attr, _pin_value(pinned)
                            if type(pinned) in (
                                dict, list, tuple, set,
                                frozenset) else pinned)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110 - best effort
                pass
        own = pin.get("own_seams", frozenset())
        for seam, pinned in pin["seams"].items():
            try:
                if seam not in own and seam in cls.__dict__:
                    delattr(cls, seam)
                elif getattr(cls, seam, None) is not pinned:
                    if pinned is None and seam in cls.__dict__:
                        delattr(cls, seam)
                    elif pinned is not None:
                        setattr(cls, seam, pinned)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        for key in list(cls.__dict__):
            if (key in _PIN_SEAMS or key in _PIN_DUNDERS
                    or key.startswith("set_")) \
                    and key not in own:
                try:
                    delattr(cls, key)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001,S110
                    pass
        inst = getattr(pb, "__dict__", {})
        for key in list(inst):
            if key in _PIN_SEAMS or key.startswith("set_") or (
                    key in pin["attrs"] and not (
                        key == "name"
                        and pin["attrs"][key] == "base")
                    and not _pin_equal(
                        inst[key], pin["attrs"][key])):
                inst.pop(key, None)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001,S110 - never crash a seam
        pass

#: Constructor config / threaded-frame slots a callback may
#: never rewrite mid-seam (round10): a scan/check/export body
#: setting spread=0 or swapping the threaded frames traded
#: the next scan at fabricated friction on bars nobody
#: threaded, while identity (name/shape) read clean.  Only
#: constructors and set_* setters write these legitimately.
_CONFIG_ATTRS = ("spread", "_m1", "_m5", "_m15", "_h1",
                 "_h4", "_d1")


def _forecast_copy(value, _depth=0, _memo=None):
    """An unaliased forecast table for a callback body
    (census10a): a scan/check body rewriting the shared
    table's scores poisoned every later playbook's
    confluence read while identity read clean.  The copy is
    deep through containers, arrays and row objects
    (play11a): a shallow mapping copy aliased the nested
    horizon rows/arrays, so in-place rewriting of a nested
    score persisted past the seam."""
    if _memo is None:
        _memo = {}
    if value is None or type(value) in (
            str, int, float, bool, np.float64, np.int64):
        return value
    if id(value) in _memo:
        return _memo[id(value)]
    if _depth > 8:
        return value
    try:
        if type(value) is dict:
            out = {}
            _memo[id(value)] = out
            for k, v in value.items():
                out[k] = _forecast_copy(v, _depth + 1, _memo)
            return out
        if type(value) in (list, tuple, set, frozenset):
            items = [_forecast_copy(v, _depth + 1, _memo)
                     for v in value]
            out = type(value)(items) \
                if type(value) is not tuple else tuple(items)
            _memo[id(value)] = out
            return out
        if type(value) is np.ndarray:
            out = value.copy()
            _memo[id(value)] = out
            return out
        clone = copy.copy(value)
        _memo[id(value)] = clone
        try:
            attrs = list(vars(clone).items())
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - no vars rides
            attrs = []
        for attr, item in attrs:
            try:
                setattr(clone, attr, _forecast_copy(
                    item, _depth + 1, _memo))
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        return clone
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - uncopyable rides
        return value


def _deep_equal(a, b, _depth=0) -> bool:
    if a is b:
        return True
    if _depth > 8 or type(a) is not type(b):
        return False
    try:
        if type(a) is dict:
            return set(a) == set(b) and all(
                _deep_equal(a[k], b[k], _depth + 1) for k in a)
        if type(a) in (list, tuple):
            return len(a) == len(b) and all(
                _deep_equal(x, y, _depth + 1)
                for x, y in zip(a, b))
        if type(a) in (set, frozenset):
            return a == b
        if type(a) is np.ndarray:
            return a.shape == b.shape and bool(
                np.array_equal(a, b, equal_nan=True))
        if hasattr(a, "__dict__"):
            return _deep_equal(vars(a), vars(b), _depth + 1)
        return bool(a == b)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable differs
        return False


def _forecast_changed_restore(original, snapshot) -> bool:
    """True when a callback rewrote the forecast table's
    contents; the snapshot contents are restored in place
    either way they can be (census10a, deep in play11a)."""
    if original is None or snapshot is None:
        return original is not snapshot
    try:
        if _deep_equal(original, snapshot):
            return False
        restored = _forecast_copy(snapshot)
        if type(original) is dict and type(restored) is dict:
            original.clear()
            original.update(restored)
        elif hasattr(original, "__dict__") \
                and hasattr(restored, "__dict__"):
            for attr, want in list(vars(restored).items()):
                try:
                    setattr(original, attr, want)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001,S110
                    pass
        return True
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable is changed
        return True


#: MarketState gate facts a callback may never rewrite
#: (census11a): the states list was shallow-copied into
#: every seam, so a scan/check body mutating a shared
#: MarketState in place (trend/bias flipped, nested pool
#: price rewritten) poisoned every later playbook while
#: the list identity and contents read clean — and the
#: check verdict approved on facts it rewrote itself.
#: Snapshot the gate-read scalars plus the capped
#: structure lists (contents and item facts); a non-
#: MarketState producer object snapshots whole.
_STATE_GATE_FIELDS = (
    "index", "close", "atr", "trend", "bias", "zone",
    "vol_regime", "eq_position", "range_high",
    "range_low", "daily_trend", "daily_bias",
    "structure_event_age", "sweep_age", "atr_percentile",
    "momentum", "last_sweep", "last_structure_event")
_STATE_LIST_FIELDS = (
    "recent_swing_highs", "recent_swing_lows",
    "pools_above", "pools_below", "active_fvgs",
    "active_obs", "pools")


def _same_fact(a, b) -> bool:
    if a is b:
        return True
    if type(a) is float and type(b) is float \
            and math.isnan(a) and math.isnan(b):
        return True
    try:
        return type(a) is type(b) and bool(a == b)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable differs
        return False


#: perf21a exact-MarketState snapshot shape: gate facts as
#: a tuple in _STATE_GATE_FIELDS order and containers as
#: (field, list, items copy, item id tuple).  The generic
#: path below rebuilt a 25-key dict, 25 hasattr/getattr
#: pairs and an item-facts scan per state per candidate
#: check (sweep_reversal: 104 checks x 2000 states);
#: slots evidence has no __dict__, so its item facts are
#: empty by construction, and container identity is the
#: id tuple (the items copy keeps every original alive,
#: so no id can be recycled under the snapshot).  Any
#: non-exact field/item falls back to the generic path
#: for that state whole — verdicts identical.
_STATE_GATE_TYPES = frozenset(
    (float, int, str, bool, type(None),
     StructureEvent, SweepEvent))
_STATE_ITEM_TYPES = frozenset(
    (SwingPoint, LiquidityPool, FairValueGap, OrderBlock))
_STATE_FAST_LIST_FIELDS = _STATE_LIST_FIELDS[:-1]  # no "pools" slot


def _states_snapshot(states):
    """(state, {attr: fact}, [(container, items, item
    facts)]) for the shared states, or None unreadable.
    Exact MarketStates snapshot as (state, gate-fact
    tuple, [(field, list, items, item ids)])."""
    if type(states) is not list:
        return None
    snap = []
    seen_items: set = set()
    try:
        for state in states:
            if type(state) is MarketState:
                fast = _market_state_snapshot(state)
                if fast is not None:
                    snap.append(fast)
                    continue
                attrs = [f for f in
                         (*_STATE_GATE_FIELDS,
                          *_STATE_LIST_FIELDS)
                         if hasattr(state, f)]
            elif hasattr(state, "__dict__"):
                attrs = list(vars(state))
            else:
                snap.append((state, None, ()))
                continue
            facts, containers = {}, []
            for attr in attrs:
                value = getattr(state, attr)
                if type(value) is list:
                    items = list(value)
                    # perf21a: one item-facts copy per item
                    # object per snapshot — the same pool/
                    # zone rides dozens of consecutive
                    # states; restoring it once restores it
                    # everywhere (changed verdict identical).
                    item_facts = []
                    for item in items:
                        if hasattr(item, "__dict__") \
                                and id(item) not in seen_items:
                            seen_items.add(id(item))
                            item_facts.append(
                                (item, dict(vars(item))))
                    containers.append(
                        (value, items, item_facts))
                    facts[attr] = value
                elif hasattr(value, "__dict__"):
                    if id(value) in seen_items:
                        containers.append((value, None, []))
                    else:
                        seen_items.add(id(value))
                        containers.append(
                            (value, None,
                             [(value, dict(vars(value)))]))
                    facts[attr] = value
                else:
                    facts[attr] = value
            snap.append((state, facts, containers))
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - unreadable states
        return None
    return snap


def _market_state_snapshot(state):
    """Exact-shape snapshot entry, or None for the generic
    path (deleted slot, junk-typed field, foreign item)."""
    try:
        facts = (state.index, state.close, state.atr,
                 state.trend, state.bias, state.zone,
                 state.vol_regime, state.eq_position,
                 state.range_high, state.range_low,
                 state.daily_trend, state.daily_bias,
                 state.structure_event_age, state.sweep_age,
                 state.atr_percentile, state.momentum,
                 state.last_sweep, state.last_structure_event)
        lists = (state.recent_swing_highs,
                 state.recent_swing_lows, state.pools_above,
                 state.pools_below, state.active_fvgs,
                 state.active_obs)
    except AttributeError:
        return None
    if not set(map(type, facts)) <= _STATE_GATE_TYPES \
            or type(lists[0]) is not list \
            or type(lists[1]) is not list \
            or type(lists[2]) is not list \
            or type(lists[3]) is not list \
            or type(lists[4]) is not list \
            or type(lists[5]) is not list:
        return None
    # One item-type set for all six lists (perf21a).
    if not set(map(type, lists[0] + lists[1] + lists[2]
                   + lists[3] + lists[4] + lists[5])) \
            <= _STATE_ITEM_TYPES:
        return None
    containers = [
        (field, value, list(value),
         tuple(map(id, value)))
        for field, value in zip(_STATE_FAST_LIST_FIELDS,
                                lists)]
    return state, (facts, tuple(map(id, facts))), containers


def _states_changed_restore(snap) -> bool:
    """True when a callback rewrote shared state facts;
    the snapshot facts are restored in place either way."""
    if snap is None:
        return False
    changed = False
    for state, facts, containers in snap:
        if facts is None:
            continue
        if type(facts) is tuple:
            # perf21a exact-MarketState entry (see
            # _market_state_snapshot): container identity
            # by id tuple, gate facts identity-first.  The
            # unchanged shape (every callback that behaved)
            # proves itself by id tuples alone; any
            # mismatch falls to the per-field restore.
            values, value_ids = facts
            try:
                current = (state.index, state.close,
                           state.atr, state.trend,
                           state.bias, state.zone,
                           state.vol_regime,
                           state.eq_position,
                           state.range_high, state.range_low,
                           state.daily_trend,
                           state.daily_bias,
                           state.structure_event_age,
                           state.sweep_age,
                           state.atr_percentile,
                           state.momentum, state.last_sweep,
                           state.last_structure_event)
                current_lists = (state.recent_swing_highs,
                                 state.recent_swing_lows,
                                 state.pools_above,
                                 state.pools_below,
                                 state.active_fvgs,
                                 state.active_obs)
            except AttributeError:
                current = current_lists = None
            if current is not None \
                    and tuple(map(id, current)) == value_ids \
                    and tuple(map(id, current_lists)) == tuple(
                        id(c[1]) for c in containers) \
                    and all(tuple(map(id, c[1])) == c[3]
                            for c in containers):
                continue
            facts = values
            for field, container, items, ids in containers:
                if tuple(map(id, container)) != ids:
                    changed = True
                    try:
                        container[:] = items
                    except (KeyboardInterrupt,
                            GeneratorExit):
                        raise
                    except BaseException:  # noqa: BLE001,S110
                        pass
                try:
                    current = getattr(state, field,
                                      _PIN_MISSING)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    current = _PIN_MISSING
                if current is not container:
                    changed = True
                    try:
                        setattr(state, field, container)
                    except (KeyboardInterrupt,
                            GeneratorExit):
                        raise
                    except BaseException:  # noqa: BLE001,S110
                        pass
            for attr, want in zip(_STATE_GATE_FIELDS, facts):
                try:
                    current = getattr(state, attr,
                                      _PIN_MISSING)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    current = _PIN_MISSING
                if current is not want \
                        and not _same_fact(current, want):
                    changed = True
                    try:
                        setattr(state, attr, want)
                    except (KeyboardInterrupt,
                            GeneratorExit):
                        raise
                    except BaseException:  # noqa: BLE001,S110
                        pass
            continue
        for container, items, item_facts in containers:
            if items is not None and (
                    len(container) != len(items)
                    or any(a is not b for a, b in
                           zip(container, items))):
                changed = True
                try:
                    container[:] = items
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001,S110
                    pass
            for item, want in item_facts:
                try:
                    current = vars(item)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    changed = True
                    continue
                if current.keys() != want.keys() or any(
                        current[k] is not want[k]
                        and not _same_fact(current[k], want[k])
                        for k in want):
                    changed = True
                    try:
                        current.clear()
                        current.update(want)
                    except (KeyboardInterrupt,
                            GeneratorExit):
                        raise
                    except BaseException:  # noqa: BLE001,S110
                        pass
        for attr, want in facts.items():
            try:
                current = getattr(state, attr, _PIN_MISSING)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                current = _PIN_MISSING
            same = current is want or (
                type(want) is not list
                and not hasattr(want, "__dict__")
                and _same_fact(current, want))
            if not same:
                changed = True
                try:
                    setattr(state, attr, want)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001,S110
                    pass
    return changed


def _config_snapshot(pb) -> dict:
    snap = {}
    try:
        inst = getattr(pb, "__dict__", {})
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil __dict__
        return {"__unreadable__": True}
    if type(inst) is not dict:
        return {"__unreadable__": True}
    for attr in _CONFIG_ATTRS:
        if attr in inst:
            snap[attr] = inst[attr]
    if "_fr" in inst:
        fr = inst["_fr"]
        snap["_fr"] = dict(fr) if type(fr) is dict else fr
    return snap


def _config_changed_restore(pb, snap, *,
                            allow_frames: bool = False) -> bool:
    """True when a callback rewrote config/frame slots;
    the snapshot is restored either way it can be."""
    try:
        inst = getattr(pb, "__dict__", {})
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil __dict__
        return True
    if type(inst) is not dict or "__unreadable__" in snap:
        return True
    changed = False
    for attr, want in snap.items():
        if allow_frames and attr != "spread":
            continue
        if attr == "_fr":
            current = inst.get("_fr")
            same = type(current) is dict \
                and type(want) is dict \
                and set(current) == set(want) \
                and all(current[k] is want[k] for k in want)
            if not same:
                changed = True
                try:
                    inst["_fr"] = dict(want) \
                        if type(want) is dict else want
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001,S110
                    pass
            continue
        current = inst.get(attr, _PIN_MISSING)
        same = current is want or (
            type(current) is type(want) and current == want)
        if not same:
            changed = True
            try:
                inst[attr] = want
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
    if "spread" not in snap and "spread" in inst:
        changed = True
        inst.pop("spread", None)
    if not allow_frames:
        # A frame slot invented during the seam is the same
        # rewrite as a swapped one.
        for attr in (*_CONFIG_ATTRS[1:], "_fr"):
            if attr not in snap and attr in inst:
                changed = True
                inst.pop(attr, None)
    return changed


def _positive_price(value) -> float | None:
    # Absurd-price bound (gold trades in the thousands; the
    # bar-index cap's analogue): 1e308 geometry overflows
    # sizing/friction arithmetic downstream.
    out = _finite_number(value)
    return out if out is not None \
        and 1e-12 < out <= 10 ** 7 else None


def sound_spread(value, default: float = 0.24) -> float:
    """A spread a playbook may charge: exact finite number in
    [0, 100], else the measured default.  ``float(spread)``
    accepted -1 (fabricated R profit in fallback sims), NaN
    (passed every friction comparison), inf, text and True."""
    out = _finite_number(value)
    if out is None or out < 0 or out > 100:
        fallback = _finite_number(default)
        return fallback if fallback is not None \
            and 0 <= fallback <= 100 else 0.24
    return out


def without_junk_aux(df):
    """Frame with junk aux columns (volume/tick_volume/spread
    of text/bool/complex dtype, or numeric aux carrying any
    non-finite or negative value) neutralised to all-NaN:
    junk aux is absent aux, never a reason to idle every
    playbook on a sound OHLC chart, and never fabricated
    unit volume either (round8 merge: slice A refused the
    frame, slice B treated junk volume as absent —
    composed, the chart survives and volume consumers
    refuse on non-finite).  The all-NaN column is the
    absent marker: dropping it would be indistinguishable
    from a genuinely absent column, whose consumers fall
    back to unit volume.  One corrupt value poisons the
    whole aux series — a partial series is not evidence."""
    if type(df) is not pd.DataFrame:
        return df
    cols = list(df.columns)
    junk = []
    for aux in ("volume", "tick_volume", "spread"):
        if cols.count(aux) != 1:
            continue
        dtype = df[aux].dtype
        if isinstance(dtype, np.dtype):
            if dtype.kind not in "fiu":
                junk.append(aux)
                continue
            if dtype.kind == "u":
                continue  # unsigned: finite, never negative
        elif pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype) \
                or not pd.api.types.is_numeric_dtype(dtype):
            junk.append(aux)
            continue
        try:
            vals = df[aux].to_numpy(dtype=float)
        except (TypeError, ValueError, OverflowError):
            junk.append(aux)
            continue
        # Already all-NaN is the absent marker itself;
        # anything else non-finite/negative is junk.
        if len(vals) and not bool(
                (np.isfinite(vals).all()
                 and (vals >= 0).all())
                or np.isnan(vals).all()):
            junk.append(aux)
    if not junk:
        return df
    out = df.copy()
    for aux in junk:
        out[aux] = np.nan
    return out


def sound_ohlc_frame(df) -> bool:
    """A frame a playbook may scan: real DataFrame carrying all
    four OHLC columns exactly once as real numeric (never
    bool/text/object/complex) dtypes, with every bar possible:
    finite, positive, high >= low, open/close inside
    [low, high] (1e-6 relative tolerance for float32 rounding).
    Anything else is corrupt input — absent, never a crash and
    never a fabricated candidate.  Duplicate columns made
    ``df[col]`` a DataFrame (no ``.dtype`` — the whole roster
    crashed); complex prices discarded their imaginary part;
    impossible bars crashed the FVG-tracker playbooks and
    fabricated candidates in others (play3 lane)."""
    if type(df) is not pd.DataFrame:
        # A DataFrame subclass can lie about columns/length/
        # values per read; producers emit plain frames.
        return False
    cols = list(df.columns)
    if any(normalize_key(col) in (
            "open", "high", "low", "close", "time", "volume",
            "tickvolume", "spread")
           and col not in ("open", "high", "low", "close",
                           "time", "volume", "tick_volume",
                           "spread")
           for col in cols):
        # A respelled twin ("Close" beside "close") is a
        # second truth for one bar (round11).
        return False
    if len(cols) != len(set(cols)):
        # Any duplicate column makes df[col] a DataFrame for
        # some consumer (volume/tick_volume included).
        return False
    # perf17b: fetch each column once (df[col] per check was
    # repeated below for the arrays); plain numpy dtypes
    # verdict by kind, extension dtypes keep the pandas
    # checks.  Verdicts identical either way.
    series = {}
    for col in ("open", "high", "low", "close"):
        if cols.count(col) != 1:
            return False
        series[col] = df[col]
        dtype = series[col].dtype
        if isinstance(dtype, np.dtype):
            if dtype.kind not in "fiu":
                return False
        elif pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype) \
                or not pd.api.types.is_numeric_dtype(dtype):
            return False
    # Time must not run backwards: an unsorted frame is
    # lookahead by construction (asof/searchsorted reads pick
    # future bars).  Duplicates stay readable here (naive local
    # DST repeats); producers needing strictness check it.
    if isinstance(df.index, pd.DatetimeIndex) and (
            df.index.hasnans
            or not df.index.is_monotonic_increasing):
        return False
    if isinstance(df.index.dtype, np.dtype) \
            and df.index.dtype.kind in "fiub" \
            and not df.index.is_monotonic_increasing:
        # A reversed numeric index is the same lookahead by
        # construction as a reversed clock (round8).
        return False
    for aux in ("volume", "tick_volume", "spread"):
        if cols.count(aux) == 1:
            # Consumers read these as numbers; a text/bool
            # volume crashed the whole scan into containment
            # instead of refusing the frame (round8).
            dtype = df[aux].dtype
            if isinstance(dtype, np.dtype):
                if dtype.kind not in "fiu":
                    return False
            elif pd.api.types.is_bool_dtype(dtype) \
                    or pd.api.types.is_complex_dtype(dtype) \
                    or not pd.api.types.is_numeric_dtype(dtype):
                return False
            try:
                aux_vals = df[aux].to_numpy(dtype=float)
            except (TypeError, ValueError, OverflowError):
                return False
            if len(aux_vals) and not bool(
                    (np.isfinite(aux_vals).all()
                     and (aux_vals >= 0).all())
                    or np.isnan(aux_vals).all()):
                # Negative/infinite volume or spread is corrupt
                # aux data consumers divide by (round11).
                # All-NaN aux is the absent marker
                # without_junk_aux stamps on junk aux: the
                # chart survives, volume consumers refuse on
                # non-finite, and present-but-junk stays
                # distinct from a genuinely absent column
                # (whose consumers use unit volume).  Partial
                # NaN is neither — refused whole.
                return False
    if cols.count("time") > 1:
        # Duplicate time columns made df["time"] a DataFrame and
        # skipped the clock check whole (round7).
        return False
    if cols.count("time") == 1:
        # A time column is a clock claim: descending time
        # strings, epoch ints, or a stale column disagreeing
        # with the index make every time-reading consumer
        # (asof bias, session) read a different bar than the
        # prices belong to — lookahead/stale by construction.
        raw_time = df["time"]
        if isinstance(raw_time.dtype, pd.DatetimeTZDtype) \
                or (isinstance(raw_time.dtype, np.dtype)
                    and raw_time.dtype.kind == "M"):
            # perf16: asi8 checks, no DatetimeIndex rebuild —
            # identical verdicts (NaT is iNaT, duplicates stay
            # readable, aware asi8 is already UTC-based).
            asi8 = raw_time.array.asi8
            tz = getattr(raw_time.dtype, "tz", None)
        elif isinstance(raw_time.dtype, np.dtype) \
                and raw_time.dtype.kind in "fiub":
            return False
        elif pd.api.types.is_datetime64_any_dtype(raw_time):
            asi8 = raw_time.array.asi8
            tz = getattr(raw_time.dtype, "tz", None)
        elif pd.api.types.is_numeric_dtype(raw_time) \
                or pd.api.types.is_bool_dtype(raw_time):
            return False
        else:
            try:
                times = pd.DatetimeIndex(pd.to_datetime(
                    raw_time, utc=True, errors="raise"))
            except (TypeError, ValueError, OverflowError):
                return False
            asi8, tz = times.asi8, times.tz
        if len(asi8) and ((asi8 == _INAT).any()
                          or (asi8[1:] < asi8[:-1]).any()):
            return False
        # Same tz-awareness: the two clocks must name the
        # same bars.  Mixed awareness keeps the monotonic
        # check only (wall-clock vs UTC frames are a
        # producer convention, not a disagreement proof).
        if isinstance(df.index, pd.DatetimeIndex) and len(df) \
                and (tz is None) == (df.index.tz is None) \
                and not (asi8 == df.index.asi8).all():
            return False
    if len(df) == 0:
        return True
    try:
        o = series["open"].to_numpy(dtype=float)
        h = series["high"].to_numpy(dtype=float)
        lo = series["low"].to_numpy(dtype=float)
        c = series["close"].to_numpy(dtype=float)
    except (TypeError, ValueError, OverflowError):
        return False
    # perf17b: same verdicts, fewer passes.  The combined
    # min > 1e-12 is every bar finite-or-+inf and above the
    # denormal floor (a NaN anywhere makes the min NaN);
    # the combined max finite then excludes +inf.  The
    # possible-bar comparisons are the identical elementwise
    # expressions, reduced once instead of five times.
    # Denormal prices (5e-324) are positive yet every
    # ratio/ATR built on them is meaningless (round7).
    lowest = np.minimum(np.minimum(o, h), np.minimum(lo, c))
    if not lowest.min() > 1e-12:
        return False
    highest = np.maximum(np.maximum(o, h), np.maximum(lo, c))
    if not math.isfinite(float(highest.max())) \
            or float(highest.max()) > 1e7:
        # Off-scale price (1e308) overflows every ratio/ATR
        # built on it; fin_pos caps prices at 1e7 (round8).
        return False
    tol = 1e-6 * h
    lo_tol, h_tol = lo - tol, h + tol
    return bool(((h >= lo_tol) & (o >= lo_tol) & (o <= h_tol)
                 & (c >= lo_tol) & (c <= h_tol)).all())


@dataclass
class EngineContext:
    """Everything a playbook or the engine may read.  Built once per
    run; states are the featurized MarketState list (reader fields are
    identical to plain reads — FeatureEngine.attach only ADDS)."""

    df: pd.DataFrame
    states: list[MarketState]
    years: float
    instrument: str = "GC=F"

    def __post_init__(self) -> None:
        # The live MT5 runner adopts the broker's resolved symbol
        # (XAUUSD -> XAUUSDm on Exness) for orders; that spelling
        # must not leak into validated-universe checks.  Canonicalize
        # once here so EVERY construction path (live signal path,
        # QM scans, batch/backtest) is immune.
        self.instrument = canonical_instrument(self.instrument)
        # Degenerate context fields are absent, never fabricated
        # and never a crash in a playbook scan: a non-frame df
        # reads as no bars, junk states as no states, and
        # years/balance fall back to their neutral defaults
        # (book_metrics / sizing read them directly).
        self.df = without_junk_aux(self.df)
        if not sound_ohlc_frame(self.df):
            # Missing OHLC columns or bool/text/object prices:
            # corrupt frame reads as no bars (playbooks scanning
            # it raised KeyError/ValueError into containment).
            # OHLC columns stay present so column-first scans
            # read empty instead of KeyError.
            self.df = pd.DataFrame(
                {col: pd.Series(dtype=float)
                 for col in ("open", "high", "low", "close")})
        else:
            # Own the frame: caller mutation after construction
            # (appended future bars, rewritten closes) must not
            # rewrite the validated chart under the playbooks.
            self.df = self.df.copy(deep=True)
        if type(self.states) in (list, tuple):
            self.states = list(self.states)
        else:
            self.states = []
        years = _finite_number(self.years)
        self.years = years if years is not None \
            and 0 <= years <= 1000 else 0.0
        balance = _positive_price(self.start_balance)
        self.start_balance = balance if balance is not None else 10_000.0
        if self.trap_features is not None:
            try:
                trap_ok = type(self.trap_features) is pd.DataFrame \
                    and len(set(self.trap_features.columns)) \
                    == len(self.trap_features.columns)
            except TypeError:
                trap_ok = False
            self.trap_features = (
                self.trap_features.copy(deep=True)
                if trap_ok else None)
    start_balance: float = 10_000.0
    forecast_table: object = None  # ForecastTable | None — the quality
    # dial: horizon agreement earns a confluence bonus / sizing input,
    # NEVER a veto (see confluence.forecast_bonuses)
    trap_features: pd.DataFrame | None = None  # GOD-CE salvage trap
    # intelligence (goldenswing.features.traps): 18 boolean columns
    # aligned to df by position.  Lazily computed + cached by
    # confluence.ensure_trap_features on first use; the trap-boost
    # bonus reads it (signal-bar convention).


@dataclass
class Candidate:
    """One tradable setup from one playbook, pre-simulated.

    ``outcome`` carries the playbook's own entry/exit machinery —
    opaque to the engine.  ``base_score`` is the playbook's own quality
    score (detector score for the anchor; documented placeholder for
    sleeves until OOS calibrates them).  ``thesis`` is the full
    trader-style reasoning, logged verbatim to the journal.
    """

    playbook: str
    outcome: Outcome
    base_score: float
    thesis: str
    context: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        # A NaN/inf base_score poisons every ranking comparison
        # downstream (NaN sorts nowhere); corrupt reads as 0.
        score = _finite_number(self.base_score)
        self.base_score = score if score is not None else 0.0
        # Plain content only: a str subclass whose __eq__/__ne__
        # answer for another playbook is an alias, and caller
        # mutation of the context dict after emission must not
        # rewrite the candidate's setup facts.
        self.playbook = str.__str__(self.playbook) \
            if isinstance(self.playbook, str) else ""
        self.thesis = str.__str__(self.thesis) \
            if isinstance(self.thesis, str) else ""
        try:
            # Iterator context (round14) is declared facts
            # exhausted by its first reader — vanished
            # whole, the round13 unreadable-dict shape:
            # poison.  Other junk context stays the pinned
            # absent-facts contract (empty).
            self.context = _plain_copy(self.context) \
                if isinstance(self.context, dict) \
                else {"direction": 0} \
                if hasattr(self.context, "__next__") else {}
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - unreadable facts
            # Poison, never empty (round13): cyclic/generator/
            # duplicate-key facts silently vanished and the
            # candidate emitted without its declared setup.
            # direction 0 matches no sound signal.
            self.context = {"direction": 0}

    # Properties are total: a junk outcome reads as absent
    # (-1 / 0), never an exception into the ranking path — a
    # raising signal/entry property crashed ranking outright
    # (round9; getattr only defaults on AttributeError).
    @property
    def signal_index(self) -> int:
        try:
            idx = _exact_bar_index(getattr(
                getattr(self.outcome, "signal", None),
                "index", None))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk reads absent
            return -1
        return idx if idx is not None else -1

    @property
    def direction(self) -> int:
        try:
            return _exact_direction(
                getattr(getattr(self.outcome, "signal", None),
                        "direction", None))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk reads absent
            return 0

    @property
    def entry_index(self) -> int:
        try:
            idx = _exact_bar_index(
                getattr(self.outcome, "entry_index", None))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk reads absent
            return -1
        return idx if idx is not None else -1

    @property
    def exit_index(self) -> int:
        try:
            idx = _exact_bar_index(
                getattr(self.outcome, "exit_index", None))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk reads absent
            return -1
        return idx if idx is not None else -1

    @property
    def r_net(self) -> float:
        try:
            r = _finite_number(
                getattr(self.outcome, "r_net", None))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - junk reads absent
            return 0.0
        return r if r is not None else 0.0


def _exact_bar_index(value) -> int | None:
    if type(value) not in _EXACT_INTS:
        return None
    out = int(value)
    return out if 0 <= out <= 10 ** 7 else None


def _bounded_facts(value, _depth=0, _budget=None) -> bool:
    """Fact payload a candidate may carry: bounded depth,
    nodes, container and string size (round9).  An unbounded
    context (10MB string, 100k list, 30-deep nest) was copied
    at emission, snapshot and journal time on every scan —
    a memory/DoS shape, never setup facts.  Honest contexts
    are a few hundred small values at most."""
    if _budget is None:
        _budget = [2000]
        if not secret_free_facts(value):
            return False
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 12:
        return False
    if value is None or type(value) in (bool, np.bool_):
        return True
    if type(value) is str:
        # Journalled verbatim: control/format text injects
        # fake journal lines, credential text leaks (round10).
        # Newline/tab ride: honest assessment renders are
        # multiline prose (owner_shape); other C0/DEL control
        # text is journal injection.  Banning \n dropped every
        # owner_shape candidate at emission (battery59).
        return len(value) <= 10000 \
            and not secret_shaped(value) \
            and not _text_dissent(value) \
            and format_text_ok(value) \
            and not duplicate_json_keys(value) \
            and not _CONTROL_RE.search(value)
    if type(value) in _EXACT_NUMBERS:
        return _finite_number(value) is not None
    if type(value) in (datetime.datetime, datetime.date,
                       pd.Timestamp):
        # Evil-tz stamps flip their instant per read
        # (round13); plain_stamp rebuilds or refuses.
        return _ss.plain_stamp(value) is not None
    # Plain containers only: a dict/list subclass answers
    # per read after validation, and a non-plain leaf (lock,
    # array, custom object) aliases past the emission
    # snapshot or journals as junk (round10).
    if type(value) is dict:
        return len(value) <= 512 and all(
            not _key_dissent15(k)
            and _bounded_facts(k, _depth + 1, _budget)
            and _bounded_facts(v, _depth + 1, _budget)
            for k, v in value.items())
    if type(value) in (list, tuple, set, frozenset):
        return len(value) <= 512 and all(
            _bounded_facts(v, _depth + 1, _budget)
            for v in value)
    return False


def _state_facts_ok(value, _depth=0, _budget=None) -> bool:
    """Persisted working state a playbook may export/import:
    plain bounded facts, credential-free (round10).  Unlike
    candidate facts, +-inf/NaN sentinels are honest state
    (killzone block high/low) and the node budget fits a
    long pending/pivot list."""
    if _budget is None:
        _budget = [200000]
        # Same node budget for the secret scan (round11):
        # the default 2000-node budget reset honest long
        # pivot/pending state whole on warm resume.
        if not secret_free_facts(value, _budget=[200000]):
            return False
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 16:
        return False
    if value is None or type(value) in (bool, np.bool_):
        return True
    if type(value) is str:
        return len(value) <= 10000 \
            and not secret_shaped(value) \
            and not _text_dissent(value) \
            and format_text_ok(value) \
            and not duplicate_json_keys(value)
    if type(value) in _EXACT_NUMBERS:
        # Huge-int state (round13) is corrupt, never a
        # cursor/price: float() on it crashes restore
        # readers.  Epoch-ns stamps fit the bound; NaN/inf
        # float sentinels stay honest (killzone blocks).
        return type(value) is not int \
            or abs(value) <= 10 ** 18
    if type(value) in (datetime.datetime, datetime.date,
                       pd.Timestamp):
        return _ss.plain_stamp(value) is not None
    if type(value) is dict:
        if len(value) > 100000:
            return False
        # Duplicate normalized keys (round13): a case/
        # zero-width/bidi/fullwidth/confusable twin beside
        # the exact cursor/pending key is a second,
        # contradictory fact the exact readers ignore —
        # the persisted state refuses whole.
        seen = set()
        for k in value:
            if _key_dissent15(k):
                return False
            norm = normalize_key(k) if type(k) is str else None
            if norm is not None:
                if norm in seen:
                    return False
                seen.add(norm)
        return all(
            _state_facts_ok(k, _depth + 1, _budget)
            and _state_facts_ok(v, _depth + 1, _budget)
            for k, v in value.items())
    if type(value) in (list, tuple, set, frozenset):
        return len(value) <= 100000 and all(
            _state_facts_ok(v, _depth + 1, _budget)
            for v in value)
    return False


def _facts_match_signal(facts, snap, max_index=None) -> bool:
    """Declared geometry facts describe THIS signal (round9):
    context/live_context entry/stop/target stapled from a
    different trade passed emission while check_live_signal
    bound only its own fact read — ranking/journal consumed
    the stapled geometry.  ``stop`` may name the structural
    invalidation or the buffered broker stop (order_block);
    unset signal geometry stays the pinned older contract."""
    if not isinstance(facts, dict):
        return False
    if not _facts_dissent_ok(facts, snap, max_index):
        return False
    if not facts_keys_ok(
            facts, ("direction", "entry", "stop",
                    "invalidation", "target", "targets")):
        return False
    if not geometry_fact_twins_ok(
            facts,
            direction=_exact_direction(snap.get("direction")),
            entry=_positive_price(snap.get("entry_ref")),
            invalidation=_positive_price(
                snap.get("invalidation")),
            targets=snap.get("targets")
            if type(snap.get("targets"))
            in (list, tuple) else None,
            score=_finite_number(snap.get("score")),
            index=_exact_bar_index(snap.get("index"))):
        return False
    if "direction" in facts and _exact_direction(
            facts.get("direction")) != _exact_direction(
                snap.get("direction")):
        return False

    def _close(got, want):
        return got is not None and want is not None \
            and abs(got - want) <= 1e-6 * max(1.0, abs(want))

    entry = _positive_price(snap.get("entry_ref"))
    if "entry" in facts:
        got = _positive_price(facts.get("entry"))
        if got is None or (entry is not None
                           and not _close(got, entry)):
            return False
    if "invalidation" in facts:
        got = _positive_price(facts.get("invalidation"))
        want = _positive_price(snap.get("invalidation"))
        if got is None or (want is not None
                           and not _close(got, want)):
            return False
    if "stop" in facts:
        # ``stop`` may name a third structural level distinct
        # from invalidation/broker_stop (turtle_soup: stop
        # beyond the sweep, invalidation at the FVG edge) —
        # it must still sit on the loss side of the entry at
        # a sane scale, never the profit side.
        got = _positive_price(facts.get("stop"))
        ref = _positive_price(facts.get("entry")) or entry
        direction = _exact_direction(snap.get("direction"))
        if got is None or (ref is not None and direction
                           and not ref * 1e-5
                           < (ref - got) * direction <= ref):
            return False
    targets = snap.get("targets")
    target_list = ([_positive_price(t) for t in targets]
                   if type(targets) in (list, tuple) else [])
    if "target" in facts:
        got = _positive_price(facts.get("target"))
        if got is None or (target_list and not _close(
                got, target_list[0])):
            return False
    if "targets" in facts:
        raw = facts.get("targets")
        if type(raw) not in (list, tuple) or len(raw) > 32:
            return False
        got_list = [_positive_price(t) for t in raw]
        if any(t is None for t in got_list):
            return False
        if target_list and (len(got_list) != len(target_list)
                            or not all(
                                _close(g, w) for g, w in
                                zip(got_list, target_list))):
            return False
    return True


def _attr_dress15(obj) -> bool:
    """Encoded/authority/secret-dress attr beside the
    validated fields (round15): setattr(sig, "ZW50cnk=",
    10) / outcome.official_entry / cand.pass described a
    second trade / carried the secret downstream while
    every validated field read clean.  Plain honest extra
    attrs ride."""
    try:
        names = list(vars(obj))
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - no readable attrs
        return False
    return any(_key_dissent15(name) for name in names)


def _sound_signal(sig, max_index: int, snap=None) -> bool:
    """A signal a playbook may emit: exact side, causal index
    (never future), readable kind/score, and geometry that does
    not contradict itself (wrong-side stop / target behind /
    NaN prices are corrupt, never a trade).  Unset geometry
    (entry_ref/invalidation 0.0, no targets) stays readable —
    older producers predate those fields.

    Round7: the WHOLE ladder is ordered (rung 2 behind entry
    sailed through a first-rung-only check), the broker stop
    is side/scale-checked, score stays on the 0-100 contract,
    ATR stays on entry scale, and every attr is read twice —
    a flipping property minting the opposite trade downstream
    of the emission filter is not a signal."""
    from .signal_sanity import snapshot_signal
    if snap is None:
        snap = snapshot_signal(sig)
    if snap is None or _attr_dress15(sig):
        return False
    direction = _exact_direction(snap["direction"])
    idx = _exact_bar_index(snap["index"])
    if direction == 0 or idx is None or idx > max_index:
        return False
    kind = snap["kind"]
    if kind is not None and (not clean_text(kind)
                             or _text_dissent(kind)):
        return False
    stamp = snap.get("timestamp")
    if stamp is not None and _ss.plain_stamp(stamp) is None:
        # Evil-tz stamp (round14): utcoffset flipping per
        # read moved the signal bar between gates while
        # every geometry fact read clean.
        return False
    score = snap["score"]
    if score is not None:
        score_f = _finite_number(score)
        if score_f is None or not 0 <= score_f <= 100 \
                or 0 < score_f <= 1e-9:
            return False
    entry = snap["entry_ref"]
    stop = snap["invalidation"]
    for value in (entry, stop):
        # Exact unset only: a float subclass whose __ne__
        # answers False to 0 read as unset geometry and
        # skipped every geometry check.
        if value is not None and not (
                type(value) in _EXACT_NUMBERS
                and _finite_number(value) == 0.0) \
                and _positive_price(value) is None:
            return False
    entry_f = _positive_price(entry)
    stop_f = _positive_price(stop)
    if entry_f is not None and stop_f is not None:
        risk = (entry_f - stop_f) * direction
        # Epsilon/overflow risk is degenerate geometry: sizing
        # divides by it (signal_sanity's floor, at emission).
        # Risk beyond the entry price is off-scale geometry.
        # The hair floor is entry*1e-5 — the producer/geometry
        # floor every family already declares (auction,
        # narrative, turtle, geometry_floor) — not 5e-5: at
        # gold 2000-4200 that invented floor (0.10-0.21)
        # dead-lived honest emission whose first target /
        # invalidation legitimately sits inside it (auction
        # acceptance target 0.067 ahead; turtle FVG
        # invalidation 0.205 at entry 4210, battery91).
        # Sub-floor economics still refuse downstream at the
        # R-floor/friction gates; emission is measurement.
        if not math.isfinite(risk) or risk <= entry_f * 1e-5 \
                or risk > entry_f:
            return False
    broker_stop = snap["broker_stop"]
    if broker_stop is not None and not (
            type(broker_stop) in _EXACT_NUMBERS
            and _finite_number(broker_stop) == 0.0):
        broker_f = _positive_price(broker_stop)
        if broker_f is None or entry_f is None \
                or (entry_f - broker_f) * direction \
                <= entry_f * 1e-5 \
                or (entry_f - broker_f) * direction > entry_f:
            return False
    atr = snap["atr"]
    if atr is not None:
        atr_f = _finite_number(atr)
        if atr_f is None or atr_f < 0 \
                or (entry_f is not None and atr_f > entry_f) \
                or (entry_f is not None
                    and 0 < atr_f <= entry_f * 1e-6):
            return False
    targets = snap["targets"]
    if targets is not None:
        if type(targets) not in (list, tuple) \
                or len(targets) > 32:
            return False
        prices = [_positive_price(t) for t in targets]
        if any(t is None for t in prices):
            return False
        if prices and entry_f is None:
            return False
        if prices and entry_f is not None:
            prev = entry_f
            for price in prices:
                dist = (price - prev) * direction
                if not math.isfinite(dist) \
                        or dist <= entry_f * 1e-5 \
                        or (price - entry_f) * direction \
                        > entry_f:
                    return False
                prev = price
    # Round9: the rest of the signal surface downstream
    # reads — entry_zone (alert/zone geometry), factors
    # (journal), sweep_index (causal bar) and live_context
    # (setup facts) — was never validated at emission: a
    # reversed/huge zone, junk factors, a future sweep bar
    # and stapled live facts all minted.
    zone = snap.get("entry_zone")
    zone_unset = zone is None or (
        type(zone) in (list, tuple) and len(zone) == 2
        and all(type(z) in _EXACT_NUMBERS
                and _finite_number(z) == 0.0 for z in zone))
    if not zone_unset:
        if type(zone) not in (list, tuple) or len(zone) != 2:
            return False
        zlo = _positive_price(zone[0])
        zhi = _positive_price(zone[1])
        if zlo is None or zhi is None or zlo > zhi \
                or (entry_f is not None
                    and (zhi - zlo > entry_f
                         or zlo < 0.5 * entry_f
                         or zhi > 2.0 * entry_f)):
            # Foreign-scale zone stapled to this entry
            # (play11a), mirroring signal_sane.
            return False
    factors = snap.get("factors")
    if factors is not None and (
            type(factors) not in (list, tuple)
            or len(factors) > 32
            or not all(clean_text(f)
                       and not _text_dissent(f)
                       for f in factors)):
        return False
    sweep = snap.get("sweep_index")
    if sweep is not None:
        sweep_i = _exact_bar_index(sweep)
        if sweep_i is None or sweep_i > idx:
            return False
    live = snap.get("live_context")
    return live is None or (
        isinstance(live, dict) and _bounded_facts(live)
        and _facts_match_signal(live, snap, max_index))


def _sound_candidate(cand, playbook_name, n_bars: int) -> bool:
    """A candidate the engine may rank: this playbook's own
    (a forged/alias name routes orders and kill-switches to
    another playbook), causal signal, ordered indices, finite
    R, sound signal geometry.

    Round7: entry/exit indices are bounded by the chart (a
    future exit_index books lookahead R no bar produced),
    R/base_score stay on their contracts, the thesis/exit
    reason are journal-safe text, and declared context facts
    must not contradict the signal they describe."""
    if type(cand) is not Candidate:
        # A Candidate subclass with a flipping playbook
        # property was kept under one name and read as
        # another downstream (round8).
        return False
    if type(playbook_name) is not str \
            or type(cand.playbook) is not str \
            or cand.playbook != playbook_name:
        return False
    outcome = cand.outcome
    if outcome is None or lying_dunders(type(outcome)) \
            or _descriptor_backed(
                outcome, ("signal", "entry_index", "exit_index",
                          "r_net", "hold_bars", "exit_reason",
                          "partial_taken", "wicked_inv",
                          "ladder", "tp1_taken", "tp2_taken",
                          "tp1_price", "tp2_price", "r_gross",
                          "r_risk_usd",
                          "precharged_spread_usd")):
        return False
    from .signal_sanity import snapshot_signal
    snap = snapshot_signal(getattr(outcome, "signal", None))
    if snap is None or not _sound_signal(
            getattr(outcome, "signal", None),
            max(n_bars - 1, -1), snap=snap):
        return False
    entry_i = _exact_bar_index(getattr(outcome, "entry_index", None))
    exit_i = _exact_bar_index(getattr(outcome, "exit_index", None))
    if entry_i is None or exit_i is None \
            or entry_i < cand.signal_index or exit_i < entry_i \
            or exit_i > n_bars - 1:
        return False
    r_net = _finite_number(getattr(outcome, "r_net", None))
    if r_net is None or abs(r_net) > 50.0:
        # Booked-R cap (round14, matching simulate_exit):
        # 9999R rode ranking/sizing as a measured outcome.
        return False
    base_score = _finite_number(cand.base_score)
    if base_score is None or not 0 <= base_score <= 100:
        return False
    if _attr_dress15(cand) or _attr_dress15(outcome):
        return False
    if (not clean_text(cand.thesis, limit=10000)
            and cand.thesis != "") \
            or _text_dissent(cand.thesis):
        return False
    if "\n" in cand.thesis or "\r" in cand.thesis:
        return False
    exit_reason = getattr(outcome, "exit_reason", None)
    if exit_reason is not None and (
            not clean_text(exit_reason, limit=128)
            or _text_dissent(exit_reason)):
        return False
    hold = _exact_bar_index(getattr(outcome, "hold_bars", None))
    signal_i = _exact_bar_index(snap.get("index"))
    if hold is None or signal_i is None or hold not in (
            exit_i - entry_i, exit_i - signal_i):
        # hold_bars contradicting the outcome's own bars
        # fabricated the average-hold bookkeeping downstream
        # (round9).  Two exact producer conventions exist:
        # fill-based producers count exit-entry, while the
        # canonical harness (simulate_signal/_v2, paper parity)
        # counts exit-signal — a 72-bar timeout entered at
        # signal+1 holds 72, not 71.  Either exact count is
        # honest; any other number is forged.
        return False
    # Outcome ladder fields downstream reads (play11a):
    # exact bool flags, tp prices ahead of entry on entry
    # scale, tp2 beyond tp1.  A foreign/wrong-side tp price
    # or text flag minted beside a sound signal.
    try:
        for flag in ("partial_taken", "wicked_inv", "ladder",
                     "tp1_taken", "tp2_taken"):
            value = getattr(outcome, flag, False)
            if type(value) is not bool:
                return False
        entry_f = _positive_price(snap.get("entry_ref"))
        direction = _exact_direction(snap.get("direction"))
        prev = entry_f
        for field_name in ("tp1_price", "tp2_price"):
            value = getattr(outcome, field_name, None)
            if value is None:
                continue
            price = _positive_price(value)
            if price is None or prev is None \
                    or not entry_f * 1e-5 \
                    < (price - prev) * direction \
                    or (price - entry_f) * direction \
                    > entry_f:
                return False
            prev = price
        # Ladder twins beside the validated fields
        # (round12): tp3/exit/fill/entry prices, a second
        # direction and wrapper meta rode unvalidated on
        # the outcome downstream management reads.
        for field_name in ("tp3_price", "exit_price",
                           "fill_price", "entry_price"):
            if not hasattr(outcome, field_name):
                continue
            value = getattr(outcome, field_name)
            if value is None:
                continue
            price = _positive_price(value)
            if price is None or entry_f is None \
                    or not 0.5 * entry_f <= price \
                    <= 2.0 * entry_f:
                return False
            if field_name == "tp3_price" and not \
                    entry_f * 1e-5 < (price - prev) \
                    * direction:
                return False
            if field_name == "entry_price" and abs(
                    price - entry_f) > 1e-6 * max(
                        1.0, abs(entry_f)):
                return False
        if hasattr(outcome, "direction") and \
                _exact_direction(outcome.direction) \
                != direction:
            return False
        # Outcome dissent twins (round14): side/sl/tp/entry/
        # score/atr/index/timestamp beside the validated
        # signal described a second trade downstream
        # management reads; each must describe THIS signal.
        _twin_facts = {}
        for field_name in ("side", "dir", "direction2", "sl",
                           "tp", "entry", "stop", "target",
                           "score", "atr", "index", "timestamp"):
            if hasattr(outcome, field_name):
                _twin_facts[field_name] = getattr(
                    outcome, field_name)
        if _twin_facts and not _facts_dissent_ok(
                _twin_facts, snap, n_bars - 1):
            return False
        for field_name in ("meta", "geometry", "execution"):
            if hasattr(outcome, field_name):
                wrapper = getattr(outcome, field_name)
                if not isinstance(wrapper, dict) or not \
                        geometry_fact_twins_ok(
                            {field_name: wrapper},
                            direction=direction,
                            entry=entry_f,
                            invalidation=_positive_price(
                                snap.get("invalidation")),
                            targets=snap.get("targets")
                            if type(snap.get("targets"))
                            in (list, tuple) else None):
                    return False
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil outcome junk
        return False
    context = cand.context
    return isinstance(context, dict) \
        and _bounded_facts(context) \
        and _facts_match_signal(context, snap, n_bars - 1)


def _snapshot_candidate(cand):
    """An unaliased copy of a kept candidate: producer mutation
    after emission (direction flipped, entry rewritten, R
    inflated through the shared outcome/signal objects) must
    not rewrite the trade the filter just approved."""
    snap = copy.copy(cand)
    snap.outcome = _safe_deepcopy(cand.outcome)
    snap.context = _plain_copy(cand.context) \
        if isinstance(cand.context, dict) else {}
    snap.playbook = str.__str__(cand.playbook)
    snap.thesis = str.__str__(cand.thesis) \
        if isinstance(cand.thesis, str) else ""
    snap.base_score = float(cand.base_score)
    return snap


def _signal_identity(signal) -> str:
    from .signal_sanity import snapshot_signal
    snap = snapshot_signal(signal)
    return _identity_repr(snap) if snap is not None else ""


def _candidate_identity(cand) -> str:
    outcome = cand.outcome
    fields = tuple(
        getattr(outcome, attr, None)
        for attr in ("entry_index", "exit_index", "r_net",
                     "hold_bars", "exit_reason",
                     "partial_taken", "wicked_inv", "ladder",
                     "tp1_taken", "tp2_taken", "tp1_price",
                     "tp2_price", "r_gross", "r_risk_usd",
                     "precharged_spread_usd"))
    return _identity_repr((
        cand.playbook, cand.thesis,
        _finite_number(cand.base_score), cand.context,
        fields)) + _signal_identity(
            getattr(outcome, "signal", None))


def _identity_repr(value) -> str:
    """Stable repr of gate-read facts for snapshot identity:
    dict order and set order are not identity, every value
    is (play11a)."""
    if type(value) is dict:
        return "{" + ",".join(
            f"{k!r}:{_identity_repr(value[k])}"
            for k in sorted(value, key=repr)) + "}"
    if type(value) in (list, tuple):
        return "[" + ",".join(
            _identity_repr(v) for v in value) + "]"
    if type(value) in (set, frozenset):
        return "{" + ",".join(sorted(
            _identity_repr(v) for v in value)) + "}"
    return repr(value)


def _filter_emitted(self, out, keep, key, snapshot=None,
                    identity=None):
    """Drop junk/forged/future/duplicate emissions, journalled
    via last_error — never silently, never into the book."""
    kept, seen, dropped = [], set(), 0
    try:
        items = list(out)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil iterator is junk
        self.last_error = "dropped emission list (unreadable)"
        return []
    if len(items) > 100000:
        # A flood emission is a producer defect, not a scan:
        # validating/snapshotting it unbounded is the DoS
        # (round9).  Honest scans emit per-bar candidates.
        self.last_error = "dropped emission list (too large)"
        return []
    for item in items:
        try:
            if not keep(item):
                dropped += 1
                continue
            k = key(item)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil attrs are junk
            dropped += 1
            continue
        if k in seen:
            dropped += 1
            continue
        if snapshot:
            # A lying __deepcopy__ mints a different trade
            # than the one keep() approved; the snapshot must
            # pass the same gate under the same key and the
            # same full identity (score/kind/R/facts — the
            # dedupe key alone never named them, play11a).
            try:
                original = item
                ident = identity(original) if identity else None
                item = snapshot(item)
                # An uncopyable emission rides by reference
                # (lock-bearing outcome/signal): producer
                # mutation after emission would rewrite the
                # approved trade — aliased is dropped, never
                # kept (round10).
                aliased = item is original or (
                    getattr(item, "outcome", None) is not None
                    and getattr(item, "outcome", None)
                    is getattr(original, "outcome", None))
                if aliased or not keep(item) \
                        or key(item) != k \
                        or (identity is not None
                            and identity(item) != ident):
                    dropped += 1
                    continue
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                dropped += 1
                continue
        seen.add(k)
        kept.append(item)
    if dropped:
        self.last_error = (
            f"dropped {dropped} junk/forged/future/duplicate "
            f"emission(s)")
    return kept


def _wrap_candidates(fn):
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        # Arity/kwarg mismatch stays a TypeError (callers fall
        # back on it); exit_mode/cost kwargs reach the body.
        # Only body errors fail closed (battery12: the fixed
        # (self, ctx) wrapper broke every exit_mode playbook).
        bound = signature.bind(self, *args, **kwargs)
        if type(bound.arguments.get("ctx")) is not EngineContext:
            # A subclass with flipping df/instrument fields
            # answers the wrapper one chart and the scan
            # another (play11a); producers build the exact
            # context.
            return []
        if not _identity_ok(self):
            self.last_error = "playbook identity shadowed"
            return []
        name_before = getattr(self, "name", None)
        ctx_obj = bound.arguments["ctx"]
        df_before = ctx_obj.df
        # The scan reads a COPY of the chart: a body mutating
        # ctx.df in place (rewritten closes) or renaming the
        # instrument rewrote the validated chart for every
        # later playbook sharing this context (round8).
        # Honest scans only read; their emissions are checked
        # against the original frame below.
        ctx_snapshot = (ctx_obj.instrument, ctx_obj.years,
                        ctx_obj.start_balance, ctx_obj.states,
                        ctx_obj.trap_features,
                        ctx_obj.forecast_table)
        config_snap = _config_snapshot(self)
        vocab_snap = _vocab_snapshot()
        states_before = list(ctx_obj.states) \
            if type(ctx_obj.states) is list else None
        states_snap = _states_snapshot(ctx_obj.states)
        states_changed = False
        try:
            if type(df_before) is pd.DataFrame:
                ctx_obj.df = df_before.copy(deep=True)
            if type(ctx_obj.trap_features) is pd.DataFrame:
                ctx_obj.trap_features = \
                    ctx_obj.trap_features.copy(deep=True)
            if ctx_obj.forecast_table is not None:
                ctx_obj.forecast_table = _forecast_copy(
                    ctx_obj.forecast_table)
            try:
                out = fn(self, *args, **kwargs)
            finally:
                ctx_obj.df = df_before
                (ctx_obj.instrument, ctx_obj.years,
                 ctx_obj.start_balance, ctx_obj.states,
                 ctx_obj.trap_features,
                 ctx_obj.forecast_table) = ctx_snapshot
                if states_before is not None:
                    # Appended/replaced states are the body's
                    # rewrite of every later playbook's chart
                    # state (round10); contents restore.
                    ctx_obj.states[:] = states_before
                # In-place MarketState rewrites restore too
                # (census11a); the emission drops below.
                states_changed = \
                    _states_changed_restore(states_snap)
        except (TypeError, ValueError):
            # Caller errors (unknown exit_mode, degenerate
            # cost/reference) raise by contract — swallowing
            # them read as an honest no-signal (battery12).
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(self, config_snap)
            raise
        except (KeyboardInterrupt, GeneratorExit):
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(self, config_snap)
            raise
        except BaseException as exc:  # noqa: BLE001 - fail closed
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(self, config_snap)
            self.last_error = safe_error_text(exc)
            return []
        if _vocab_changed_restore(vocab_snap):
            self.last_error = \
                "playbook vocabulary changed in scan"
            return []
        if _config_changed_restore(self, config_snap):
            self.last_error = \
                "playbook config changed in scan"
            return []
        if states_changed:
            self.last_error = \
                "playbook states changed in scan"
            return []
        if type(out) is not list:
            # A list subclass can lie per iteration (yield the
            # checked item, then another); producers return
            # plain lists.
            self.last_error = "candidates() returned no plain list"
            return []
        if type(getattr(self, "name", None)) is not str \
                or self.name != name_before \
                or bound.arguments["ctx"].df is not df_before \
                or not _identity_ok(self):
            # Renaming itself (or swapping the chart, or
            # rewriting the measured gate/geometry) during
            # the scan executes as another playbook / on bars
            # nobody validated (census7a/9a).  Restore the
            # pinned declaration; the emission still drops.
            _restore_pin_identity(self)
            self.last_error = "playbook identity changed in scan"
            return []
        ctx = bound.arguments.get("ctx")
        try:
            n_bars = len(ctx.df)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - degenerate frame
            # df=None/junk: the body may still have emitted,
            # but no emission can be checked against a frame
            # that has no length — fail closed, never crash
            # in the wrapper after the body returned [].
            self.last_error = "degenerate ctx.df: no length"
            return []
        def _stamp_ok(cand):
            # The stamp must name the signal bar when the chart
            # carries timestamps (future/stale stamp = a
            # different signal wearing this geometry).
            try:
                stamp = getattr(cand.outcome.signal,
                                "timestamp", None)
                if stamp is None:
                    return True
                return stamp_in_frame(stamp, ctx.df)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                return False

        try:
            _closes = ctx.df["close"].to_numpy(dtype=float)
            _finite = _closes[np.isfinite(_closes)
                               & (_closes > 0)]
            scale_median = float(np.median(_finite)) \
                if len(_finite) else None
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - no scale anchor
            _closes = None
            scale_median = None

        def _scale_ok(cand):
            # Foreign-scale entry on this chart (round10);
            # unset entry geometry stays the older contract.
            # Anchor is the SIGNAL BAR's close, never the
            # whole-frame median: price moving >2x across a
            # long frame (gold 2000 -> 4300) made every
            # historical touch read foreign-scale, and the
            # median judges a bar by future closes.
            entry = _positive_price(getattr(
                cand.outcome.signal, "entry_ref", None))
            if entry is None:
                return True
            anchor = scale_median
            idx = _exact_bar_index(getattr(
                cand.outcome.signal, "index", None))
            if _closes is not None and idx is not None \
                    and 0 <= idx < len(_closes) \
                    and np.isfinite(_closes[idx]) \
                    and _closes[idx] > 0:
                anchor = float(_closes[idx])
            return anchor is not None \
                and 0.5 * anchor <= entry <= 2.0 * anchor
        return _filter_emitted(
            self, out,
            lambda c: _sound_candidate(c, self.name, n_bars)
            and _stamp_ok(c) and _scale_ok(c),
            # Distinct kind or distinct fill is a distinct
            # trade, not a duplicate vote (play11a, mirroring
            # live_signal's kind key); exact duplicates and
            # score-inflated twins still dedupe to first.
            lambda c: (c.signal_index, c.direction,
                       _positive_price(getattr(
                           c.outcome.signal, "entry_ref", None)),
                       _positive_price(getattr(
                           c.outcome.signal, "invalidation", None)),
                       _positive_price(getattr(
                           c.outcome.signal, "broker_stop", None)),
                       tuple(_positive_price(t) for t in
                             (getattr(c.outcome.signal, "targets",
                                      None) or ())),
                       getattr(c.outcome.signal, "kind", None)
                       if type(getattr(c.outcome.signal,
                                       "kind", None)) is str
                       else None,
                       c.entry_index, c.exit_index),
            snapshot=_snapshot_candidate,
            identity=_candidate_identity)
    wrapper._gs_seam_wrapped = _SEAM_WRAPPED
    return wrapper


def _wrap_live_signal(fn):
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        bound = signature.bind(self, *args, **kwargs)
        bound.apply_defaults()
        if _exact_bar_index(bound.arguments.get("t")) is None:
            return []
        states = bound.arguments.get("states")
        bound.arguments["states"] = list(states) \
            if type(states) in (list, tuple) else []
        df = bound.arguments.get("df")
        if df is not None:
            df = without_junk_aux(df)
            bound.arguments["df"] = df
        if df is not None and not sound_ohlc_frame(df):
            return []
        if not _identity_ok(self):
            self.last_error = "playbook identity shadowed"
            return []
        if df is not None and bound.arguments.get("t") >= len(df):
            # A future t mints signals from bars that do not
            # exist yet; refuse BEFORE the body scans them.
            self.last_error = "live_signal t beyond frame"
            return []
        if type(df) is pd.DataFrame:
            # Body mutations hit a copy, never the loop's
            # shared frame (round8).
            bound.arguments["df"] = df.copy(deep=True)
        name_before = getattr(self, "name", None)
        config_snap = _config_snapshot(self)
        vocab_snap = _vocab_snapshot()
        # The judged bar's shared state facts restore after
        # the body (census11a): rewriting states[t] in place
        # poisoned the next bar/playbook reading it.
        judged = bound.arguments["states"]
        t_idx = bound.arguments.get("t")
        states_snap = _states_snapshot(
            [judged[t_idx]]
            if type(t_idx) is int
            and 0 <= t_idx < len(judged) else [])
        try:
            out = fn(*bound.args, **bound.kwargs)
        except (TypeError, ValueError):
            _vocab_changed_restore(vocab_snap)
            _states_changed_restore(states_snap)
            _config_changed_restore(self, config_snap)
            raise
        except (KeyboardInterrupt, GeneratorExit):
            _vocab_changed_restore(vocab_snap)
            _states_changed_restore(states_snap)
            _config_changed_restore(self, config_snap)
            raise
        except BaseException as exc:  # noqa: BLE001 - fail closed
            _vocab_changed_restore(vocab_snap)
            _states_changed_restore(states_snap)
            _config_changed_restore(self, config_snap)
            self.last_error = safe_error_text(exc)
            return []
        if _vocab_changed_restore(vocab_snap):
            _states_changed_restore(states_snap)
            self.last_error = \
                "playbook vocabulary changed in scan"
            return []
        states_changed = _states_changed_restore(states_snap)
        if _config_changed_restore(self, config_snap):
            self.last_error = \
                "playbook config changed in scan"
            return []
        if states_changed:
            self.last_error = \
                "playbook states changed in scan"
            return []
        if type(out) is not list:
            self.last_error = "live_signal() returned no plain list"
            return []
        if getattr(self, "name", None) != name_before \
                or not _identity_ok(self):
            _restore_pin_identity(self)
            self.last_error = "playbook identity changed in scan"
            return []
        t = bound.arguments.get("t")

        def _live_ok(sig):
            if not _sound_signal(sig, t):
                return False
            if df is None:
                return True
            entry = _positive_price(
                getattr(sig, "entry_ref", None))
            if entry is not None \
                    and not frame_scale_ok(
                        entry, df,
                        index=_exact_bar_index(
                            getattr(sig, "index", None))):
                return False
            try:
                stamp = getattr(sig, "timestamp", None)
                if stamp is None:
                    return True
                return stamp_in_frame(stamp, df)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                return False
        return _filter_emitted(
            self, out,
            _live_ok,
            # Distinct target/kind is a distinct trade, not
            # a duplicate vote (round10); exact duplicates
            # still dedupe to one.
            lambda sig: (_exact_bar_index(sig.index),
                         _exact_direction(sig.direction),
                         _positive_price(
                             getattr(sig, "entry_ref", None)),
                         _positive_price(
                             getattr(sig, "invalidation", None)),
                         _positive_price(
                             getattr(sig, "broker_stop", None)),
                         tuple(_positive_price(x) for x in
                               (getattr(sig, "targets", None)
                                or ())),
                         getattr(sig, "kind", None)
                         if type(getattr(sig, "kind", None))
                         is str else None),
            snapshot=_safe_deepcopy,
            identity=_signal_identity)
    wrapper._gs_seam_wrapped = _SEAM_WRAPPED
    return wrapper


#: Identity/gate attrs a restored state may never restamp:
#: a forged persisted state renaming the playbook to qm_m5 or
#: flipping live/regime/threshold executes as another playbook
#: (or never) while the registry census stays put (round7).
_SEAM_ATTRS = ("candidates", "live_signal", "check_context",
               "check_live_signal", "export_state",
               "import_state", "evaluate", "_tactical_pattern")
_IDENTITY_ATTRS = ("name", "live", "regime_scope",
                   "session_scope", "live_threshold",
                   "requires_sweep_confirmation",
                   "requires_narrative_chain",
                   "description", "context_description",
                   "hunting_ground")


def _wrap_import_state(fn):
    @functools.wraps(fn)
    def wrapper(self, state):
        try:
            state = _plain_copy(state) \
                if isinstance(state, dict) else {}
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - duplicate keys reset
            state = {}
        if not _state_facts_ok(state):
            # Credential/unbounded/non-plain persisted facts
            # reset whole, never handed to the body (round10).
            state = {}
        config_snap = _config_snapshot(self)
        vocab_snap = _vocab_snapshot()
        identity = {}
        class_identity = {}
        for attr in _IDENTITY_ATTRS:
            try:
                identity[attr] = getattr(self, attr)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
            try:
                class_identity[attr] = getattr(type(self), attr)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        class_seams = {}
        own_seams = set()
        for seam in _SEAM_ATTRS:
            try:
                class_seams[seam] = getattr(type(self), seam)
                if seam in type(self).__dict__:
                    own_seams.add(seam)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        instance_seams = {
            seam: self.__dict__[seam] for seam in _SEAM_ATTRS
            if seam in getattr(self, "__dict__", {})}
        hunting = identity.get("hunting_ground")
        hunting_contents = None
        try:
            hunting_contents = (set(hunting.excluded),
                                dict(hunting.bonuses))
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001
            hunting_contents = None
        try:
            fn(self, state)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException as exc:  # noqa: BLE001 - corrupt state
            # A corrupt persisted state resets the machine; it
            # never bricks warm-resume startup (play3 lane).
            self.last_error = (
                "import_state reset: " + safe_error_text(exc))
            try:
                fn(self, {})
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException as reset_exc:  # noqa: BLE001
                self.last_error += (
                    "; reset also failed: "
                    + safe_error_text(reset_exc))
        for attr, value in identity.items():
            try:
                if getattr(self, attr, None) is not value:
                    setattr(self, attr, value)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        # Restamping the CLASS renames every other instance
        # too; in-place hunting mutation rewrites the shared
        # gate object identity restore cannot see (census7a).
        for attr, value in class_identity.items():
            try:
                if getattr(type(self), attr, None) is not value:
                    setattr(type(self), attr, value)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        if hunting is not None and hunting_contents is not None:
            try:
                hunting.excluded = set(hunting_contents[0])
                hunting.bonuses = dict(hunting_contents[1])
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        # Seams are identity too: a forged state restamping
        # type(self).candidates (or shadowing self.live_signal)
        # executed as another playbook while name/live read
        # clean (round8).
        for seam, value in class_seams.items():
            try:
                if getattr(type(self), seam, None) is not value:
                    if seam in own_seams:
                        setattr(type(self), seam, value)
                    elif seam in type(self).__dict__:
                        delattr(type(self), seam)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        for seam in _SEAM_ATTRS:
            try:
                if seam in instance_seams:
                    if self.__dict__.get(seam) \
                            is not instance_seams[seam]:
                        self.__dict__[seam] = instance_seams[seam]
                elif seam in self.__dict__:
                    del self.__dict__[seam]
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S110
                pass
        # Measured identity (target_r/shape/...) is not in
        # _IDENTITY_ATTRS: a state callback restamping it
        # persisted past warm resume (census9a).
        if not _identity_ok(self):
            _restore_pin_identity(self)
        _vocab_changed_restore(vocab_snap)
        _config_changed_restore(self, config_snap)
        try:
            processed = getattr(self, "_processed", -1)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil cursor
            processed = -1
        if type(processed) not in _EXACT_INTS \
                or not -1 <= int(processed) <= 10 ** 6:
            self._processed = -1
        else:
            self._processed = int(processed)
    wrapper._gs_seam_wrapped = _SEAM_WRAPPED
    return wrapper


def _wrap_frame_setter(fn):
    """set_frames/set_situation/set_*_frame: junk frames are
    absent (None), never a crash in the threading seam."""
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        # Arity/kwarg mismatch stays a TypeError: callers fall
        # back on it (owner_shape set_frames(m5, h1, h4) vs the
        # earner shape with m15_df/m1_df).  Only body errors
        # fail closed.
        signature.bind(self, *args, **kwargs)
        if not _identity_ok(self):
            # A shadow that predates the setter is not the
            # setter's doing: restoring here absolved it and
            # the next scan minted under the pinned name
            # (battery58: lying hierarchy vocabulary set
            # before set_frames traded the original shape).
            # Refuse without restoring, like the other seams;
            # only a mutation DURING the setter body (below)
            # is restored.
            self.last_error = "playbook identity shadowed"
            return None

        def clean(value, key=None):
            if type(value) is pd.DataFrame:
                # Own the threaded frame: caller mutation after
                # set_frames must not rewrite the chart a
                # playbook already validated.
                value = without_junk_aux(value)
                return value.copy(deep=True) \
                    if sound_ohlc_frame(value) else None
            if isinstance(value, dict):
                out = {}
                seen_norm = set()
                for k, v in value.items():
                    plain_k = _plain_copy(k)
                    # Duplicate/respelled frame keys ("M15"
                    # beside an EvilStr twin or "m15") collapsed
                    # last-wins: the threaded chart was chosen
                    # by insertion order (round8).
                    norm = normalize_key(plain_k) \
                        if isinstance(plain_k, str) else None
                    if plain_k in out or (
                            norm is not None
                            and norm in seen_norm):
                        raise ValueError(
                            f"duplicate frame key {plain_k!r}")
                    if norm is not None:
                        seen_norm.add(norm)
                    out[plain_k] = clean(v, plain_k)
                return out
            if type(value) in (list, tuple):
                return [clean(v) for v in value]
            if isinstance(value, str):
                plain = str.__str__(value)
                # Secret threaded fact refuses the whole
                # setter (round12 merge): scrubbing it to
                # None left a present-but-holed situation
                # snapshot downstream gates read as threaded.
                # Exception (battery78): an id/label field
                # whose readers already clean-id it
                # (situation_id, opening_type) scrubs to
                # absent — nuking the whole snapshot also
                # killed the honest zones beside it, which
                # play10b pins as surviving.
                if secret_shaped(plain):
                    if key in ("situation_id",
                               "opening_type"):
                        return None
                    raise ValueError(
                        "secret-shaped threaded fact")
                return plain
            if value is None or type(value) in _EXACT_NUMBERS \
                    or type(value) is bool:
                return value
            return None
        try:
            args = tuple(clean(a) for a in args)
            kwargs = {k: clean(v) for k, v in kwargs.items()}
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException as exc:  # noqa: BLE001 - evil container
            if "secret-shaped threaded fact" in str(exc) \
                    and "_situation" in getattr(
                        self, "__dict__", {}):
                self.__dict__["_situation"] = None
            self.last_error = safe_error_text(exc)
            return None
        config_snap = _config_snapshot(self)
        vocab_snap = _vocab_snapshot()
        try:
            out = fn(self, *args, **kwargs)
        except (KeyboardInterrupt, GeneratorExit):
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(
                self, config_snap, allow_frames=True)
            raise
        except BaseException as exc:  # noqa: BLE001 - fail closed
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(
                self, config_snap, allow_frames=True)
            self.last_error = safe_error_text(exc)
            return None
        if _vocab_changed_restore(vocab_snap):
            self.last_error = \
                "playbook vocabulary changed in setter"
            return None
        if _config_changed_restore(
                self, config_snap, allow_frames=True):
            self.last_error = \
                "playbook config changed in setter"
            return None
        if not _identity_ok(self):
            _restore_pin_identity(self)
            self.last_error = \
                "playbook identity changed in setter"
            return None
        return out
    wrapper._gs_seam_wrapped = _SEAM_WRAPPED
    return wrapper


def _wrap_check(fn):
    """check_context/check_live_signal are total: a junk or
    alias candidate/signal is refused with a reason, never a
    crash into the gate and never a pass."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        if not _identity_ok(self):
            return False, "playbook identity shadowed"
        config_snap = _config_snapshot(self)
        vocab_snap = _vocab_snapshot()
        # A check body mutating the signal/context/candidate
        # it was asked to verify approves facts it rewrote
        # itself (round10): snapshot, compare, restore.
        from .signal_sanity import snapshot_signal
        restorations = []

        def watch_signal(signal):
            snap = snapshot_signal(signal)
            if snap is None:
                return

            def restore():
                if snapshot_signal(signal) == snap:
                    return False
                for attr, want in snap.items():
                    try:
                        setattr(signal, attr, want)
                    except (KeyboardInterrupt, GeneratorExit):
                        raise
                    except BaseException:  # noqa: BLE001,S110
                        pass
                return True
            restorations.append(restore)

        def watch_dict(mapping):
            try:
                plain = _plain_copy(mapping)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                return

            def restore():
                try:
                    if _plain_copy(mapping) == plain:
                        return False
                    mapping.clear()
                    mapping.update(plain)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    return True
                return True
            restorations.append(restore)

        def watch(value):
            if type(value) is Candidate:
                fields = (value.playbook, value.base_score,
                          value.thesis)
                outcome = value.outcome
                outcome_fields = tuple(
                    getattr(outcome, attr, None)
                    for attr in ("entry_index", "exit_index",
                                 "r_net", "hold_bars",
                                 "exit_reason", "partial_taken",
                                 "wicked_inv", "ladder",
                                 "tp1_taken", "tp2_taken",
                                 "tp1_price", "tp2_price",
                                 "r_gross", "r_risk_usd",
                                 "precharged_spread_usd"))
                watch_signal(getattr(outcome, "signal", None))
                if isinstance(value.context, dict):
                    watch_dict(value.context)

                def restore_cand():
                    changed = (value.playbook, value.base_score,
                               value.thesis) != fields or tuple(
                        getattr(outcome, attr, None)
                        for attr in ("entry_index", "exit_index",
                                     "r_net", "hold_bars",
                                     "exit_reason",
                                     "partial_taken",
                                     "wicked_inv", "ladder",
                                     "tp1_taken", "tp2_taken",
                                     "tp1_price", "tp2_price",
                                     "r_gross", "r_risk_usd",
                                     "precharged_spread_usd")) \
                        != outcome_fields
                    if changed:
                        (value.playbook, value.base_score,
                         value.thesis) = fields
                        for attr, want in zip(
                                ("entry_index", "exit_index",
                                 "r_net", "hold_bars",
                                 "exit_reason", "partial_taken",
                                 "wicked_inv", "ladder",
                                 "tp1_taken", "tp2_taken",
                                 "tp1_price", "tp2_price",
                                 "r_gross", "r_risk_usd",
                                 "precharged_spread_usd"),
                                outcome_fields):
                            try:
                                setattr(outcome, attr, want)
                            except (KeyboardInterrupt,
                                    GeneratorExit):
                                raise
                            except BaseException:  # noqa: BLE001,S110
                                pass
                    return changed
                restorations.append(restore_cand)
            elif type(value) is EngineContext:
                fields = (value.df, value.instrument,
                          value.years, value.start_balance,
                          value.states, value.trap_features,
                          value.forecast_table)
                states = list(value.states) \
                    if type(value.states) is list else None
                # The body reads COPIES of chart/trap/forecast
                # (play11a): in-place rewriting of the shared
                # frame contents persisted for every later
                # playbook while identity fields read clean.
                # Copies are compared after, so approving on
                # a rewritten chart still refuses.
                df_copy = fields[0].copy(deep=True) \
                    if type(fields[0]) is pd.DataFrame \
                    else fields[0]
                trap_copy = fields[5].copy(deep=True) \
                    if type(fields[5]) is pd.DataFrame \
                    else fields[5]
                forecast_copy = _forecast_copy(fields[6]) \
                    if fields[6] is not None else None
                states_copy = list(states) \
                    if states is not None else fields[4]
                states_snap = _states_snapshot(
                    states if states is not None else [])
                value.df = df_copy
                value.trap_features = trap_copy
                value.forecast_table = forecast_copy
                value.states = states_copy

                def _frame_same(copy_frame, original):
                    if copy_frame is original:
                        return True
                    if type(copy_frame) is not pd.DataFrame \
                            or type(original) is not pd.DataFrame:
                        return False
                    try:
                        return bool(copy_frame.equals(original))
                    except (KeyboardInterrupt, GeneratorExit):
                        raise
                    except BaseException:  # noqa: BLE001
                        return False

                def restore_ctx():
                    changed = value.df is not df_copy \
                        or value.instrument != fields[1] \
                        or value.years != fields[2] \
                        or value.start_balance != fields[3] \
                        or value.states is not states_copy \
                        or value.trap_features is not trap_copy \
                        or value.forecast_table \
                        is not forecast_copy \
                        or (states is not None
                            and states_copy != states) \
                        or not _frame_same(df_copy, fields[0]) \
                        or not _frame_same(trap_copy, fields[5]) \
                        or (fields[6] is not None
                            and not _deep_equal(
                                forecast_copy, fields[6]))
                    (value.df, value.instrument,
                     value.years, value.start_balance,
                     value.states, value.trap_features,
                     value.forecast_table) = fields
                    if states is not None \
                            and type(fields[4]) is list:
                        fields[4][:] = states
                    # In-place MarketState rewrites (census11a)
                    # restore and refuse the verdict.
                    return _states_changed_restore(
                        states_snap) or changed
                restorations.append(restore_ctx)
            elif isinstance(value, dict):
                watch_dict(value)
            elif value is not None and hasattr(
                    value, "direction") and hasattr(
                    value, "entry_ref"):
                watch_signal(value)

        try:
            for value in (*args, *kwargs.values()):
                watch(value)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil facts
            for restore in restorations:
                try:
                    restore()
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001,S110
                    pass
            return False, "context check facts unreadable"

        def mutated():
            try:
                changed = _vocab_changed_restore(vocab_snap)
                changed = _config_changed_restore(
                    self, config_snap) or changed
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                changed = True
            for restore in restorations:
                try:
                    changed = restore() or changed
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    changed = True
            return changed

        try:
            out = fn(self, *args, **kwargs)
        except (KeyboardInterrupt, GeneratorExit):
            mutated()
            raise
        except BaseException as exc:  # noqa: BLE001 - fail closed
            mutated()
            return False, ("context check error: "
                           + safe_error_text(exc))
        if mutated():
            return False, "context check mutated its facts"
        if not _identity_ok(self):
            _restore_pin_identity(self)
            return False, "playbook identity changed in check"
        if type(out) is tuple and len(out) == 2 \
                and type(out[0]) is bool \
                and type(out[1]) is str \
                and (out[1] == ""
                     or clean_text(out[1], limit=1000)):
            # Exact types: a tuple subclass flips its verdict
            # between the wrapper's read and the gate's.  The
            # reason is journalled verbatim: control/newline
            # text injects fake journal lines (round8).
            return out
        return False, "context check returned no verdict"
    wrapper._gs_seam_wrapped = _SEAM_WRAPPED
    return wrapper


def _wrap_export_state(fn):
    @functools.wraps(fn)
    def wrapper(self):
        if not _identity_ok(self):
            self.last_error = "playbook identity shadowed"
            return {}
        config_snap = _config_snapshot(self)
        vocab_snap = _vocab_snapshot()
        try:
            out = fn(self)
            if _vocab_changed_restore(vocab_snap):
                self.last_error = \
                    "playbook vocabulary changed in export_state"
                return {}
            if _config_changed_restore(self, config_snap):
                self.last_error = \
                    "playbook config changed in export_state"
                return {}
            if not _identity_ok(self):
                _restore_pin_identity(self)
                self.last_error = \
                    "playbook identity changed in export_state"
                return {}
            plain = _plain_copy(out) \
                if isinstance(out, dict) else {}
            if not _state_facts_ok(plain):
                # Credential/unbounded/non-plain state is
                # never persisted (round10).
                self.last_error = \
                    "export_state returned unpersistable facts"
                return {}
            return plain
        except (KeyboardInterrupt, GeneratorExit):
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(self, config_snap)
            raise
        except BaseException as exc:  # noqa: BLE001 - fail closed
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(self, config_snap)
            self.last_error = safe_error_text(exc)
            return {}
    wrapper._gs_seam_wrapped = _SEAM_WRAPPED
    return wrapper


class Playbook(abc.ABC):
    """One entry system.  Subclasses implement :meth:`candidates`.

    REQUIRED CONTEXT (Phase 10 refinement): a real trader only trades
    a setup where it is good and sits out everywhere else.  Each
    playbook therefore declares the context its experiment report
    validated — the session/regime/HTF state and setup gates where it
    is genuinely good ("where I trade").  The confluence engine
    enforces it: a candidate firing outside its playbook's declared
    context is skipped as a ``context-violation`` and journalled as a
    SYSTEM BUG, never traded.  Backtests grade mechanical rules, not
    the trader using them — this contract is the trader's discipline.
    """

    #: machine name, used in the journal and the confluence log
    name: str = "base"
    #: human description of the setup this playbook fishes for
    description: str = ""
    #: True -> candidates may enter the live P&L book.
    #: False -> not live: scored, logged, never in live P&L.
    #: (There is NO shadow tier — owner order 2026-12-10.
    #: Every registered playbook carries live=True; a playbook
    #: is live and trading, or it is being fixed while staying
    #: live.)
    live: bool = False
    #: Regime this playbook may fire in: "trend" (D1 bias != 0),
    #: "range" (D1 flat + defined range), or "both".  Enforced by
    #: ``confluence.ConfluenceEngine.gate_paper_signal`` (paper
    #: path) — a range playbook can never fire in a TREND verdict
    #: and a trend
    #: playbook can never fire in a RANGE verdict.  Default
    #: "trend": every pre-existing playbook is a trend playbook.
    regime_scope: str = "trend"
    #: True -> this playbook fires only when the boundary machine
    #: (``live/range.py`` BoundaryTracker) has CONFIRMED a sweep on
    #: the signal's edge (wick beyond + close inside + M15 BOS
    #: reclaim + FVG).  A wick alone never arms it.  Enforced by
    #: ``confluence.ConfluenceEngine.gate_paper_signal`` (paper
    #: path) against the verdict's ``sweep_confirmed_edges``.
    #: Default False; only the
    #: range edge sweep playbook opts in.
    requires_sweep_confirmation: bool = False
    #: True -> this playbook fires only with a COMPLETE narrative
    #: chain (``live/narrative.py`` ENTRY state at the signal's
    #: direction: HTF zone -> sweep -> displacement -> CHoCH/BOS +
    #: FVG).  A single pattern alone never trades.  Enforced by
    #: ``confluence.ConfluenceEngine.gate_paper_signal`` (gate 0e,
    #: paper path) against the verdict's ``narrative`` state.
    #: Default False;
    #: only the narrative playbook opts in.
    requires_narrative_chain: bool = False
    #: minimum base_score for live-book membership (anchor: 60.0).
    live_threshold: float = 60.0
    #: Where this playbook is genuinely good, in the words of its
    #: experiment report.  :meth:`check_context` enforces the checkable
    #: part; the rest is the documented scope (market, timeframe,
    #: sessions) for anyone porting the playbook elsewhere.
    context_description: str = ""
    #: Session scope — a FIRST-CLASS playbook property.  "any" means
    #: session-agnostic (the works-always core); otherwise the single
    #: session name the playbook may fire in ("asia" | "london" |
    #: "overlap" | "newyork" | "off").  The engine never lets a
    #: session-scoped playbook fire outside its session, and its
    #: backtest is judged on its session only.
    session_scope: str = "any"
    #: The playbook's hunting ground, DERIVED FROM ITS MEASURED CONTEXT
    #: MAP (goldenswing/contextmap.py) — data, not prose.  ``excluded``
    #: cells never fire; ``bonuses`` reward proven cells.  Derived by
    #: scripts/measure_context_maps.py; the derivation rules live in
    #: contextmap.derive_hunting_ground.
    hunting_ground: HuntingGround = HuntingGround()

    def __init_subclass__(cls, **kwargs) -> None:
        """Total seams for every playbook (play3 lane): degenerate
        ctx/frames/state/config reads as absent — fail closed
        with ``last_error`` evidence, never a crash into the
        runner and never a fabricated candidate/signal.  Only
        methods defined on the subclass itself are wrapped, so
        inheritance never double-wraps."""
        super().__init_subclass__(**kwargs)
        if "candidates" in cls.__dict__:
            cls.candidates = _wrap_candidates(cls.__dict__[
                "candidates"])
        if "live_signal" in cls.__dict__:
            cls.live_signal = _wrap_live_signal(cls.__dict__[
                "live_signal"])
        if "import_state" in cls.__dict__:
            cls.import_state = _wrap_import_state(cls.__dict__[
                "import_state"])
        for check_name in ("check_context", "check_live_signal"):
            if check_name in cls.__dict__:
                setattr(cls, check_name,
                        _wrap_check(cls.__dict__[check_name]))
        if "export_state" in cls.__dict__:
            cls.export_state = _wrap_export_state(
                cls.__dict__["export_state"])
        for name, fn in list(cls.__dict__.items()):
            if name.startswith("set_") and callable(fn):
                setattr(cls, name, _wrap_frame_setter(fn))
        # Pin the declared identity/seams (census8a): later
        # class mutation is a different playbook, refused by
        # _identity_ok and by the registry.
        _PINNED_IDENTITY[cls] = _snapshot_pin(cls)

    @abc.abstractmethod
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        """Scan and simulate.  Every returned candidate is a complete,
        causal, pre-simulated trade — the engine only ranks and books."""
        raise NotImplementedError

    def describe_context(self) -> str:
        """Human-readable required context, from the experiment report."""
        return str.__str__(self.context_description) \
            if isinstance(self.context_description, str) else ""

    def check_context(self, candidate: Candidate,
                      ctx: EngineContext) -> tuple[bool, str]:
        """Is this candidate inside the playbook's declared required
        context?  Returns ``(True, "")`` or ``(False, reason)``.

        Delegates to :meth:`check_live_signal` — one gate
        implementation for the batch and live paths.  The checks must
        be INDEPENDENT re-verifications of the validated context: loose
        enough that no legitimately scanned candidate can fail them
        (the confluence canary proves this), strict enough to catch a
        scanner regression as a system bug instead of a trade.

        The live loop calls :meth:`check_live_signal` directly, which
        shares the same gates without needing a pre-simulated outcome.
        """
        try:
            if not _identity_ok(self) \
                    or type(candidate) is not Candidate \
                    or type(candidate.playbook) is not str \
                    or type(self.name) is not str \
                    or candidate.playbook != self.name \
                    or candidate.outcome is None \
                    or lying_dunders(type(candidate.outcome)) \
                    or _exact_direction(getattr(
                        getattr(candidate.outcome, "signal",
                                None),
                        "direction", None)) == 0:
                return False, "candidate is not this playbook's own"
            if type(ctx) is not EngineContext:
                return False, "no engine context"
            return self.check_live_signal(
                candidate.outcome.signal, ctx,
                candidate.context)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil candidate
            return False, "candidate is not this playbook's own"

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        """Required-context check for a live (un-simulated) signal.

        ``signal`` is the GoldenSignal-like; ``context`` carries the
        playbook-specific setup facts the batch path keeps on
        ``Candidate.context`` (may be None for playbooks whose gates
        need only the signal and chart state).  Playbooks whose batch
        :meth:`check_context` needs candidate fields override this to
        share the gate logic.
        """
        return True, ""

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental signal check at closed bar ``t`` for the live loop.

        Unlike :meth:`candidates`, this does NOT pre-simulate — the
        live executor manages the position with the playbook's exit
        policy.  ``df`` is the loop's bar frame (needed by playbooks
        whose trigger needs OHLC, e.g. resting-limit fills); playbooks
        that only need chart state ignore it.  Returns a (possibly
        empty) list of signals — most playbooks emit at most one per
        bar, but a resting-limit sleeve can fill several setups on the
        same bar.  Must be causal: only bars ``<= t`` may inform the
        result.  Default []: the playbook doesn't support live
        incremental mode yet.
        """
        return []

    def export_state(self) -> dict:
        """Working state for warm resume (pending setups, cursors).
        Default: stateless.  Playbooks with cross-bar working state
        (e.g. resting-limit orders) override both this and
        :meth:`import_state`."""
        return {}

    def import_state(self, state: dict) -> None:
        """Restore working state after a restart.  Default: no-op."""
        return

    # --------------------------------------------- trigger-aware boundary
    # Trigger direction is IMMUTABLE authority.  A playbook never
    # re-decides direction: it inherits the trigger direction and
    # validates only its own tactical pattern, location, score,
    # invalidation and costs at that direction.  A tactical pattern
    # that fires the other way is ``pattern_absent`` for this trigger
    # (the trigger did not fire that way), NEVER a
    # ``direction_mismatch`` rejection — that string must not appear
    # on this path.  TTL / invalidation / zone-exit stay with the
    # trigger; the playbook never extends them.
    def _tactical_pattern(self, bars, direction: int,
                          trigger_ctx: dict) -> dict | None:
        """Playbook-specific tactical pattern at ``direction``.

        Return a dict with at least ``score``, ``invalidation`` and
        ``costs`` when the playbook's own pattern is present at this
        direction, else None.  Default None: the base playbook has no
        tactical pattern of its own, so ``evaluate`` reports
        ``pattern_absent``.  Subclasses override this hook; they must
        NOT return a direction field that contradicts the trigger —
        ``evaluate`` treats any such result as absent.
        """
        return None

    def evaluate(self, bars, ctx) -> "PlaybookVerdict":
        """Evaluate this playbook for ONE trigger fire.

        ``bars`` is the bar frame (DataFrame or dict of frames);
        ``ctx`` is the trigger context (dict or object carrying
        ``direction`` / ``trigger_direction``, ``zone``,
        ``invalidation``, ``ttl`` / ``ttl_bars``, ``zone_exit``).
        The trigger context is deep-copied per playbook, so one
        playbook can never mutate another's snapshot.

        Total on degenerate input: a junk trigger direction is
        no direction (``pattern_absent`` — never truncated into
        a side, never a raise), and a tactical result that is
        not a dict, or carries a corrupt score / invalidation /
        costs / geometry, is ``invalid`` — never a fabricated
        ``valid`` verdict downstream sizing could trade on.
        """
        try:
            raw_name = self.name
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil name
            raw_name = None
        name = raw_name if clean_text(raw_name) \
            else type(self).__name__ \
            if clean_text(type(self).__name__) else "playbook"
        trigger_ctx = snapshot_trigger_context(ctx)
        direction = _exact_direction(trigger_ctx.get("direction"))
        if not _identity_ok(self):
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction,
                score=0.0,
                reason="invalid: playbook identity shadowed",
                trigger_context=trigger_ctx)
        # The tactical pattern reads a COPY of the bars: one
        # playbook rewriting the shared frame changed the
        # next playbook's verdict (and the caller's chart)
        # in evaluate_all (round8).  Read-only/CoW frames
        # copy cleanly; honest patterns only read.
        bars = _copy_bars(bars)
        if bars is _BARS_UNREADABLE:
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction, score=0.0,
                reason="invalid: bars unreadable",
                trigger_context=trigger_ctx)
        if direction == 0:
            return PlaybookVerdict(
                playbook=name, status="pattern_absent",
                direction=0, score=0.0,
                reason="pattern_absent: no trigger direction",
                trigger_context=trigger_ctx)
        config_snap = _config_snapshot(self)
        vocab_snap = _vocab_snapshot()
        try:
            found = self._tactical_pattern(
                bars, direction, copy.deepcopy(trigger_ctx))
        except (KeyboardInterrupt, GeneratorExit):
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(self, config_snap)
            raise
        except BaseException as exc:  # noqa: BLE001 - never breaks trigger
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(self, config_snap)
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction, score=0.0,
                reason="invalid: tactical pattern error: "
                + safe_error_text(exc),
                trigger_context=trigger_ctx)
        if _vocab_changed_restore(vocab_snap) or \
                _config_changed_restore(self, config_snap):
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction, score=0.0,
                reason="invalid: config changed in evaluation",
                trigger_context=trigger_ctx)
        if getattr(self, "name", None) != name \
                or not _identity_ok(self):
            # Tactical callback rewrote the measured identity
            # mid-evaluation (census9a): verdict minted under
            # it is invalid; declaration restored.
            _restore_pin_identity(self)
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction, score=0.0,
                reason="invalid: identity changed in evaluation",
                trigger_context=trigger_ctx)
        if not found:
            return PlaybookVerdict(
                playbook=name, status="pattern_absent",
                direction=direction, score=0.0,
                reason="pattern_absent",
                trigger_context=trigger_ctx)
        if isinstance(found, dict):
            # Plain facts: a dict/str/float subclass lies per
            # read, and the verdict must not alias the tactical
            # result the caller can still mutate.  Duplicate /
            # respelled known keys are contradictory facts.
            if len(found) > 64 or not facts_keys_ok(
                    found, ("direction", "score", "invalidation",
                            "costs", "entry", "stop", "target",
                            "pattern", "reason", "location")):
                found = None
            else:
                try:
                    found = _plain_copy(found)
                except (KeyboardInterrupt, GeneratorExit):
                    raise
                except BaseException:  # noqa: BLE001
                    found = None
        if isinstance(found, dict) and not \
                geometry_fact_twins_ok(
                    found, direction=direction,
                    entry=_positive_price(found.get("entry")),
                    invalidation=_positive_price(
                        found.get("invalidation")),
                    target=_positive_price(
                        found.get("target"))):
            found = None
        if not isinstance(found, dict):
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction, score=0.0,
                reason="invalid: tactical pattern is not a dict",
                trigger_context=trigger_ctx)
        # A tactical result pointing the other way (or nowhere
        # readable) is absent for this trigger, never a
        # direction_mismatch rejection.
        if "direction" in found and _exact_direction(
                found.get("direction")) != direction:
            return PlaybookVerdict(
                playbook=name, status="pattern_absent",
                direction=direction, score=0.0,
                reason="pattern_absent: tactical pattern not at trigger direction",
                trigger_context=trigger_ctx)
        score = _finite_number(found.get("score", 0.0))
        invalidation = _positive_price(found.get("invalidation"))
        costs = found.get("costs")
        if isinstance(costs, dict):
            # A huge cost overflows every ranking sum (round7);
            # empty costs stay the pinned readable shape.
            costs_ok = len(costs) <= 64 and all(
                clean_text(k)
                and (_finite_number(v) is not None
                     and 0 <= _finite_number(v) <= 1e6)
                for k, v in costs.items()) and sum(
                _finite_number(v) for v in costs.values()) <= 1e6
        else:
            cost_value = _finite_number(costs)
            costs_ok = cost_value is not None \
                and 0 <= cost_value <= 1e6
        entry = found.get("entry")
        stop = found.get("stop")
        target = found.get("target")
        geometry_ok = True
        for value in (entry, stop, target):
            if value is not None and _positive_price(value) is None:
                geometry_ok = False
        if entry is None and (stop is not None
                              or target is not None):
            # A stop/target with no entry has no verifiable
            # side (round8).
            geometry_ok = False
        if geometry_ok and entry is not None:
            entry_f = _positive_price(entry)
            # Invalidation/stop sit on the loss side, target ahead:
            # a wrong-side level is corrupt geometry, not a trade.
            # Epsilon/off-scale geometry is degenerate, the
            # same floor signal_sanity applies (round7).
            if invalidation is not None and not (
                    entry_f * 1e-5
                    < (entry_f - invalidation) * direction
                    <= entry_f):
                geometry_ok = False
            if stop is not None and not (
                    entry_f * 1e-5
                    < (entry_f - _positive_price(stop)) * direction
                    <= entry_f):
                geometry_ok = False
            if target is not None and not (
                    entry_f * 1e-5
                    < (_positive_price(target) - entry_f)
                    * direction <= entry_f):
                geometry_ok = False
        location_ok, location = _bounded_plain(
            found.get("location"))
        if score is None or not 0 <= score <= 100 \
                or invalidation is None \
                or not costs_ok or not geometry_ok \
                or not location_ok:
            # Scores live on the 0-100 contract (registry gate
            # attrs); a 1e308 score overflows every ranking sum.
            return PlaybookVerdict(
                playbook=name, status="invalid",
                direction=direction,
                score=score if score is not None
                and 0 <= score <= 100 else 0.0,
                reason="invalid: corrupt score, invalidation, "
                       "costs or geometry",
                trigger_context=trigger_ctx)
        pattern = found.get("pattern", name)
        reason = found.get("reason", "valid")
        return PlaybookVerdict(
            playbook=name, status="valid",
            direction=direction, score=score,
            invalidation=invalidation,
            costs=_plain_copy(costs),
            entry=_positive_price(entry),
            stop=_positive_price(stop),
            target=_positive_price(target),
            pattern=pattern if clean_text(pattern) else name,
            location=location,
            reason=reason if clean_text(reason, limit=1000)
            else "valid",
            trigger_context=trigger_ctx)

@dataclass(frozen=True)
class PlaybookVerdict:
    """Result of :meth:`Playbook.evaluate` for one trigger fire.

    ``status`` is ``pattern_absent`` (normal — most triggers have no
    pattern for this playbook), ``valid`` or ``invalid``.  There is
    no ``direction_mismatch`` status on this path by design.
    ``direction`` is always the trigger direction, never re-decided.
    """

    playbook: str
    status: str = "pattern_absent"
    direction: int = 0
    score: float = 0.0
    invalidation: object = None
    costs: object = None
    entry: object = None
    stop: object = None
    target: object = None
    pattern: str = ""
    location: object = None
    reason: str = "pattern_absent"
    trigger_context: dict = field(default_factory=dict)


def _safe_deepcopy(value):
    """Deep-copy, falling back per-value: an uncopyable field
    (a lock, a live handle) rides by reference instead of
    killing the trigger evaluation for every playbook."""
    try:
        return copy.deepcopy(value)
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - uncopyable, keep reference
        if isinstance(value, dict):
            return {k: _safe_deepcopy(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            copied = [_safe_deepcopy(v) for v in value]
            return copied if isinstance(value, list) else tuple(copied)
        return value


_TRIGGER_KNOWN_KEYS = (
    "direction", "trigger_direction", "zone", "invalidation",
    "ttl", "ttl_bars", "zone_exit", "timestamp", "bar_index",
    "session", "killzone", "amd_phase", "trigger_tf",
    "zone_tf", "bias_tf", "entry", "stop", "target", "kind",
    "playbook")
_TRIGGER_TEXT_KEYS = ("session", "killzone", "amd_phase",
                      "trigger_tf", "zone_tf", "bias_tf",
                      "kind", "playbook")
_BARS_UNREADABLE = object()


def _bounded_plain(value, _budget=None, _depth=0):
    """(ok, plain copy) for fact data with a hard budget:
    depth, node count, container/string size.  A megabyte
    note or a 5000-deep nest is not a trigger fact; it is
    dropped whole rather than copied into every playbook's
    snapshot (round9).  Exact scalars and datetimes ride;
    subclasses plainify; anything else is not plain data."""
    if _budget is None:
        _budget = [512]
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 8:
        return False, None
    if value is None or type(value) is bool:
        return True, value
    if isinstance(value, datetime.datetime):
        # Exact stamp or Timestamp only, rebuilt plain: a
        # datetime subclass answers comparisons per read.
        if type(value) not in (datetime.datetime,
                               pd.Timestamp):
            return False, None
        plain_stamp = _ss.plain_stamp(value)
        return plain_stamp is not None, plain_stamp
    if isinstance(value, str):
        plain = str.__str__(value)
        return (len(plain) <= 1000
                and not secret_shaped(plain)
                and not _text_dissent(plain)
                and format_text_ok(plain)
                and not duplicate_json_keys(plain)
                and not _CONTROL_RE.search(plain)), plain
    if isinstance(value, bool):
        return True, bool(value)
    if isinstance(value, int):
        plain = int.__int__(value)
        return abs(plain) <= 10 ** 18, plain
    if isinstance(value, float):
        plain = float.__float__(value)
        return math.isfinite(plain), plain
    if type(value) in _EXACT_NUMBERS:
        plain = _finite_number(value)
        return plain is not None, plain
    if isinstance(value, dict):
        if len(value) > 256:
            return False, None
        out = {}
        for k, v in value.items():
            if type(k) is not str or not clean_text(k) \
                    or secret_fact_key(k) \
                    or _key_dissent15(k):
                return False, None
            ok, plain_v = _bounded_plain(
                v, _budget, _depth + 1)
            if not ok or k in out:
                return False, None
            out[k] = plain_v
        return True, out
    if isinstance(value, (list, tuple)):
        if len(value) > 256:
            return False, None
        items = []
        for v in value:
            ok, plain_v = _bounded_plain(
                v, _budget, _depth + 1)
            if not ok:
                return False, None
            items.append(plain_v)
        return True, items if isinstance(value, list) \
            else tuple(items)
    if isinstance(value, (set, frozenset)):
        if len(value) > 256:
            return False, None
        items = []
        for v in value:
            ok, plain_v = _bounded_plain(
                v, _budget, _depth + 1)
            if not ok:
                return False, None
            items.append(plain_v)
        try:
            return True, set(items)
        except TypeError:
            return False, None
    return False, None


def _copy_bars(bars):
    """An unaliased plain copy of the bars a tactical
    pattern may read (round9): DataFrame subclasses and
    dict/list containers aliased the caller's chart, so one
    playbook's mutation rewrote the next playbook's bars.
    Respelled duplicate frame keys are two charts claiming
    one slot — unreadable, never last-wins."""
    try:
        if isinstance(bars, pd.DataFrame):
            return pd.DataFrame(bars).copy(deep=True)
        if isinstance(bars, dict):
            if len(bars) > 64:
                return _BARS_UNREADABLE
            out, seen = {}, set()
            for k, v in bars.items():
                if type(k) is not str or not clean_text(k) \
                    or secret_fact_key(k) \
                    or _key_dissent15(k):
                    return _BARS_UNREADABLE
                norm = normalize_key(k)
                if norm in seen:
                    return _BARS_UNREADABLE
                seen.add(norm)
                copied = _copy_bars(v)
                if copied is _BARS_UNREADABLE:
                    return _BARS_UNREADABLE
                out[k] = copied
            return out
        if isinstance(bars, (list, tuple)):
            if len(bars) > 256:
                return _BARS_UNREADABLE
            items = [_copy_bars(v) for v in bars]
            if any(v is _BARS_UNREADABLE for v in items):
                return _BARS_UNREADABLE
            return items if isinstance(bars, list) \
                else tuple(items)
        ok, plain = _bounded_plain(bars)
        return plain if ok else _BARS_UNREADABLE
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil bars absent
        return _BARS_UNREADABLE


def _trigger_zone(value):
    """(bottom, top) plain floats or None: a pair, or a
    bottom/top (low/high) dict.  Inverted/NaN/junk zones
    are absent, never a validity window."""
    pair = None
    if type(value) in (list, tuple) and len(value) == 2:
        pair = (value[0], value[1])
    elif type(value) is dict:
        if set(value) == {"bottom", "top"}:
            pair = (value["bottom"], value["top"])
        elif set(value) == {"low", "high"}:
            pair = (value["low"], value["high"])
    if pair is None:
        return None
    lo = _positive_price(pair[0])
    hi = _positive_price(pair[1])
    if lo is None or hi is None or lo > hi or hi - lo > hi:
        return None
    return lo, hi


def _sanitize_trigger_facts(out: dict) -> dict:
    """Drop junk trigger facts, keep honest ones plain
    (round9): geometry on the wrong side of the entry, a
    string clock, a junk session label or an unbounded
    unknown fact must not ride into every playbook as if
    the trigger declared it.  Direction/ttl are already
    normalised by the caller."""
    direction = out.get("direction", 0)
    clean = {"direction": direction}
    entry = _positive_price(out.get("entry")) \
        if "entry" in out else None
    if entry is not None:
        clean["entry"] = entry
    for key in ("invalidation", "stop", "target"):
        if key not in out:
            continue
        price = _positive_price(out[key])
        if price is None:
            continue
        if entry is not None and direction:
            dist = (entry - price) * direction \
                if key != "target" else (price - entry) \
                * direction
            if not entry * 1e-5 < dist <= entry:
                continue
        clean[key] = price
    if "zone" in out:
        zone = _trigger_zone(out["zone"])
        if zone is not None and (entry is None or (
                entry * 0.5 <= zone[0]
                and zone[1] <= entry * 2)):
            clean["zone"] = list(zone) \
                if type(out["zone"]) is list else zone
        elif type(out["zone"]) is dict and not (
                {"bottom", "top", "low", "high"}
                & set(out["zone"])):
            # Producer-defined zone dict (pinned shape):
            # bounded plain evidence, not a price window
            # this organ may reinterpret.
            ok, plain = _bounded_plain(out["zone"])
            if ok:
                clean["zone"] = plain
    if "ttl_bars" in out:
        ttl = out["ttl_bars"]
        if type(ttl) is int and 0 <= ttl <= 10 ** 6:
            clean["ttl_bars"] = ttl
    if "bar_index" in out:
        idx = _exact_bar_index(out["bar_index"])
        if idx is not None:
            clean["bar_index"] = idx
    if "timestamp" in out:
        ok, stamp = _bounded_plain(out["timestamp"])
        if ok and isinstance(stamp, datetime.datetime):
            clean["timestamp"] = stamp
    for key in _TRIGGER_TEXT_KEYS:
        if key in out and clean_text(out[key]) \
                and not _text_dissent(out[key]):
            clean[key] = out[key]
    if "zone_exit" in out:
        value = out["zone_exit"]
        if type(value) is bool or (clean_text(value)
                                   and not _text_dissent(value)):
            clean["zone_exit"] = value
    for key, value in out.items():
        if key in _TRIGGER_KNOWN_KEYS or len(clean) >= 64:
            continue
        if type(key) is not str or not clean_text(key) \
                or secret_fact_key(key) \
                or _key_dissent15(key):
            continue
        # Synonym/wrapper geometry twins are dropped, never
        # carried as declared facts (round12): side=-1 or
        # meta={direction:-1} beside the exact direction
        # described the opposite trade to the next reader.
        _norm = normalize_key(key)
        if _norm in _ss._GEOMETRY_SYNONYMS \
                or _norm in _ss._WRAPPER_KEYS:
            continue
        ok, plain = _bounded_plain(value)
        if ok:
            clean[key] = plain
    return clean


def snapshot_trigger_context(ctx) -> dict:
    """Plain, bounded, sanitised trigger snapshot so one
    playbook cannot mutate another's, and junk facts never
    ride as declared (round9).  Accepts a dict or an object
    with attributes.  Direction is exactly +1/-1, else 0 —
    never truncated into a side; respelled twins of ANY
    known fact (``Zone`` beside ``zone``) are contradictory
    facts: no direction.  Unknown facts survive only as
    bounded plain data."""
    if ctx is None:
        return {"direction": 0}
    if isinstance(ctx, dict):
        if not facts_keys_ok(ctx, _TRIGGER_KNOWN_KEYS):
            return {"direction": 0}
        raw = {}
        try:
            items = list(ctx.items())
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil dict absent
            return {"direction": 0}
        if len(items) > 256:
            return {"direction": 0}
        for key, value in items:
            if type(key) is not str:
                continue
            plain_key = str.__str__(key)
            if plain_key in raw:
                return {"direction": 0}
            # Known geometry/zone facts are validated by the
            # sanitizer from their raw shape; everything
            # else must already be bounded plain data.
            if plain_key in ("zone", "entry", "stop",
                             "target", "invalidation"):
                raw[plain_key] = value
                continue
            ok, plain = _bounded_plain(value)
            if ok:
                raw[plain_key] = plain
            elif plain_key in ("direction",
                               "trigger_direction",
                               "ttl", "ttl_bars"):
                # Keep the raw dress (battery53): a Decimal
                # ttl dropped here left its ttl_bars twin
                # standing as an honest window — the twin
                # check below must see it to poison both.
                raw[plain_key] = value
    else:
        raw = {}
        for key in _TRIGGER_KNOWN_KEYS:
            try:
                value = getattr(ctx, key)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001,S112 - absent
                continue
            if key in ("zone", "entry", "stop", "target",
                       "invalidation", "direction",
                       "trigger_direction", "ttl", "ttl_bars"):
                raw[key] = value
                continue
            ok, plain = _bounded_plain(value)
            if ok:
                raw[key] = plain
        # EngineContext-style objects carry no trigger fields; the
        # caller passes the trigger dict separately in that case.
    out = raw
    if "direction" in out and "trigger_direction" in out:
        # Two direction truths: a downstream reader of the
        # twin routes the opposite trade (census7a).
        if _exact_direction(out["direction"]) != \
                _exact_direction(out["trigger_direction"]) \
                or _exact_direction(out["direction"]) == 0:
            out["direction"] = 0
        del out["trigger_direction"]
    elif "trigger_direction" in out:
        out["direction"] = out.pop("trigger_direction")
    out["direction"] = _exact_direction(out.get("direction"))
    ttl_values = [out[k] for k in ("ttl_bars", "ttl") if k in out]
    if ttl_values:
        # Decimal/Fraction/text TTL dress and twin disagreement
        # are not a validity window; neither survives.
        if len(set(map(repr, ttl_values))) != 1 or any(
                type(v) not in _EXACT_INTS
                or not 0 <= int(v) <= 10 ** 6
                for v in ttl_values):
            out.pop("ttl_bars", None)
            out.pop("ttl", None)
        else:
            out["ttl_bars"] = int(ttl_values[0])
            out.pop("ttl", None)
    return _sanitize_trigger_facts(out)


def _sound_verdict(verdict, name, trigger_direction: int) -> bool:
    """A verdict the desk may rank: exact identity/status, the
    TRIGGER direction (never re-decided), score on the 0-100
    contract, and — when valid — a real invalidation and
    geometry that does not contradict itself.  A forged
    ``valid`` verdict pointing the other way with a NaN score
    sailed through evaluate_all before this check."""
    if type(verdict) is not PlaybookVerdict:
        # A verdict subclass with flipping status/direction
        # properties was ranked as one trade and read as
        # another (round8).
        return False
    if not clean_text(verdict.playbook) \
            or not clean_text(name) \
            or verdict.playbook != name \
            or type(verdict.status) is not str \
            or verdict.status not in (
                "pattern_absent", "valid", "invalid") \
            or type(verdict.direction) is not int \
            or verdict.direction != trigger_direction \
            or not clean_text(verdict.reason, limit=1000) \
            or _text_dissent(verdict.reason) \
            or not (verdict.pattern == ""
                    or (clean_text(verdict.pattern)
                        and not _text_dissent(verdict.pattern))) \
            or _attr_dress15(verdict) \
            or type(verdict.trigger_context) is not dict:
        # Every status is journalled: a forged invalid /
        # pattern_absent verdict with newline reason/pattern
        # injected fake journal lines (round9).
        return False
    score = _finite_number(verdict.score)
    if score is None or not 0 <= score <= 100:
        return False
    # The verdict's trigger facts must be a snapshot the
    # trigger organ itself would mint: junk ttl/zone facts
    # riding a forged verdict are not declared facts.
    _ctx_snap = snapshot_trigger_context(
        verdict.trigger_context)
    if "direction" not in verdict.trigger_context:
        _ctx_snap.pop("direction", None)
    if _ctx_snap != verdict.trigger_context:
        return False
    if not _bounded_plain(verdict.location)[0]:
        return False
    if verdict.status != "valid":
        # Non-valid verdicts carry no trade geometry/costs
        # a downstream reader could rank by mistake.
        return verdict.invalidation is None \
            and verdict.entry is None \
            and verdict.stop is None \
            and verdict.target is None \
            and (verdict.costs is None
                 or _finite_number(verdict.costs) == 0.0
                 or verdict.costs == {})
    
    invalidation = _positive_price(verdict.invalidation)
    if invalidation is None or trigger_direction == 0:
        return False
    costs = verdict.costs
    if isinstance(costs, dict):
        if len(costs) > 64 or not all(
                clean_text(k) and not _key_dissent15(k)
                and _finite_number(v) is not None
                and 0 <= _finite_number(v) <= 1e6
                for k, v in costs.items()) or sum(
                _finite_number(v)
                for v in costs.values()) > 1e6:
            return False
    else:
        cost = _finite_number(costs)
        if cost is None or not 0 <= cost <= 1e6:
            return False
    ctx_direction = verdict.trigger_context.get("direction")
    if ctx_direction is not None and _exact_direction(
            ctx_direction) != trigger_direction:
        return False
    entry = _positive_price(verdict.entry)
    if verdict.entry is None and (verdict.stop is not None
                                  or verdict.target is not None):
        return False
    for value in (verdict.entry, verdict.stop, verdict.target):
        if value is not None and _positive_price(value) is None:
            return False
    if entry is not None:
        if not entry * 1e-5 < (entry - invalidation) \
                * trigger_direction <= entry:
            return False
        stop = _positive_price(verdict.stop)
        if stop is not None and not entry * 1e-5 < (
                entry - stop) * trigger_direction <= entry:
            return False
        target = _positive_price(verdict.target)
        if target is not None and not entry * 1e-5 < (
                target - entry) * trigger_direction <= entry:
            return False
    return True


def evaluate_all_playbooks(playbooks, bars, ctx) -> list[PlaybookVerdict]:
    """Evaluate EVERY playbook exactly once per trigger fire.

    Each playbook gets its own deep-copied trigger snapshot, so
    evaluation order cannot leak state between playbooks.  A
    playbook that raises — or is not a playbook at all — is
    reported ``invalid``, never allowed to abort the remaining
    playbooks.  A junk roster (None / text / a dict) evaluates
    nobody rather than iterating its characters/keys as
    playbooks.
    """
    if playbooks is None or isinstance(
            playbooks, (str, bytes, dict)):
        return []
    try:
        roster = []
        for pb in playbooks:
            roster.append(pb)
            if len(roster) > 1000:
                # A roster past any registry census is a
                # junk/DoS roster: nobody votes (round9).
                return []
    except (KeyboardInterrupt, GeneratorExit):
        raise
    except BaseException:  # noqa: BLE001 - evil roster iterates nobody
        return []
    trigger_direction = _exact_direction(
        snapshot_trigger_context(ctx).get("direction"))
    verdicts: list[PlaybookVerdict] = []
    seen_ids: set = set()
    seen_names: set = set()
    for pb in roster:
        # One playbook, one vote: the same instance listed
        # twice — or two instances of one named playbook —
        # double-counts its vote in every ranking sum.
        try:
            name = getattr(pb, "name", None)
        except (KeyboardInterrupt, GeneratorExit):
            raise
        except BaseException:  # noqa: BLE001 - evil name absent
            name = None
        # A junk-text name is no identity: it is journalled
        # verbatim downstream (round9).
        name = name if clean_text(name) \
            and not _text_dissent(name) else None
        attribution = name or (
            type(pb).__name__
            if clean_text(type(pb).__name__) else "playbook")
        # Respelled twins ("qm_m5 ", "QM_M5", homoglyph) are
        # the same playbook voting twice (round7).  An unnamed
        # but evaluable instance casts no vote — each is
        # reported invalid (census7a: two unnamed fakes
        # claiming a registered verdict are two roster
        # defects, not one silently swallowed).  A junk
        # non-playbook object (no evaluate at all) is not a
        # roster member: repeated junk dedupes to one invalid
        # note (play9c).  The same instance twice is still
        # one playbook, evaluated exactly once.
        if name:
            norm_name = normalize_key(name)
        else:
            try:
                evaluable = callable(getattr(pb, "evaluate", None))
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001 - evil attr absent
                evaluable = False
            norm_name = "" if evaluable else normalize_key(
                attribution)
        if id(pb) in seen_ids or (
                norm_name and norm_name in seen_names):
            continue
        seen_ids.add(id(pb))
        if norm_name:
            seen_names.add(norm_name)
        if name is None:
            verdicts.append(PlaybookVerdict(
                playbook=attribution, status="invalid",
                direction=trigger_direction, score=0.0,
                reason="invalid: playbook has no exact name",
                trigger_context=snapshot_trigger_context(ctx)))
            continue
        config_snap = _config_snapshot(pb)
        vocab_snap = _vocab_snapshot()
        try:
            # Each playbook gets its OWN snapshot: mutating
            # the shared ctx flipped the next playbook's
            # trigger direction (census7a).
            verdict = pb.evaluate(
                bars, snapshot_trigger_context(ctx))
            if _vocab_changed_restore(vocab_snap):
                raise ValueError(
                    "vocabulary changed in evaluation")
            if _config_changed_restore(pb, config_snap):
                raise ValueError("config changed in evaluation")
            if getattr(pb, "name", None) != name or (
                    isinstance(pb, Playbook)
                    and not _identity_ok(pb)):
                if isinstance(pb, Playbook):
                    _restore_pin_identity(pb)
                raise ValueError("identity changed in evaluation")
            if not _sound_verdict(verdict, name,
                                  trigger_direction):
                raise ValueError(
                    f"evaluate returned no verdict: {verdict!r}")
            # Snapshot: the verdict's mutable context/costs
            # must not be rewritten after the desk ranked it.
            snap = copy.copy(verdict)
            try:
                # Plain scalars too: a numpy/subclass field
                # read differently after ranking (round9).
                for field_name, plain in (
                        ("playbook", str.__str__(
                            verdict.playbook)),
                        ("status", str.__str__(verdict.status)),
                        ("direction", int(verdict.direction)),
                        ("score", float(
                            _finite_number(verdict.score))),
                        ("invalidation", _positive_price(
                            verdict.invalidation)),
                        ("entry", _positive_price(
                            verdict.entry)),
                        ("stop", _positive_price(verdict.stop)),
                        ("target", _positive_price(
                            verdict.target)),
                        ("pattern", str.__str__(
                            verdict.pattern)),
                        ("reason", str.__str__(verdict.reason)),
                        ("trigger_context",
                         snapshot_trigger_context(
                             verdict.trigger_context)),
                        ("costs", _bounded_plain(
                            verdict.costs)[1]),
                        ("location", _bounded_plain(
                            verdict.location)[1])):
                    object.__setattr__(snap, field_name, plain)
            except (KeyboardInterrupt, GeneratorExit):
                raise
            except BaseException:  # noqa: BLE001
                raise ValueError(
                    "verdict facts unreadable") from None
            verdicts.append(snap)
        except (KeyboardInterrupt, GeneratorExit):
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(pb, config_snap)
            raise
        except BaseException as exc:  # noqa: BLE001 - one bad playbook
            _vocab_changed_restore(vocab_snap)
            _config_changed_restore(pb, config_snap)
            # The reason is journalled verbatim: an exception
            # string carrying newlines/control chars injects
            # fake journal lines (round8); credential-shaped
            # messages redact whole (round10).
            detail = safe_error_text(exc)
            verdicts.append(PlaybookVerdict(
                playbook=attribution,
                status="invalid", direction=_exact_direction(
                    snapshot_trigger_context(ctx).get("direction")),
                score=0.0,
                reason=f"invalid: evaluate error: {detail}",
                trigger_context=snapshot_trigger_context(ctx)))
    return verdicts
