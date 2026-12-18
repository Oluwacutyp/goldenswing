"""Startup preflight: every live defect class fixed this month,
checked for real at engine start, reported on Telegram.

Owner order 2026-12-12 (live-readiness lane): market reopens
Monday; the engine must prove itself at startup instead of the
owner discovering a silent starvation/halt/mirror bug from a
screenshot.  Each check reads the REAL startup state (stack
frames, warm report, risk guards, sender config, command
registry, autostart journal) — nothing here is a hardcoded
"ok".  A check that cannot run says so (WARN), never passes
silently.

Verdict-first render: one headline, counts, then only the
rows with something to say (WARN/FAIL).  PASS rows collapse
into the count.

Degenerate snapshot values are absent/unreadable, never
evidence: NaN/inf/negative bar counts, "false" flags, NaN
registry counts and NaN equity all read PASS before the
2026-12-13 preflight audit — a green headline fabricated
from corrupt reads is worse than no preflight at all.
"""
from __future__ import annotations

import html
import math
import re
import types
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""


def _exact_int(value) -> int | None:
    """A count as written: int (never bool), or an integral
    finite float.  Strings/NaN/inf/fractions are unreadable."""
    # Exact types only: an int/float subclass can lie in its
    # comparisons (EvilInt(-5) read as a sane bar count, c5b).
    if type(value) is int:
        return value
    if type(value) is float and math.isfinite(value) \
            and value.is_integer():
        return int(value)
    return None


def _finite(value) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        v = float(value)
    except (OverflowError, ValueError):
        return None  # 10**400 equity crashed the check (config4b)
    return v if math.isfinite(v) else None


def _count_text(value) -> str:
    """A count for display, bounded: formatting 10**5000 raised
    past Python's int-string limit and the check read "broke"."""
    return str(value) if -10**12 < value < 10**12 else "huge"


def _flag(value) -> bool | None:
    """Exactly True/False; "false"/1/None are unknown, and an
    unknown flag is never read in the passing direction."""
    return value if isinstance(value, bool) else None


_BUILTIN_ITERS = (type(iter([])), type(iter(())), type(iter(set())),
                  type(iter(frozenset())), type(iter({})),
                  type(iter(range(0))))


def _materialize(value, cap: int = 10000) -> list | None:
    """List/tuple/set/generator -> list, capped.  A generator
    snapshot field read as unreadable (FAIL/WARN) or, in render,
    as "no checks ran" — iterable input is real input.  Strings
    and dicts are not sequences here."""
    if type(value) in (str, bytes, dict):
        return None
    try:
        # Exact containers only: a list subclass can iterate
        # forged items over its stored ones (c5b).  Builtin
        # iterators and generators stay readable input.
        if type(value) in (list, tuple, set, frozenset):
            items = list(value)
            return items if len(items) <= cap else None
        if type(value) in _BUILTIN_ITERS \
                or isinstance(value, types.GeneratorType):
            items = []
            for item in value:
                items.append(item)
                if len(items) > cap:
                    return None
            return items
    except (Exception, SystemExit):  # noqa: BLE001 — a raising
        return None     # generator is unreadable, never a crash;
        # KeyboardInterrupt still propagates (risk9c)
    return None


def _str_list(value) -> list[str] | None:
    """A list of names.  A bare string is ONE name (never
    iterated by character); junk elements make it unreadable."""
    if type(value) is str:
        return [value] if value else []
    items = _materialize(value)
    if items is not None and all(type(v) is str for v in items):
        return items
    return None


# Cyrillic/Greek lookalikes fold to the Latin letter they mimic:
# "рb1" beside "pb1" is one playbook counted twice, and
# "watchdog dеad" is a death line respelled past the scan (c5b).
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x", "Α": "A", "Β": "B", "Ε": "E",
    "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O",
    "Ρ": "P", "Τ": "T", "Χ": "X", "Ζ": "Z",
    "ӏ": "l", "Ӏ": "I",
    # Small caps: "ᴅᴇᴀᴅ" is a death line respelled (modes6c).
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f",
    "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l",
    "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s",
    "ᴛ": "t", "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})
_INVISIBLE = re.compile(
    "[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


_UNICODE_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _decode_text(text: str) -> str:
    """Percent/entity/unicode-escape dress decoded (risk9c):
    "h%61lted", "&#104;alted" and double-encoded "%2568alted"
    are the halt word wearing an encoding, never a new field.
    Bounded rounds; a bare "%" in "14.96%" is untouched."""
    from urllib.parse import unquote
    out = text
    for _ in range(3):
        decoded = html.unescape(unquote(out))
        decoded = _UNICODE_ESCAPE_RE.sub(
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == out:
            break
        out = decoded
    return out


_LEET = str.maketrans({"4": "a", "3": "e", "5": "s", "7": "t",
                       "@": "a", "$": "s", "0": "o"})


def _leet_variants(text: str) -> list:
    """Leet-folded variants (risk9c): "h41t"/"5topped" are
    halt/stopped; digit 1 is l or i ("d1sabled"), so both
    readings are checked, never guessed."""
    base = text.translate(_LEET)
    return list(dict.fromkeys(
        (base.replace("1", "l"), base.replace("1", "i"))))


def _canon(text: str) -> str:
    """Name/line identity: percent/entity dress decoded
    (risk9c), NFKD (fullwidth folds, accents split),
    combining marks and invisible characters dropped
    ("dea\u0301d" / "de\u00adad" are "dead", modes6c),
    homoglyphs folded, case folded."""
    folded = unicodedata.normalize("NFKD", _decode_text(text))
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M"))
    return _INVISIBLE.sub("", folded).translate(
        _HOMOGLYPHS).casefold()


def _key_canon(text: str) -> str:
    """Field-name identity (risk7c): separators/punctuation are
    spelling, not identity — "halt_ed" / "halt-ed" / "halted."
    beside halted=False read PASS, as did capital-I/digit-1
    for l ("haIted", "ha1ted") and a str-subclass key carrying
    the respelling.  Squash to alphanumerics after folding."""
    folded = _decode_text(text).replace("I", "l") \
        .replace("1", "l").replace("0", "o").translate(_LEET)
    return re.sub(r"[^a-z0-9]", "", _canon(folded))


def _key_canons(text: str) -> set:
    """Field-name identity under leet ambiguity (risk9c):
    "d1sabled" is disabled with 1=i, "ha1ted" is halted with
    1=l — both readings, so neither respelling slips past."""
    decoded = _decode_text(text)
    return {_key_canon(decoded),
            _key_canon(decoded.replace("1", "i")
                       .replace("I", "i"))}


#: Memoised known-field canon sets, keyed by the exact known
#: tuple.  _dict_rows checks every journal trade row against
#: the same 18 fields; recomputing their canon per row made
#: /status canonicalise ~19 strings x every closed trade in
#: the index window before it could filter to today
#: (battery47 latency).  The canon of a fixed tuple never
#: changes, so the memo is exact, not an approximation.
_KNOWN_CANON_CACHE: dict = {}


def _known_canon(known) -> set:
    if type(known) is tuple and all(type(k) is str
                                     for k in known):
        cached = _KNOWN_CANON_CACHE.get(known)
        if cached is None:
            if len(_KNOWN_CANON_CACHE) >= 512:
                _KNOWN_CANON_CACHE.clear()
            cached = frozenset(_key_canon(k) for k in known)
            _KNOWN_CANON_CACHE[known] = cached
        return cached
    return {_key_canon(k) for k in known}


def _respelled_keys(section, known) -> list:
    """Keys that canon-collide with a known field but are not
    spelled exactly ("hаlted"=True beside halted=False, risk6c):
    a second, contradictory read of one field that the exact-key
    read alone never sees.  Shared by the halt-truth seams."""
    if type(section) is not dict:
        return []
    known_canon = _known_canon(known)
    out = []
    for k in section:
        if not isinstance(k, str):
            continue
        stored = str.__str__(k)
        if stored not in known \
                and _key_canons(stored) & known_canon:
            out.append(stored)
    return out


#: Contradiction fields: a second halt-truth read under another
#: name.  Beside halted=False every one of these read PASS
#: (risk7c: status="halt", needs_review, halt_since, paused).
_CONTRA_FLAG_KEYS = frozenset({
    "needsreview", "manualreview", "manualreviewrequired",
    "reviewrequired", "paused", "blocked", "killswitch",
    "halted", "haltlatched", "riskhalt", "entriesblocked",
    "newriskdenied",
    # Halt synonyms (risk8c): every one of these beside
    # halted=False read PASS — the exact-field read alone
    # never saw the second halt-truth claim.
    "halt", "ishalted", "haltactive", "drawdownhalted",
    "consecutivelosshalt", "stopped", "disabled", "frozen",
    "locked", "suspended", "emergencystop", "circuitbreaker",
    "manualclearrequired", "clearancerequired",
    "riskstatemissing", "statefilemissing", "breached"})
_CONTRA_STATE_KEYS = frozenset({"status", "state", "mode"})
_CONTRA_STATE_VALUES = frozenset({
    "halt", "halted", "haltlatch", "haltlatched", "paused",
    "stopped", "degraded", "needsreview", "blocked",
    "killswitch", "manualreview", "tripped", "frozen",
    "locked", "suspended", "disabled"})
_CONTRA_STAMP_KEYS = frozenset({
    "haltsince", "haltedsince", "haltedat", "haltstamp",
    "haltlatchedat"})
#: Inverted enable flags: exactly True is the only healthy
#: read; False/junk beside halted=False is a stopped engine
#: wearing a nominal risk row (risk8c).
_CONTRA_ENABLE_KEYS = frozenset({
    "entriesenabled", "tradingenabled", "newriskenabled",
    "riskallowed", "statefilepresent", "riskstatepresent"})


def _truthy_evidence(value) -> bool:
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        try:
            return len(value) > 0
        except (Exception, SystemExit):  # noqa: BLE001
            return True  # evil container: evidence, fail closed
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(str.__str__(value).strip())
    try:
        return value != 0
    except (Exception, SystemExit):  # noqa: BLE001
        return True  # evil __eq__ (risk9c): flagged, never crash
    # KeyboardInterrupt propagates.


def _contradiction_fields(section, _depth: int = 0) -> list:
    """Halt evidence under non-halted names in one section.

    Nested sections/lists are judged too (risk9c:
    {"detail": {"halted": True}} beside halted=False read
    PASS — the latch was one level down, not absent)."""
    if type(section) is not dict or _depth > 3:
        return []
    out = []
    for k, v in section.items():
        if type(v) is dict:
            out.extend(f"{k}.{sub}" for sub in
                       _contradiction_fields(v, _depth + 1))
        elif type(v) in (list, tuple):
            for item in v[:100]:
                if type(item) is dict:
                    out.extend(
                        f"{k}.{sub}" for sub in
                        _contradiction_fields(item, _depth + 1))
        if not isinstance(k, str):
            continue
        names = _key_canons(str.__str__(k))
        name = _key_canon(str.__str__(k))
        if _depth == 0 and str.__str__(k) == "halted":
            continue  # the exact field; its own seam judges it
        # A recorded halt reason/cause or a read error
        # beside a nominal claim is the contradiction
        # itself (risk8c: recovery.json nominal +
        # halt_reason loaded at full risk).
        if names & _CONTRA_FLAG_KEYS and _truthy_evidence(v) or names & _CONTRA_STATE_KEYS and isinstance(v, str) \
                and _key_canons(str.__str__(v)) \
                & _CONTRA_STATE_VALUES or names & _CONTRA_STAMP_KEYS and _truthy_evidence(v) or names & _CONTRA_ENABLE_KEYS and v is not True or names & {"haltreason", "haltcauses", "error"} \
                and _truthy_evidence(v):
            out.append(str.__str__(k))
        elif name == "riskmultiplier" and v is not None:
            mult = _finite(v)
            if mult is None or mult != 1.0:
                out.append(str.__str__(k))
        elif names & {"drawdownpct", "currentdrawdownpct",
                      "dailydrawdownpct", "drawdown"} \
                and v is not None:
            # At/over the 15% sole halt, in fraction dress
            # (0.20) or percent dress (20); the ambiguous
            # band between is unreadable, never healthy.
            dd = _finite(v)
            if dd is None or 0.15 <= dd <= 1.0 or dd > 1.0:
                out.append(str.__str__(k))
    return out


_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|"
    r"bot[_-]?token|token|password|passwd|secret|authorization|"
    r"private[_-]?key|credential\w*)\b[\"']?\s*"
    r"(?:[:=]|%3d|&#61;|&#x3d;)\s*[\"']?\S+")
# Leet keyword dress (risk9c: "t0ken=X", "p@ssw0rd: X" rode
# the halt line verbatim past the plain keyword scan).
_SECRET_LEET_RE = re.compile(
    r"(?i)\b(t[0o]ken|passw[0o]rd|p@ssw[0o]rd|s[3e]cret|"
    r"auth[0o]rization|b[3e]arer|cred[3e]ntial\w*|"
    r"pr[1i]vate[_-]?key|api[_-]?k[3e]y)\b[\"']?\s*"
    r"(?:[:=]|%3d|&#61;|&#x3d;)\s*[\"']?\S+")
# Spaced-letter keyword (risk9c: "t o k e n X").
_SECRET_SPACED_RE = re.compile(
    r"(?i)\b(?:t\s+o\s+k\s+e\s+n|s\s+e\s+c\s+r\s+e\s+t|"
    r"p\s+a\s+s\s+s\s+w\s+o\s+r\s+d)\s+\S+")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+\S+")
_BOT_TOKEN_RE = re.compile(r"\b[0-9]{8,12}:[A-Za-z0-9_-]{30,}\b")


def _redact(text: str) -> str:
    """Secrets never ride a rendered verdict (modes7c): a
    token in an autostart line / halt reason / code version
    rendered verbatim to Telegram.  Homoglyph/fullwidth key
    respellings fold before the scan."""
    folded = unicodedata.normalize("NFKC", text).translate(
        _HOMOGLYPHS)
    folded = _BOT_TOKEN_RE.sub("<redacted>", folded)
    folded = _SECRET_VALUE_RE.sub(r"\1=<redacted>", folded)
    folded = _SECRET_LEET_RE.sub(r"\1=<redacted>", folded)
    folded = _SECRET_SPACED_RE.sub("<redacted>", folded)
    return _BEARER_RE.sub("Bearer <redacted>", folded)


def _pct_text(value: float, thresholds=(0.10, 0.15)) -> str:
    """Percent display that never rounds across a threshold
    (risk9c: 14.999% rendered "15.00%" — the limit itself —
    beside a WARN; 9.999% rendered the 10% clear line).
    Precision grows until the printed value sits on the
    true side of every threshold."""
    for places in (2, 3, 4, 5, 6):
        text = f"{value:.{places}%}"
        parsed = float(text.rstrip("%")) / 100.0
        if all((value < t) == (parsed < t)
               and (value > t) == (parsed > t)
               for t in thresholds):
            return text
    return f"{value:.6%}"


def _section(snap: dict, key: str) -> dict | None:
    if _respelled_keys(snap, (key,)):
        return None  # respelled twin section (modes7c)
    value = snap.get(key)
    if value is None:
        return {}
    # Exact dict only: a dict subclass can answer .get with
    # forged state over its stored halt (c5b).
    return value if type(value) is dict else None


_KNOWN_TFS = frozenset({
    "M1", "M2", "M3", "M4", "M5", "M6", "M10", "M12", "M15",
    "M20", "M30", "H1", "H2", "H3", "H4", "H6", "H8", "H12",
    "D1", "W1", "MN1"})
# Clock length in minutes, for formation-vs-trigger order:
# formation is the UP ladder, strictly above the trigger.
_TF_MINUTES = {
    "M1": 1, "M2": 2, "M3": 3, "M4": 4, "M5": 5, "M6": 6,
    "M10": 10, "M12": 12, "M15": 15, "M20": 20, "M30": 30,
    "H1": 60, "H2": 120, "H3": 180, "H4": 240, "H6": 360,
    "H8": 480, "H12": 720, "D1": 1440, "W1": 10080,
    "MN1": 43200}


def _tf_checks(snap: dict) -> list[Check]:
    """Empty-TF starvation class (2026-12-12 live seam): a warm
    TF that fetched empty starved its clock all session."""
    expected = _str_list(snap.get("expected_tfs"))
    if expected is None:
        return [Check("timeframes", FAIL,
                      "expected TF list unreadable — warm state "
                      "cannot be proven")]
    if not expected:
        # No expected clocks = no clock proven warm; WARN here
        # let a starved engine headline PASS-with-warnings.
        return [Check("timeframes", FAIL,
                      "expected TF list EMPTY — no warm clock "
                      "can be proven")]
    if len({tf.strip().upper() for tf in expected}) != len(expected):
        # "M5" + " m5 " is one clock counted twice (config4b).
        return [Check("timeframes", FAIL,
                      "expected TF list carries duplicates — "
                      "warm clocks double-counted")]
    if any(not tf.strip() for tf in expected):
        return [Check("timeframes", FAIL,
                      "expected TF list carries blank names — "
                      "warm state cannot be proven")]
    unknown = [tf for tf in expected if tf not in _KNOWN_TFS]
    if unknown:
        # A homoglyph/lowercase/invented clock ("М5", "m5",
        # "X9") with a forged bar count under the same respelled
        # key read PASS — no such clock ever warmed (c5b).  The
        # roster mirrors the runner's warm-TF sanitizer set.
        return [Check("timeframes", FAIL,
                      f"unknown/respelled timeframe(s): "
                      f"{', '.join(unknown)} — warm state "
                      "cannot be proven")]
    frames = snap.get("frame_bars")
    if type(frames) is not dict:
        return [Check("timeframes", FAIL,
                      "frame bar counts unreadable — warm state "
                      "cannot be proven")]
    _expected_canon = {_canon(tf) for tf in expected}
    if any(type(k) is not str
           or (_canon(k.strip()) in _expected_canon
               and k not in expected)
           for k in frames):
        # A homoglyph/respelled duplicate key ("М5"=0 beside
        # M5=5000) is a second, contradictory read of one
        # clock; the exact-key read alone read PASS (modes6c).
        return [Check("timeframes", FAIL,
                      "frame bar counts carry respelled "
                      "duplicate clock keys — warm state "
                      "cannot be proven")]
    counts = {}
    corrupt = []
    for tf in expected:
        n = _exact_int(frames.get(tf))
        # Sane bound: 10M bars is ~19 years of M1.  A count
        # beyond that is a corrupt read fabricating warm depth.
        if n is None or n < 0 or n > 10_000_000:
            corrupt.append(tf)
        else:
            counts[tf] = n
    out = []
    if corrupt:
        out.append(Check(
            "timeframes", FAIL,
            f"corrupt bar count for: {', '.join(corrupt)} — "
            "warm history unproven for those clocks"))
    missing = [tf for tf in expected if counts.get(tf) == 0]
    if missing:
        out.append(Check(
            "timeframes", FAIL,
            f"empty/missing warm history: {', '.join(missing)} — "
            "those clocks starve until recovery on first close"))
    thin = [f"{tf}={counts[tf]}" for tf in expected
            if 0 < counts.get(tf, 0) < 50]
    if thin:
        out.append(Check("timeframes", WARN,
                         f"thin warm history: {', '.join(thin)}"))
    if not out:
        out.append(Check(
            "timeframes", PASS,
            " ".join(f"{tf}={counts.get(tf, 0)}" for tf in expected)))
    return out


def _warmup_checks(snap: dict) -> list[Check]:
    if _respelled_keys(snap, ("warm_report",)):
        return [Check("warmup", FAIL,
                      "respelled duplicate warm_report key — "
                      "roster warm state unproven")]
    report = snap.get("warm_report")
    if report is None:
        return [Check("warmup", WARN, "no warm report recorded")]
    report = _materialize(report)
    if report is None:
        return [Check("warmup", FAIL,
                      "warm report unreadable — roster warm state "
                      "cannot be proven")]
    if not report:
        return [Check("warmup", FAIL,
                      "warm report EMPTY — 0 playbooks warmed; "
                      "the roster never ran")]
    not_warmed = []
    for row in report:
        name = row.get("playbook") if type(row) is dict else None
        # A warmed row with no readable playbook name proves
        # nothing about WHICH playbook warmed.  A row that
        # contradicts itself (warmed beside bars=0, a failure
        # reason, or an invented clock) proves the opposite.
        bars = row.get("bars") if type(row) is dict else None
        signals = row.get("signals") if type(row) is dict else None
        reason = row.get("reason") if type(row) is dict else None
        clock = row.get("clock") if type(row) is dict else None
        formation = (row.get("formation_tf")
                     if type(row) is dict else None)
        # Contradiction keys beyond the real row shape: a
        # warmed row carrying an error / failed status / ok=
        # False proves the opposite (modes6c).
        _err = row.get("error") if type(row) is dict else None
        _status = row.get("status") if type(row) is dict else None
        _ok = row.get("ok") if type(row) is dict else None
        _resp_row = _respelled_keys(row, (
            "playbook", "warmed", "bars", "signals", "reason",
            "clock", "formation_tf", "error", "status", "ok",
            "failed", "halted", "blocked")) \
            if type(row) is dict else []
        _bad_keys = any(
            type(row) is dict and row.get(k) is not None
            and row.get(k) is not False and row.get(k) != 0
            and not (type(row.get(k)) is str
                     and not row.get(k).strip())
            for k in ("failed", "halted", "blocked"))
        _contradicts = (
            bool(_resp_row) or _bad_keys
            or (_err is not None
             and not (type(_err) is str and not _err.strip()))
            or (_status is not None
                and not (type(_status) is str
                         and _canon(_status.strip()) in (
                             "warmed", "ok", "pass", "passed",
                             "ready", "done", "")))
            or (_ok is not None and _ok is not True))
        frames = snap.get("frame_bars")
        frame_n = (_exact_int(frames.get(clock))
                   if type(frames) is dict
                   and type(clock) is str else None)
        if type(row) is not dict \
                or row.get("warmed") is not True \
                or type(name) is not str or not name.strip() \
                or (bars is not None
                    and (_exact_int(bars) is None
                         or not 1 <= _exact_int(bars)
                         <= 10_000_000
                         or (frame_n is not None
                             and frame_n >= 0
                             and _exact_int(bars) > frame_n))) \
                or (signals is not None
                    and (_exact_int(signals) is None
                         or not 0 <= _exact_int(signals)
                         <= 10_000_000
                         # More signals than bars scanned: the
                         # scan never ran over those bars.
                         or (bars is not None
                             and _exact_int(bars) is not None
                             and _exact_int(signals)
                             > _exact_int(bars)))) \
                or _contradicts \
                or (reason is not None
                    and not (type(reason) is str
                             and not reason.strip())) \
                or (clock is not None and clock not in _KNOWN_TFS) \
                or (formation is not None
                    and formation not in _KNOWN_TFS) \
                or (formation is not None and clock is not None
                    and formation in _TF_MINUTES
                    and clock in _TF_MINUTES
                    and _TF_MINUTES[formation]
                    <= _TF_MINUTES[clock]):
            not_warmed.append(name if type(name) is str
                              and name.strip() else "?")
    names = [_canon(row.get("playbook").strip()) for row in report
             if type(row) is dict
             and type(row.get("playbook")) is str
             and row.get("playbook").strip()]
    if len(set(names)) != len(names):
        # 129 copies of one warmed playbook read "129/129
        # warmed" while the rest of the roster never ran.
        return [Check("warmup", FAIL,
                      f"warm report carries duplicate playbooks "
                      f"({len(names)} rows, {len(set(names))} "
                      f"distinct) — roster warm state unproven")]
    if not_warmed:
        return [Check("warmup", FAIL,
                      f"{len(report) - len(not_warmed)}/{len(report)} "
                      f"warmed; NOT warmed: {', '.join(not_warmed)}")]
    reg = _section(snap, "registry")
    total = _exact_int(reg.get("total")) if reg else None
    if total is not None and 0 < total <= 100_000 \
            and len(report) > total:
        # More warmed rows than registered playbooks: copies or
        # invented names fabricating roster coverage (c5b).
        return [Check("warmup", FAIL,
                      f"{len(report)} warmed rows for a "
                      f"{total}-playbook registry — roster warm "
                      "state unproven")]
    return [Check("warmup", PASS, f"{len(report)}/{len(report)} warmed")]


_STAMP_KEYS = frozenset({
    "asof", "updatedat", "snapshotts", "ts", "timestamp",
    "readat", "checkedat", "observedat", "generatedat",
    "fetchedat", "snapshottime", "readtime", "validfrom"})
_EXPIRY_KEYS = frozenset({"expiresat", "validuntil", "expiry"})
_DAY_KEYS = frozenset({"day", "tradingday", "riskday",
                       "sessionday", "nyday"})


def _stamp_issue(section: dict, snap: dict, label: str):
    """Stale/future/naive stamp or foreign day in one section
    (risk8c): a risk read from 2020, tomorrow, or an unknown
    timezone dressed as current read PASS.  Stamp keys in
    leet/encoded dress and synonym stamp names (risk9c:
    "as_0f", observed_at, expires_at past, session_day)
    are the same freshness claim.  Returns a detail string
    or None.  Absent stamps prove nothing either way (the
    real builder's sections carry none)."""
    now = _parse_stamp(snap.get("now_iso")) \
        or datetime.now(timezone.utc)
    for key, raw in section.items():
        if not isinstance(key, str) or raw is None:
            continue
        names = _key_canons(str.__str__(key))
        if names & (_STAMP_KEYS | _EXPIRY_KEYS):
            stamp = _parse_stamp(raw)
            if stamp is None:
                return (f"{label} {key} unreadable — freshness "
                        "unproven")
            if type(raw) is str and not re.search(
                    r"(?:Z|z|[+-]\d{2}:?\d{2})$", raw.strip()):
                return (f"{label} {key} timezone-naive — "
                        "freshness unproven")
            age = (now - stamp).total_seconds()
            if names & _EXPIRY_KEYS:
                if age > 0:
                    return (f"{label} {key} expired — state "
                            "past its validity, halt state "
                            "unproven")
                continue
            if age < -300:
                return (f"{label} {key} is {-age / 3600:.1f}h "
                        "in the future — clock skew, "
                        "freshness unproven")
            if age > 3600:
                return (f"{label} {key} stale — "
                        f"{age / 3600:.1f}h old, halt state "
                        "unproven")
        elif names & _DAY_KEYS:
            from .market_hours import trading_day as _tday
            current = _tday(now)
            if current is None or raw != current.isoformat():
                return (f"{label} {key}={raw!r} is not the "
                        "current trading day — state from "
                        "another day, halt state unproven")
    return None


def _risk_checks(snap: dict) -> list[Check]:
    """Stale halt latch class: engine up, halt latched from a
    previous day/session, silently taking nothing."""
    risk = _section(snap, "risk")
    if risk is None:
        return [Check("risk halt", FAIL,
                      "risk state unreadable — halt state "
                      "cannot be proven")]
    # Respelled duplicate keys are a second read of the halt
    # state ("hаlted"=True beside halted=False read PASS,
    # risk6c) — in the snapshot sections, the risk fields, or
    # the account equity/balance the drawdown judgement uses.
    _resp = (
        _respelled_keys(snap, ("risk", "account"))
        + _respelled_keys(risk, (
            "halted", "halt_reason", "halt_causes",
            "day_start_balance", "equity", "balance",
            "peak_drawdown_pct", "max_drawdown_pct",
            "consecutive_losses", "max_consecutive_losses"))
        + _respelled_keys(_section(snap, "account") or {}, (
            "equity", "balance", "margin_free", "free_margin",
            "trade_mode", "connected", "currency", "leverage",
            "login")))
    if _resp:
        return [Check("risk halt", FAIL,
                      "respelled duplicate halt/risk key(s): "
                      f"{', '.join(_resp)} — halt state "
                      "contradicts itself")]
    halted = _flag(risk.get("halted"))
    if halted is True:
        reason = risk.get("halt_reason")
        # Markup is data, never a forged verdict/link
        # (risk8c: "[🟢 PREFLIGHT PASSED](url) <b>ok</b>"
        # rode the halt line verbatim).
        reason = (reason.replace("[", "(").replace("]", ")")
                  .replace("<", "‹").replace(">", "›")
                  .replace("`", "'")
                  if type(reason) is str and reason else "?")
        detail = (f"HALT LATCHED: {reason} "
                  "— engine takes nothing until cleared")
        # Numbers, not just the verdict (halt lane 2026-12-14:
        # equity 56.14 vs day start 30.92 read as a plain latch).
        start = _finite(risk.get("day_start_balance"))
        equity = _finite(risk.get("equity"))
        peak = _finite(risk.get("peak_drawdown_pct"))
        limit = _finite(risk.get("max_drawdown_pct"))
        if start and start > 0 and equity is not None:
            dd = (start - equity) / start
            detail += (f" — equity {equity:.2f}, day start "
                       f"{start:.2f}, current drawdown "
                       f"{_pct_text(dd)}")
            if peak is not None:
                detail += f", peak drawdown {_pct_text(peak)}"
            causes = _materialize(risk.get("halt_causes"))
            if causes is not None and "drawdown" in causes and limit:
                detail += (f"; clears automatically when "
                           f"drawdown recovers below "
                           f"{max(0.0, limit - 0.05):.0%} "
                           f"(limit {limit:.0%}) or at the "
                           f"trading-day roll")
        return [Check("risk halt", FAIL, detail)]
    _contra = _contradiction_fields(risk)
    if _contra:
        # Halt evidence under another name beside halted=False
        # (status="halt", needs_review, halt_since, paused —
        # risk7c): the exact halted read alone read PASS.
        return [Check("risk halt", FAIL,
                      "halt evidence beside not-halted: "
                      f"{', '.join(_contra)} — guard state "
                      "inconsistent, halt state unproven")]
    _fresh = _stamp_issue(risk, snap, "risk")
    if _fresh:
        return [Check("risk halt", WARN, _fresh)]
    # Foreign account identity (risk8c): risk state carrying
    # another login/account than the account read is another
    # account's halt truth rendered current.
    _acct0 = _section(snap, "account") or {}
    for _key in ("login", "account_id", "account_login"):
        if risk.get(_key) is None:
            continue
        _risk_id = _exact_int(risk.get(_key))
        if _risk_id is None and type(risk.get(_key)) is str \
                and risk.get(_key).strip().isdigit():
            _risk_id = int(risk.get(_key).strip())
        _acct_id = None
        for _akey in ("login", "account_id", "account_login"):
            _acct_id = _exact_int(_acct0.get(_akey))
            if _acct_id is None and type(
                    _acct0.get(_akey)) is str \
                    and _acct0.get(_akey).strip().isdigit():
                _acct_id = int(_acct0.get(_akey).strip())
            if _acct_id is not None:
                break
        if _risk_id is None or _acct_id is None \
                or _risk_id != _acct_id:
            return [Check(
                "risk halt", WARN,
                f"risk {_key}={risk.get(_key)!r} does not "
                f"match account login {_acct_id!r} — halt "
                "state may be another account's, unproven")]
    # Current drawdown past the limit with no halt latched is
    # the streak-at-cap inconsistency in equity form: the guard
    # should have latched and did not (config4b: day start 100,
    # equity 50, limit 15% read PASS).  Only judged when every
    # input is present and sane; absent fields prove nothing.
    _start = _finite(risk.get("day_start_balance"))
    _equity = _finite(risk.get("equity"))
    _limit = _finite(risk.get("max_drawdown_pct"))
    _peak = _finite(risk.get("peak_drawdown_pct"))
    # Present-but-corrupt drawdown inputs read PASS (modes5c):
    # a 0 limit, a negative/string day start, or junk equity
    # beside a sane start+limit all skipped the drawdown
    # judgement entirely.  Absent/None is honestly unknown
    # (day start anchors on first equity read); corrupt is not.
    for _key, _val in (("day_start_balance", _start),
                       ("equity", _equity),
                       ("max_drawdown_pct", _limit),
                       ("peak_drawdown_pct", _peak)):
        if risk.get(_key) is not None and _val is None:
            return [Check("risk halt", WARN,
                          f"{_key} unreadable/corrupt — "
                          "halt proximity unproven")]
    if _start is not None and _start <= 0:
        return [Check("risk halt", WARN,
                      "day_start_balance corrupt (<= 0) — "
                      "halt proximity unproven")]
    if _peak is not None and _peak < 0:
        return [Check("risk halt", WARN,
                      "peak_drawdown_pct corrupt (< 0) — "
                      "halt proximity unproven")]
    if _equity is not None and _equity <= 0:
        return [Check("risk halt", FAIL,
                      "risk equity <= 0 but no halt latched — "
                      "guard state inconsistent")]
    if _equity is not None and _equity > 1e12:
        return [Check("risk halt", WARN,
                      "risk equity corrupt (huge) — "
                      "halt proximity unproven")]
    if _start is not None and _start > 1e12:
        return [Check("risk halt", WARN,
                      "day_start_balance corrupt (huge) — "
                      "halt proximity unproven")]
    if _limit is not None and not 0.01 <= _limit <= 0.50:
        # A 99% limit disables the drawdown guard exactly like
        # a 10**9 loss cap; a 0.1% limit halts on spread noise.
        # Either reads "not halted" PASS over a dead guard (c5b).
        return [Check("risk halt", WARN,
                      f"max_drawdown_pct {_limit:.1%} outside the "
                      "sane 1%-50% band — drawdown guard "
                      "effectively disabled/corrupt")]
    # The guard judges equity when known, else the balance
    # leg (risk8c: equity absent + realised balance 20% under
    # the anchor read PASS because only equity was judged).
    _bal0 = _finite(risk.get("balance"))
    _current = _equity if _equity is not None else _bal0
    _leg = "equity" if _equity is not None else "balance"
    _dd = None
    if _equity is not None and _bal0 is not None \
            and _bal0 > 0 and _equity > 20.0 * _bal0:
        # Unit-inflated equity is an unknown read to the
        # guard (>20x balance); here it fabricated a deeply
        # negative drawdown PASS (risk8c).
        return [Check("risk halt", WARN,
                      f"risk equity {_equity:.2f} is over 20x "
                      f"balance {_bal0:.2f} — inflated read, "
                      "halt proximity unproven")]
    if _start and _start > 0 and _current is not None \
            and _current > 0 and max(_start, _current) \
            / min(_start, _current) > 20.0:
        # Denormal/bogus anchor or inflated recovery read:
        # the drawdown arithmetic is fiction (risk8c).
        return [Check("risk halt", WARN,
                      f"day start {_start:.2f} vs {_leg} "
                      f"{_current:.2f} differ by over 20x — "
                      "anchor/read corrupt, halt proximity "
                      "unproven")]
    if _start and _start > 0 and _current is not None and _limit:
        _dd = (_start - _current) / _start
        if _dd >= _limit:
            return [Check(
                "risk halt", FAIL,
                f"drawdown {_pct_text(_dd)} ({_leg} "
                f"{_current:.2f} vs day start {_start:.2f}) "
                f"at/over the {_limit:.0%} limit but no halt "
                "latched — guard state inconsistent")]
        if _peak is not None and _peak < _dd - 1e-9:
            # Peak is the day's maximum drawdown; below the
            # current drawdown the state is fabricated (c5b).
            return [Check(
                "risk halt", FAIL,
                f"peak drawdown {_pct_text(_peak)} below "
                f"current drawdown {_pct_text(_dd)} — guard "
                "state inconsistent")]
        if _peak is not None and _peak >= _limit \
                and _dd >= max(0.0, _limit - 0.05):
            # The latch fires at the limit and clears only
            # below limit-5%: peak past the limit with current
            # drawdown still above the clear line and no halt
            # is a latch that should be holding (c5b).
            return [Check(
                "risk halt", FAIL,
                f"peak drawdown {_pct_text(_peak)} past the "
                f"{_limit:.0%} limit, current "
                f"{_pct_text(_dd)} still "
                "above the clear line, but no halt latched — "
                "guard state inconsistent")]
        if _dd >= _limit - 0.01:
            # Within a point of the sole halt (risk8c:
            # 14.96% displayed as 15.0% beside a green PASS
            # with no proximity named at all).
            return [Check(
                "risk halt", WARN,
                f"drawdown {_pct_text(_dd, (0.10, _limit))} "
                "within 1 point of the "
                f"{_limit:.0%} limit ({_leg} "
                f"{_current:.2f} vs day start {_start:.2f}) "
                "— one adverse move latches the halt")]
    if _peak is not None and _peak > 1.0:
        # Peak past 100% means equity went deeply negative and
        # recovered — a fabricated/corrupt guard read (c5b2:
        # peak 500% beside current 0% read PASS).
        return [Check("risk halt", WARN,
                      "peak_drawdown_pct corrupt (> 100%) — "
                      "halt proximity unproven")]
    _acct = _section(snap, "account")
    _acct_equity = (_finite(_acct.get("equity"))
                    if _acct else None)
    if _equity is not None and _acct_equity is not None \
            and abs(_equity - _acct_equity) > max(
                0.01, 0.001 * max(abs(_equity),
                                  abs(_acct_equity))):
        # Risk equity and account equity are the same read in
        # the runner snapshot; disagreement means one side is
        # stale/forged and the drawdown judgement is fiction.
        return [Check("risk halt", WARN,
                      f"risk equity {_equity:.2f} disagrees with "
                      f"account equity {_acct_equity:.2f} — halt "
                      "proximity unproven")]
    _risk_bal = _finite(risk.get("balance"))
    if risk.get("balance") is not None and _risk_bal is None:
        return [Check("risk halt", WARN,
                      "risk balance unreadable/corrupt — "
                      "halt proximity unproven")]
    _acct_bal = (_finite(_acct.get("balance"))
                 if _acct else None)
    if _risk_bal is not None and _acct_bal is not None \
            and abs(_risk_bal - _acct_bal) > max(
                0.01, 0.001 * max(abs(_risk_bal),
                                  abs(_acct_bal))):
        # Same read, two spellings (modes6c): risk balance
        # 9999 beside account balance 52.79 read PASS while
        # the equity pair was already cross-checked.
        return [Check("risk halt", WARN,
                      f"risk balance {_risk_bal:.2f} disagrees "
                      f"with account balance {_acct_bal:.2f} — "
                      "halt proximity unproven")]
    if risk.get("floating_pnl") is not None:
        _floating = _finite(risk.get("floating_pnl"))
        if _floating is None or (
                _equity is not None and _risk_bal is not None
                and abs(_floating - (_equity - _risk_bal))
                > 0.01):
            # Floating PnL is equity minus balance by
            # definition (risk9c: +5000 beside equity 99 /
            # balance 100 read PASS — one leg is fabricated
            # and the drawdown judgement is fiction).
            return [Check("risk halt", WARN,
                          "floating_pnl incoherent with "
                          "equity/balance — halt proximity "
                          "unproven")]
    if halted is None:
        # Absent read PASS beside a sane streak/cap (modes5c):
        # no halt flag is no halt proof, present or not.
        return [Check("risk halt", WARN,
                      "halt flag unreadable/absent — halt "
                      "state unproven")]
    _causes = _materialize(risk.get("halt_causes"))
    if risk.get("halt_causes") is not None and _causes is None:
        return [Check("risk halt", WARN,
                      "halt causes unreadable — halt state "
                      "unproven")]
    if _causes:
        # Not halted beside live halt causes: the latch state
        # contradicts itself (real clears empty the causes).
        return [Check("risk halt", FAIL,
                      f"not halted but halt cause(s) present: "
                      f"{', '.join(str(c) for c in _causes)} — "
                      "guard state inconsistent")]
    _reason = risk.get("halt_reason")
    if _reason is not None and not (type(_reason) is str
                                    and not _reason.strip()):
        return [Check("risk halt", WARN,
                      "not halted but a halt reason is recorded "
                      "— halt state unproven")]
    streak = _exact_int(risk.get("consecutive_losses"))
    cap = _exact_int(risk.get("max_consecutive_losses"))
    if streak is not None and streak < 0:
        streak = None
    if cap is not None and (cap < 1 or cap > 1000):
        # A cap of 0 (or 10**9) disables the consecutive-loss
        # guard while reading as "not halted" PASS.
        return [Check("risk halt", FAIL,
                      f"max_consecutive_losses={_count_text(cap)} "
                      "— loss guard disabled/corrupt, halt can "
                      "never latch on streak")]
    if streak is None or cap is None:
        return [Check("risk halt", WARN,
                      "loss streak/cap unreadable — halt "
                      "proximity unproven")]
    if cap and streak >= cap:
        return [Check("risk halt", FAIL,
                      f"consecutive losses {_count_text(streak)}/{cap} at/over "
                      "the cap but no halt latched — guard state "
                      "inconsistent")]
    if cap and streak >= cap - 1:
        return [Check("risk halt", WARN,
                      f"consecutive losses {streak}/{cap} — one more "
                      "loss latches the halt")]
    _dd_txt = (f", drawdown {_pct_text(_dd)} of the "
               f"{_limit:.0%} limit"
               if _dd is not None and _limit else "")
    return [Check("risk halt", PASS,
                  f"not halted, loss streak {streak}{_dd_txt}")]


def _mirror_checks(snap: dict) -> list[Check]:
    """Mirror scoping class (2026-12-12): recipient got owner
    /status.  Probe the REAL predicate with sample texts."""
    from ..alerts.telegram import mirror_worthy
    probes = [
        ("status stays owner-only",
         mirror_worthy("MT5 engine started\nsymbol: XAUUSD") is False),
        ("signal mirrors",
         mirror_worthy("GOLD · BUY setup") is True),
        ("fill mirrors", mirror_worthy("MT5 FILL ticket 1") is True),
        ("warning owner-only",
         mirror_worthy("⚠️ feed stale") is False),
        ("take signal mirrors",
         mirror_worthy("✅ TAKE — ob LONG") is True),
        ("recap chart owner-only",
         mirror_worthy("📅 daily recap", has_chart=True) is False),
    ]
    bad = [name for name, ok in probes if not ok]
    if bad:
        return [Check("mirror scoping", FAIL,
                      f"predicate wrong on: {', '.join(bad)}")]
    # Owner/mirror conflation (risk7c): the mirror recipient
    # (8858363750, signals/lifecycle only) carrying owner
    # identity, or an alert recipient that IS the owner, read
    # PASS — owner-only surfaces then mirror to the wrong role.
    _owner_ids = set()

    def _owner_values(value, depth=0):
        """Owner identity in any dress (risk9c): leet O for
        0, scientific/hex/percent/entity digits, or nested
        in a dict/list — the mirror id is the mirror id."""
        if depth > 3:
            return
        if type(value) is int:
            _owner_ids.add(str(value))
        elif type(value) is float and math.isfinite(value) \
                and value.is_integer():
            _owner_ids.add(str(int(value)))
        elif type(value).__name__ == "Decimal":
            _digits = re.sub(r"\D", "", str(value))
            if _digits:
                _owner_ids.add(str(int(_digits)))
        elif type(value) is str:
            text = unicodedata.normalize(
                "NFKC", _decode_text(value)).strip()
            if re.fullmatch(r"[+-]?0[xX][0-9a-fA-F]+", text):
                _owner_ids.add(str(int(text, 16)))
            elif re.fullmatch(
                    r"[+-]?[0-9]+(?:\.[0-9]+)?[eE][+-]?[0-9]+",
                    text):
                num = float(text)
                if math.isfinite(num) and num.is_integer():
                    _owner_ids.add(str(int(num)))
            elif re.fullmatch(r"[+-]?[0-9OoIl|\s]+", text):
                digits = re.sub(
                    r"\s", "", text.translate(str.maketrans(
                        {"O": "0", "o": "0", "I": "1",
                         "l": "1", "|": "1"})))
                if digits.lstrip("+-").isdigit():
                    _owner_ids.add(str(int(digits)))
            else:
                digits = re.sub(r"\D", "", text)
                if digits:
                    _owner_ids.add(str(int(digits)))
        elif type(value) is dict:
            for sub in value.values():
                _owner_values(sub, depth + 1)
        elif type(value) in (list, tuple, set, frozenset):
            for sub in value:
                _owner_values(sub, depth + 1)

    def _walk_sections(section, depth=0):
        if type(section) is not dict or depth > 3:
            return
        for _k, _v in section.items():
            if isinstance(_k, str) and _key_canons(
                    str.__str__(_k)) & {
                    "ownerchatid", "ownerid",
                    "ownertelegramid", "telegramownerid"}:
                _owner_values(_v)
            if type(_v) is dict:
                _walk_sections(_v, depth + 1)

    _walk_sections(snap)
    recipients = _str_list(snap.get("alert_recipients"))
    _recip_ids = {r.strip() for r in recipients or []}
    if "8858363750" in _owner_ids or _owner_ids & _recip_ids:
        return [Check("mirror scoping", FAIL,
                      "owner authority conflated with mirror "
                      "recipient — mirror is signals/lifecycle "
                      "only, never the owner")]
    if recipients is None:
        return [Check("mirror scoping", WARN,
                      "predicate ok but alert recipients "
                      "unreadable — mirror delivery unproven")]
    if not recipients or not any(r.strip() for r in recipients):
        return [Check("mirror scoping", WARN,
                      "predicate ok but NO alert recipients "
                      "configured (GS_TELEGRAM_ALERT_CHAT_IDS)")]
    if any(not r.strip() for r in recipients):
        return [Check("mirror scoping", WARN,
                      "predicate ok but alert recipients carry "
                      "blank entries — mirror delivery unproven")]
    recipients = [r.strip() for r in recipients]
    # A recipient that is not a Telegram chat id ("not-a-chat",
    # "0", "+123") can never receive the mirror — delivery was
    # PASS on junk (config4b).  Duplicates double-send.  ASCII
    # digits only: \d also matches Arabic-Indic digits (c5b).
    if any(not re.fullmatch(r"-?[1-9][0-9]{0,18}", r)
           or not -2**63 <= int(r) < 2**63
           for r in recipients):
        return [Check("mirror scoping", WARN,
                      "predicate ok but alert recipients are not "
                      "valid chat ids — mirror delivery unproven")]
    if len(set(recipients)) != len(recipients):
        return [Check("mirror scoping", WARN,
                      "predicate ok but alert recipients carry "
                      "duplicates — mirror would double-send")]
    return [Check("mirror scoping", PASS,
                  f"signals/lifecycle only → {', '.join(recipients)}; "
                  "recipient must /start the bot once or Telegram "
                  "refuses delivery")]


# "custom" is deliberately NOT known: it is only the runner's
# getattr default for a sender carrying no mode at all, so a
# modeless sender read delivery PASS (c5b).
_KNOWN_SENDER_MODES = {"live", "skill", "outbox"}


def _telegram_checks(snap: dict) -> list[Check]:
    raw = _str_list(snap.get("sender_modes"))
    if raw is None:
        return [Check("telegram", FAIL,
                      "sender modes unreadable — delivery "
                      "cannot be proven")]
    modes = [m.strip().lower() for m in raw]
    if not modes:
        return [Check("telegram", FAIL,
                      "no sender configured — alerts and command "
                      "replies silently dropped")]
    if all(m == "outbox" for m in modes):
        return [Check("telegram", FAIL,
                      "sender in outbox mode only — nothing reaches "
                      "the phone (token/chat id missing?)")]
    if len(set(modes)) != len(modes):
        return [Check("telegram", WARN,
                      "duplicate sender modes — alerts would "
                      "double-send, delivery unproven")]
    unknown = [m for m in modes if m not in _KNOWN_SENDER_MODES]
    if unknown:
        return [Check("telegram", WARN,
                      f"unrecognized sender mode(s): "
                      f"{', '.join(unknown)} — delivery unproven")]
    if "outbox" in modes:
        # A live sender beside an outbox one: one delivery path
        # is dead and PASS hid which alerts it swallows (c5b).
        return [Check("telegram", WARN,
                      "an outbox sender rides beside a live one "
                      "— part of delivery silently dropped")]
    if snap.get("owner_gate_set") is not True:
        return [Check("telegram", WARN,
                      "owner gate unset — commands may gate out")]
    return [Check("telegram", PASS, f"sender modes: {', '.join(modes)}")]


def _parse_stamp(value) -> datetime | None:
    if type(value) is not str or not value.strip():
        return None
    text = value.strip()
    if ":" not in text:
        return None  # date-only: midnight is a guess
    try:
        ts = datetime.fromisoformat(
            text[:-1] + "+00:00" if text.endswith(("Z", "z"))
            else text)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts


def _autostart_checks(snap: dict) -> list[Check]:
    auto = _section(snap, "autostart")
    if auto is None:
        return [Check("autostart", FAIL,
                      "autostart state unreadable — survival "
                      "cannot be proven")]
    if _respelled_keys(auto, ("opted_out", "applicable",
                              "log_present", "last_line")):
        return [Check("autostart", FAIL,
                      "respelled duplicate autostart key(s) — "
                      "survival state contradicts itself")]
    if auto.get("opted_out") is True:
        return [Check("autostart", WARN,
                      "GS_AUTOSTART_SELF_INSTALL=0 — restart/RDP "
                      "drop will NOT self-recover")]
    if auto.get("applicable") is False:
        return [Check("autostart", WARN,
                      "not a Windows box — tasks n/a here")]
    if not isinstance(auto.get("opted_out"), bool) \
            or not isinstance(auto.get("applicable"), bool):
        # "false"/1/None flags read PASS: an unknown opt-out or
        # applicability is never read in the passing direction.
        return [Check("autostart", WARN,
                      "autostart opted_out/applicable flags "
                      "unreadable — survival unproven")]
    if auto.get("log_present") is not True:
        return [Check("autostart", FAIL,
                      "no autostart journal — self-install never ran "
                      "or failed before journaling")]
    last = auto.get("last_line")
    if type(last) is not str or not last.strip():
        return [Check("autostart", FAIL,
                      "autostart journal present but EMPTY — "
                      "self-install never journaled a tick")]
    last = last.strip()
    # Content, not just presence: a journal whose last line is
    # a failure, or only about Devon, proves nothing about
    # GoldenSwing survival — both read PASS before.
    # Scan the canonical line: homoglyph/fullwidth/zero-width
    # respellings ("dеad", "de\u200bad", "devon:" lowercase)
    # slipped every word list below (c5b).
    # Leet dress too (risk9c: "watchdog d34d" read PASS);
    # the death scan runs on every leet reading of the line.
    canon = _leet_variants(_canon(last))[0]
    _canon_variants = _leet_variants(_canon(last))
    body = canon.split(" ", 1)[1] if " " in canon else canon
    if body.startswith("devon:") or canon.startswith("devon:"):
        return [Check("autostart", FAIL,
                      "autostart journal last line is Devon-only "
                      f"({last[:80]}) — GoldenSwing task "
                      "survival unproven")]
    # Negation/death words read PASS (modes5c): "tasks NOT
    # present", "watchdog stopped, tasks present".  The one
    # legit death line is the recovery spawn that follows it.
    _neg_variants = [re.sub(
        r"was dead\s*[—-]\s*started detached", "", v)
        for v in _canon_variants]
    if any(re.search(r"\bnot[-\s]+(present|running|alive|installed|"
                 r"registered)\b|\bno\s+(watchdog|task|tick|"
                 r"supervisor)\b|\b(dead|stopped|disabled|"
                 r"exited|crashed|missing|absent|killed|offline|"
                 r"inactive|terminated|unregistered|"
                 r"deregistered|uninstalled|removed|deleted|"
                 r"gone|down|off|unreachable|hung|frozen|"
                 r"silent|stale|expired|unresponsive|stuck|"
                 r"wedged|zombie|defunct|paused|halted|suspended|"
                 r"asleep|sleeping|broken|vanished|disappeared|"
                 r"inoperable|deadlocked)\b|"
                 r"\bheartbeat\s+lost\b|\blost\s+heartbeat\b|"
                 r"\bnot\s+working\b|\bnever\s+"
                 r"(started|ran|running|present|alive)\b|"
                 r"\bno\s+longer\b|\bisn'?t\b|\bain'?t\b|"
                 r"\bnot\s+(responding|found)\b|"
                 r"\btimed?\s*out\b|\btimeout\b|[✗✘❌]|"
                 r"\b(alive|present|running|installed|"
                 r"registered)\s*[:=]\s*(false|no|0|off)\b|"
                 r"kill switch|crash-loop backoff",
                 _neg) for _neg in _neg_variants):
        return [Check("autostart", FAIL,
                      f"autostart journal last line reports "
                      f"not-alive: {last[:120]}")]
    if any(re.search(r"\bfail\w*\b|\braised\b|\berror\b|"
                     r"\bexception\b|\btraceback\b|"
                     r"\bpanic\b|\bsegfault\b|\bcrash\w*\b|"
                     r"\bunknown\b|refusing to start", v)
           for v in _canon_variants):
        return [Check("autostart", FAIL,
                      f"autostart journal last line reports "
                      f"failure: {last[:120]}")]
    # Word boundaries: "taskbar"/"ticklish"/"presenting"
    # contain the proof words as substrings and read PASS.
    if not re.search(r"\b(goldenswing|watchdog|tasks?|tick|"
                     r"alive|present|installed|registered|"
                     r"register|spawn\w*|supervisor)\b",
                     canon):
        # A fresh line about nothing ("hello world") is not a
        # watchdog tick — content must name the survival proof.
        return [Check("autostart", FAIL,
                      "autostart journal last line names no "
                      f"watchdog/task proof: {last[:120]}")]
    # The watchdog journals every 5-minute tick; a journal whose
    # last line is old means the tasks are gone/disabled even
    # though the file exists — presence alone is not survival.
    # Freshness is judged against the snapshot clock when one
    # is carried.  Without one, only an absurd stamp (before
    # this engine existed, or past 2100) is judged — a 2020
    # stamp read PASS beside no clock at all (c5b); a merely
    # old stamp with no clock proves nothing either way.
    if snap.get("now_iso") is None:
        stamp = _parse_stamp(last.split(" ", 1)[0])
        if stamp is not None and not 2025 <= stamp.year <= 2100:
            return [Check(
                "autostart", WARN,
                "autostart journal stamp absurd "
                f"({last[:80]}) — freshness unproven")]
    if snap.get("now_iso") is not None:
        now = _parse_stamp(snap.get("now_iso"))
        stamp = _parse_stamp(last.split(" ", 1)[0])
        wall = datetime.now(timezone.utc)
        if now is not None and (now.year > 2100
                                or now > wall + timedelta(days=14)):
            now = None  # forged future clock pair read PASS
        if stamp is not None and (stamp.year > 2100
                                  or stamp > wall
                                  + timedelta(days=14)):
            stamp = None
        if now is None or stamp is None:
            return [Check("autostart", WARN,
                          "autostart journal freshness unproven — "
                          f"unreadable stamp/clock ({last[:80]})")]
        age_s = (now - stamp).total_seconds()
        if age_s < -300:
            return [Check("autostart", WARN,
                          "autostart journal stamp is in the "
                          f"future ({last[:80]}) — clock skew, "
                          "freshness unproven")]
        if age_s > 1200:  # 5-min tick: 20m silent = tasks gone
            return [Check("autostart", WARN,
                          f"autostart journal STALE — last tick "
                          f"{age_s / 3600:.1f}h ago ({last[:80]}); "
                          "watchdog tasks may be gone or disabled")]
    return [Check("autostart", PASS,
                  f"journal present; last: {last}")]


def _export_fx_checks(snap: dict) -> list[Check]:
    fx = _section(snap, "export_fx")
    if fx is not None and _respelled_keys(
            fx, ("registered", "parse_ok", "parse_error",
                 "symbols")):
        return [Check("export_fx", FAIL,
                      "respelled duplicate export_fx key(s) — "
                      "registration state contradicts itself")]
    if fx is None or fx.get("registered") is not True:
        return [Check("export_fx", FAIL, "/export_fx not registered")]
    if fx.get("parse_ok") is not True:
        return [Check("export_fx", FAIL,
                      f"arg parse broken: {fx.get('parse_error')}")]
    _perr = fx.get("parse_error")
    if _perr is not None and not (type(_perr) is str
                                  and not _perr.strip()):
        # parse_ok beside a recorded parse error contradicts
        # itself; the error is the evidence (c5b).
        return [Check("export_fx", FAIL,
                      f"arg parse error recorded beside "
                      f"parse_ok: {_perr}")]
    symbols = _exact_int(fx.get("symbols"))
    if symbols is None:
        return [Check("export_fx", WARN,
                      "/export_fx registered, args parse, "
                      "symbol count unreadable")]
    if symbols > 100_000:
        return [Check("export_fx", FAIL,
                      "/export_fx symbol count corrupt: "
                      f"{_count_text(symbols)}")]
    if symbols < 1:
        return [Check("export_fx", FAIL,
                      "/export_fx registered but exports "
                      f"{symbols} symbols — nothing to export")]
    return [Check("export_fx", PASS,
                  "/export_fx registered, args parse "
                  f"({symbols} symbols)")]


def _registry_checks(snap: dict) -> list[Check]:
    reg = _section(snap, "registry")
    if reg is not None and _respelled_keys(
            reg, ("total", "executing", "disabled")):
        return [Check("registry", FAIL,
                      "respelled duplicate registry key(s) — "
                      "roster truth unproven")]
    if reg is None:
        return [Check("registry", WARN, "registry counts unreadable")]
    total = _exact_int(reg.get("total"))
    executing = _exact_int(reg.get("executing"))
    if total is None or executing is None:
        return [Check("registry", WARN, "registry counts unavailable")]
    if total <= 0 or total > 100_000 or executing < 0 \
            or executing > total:
        return [Check("registry", FAIL,
                      "registry counts corrupt: "
                      f"{_count_text(executing)}/"
                      f"{_count_text(total)} executing — roster "
                      "truth unproven")]
    if executing == 0:
        return [Check("registry", FAIL,
                      f"0/{total} playbooks executing — engine "
                      "takes nothing")]
    disabled = _str_list(reg.get("disabled"))
    if disabled is None:
        return [Check("registry", WARN,
                      f"{executing}/{total} executing; disabled "
                      "list unreadable")]
    if disabled:
        if len({_canon(d.strip()) for d in disabled}) \
                != len(disabled) \
                or any(not d.strip() for d in disabled):
            return [Check("registry", FAIL,
                          f"{executing}/{total} executing; "
                          f"disabled list carries duplicates/"
                          f"blanks — roster truth unproven")]
        if len(disabled) > total - executing:
            # Executing already excludes the disabled, so more
            # disabled than non-executing (incl. all-executing
            # beside a disabled name) is impossible (c5b).
            return [Check("registry", FAIL,
                          f"{executing}/{total} executing beside "
                          f"{len(disabled)} disabled — roster "
                          "truth unproven")]
        return [Check("registry", WARN,
                      f"{executing}/{total} executing; disabled: "
                      f"{', '.join(disabled)}")]
    if executing < total:
        # Subset executing with nothing disabled: a narrowed
        # execute list or a roster that never covered the
        # registry — never a silent PASS (29/74 read PASS live).
        return [Check("registry", WARN,
                      f"{executing}/{total} executing — "
                      f"{total - executing} registered playbook(s) "
                      "not executing and none disabled")]
    return [Check("registry", PASS, f"{executing}/{total} executing")]


def _account_checks(snap: dict) -> list[Check]:
    acct = _section(snap, "account")
    if acct is None:
        return [Check("account", WARN,
                      "account read unreadable — demo/equity "
                      "unproven")]
    mode = _exact_int(acct.get("trade_mode"))
    equity = _finite(acct.get("equity"))
    out = []
    _fresh = _stamp_issue(acct, snap, "account")
    if _fresh:
        out.append(Check("account", WARN, _fresh))
    if mode == 2:
        out.append(Check("account", WARN,
                         "LIVE account (trade_mode=2), not demo"))
    elif mode != 0:
        out.append(Check("account", WARN,
                         f"trade_mode={acct.get('trade_mode')!r} "
                         "(expected 0=demo)"))
    if acct.get("equity") is None:
        out.append(Check("account", WARN,
                         "equity unknown — account read incomplete"))
    elif equity is None:
        out.append(Check("account", WARN,
                         "equity unreadable — account read "
                         "incomplete"))
    elif equity <= 0:
        out.append(Check("account", FAIL, f"equity {equity}"))
    elif equity < 0.01:
        out.append(Check("account", WARN,
                         f"equity {equity} below one cent — "
                         "account cannot fund a min lot"))
    elif equity > 1e12:
        out.append(Check("account", WARN,
                      "equity corrupt/huge — account read "
                      "unproven"))
    for key in ("balance", "margin_free", "free_margin"):
        if key not in acct or acct.get(key) is None:
            continue
        val = _finite(acct.get(key))
        if val is None or abs(val) > 1e12:
            out.append(Check("account", WARN,
                             f"{key} unreadable — account read "
                             "incomplete"))
        elif val < 0:
            out.append(Check(
                "account", FAIL if key != "balance" else WARN,
                f"{key} {val:.2f} — account read inconsistent "
                "with a healthy demo"))
        elif key in ("margin_free", "free_margin") \
                and equity is not None and equity > 0 \
                and val > equity + 0.01:
            # Free margin is equity minus used margin; above
            # equity the read is fabricated/corrupt (modes5c:
            # margin_free 99999 beside equity 52.79 read PASS).
            out.append(Check(
                "account", WARN,
                f"{key} {val:.2f} above equity {equity:.2f} — "
                "account read inconsistent"))
    if "margin_used" in acct and acct.get("margin_used") \
            is not None:
        _mu = _finite(acct.get("margin_used"))
        _free0 = _finite(acct.get("margin_free")) \
            if _finite(acct.get("margin_free")) is not None \
            else _finite(acct.get("free_margin"))
        if _mu is None or _mu < 0 or (
                equity is not None and equity > 0
                and (_mu > equity + 0.01 or (
                    _free0 is not None
                    and abs(_free0 + _mu - equity)
                    > max(0.01, 0.001 * equity)))):
            # Free + used margin is equity by definition
            # (risk9c: margin_used 9999 beside equity 100 /
            # free 100 read PASS).
            out.append(Check(
                "account", WARN,
                "margin_used incoherent with equity/free "
                "margin — account read inconsistent"))
    if "floating_pnl" in acct and acct.get(
            "floating_pnl") is not None:
        _fl = _finite(acct.get("floating_pnl"))
        _bal0 = _finite(acct.get("balance"))
        if _fl is None or (equity is not None
                           and _bal0 is not None
                           and abs(_fl - (equity - _bal0))
                           > 0.01):
            out.append(Check(
                "account", WARN,
                "floating_pnl incoherent with equity/"
                "balance — account read inconsistent"))
    _mf = _finite(acct.get("margin_free"))
    _fm = _finite(acct.get("free_margin"))
    if _mf is not None and _fm is not None \
            and abs(_mf - _fm) > 0.01:
        # Two aliases for one read disagreeing: one is stale
        # or forged, and each alone passed (c5b).
        out.append(Check("account", WARN,
                         f"margin_free {_mf:.2f} disagrees with "
                         f"free_margin {_fm:.2f} — account read "
                         "inconsistent"))
    _bal = _finite(acct.get("balance"))
    _free = _mf if _mf is not None else _fm
    if _bal is not None and _free is not None \
            and equity is not None and equity > 0 \
            and abs(_free - equity) <= 0.01 \
            and abs(_bal - equity) > 0.01:
        # Free margin == equity means no open position, so
        # balance must equal equity; a balance far away is a
        # fabricated read (c5b).
        out.append(Check("account", WARN,
                         f"balance {_bal:.2f} beside equity "
                         f"{equity:.2f} with full free margin — "
                         "account read inconsistent"))
    # Identity/connection facts the real account read carries:
    # disconnected beside a stale equity, blank currency, zero
    # leverage or a junk login all read PASS (c5b2).  Absent is
    # unknown (older shapes omit them); present-corrupt is not.
    if "connected" in acct and acct.get("connected") is not None:
        if acct.get("connected") is False:
            out.append(Check(
                "account", FAIL,
                "terminal disconnected — equity read is stale"))
        elif acct.get("connected") is not True:
            out.append(Check(
                "account", WARN,
                "connected flag unreadable — account read "
                "unproven"))
    if "currency" in acct and acct.get("currency") is not None:
        _cur = acct.get("currency")
        if type(_cur) is not str \
                or not re.fullmatch(r"[A-Za-z]{3}",
                                    _cur.strip()):
            # "not-a-currency!"/emoji read PASS under a length
            # bound (modes6c); MT5 currencies are 3 letters
            # (USD, USC cents, EUR).  Junk is a corrupt read.
            out.append(Check("account", WARN,
                             "currency unreadable — account "
                             "read unproven"))
    if "leverage" in acct and acct.get("leverage") is not None:
        _lev = _finite(acct.get("leverage"))
        if _lev is None or not 1 <= _lev <= 1_000_000:
            out.append(Check("account", WARN,
                             "leverage unreadable/corrupt — "
                             "account read unproven"))
    if "login" in acct and acct.get("login") is not None:
        _login = _exact_int(acct.get("login"))
        if _login is None or not 0 < _login < 2**63:
            out.append(Check("account", WARN,
                             "login unreadable/corrupt — "
                             "account read unproven"))
    if not out:
        out.append(Check("account", PASS,
                         f"demo, equity {equity}"))
    return out



_CONFIG_FIELDS = (
    "allow_live", "paused", "news_pause_enabled",
    "entry_gates_enabled", "startup_gate_enabled",
    "hierarchy_required", "hot_scalp_live_enabled",
    "risk_pct", "max_daily_trades", "max_hourly_trades",
    "max_positions", "friday_close_hour",
    "friday_close_action", "margin_shield_pct",
    "margin_buffer_pct", "poll_interval_seconds")
_CONFIG_SECRET_KEYS = frozenset({
    "dashboard_token", "password", "token", "secret",
    "login", "api_key", "bot_token"})


def _config_checks(snap: dict) -> list[Check]:
    """Env/config authority state (config6b): preflight had no
    config row at all, so allow_live armed, every gate off,
    junk risk/caps — and even a secret riding the snapshot —
    read a green headline.  Absent config key = legacy
    snapshot shape (no row); the live builder always supplies
    it.  Present-but-junk is FAIL, armed/off is WARN named."""
    if "config" not in snap:
        return []
    cfg = snap.get("config")
    if type(cfg) is not dict:
        return [Check("config", FAIL,
                      "config snapshot unreadable — authority "
                      "state cannot be proven")]
    def _key_label(k):
        # A forged key name must not forge a render line.
        label = "".join(
            c if c.isascii() and (c.isalnum() or c in "_.-")
            else "?" for c in str.__str__(k))
        return label.strip()[:48] or "unprintable"

    secret_keys = [_key_label(k) for k in cfg if type(k) is str
                   and (_canon(k.strip()) in _CONFIG_SECRET_KEYS
                        or re.search(
                            r"token|secret|password|passwd|"
                            r"api[_-]?key|private[_-]?key|"
                            r"credential|authorization",
                            _canon(k.strip())))]
    # Bytes/non-str keys are unreadable authority rows too
    # (config7b): {b"token": ...} rode past the str-only scan.
    secret_keys += ["non-text key" for k in cfg
                    if type(k) is not str]
    if secret_keys:
        # Name the key, never the value.
        return [Check("config", FAIL,
                      "secret key(s) in config snapshot: "
                      f"{', '.join(secret_keys)} — secrets never "
                      "ride preflight/journal/Telegram")]
    # Unknown keys are unjudged authority (config7b):
    # max_drawdown_pct=0.99 / demo=False / owner_id beside the
    # honest fields read PASS because only known fields were
    # read.  The snapshot shape is exact.
    unknown = [_key_label(k) for k in cfg
               if k not in _CONFIG_FIELDS]
    if unknown:
        return [Check("config", FAIL,
                      "unknown key(s) in config snapshot: "
                      f"{', '.join(unknown)} — authority state "
                      "cannot be proven")]
    respelled = _respelled_keys(cfg, _CONFIG_FIELDS)
    missing = [k for k in _CONFIG_FIELDS if k not in cfg]
    if respelled or missing:
        return [Check("config", FAIL,
                      "config snapshot "
                      + (f"respelled key(s): {', '.join(respelled)} "
                         if respelled else "")
                      + (f"missing field(s): {', '.join(missing)}"
                         if missing else "")
                      + " — authority state cannot be proven")]
    junk = []
    for key in ("allow_live", "paused", "news_pause_enabled",
                "entry_gates_enabled", "startup_gate_enabled",
                "hierarchy_required", "hot_scalp_live_enabled"):
        if type(cfg[key]) is not bool:
            junk.append(key)
    risk = _finite(cfg["risk_pct"])
    if risk is None or not 0.0 <= risk <= 0.10:
        junk.append("risk_pct")
    for key, lo, hi in (("max_daily_trades", 0, 100000),
                        ("max_hourly_trades", 0, 100000),
                        ("max_positions", 1, 3),
                        ("friday_close_hour", 0, 23)):
        val = _exact_int(cfg[key])
        if val is None or type(cfg[key]) is not int \
                or not lo <= val <= hi:
            junk.append(key)
    if type(cfg["friday_close_action"]) is not str \
            or cfg["friday_close_action"] not in ("hold", "close"):
        junk.append("friday_close_action")
    for key in ("margin_shield_pct", "margin_buffer_pct"):
        val = _finite(cfg[key])
        if val is None or not 0.0 <= val <= 100.0:
            junk.append(key)
    poll = _finite(cfg["poll_interval_seconds"])
    if poll is None or not 0.0 < poll <= 3600.0:
        junk.append("poll_interval_seconds")
    if junk:
        return [Check("config", FAIL,
                      f"junk config value(s): {', '.join(junk)} "
                      "— authority state cannot be proven")]
    warns = []
    if cfg["allow_live"]:
        warns.append("allow_live ON — real-money authority "
                     "armed; demo-only rests on the account")
    if cfg["paused"]:
        warns.append("paused — engine takes nothing")
    if not cfg["hot_scalp_live_enabled"]:
        warns.append("hot_scalp_live OFF — sleeve takes nothing")
    for key, label in (("news_pause_enabled", "news_pause"),
                       ("entry_gates_enabled", "entry_gates"),
                       ("startup_gate_enabled", "startup_gate"),
                       ("hierarchy_required", "hierarchy")):
        if not cfg[key]:
            warns.append(f"{label} OFF")
    if cfg["margin_shield_pct"] < 0.01:
        warns.append("margin_shield_pct ~0 — margin shield "
                     "effectively disabled")
    if cfg["margin_buffer_pct"] < 0.01:
        warns.append("margin_buffer_pct ~0 — margin buffer "
                     "effectively disabled")
    if risk > 0.05:
        warns.append(f"risk_pct {risk:.1%} above half the "
                     "10% cap")
    if warns:
        return [Check("config", WARN, "; ".join(warns))]
    return [Check("config", PASS,
                  f"demo-only authority, gates on, "
                  f"risk {risk:.1%}, friday "
                  f"{cfg['friday_close_action']} "
                  f"{cfg['friday_close_hour']:02d}:00")]


_CHECKS = (
    ("timeframes", _tf_checks),
    ("warmup", _warmup_checks),
    ("risk halt", _risk_checks),
    ("mirror scoping", _mirror_checks),
    ("telegram", _telegram_checks),
    ("autostart", _autostart_checks),
    ("export_fx", _export_fx_checks),
    ("registry", _registry_checks),
    ("account", _account_checks),
    ("config", _config_checks),
)


def _snapshot_snap(snap: dict) -> dict:
    """One frozen read of the startup snapshot (risk7c TOCTOU):
    a recipients/warm generator consumed by a later check
    latched snap["risk"]["halted"] after the risk row had
    already read PASS.  Consume iterables first (copying rows
    as they yield), then copy plain sections — every mutation
    during consumption is in the copy the checks judge."""
    out = dict(snap)
    for key, value in list(out.items()):
        if type(value) in _BUILTIN_ITERS or isinstance(
                value, types.GeneratorType):
            items = []
            try:
                for item in value:
                    items.append(dict(item)
                                 if type(item) is dict else item)
                    if len(items) > 10000:
                        items = []
                        break
            except (Exception, SystemExit):  # noqa: BLE001
                items = []  # raising stream; KI propagates
            out[key] = items
    for key, value in list(out.items()):
        if type(value) is dict:
            out[key] = {
                k: (dict(v) if type(v) is dict else
                    list(v) if type(v) in (list, tuple) else v)
                for k, v in value.items()}
        elif type(value) in (list, tuple, set, frozenset):
            out[key] = [dict(v) if type(v) is dict else v
                        for v in value]
    return out


def run_preflight(snap: dict) -> list[Check]:
    if type(snap) is not dict:
        return [Check("preflight", FAIL,
                      "startup snapshot unreadable — no check "
                      "could run")]
    snap = _snapshot_snap(snap)
    checks: list[Check] = []
    _resp_top = _respelled_keys(snap, (
        "expected_tfs", "frame_bars", "warm_report", "risk",
        "alert_recipients", "sender_modes", "owner_gate_set",
        "config", "autostart", "export_fx", "registry",
        "account", "now_iso"))
    if _resp_top:
        checks.append(Check(
            "preflight", FAIL,
            "respelled duplicate snapshot key(s): "
            f"{', '.join(_resp_top)} — startup state "
            "contradicts itself"))
    for name, fn in _CHECKS:
        try:
            checks.extend(fn(snap))
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            checks.append(Check(name, FAIL,
                                f"check itself broke: {exc!r}"))
    return checks


def _clean_text(value, cap: int = 300) -> str:
    """One line, no forged rows: embedded newlines/control in a
    name/detail/version must not inject fake verdict lines.
    Unicode line/paragraph separators and bidi overrides forge
    rows just as well (config4b); length is capped so a huge
    detail cannot push the report past Telegram's limit."""
    try:
        # str.__str__ reads a subclass's stored text, never a
        # lying __str__/strip override (c5b).
        text = str.__str__(value) if isinstance(value, str) \
            else str(value)
    except (Exception, SystemExit):  # noqa: BLE001 — evil
        return "?"  # __str__; KeyboardInterrupt propagates
    text = re.sub(
        r"[\x00-\x1f\x7f\u0085\u2028\u2029\u202a-\u202e"
        r"\u2066-\u2069\u200b-\u200f\ufeff]+", " ", text).strip()
    return _redact(text)[:cap]


def render_preflight(checks, *, code_version: str = "") -> str:
    rows: list[Check] = []
    # Stream iterators row by row (modes7c TOCTOU): collecting
    # a generator first let it mutate an already-yielded row
    # FAIL->PASS before the verdict read it.
    if type(checks) in _BUILTIN_ITERS or isinstance(
            checks, types.GeneratorType):
        def _stream():
            for count, item in enumerate(checks, 1):
                if count > 10000:
                    raise ValueError("check stream too long")
                yield item
        materialized = _stream()
    else:
        materialized = _materialize(checks)
    if materialized is not None:
        try:
            _iter_rows = iter(materialized)
            while True:
                try:
                    c = next(_iter_rows)
                except StopIteration:
                    break
                try:
                    name = getattr(c, "name", None)
                    status = getattr(c, "status", None)
                    detail = getattr(c, "detail", "")
                except (Exception, SystemExit):  # noqa: BLE001
                    rows.append(Check("?", FAIL,
                                      "check row unreadable"))
                    continue
                _name = (_clean_text(name, 80)
                         if type(name) is str else "")
                # A PASS row whose name/detail is unreadable
                # (subclass liar, junk detail, "?") proves no
                # check ran — it must not count green (c5b2).
                _readable = bool(_name) and _name != "?" \
                    and type(detail) is str
                _detail_canon = re.sub(
                    r"\b(?:not|no|never)\s+(?:halted|halt|blocked|"
                    r"paused|degraded|unknown|unproven|corrupt|"
                    r"stale|missing|disabled|denied|frozen|"
                    r"locked|suspended|warnings?|errors?|"
                    r"failures?|unreadable|disconnected|"
                    r"offline|empty)\b|"
                    r"\b0\s+(?:warn\w*|fail\w*|error\w*|unknown|"
                    r"missing)\b|"
                    r"\bhalt\s+cleared\b|"
                    r"\bno\s+halt\b", " ",
                    _canon(detail) if type(detail) is str else "")
                # Separator/spaced spellings are the same claim
                # (risk7c: "halt_active", "H A L T latched",
                # "needs_review: t1" rendered green).
                _spaced_variants = [
                    re.sub(r"[^a-z0-9]+", " ", v)
                    for v in _leet_variants(_detail_canon)]
                _spaced = _spaced_variants[0]
                _squashed_variants = [
                    v.replace(" ", "")
                    for v in _spaced_variants]
                _squashed = _squashed_variants[0]
                _name_squashed = re.sub(
                    r"[^a-z0-9]", "", _canon(_name))
                # Unknown/corrupt/stale beside PASS is the
                # same contradiction (risk8c: every one of
                # these details rendered a green headline).
                _detail_halt = any(bool(re.search(
                    r"\bhalt\w*\b|\bblocked\b|\bdegraded\b|"
                    r"\bkill switch\b|\bnot ready\b|"
                    r"\bneeds review\b|"
                    r"\bmanual (?:review|clearance)\b|"
                    r"\brisk denied\b|\bentries stopped\b|"
                    r"\btakes nothing\b|"
                    r"\bguard state inconsistent\b|"
                    r"\bpreflight failed\b|"
                    r"\bunknown\b|\bunproven\b|\bcorrupt\w*\b|"
                    r"\bstale\b|\bdisconnected\b|\boffline\b|"
                    r"\berrors?\b|\bfailed\b|\bfailures?\b|"
                    r"\bmissing\b|\bdisabled\b|\bdenied\b|"
                    r"\bunreadable\b|\bassumed\b|\bempty\b|"
                    r"\bfrozen\b|\blocked\b|\bsuspended\b|"
                    r"\btripped\b|\bwarnings?\b|\bstopped\b|"
                    r"\bnot verified\b|\bno data\b|"
                    r"\bclearance required\b|"
                    r"\breview required\b|"
                    r"\bcircuit breaker\b", _spaced))
                    for _spaced in _spaced_variants) or any(
                    w in _squashed
                    for _squashed in _squashed_variants
                    for w in (
                        "halt", "needsreview", "manualreview",
                        "manualclearance", "killswitch",
                        "notready", "unknown", "unproven",
                        "corrupt", "disconnected",
                        "clearancerequired",
                        "reviewrequired")) or (
                    type(detail) is str and any(
                        mark in detail for mark in
                        ("⛔", "⚠", "🔴", "🟡")))
                _name_halt = _name_squashed not in (
                    "riskhalt", "preflight") and any(
                    w in _name_squashed for w in (
                        "halt", "needsreview", "manualreview",
                        "killswitch", "unknown", "corrupt",
                        "stale", "disabled", "frozen"))
                if status == PASS and type(status) is str \
                        and _readable and (_detail_halt
                                           or _name_halt):
                    # A PASS row whose own name/detail says
                    # halted / blocked / needs-review (any
                    # respelling, modes7c+risk7c) contradicts
                    # itself — the detail is the evidence.
                    # Honest negations ("not halted, loss
                    # streak 1") are stripped first.
                    status = FAIL
                rows.append(Check(
                    _name if _name else "?",
                    # Exact str only: an object whose __eq__ claims
                    # "PASS" forged a green headline (config4b).
                    status if type(status) is str
                    and status in (PASS, WARN, FAIL)
                    and _readable else FAIL,
                    _clean_text(detail)
                    if type(detail) is str else "?"))
        except (Exception, SystemExit):  # noqa: BLE001
            rows.append(Check("?", FAIL,
                              "check stream unreadable"))
    if len({(c.name, c.status, c.detail) for c in rows}) \
            != len(rows):
        # Exact-duplicate rows are copies, not checks: nine
        # copies of one PASS row rendered a green headline
        # with eight checks never run (c5b).
        rows.append(Check("preflight", FAIL,
                          "duplicate check rows — report "
                          "unproven"))
    _pass_names = [re.sub(r"[^a-z0-9]", "", _canon(c.name))
                   for c in rows if c.status == PASS]
    if len(set(_pass_names)) != len(_pass_names):
        # Same check PASSing twice under distinct details is
        # copies, not checks: nine "account" PASS rows
        # rendered green with eight checks never run (c5b2).
        # (WARN/FAIL rows may repeat a name — timeframes and
        # account legitimately emit several.)
        rows.append(Check("preflight", FAIL,
                          "duplicate PASS check rows — report "
                          "unproven"))
    if len(rows) > 100:
        # The real preflight emits ~10 rows; hundreds of forged
        # PASS rows are a corrupt report, not a green one.
        rows = rows[:100] + [Check(
            "preflight", FAIL,
            "check count corrupt (>100 rows) — report unproven")]
    if not rows:
        rows = [Check("preflight", FAIL,
                      "no checks ran — startup state unproven")]
    fails = [c for c in rows if c.status == FAIL]
    warns = [c for c in rows if c.status == WARN]
    passes = [c for c in rows if c.status == PASS]
    verdict = ("🔴 PREFLIGHT FAILED" if fails else
               "🟡 PREFLIGHT PASSED WITH WARNINGS" if warns else
               "🟢 PREFLIGHT PASSED")
    lines = [(f"{verdict} — {len(passes)} pass, {len(warns)} warn, "
              f"{len(fails)} fail")]
    if type(code_version) is str \
            and _clean_text(code_version, 80):
        lines.append(f"code: {_clean_text(code_version, 80)}")
    shown = (fails + warns)[:20]
    for c in shown:
        lines.append(f"{'🔴' if c.status == FAIL else '🟡'} "
                     f"{c.name}: {c.detail}")
    if len(fails) + len(warns) > len(shown):
        lines.append(f"…and {len(fails) + len(warns) - len(shown)}"
                     " more warn/fail rows")
    if passes:
        line = "✅ " + " · ".join(
            f"{c.name} ({c.detail})" if c.detail else c.name
            for c in passes)
        lines.append(line[:1000])
    return "\n".join(lines)[:3900]
