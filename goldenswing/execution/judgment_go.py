"""The judgment's Go rung (owner order 2026-12-04 — stop
forcing Python; the judgment core first).

The verdict is CODE, always (execution/judgment.py) — the Go
rung is the SAME code in Go, not a new judgment: one evaluation
per process, JSON in on stdin, the verdict JSON out on stdout
(goldenswing/execution/judgment_go/gsjudgment). The Python rung
stays as the fallback AND the reference: when the Go binary is
unavailable, or a Go call fails for any reason, the Python
rung decides — a failed rung never decides a trade by failing,
and the runner's authority seam fails closed above this.

Wiring: the engine calls :func:`evaluate_judgment_rung` from
``_judgment_evaluate``. Strict mode (``GS_JUDGMENT_STRICT=1``,
prove-only) runs BOTH rungs per call and raises on any verdict
difference, so the fallback can never silently mask a port
difference while the port is being proven.

Binary resolution: ``GS_JUDGMENT_GO_BIN`` wins; else
``goldenswing/execution/judgment_go/gsjudgment`` beside this
file (``.exe`` on Windows). The binary is a build artifact —
built by ``go build`` from the Go source in the same directory,
never hand-edited, never committed as a blob.
"""
from __future__ import annotations

import base64
import binascii
import html
import json
import math
import os
import re
import subprocess
import sys
import unicodedata

from .judgment import (
    _KNOWN_READ_NAMES,
    CHART_BARS,
    CONFIDENCE_UNCALIBRATED_CAP,
    EXPECTED_R_CAP,
    evaluate_judgment,
)


def _exact_str(v):
    return str.__str__(v) if isinstance(v, str) else None


def _dict(v):
    if not isinstance(v, dict) or dict.__len__(v) > 10000:
        return {}
    return dict(dict.items(v))


def _seq(v, cap):
    if isinstance(v, list):
        if list.__len__(v) > cap:
            return None
        return [list.__getitem__(v, i)
                for i in range(list.__len__(v))]
    if isinstance(v, tuple):
        if tuple.__len__(v) > cap:
            return None
        return [tuple.__getitem__(v, i)
                for i in range(tuple.__len__(v))]
    if v is not None and not isinstance(
            v, (str, bytes, bytearray, dict)) \
            and hasattr(v, "__iter__"):
        # Deque/view/custom-iterable dress is the
        # container it carries (judge13c), bounded.
        rows = []
        try:
            for item in v:
                rows.append(item)
                if len(rows) > cap:
                    return None
        except Exception:  # noqa: BLE001 - unreadable
            return None
        return rows
    return None


def _fin(v):
    from decimal import Decimal
    from fractions import Fraction
    if type(v) is Fraction:
        try:
            out = float(v)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if type(v) is Decimal:
        if not v.is_finite():
            return None
        out = float(v)
        return out if math.isfinite(out) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float.__float__(v) if isinstance(v, float) \
            else float(int.__int__(v))
    except OverflowError:
        return None
    return f if math.isfinite(f) else None

__all__ = [
    "JudgmentGoError",
    "evaluate_judgment_go",
    "evaluate_judgment_rung",
    "go_available",
    "go_bin_path",
]

#: One evaluation's wall-clock budget. A verdict is pure math
#: over a few hundred bars; 10s is generous, and a hung rung
#: must never stall the order path — the seam fails closed.
_GO_TIMEOUT_S = 10.0


class JudgmentGoError(RuntimeError):
    """The Go rung could not produce a verdict (missing binary,
    timeout, malformed output). The caller falls back to the
    Python rung; in strict mode this error is the prove
    failure, not a fallback."""


def go_bin_path():
    """The gsjudgment binary: env override, else the build
    artifact beside the Go source (``.exe`` on Windows)."""
    override = (os.environ.get("GS_JUDGMENT_GO_BIN") or "").strip()
    if override:
        return override
    here = os.path.dirname(os.path.abspath(__file__))
    name = "gsjudgment.exe" if sys.platform == "win32" \
        else "gsjudgment"
    return os.path.join(here, "judgment_go", name)


_GO_AVAILABLE = None


def go_available() -> bool:
    """True when the Go binary exists and is executable. Cached
    per process (a missing binary is not re-probed per tick)."""
    global _GO_AVAILABLE
    if _GO_AVAILABLE is None:
        try:
            path = go_bin_path()
            _GO_AVAILABLE = os.path.isfile(path) and os.access(
                path, os.X_OK)
        except (OSError, ValueError):
            _GO_AVAILABLE = False
    return _GO_AVAILABLE


def _plain_snapshot(value, _depth=0, _budget=None):
    """Deep copy of plain containers BEFORE any callback
    (isoformat/item/to_dict) can run (judge10b: a forged
    isoformat mutated a nested sibling dict that the
    top-level snapshot still referenced).  Non-container
    objects ride as-is; cycles/depth/budget -> None."""
    if _budget is None:
        _budget = [100000]
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 64:
        return None
    if isinstance(value, dict):
        if dict.__len__(value) > 10000:
            return None
        return {k: _plain_snapshot(v, _depth + 1, _budget)
                for k, v in dict.items(value)}
    if isinstance(value, (list, tuple)) or (
            value is not None and not isinstance(
                value, (str, bytes, bytearray, dict, set,
                        frozenset))
            and hasattr(value, "__iter__")
            and not hasattr(value, "isoformat")
            and not hasattr(value, "item")):
        rows = _seq(value, 10000)
        if rows is None:
            return None
        return [_plain_snapshot(v, _depth + 1, _budget)
                for v in rows]
    if isinstance(value, (set, frozenset)):
        if len(value) > 10000:
            return None
        return [_plain_snapshot(v, _depth + 1, _budget)
                for v in sorted(value, key=lambda v: (
                    str(type(v)), repr(v)))]
    return value


def _jsonable(value, _seen=None, _depth=0):
    """The request as plain JSON data: numpy scalars -> Python
    scalars, pandas Timestamps -> ISO strings, NaN/Inf/huge
    ints -> None, sets -> sorted lists, Decimal -> float,
    circular refs -> None (never RecursionError into the
    fallback), dict keys stringified with FIRST voice winning
    on collision (1/'1'/True must not silently overwrite)."""
    if _depth == 0 and _seen is None:
        value = _plain_snapshot(value)
    if value is None or type(value) is bool:
        return value
    if isinstance(value, str):
        text = str.__str__(value)
        return text if len(text) <= 1_000_000 else None
    if isinstance(value, float):
        f = float.__float__(value)
        return f if math.isfinite(f) else None
    if isinstance(value, int):
        value = int.__int__(value)
        return value if abs(value) <= 2 ** 63 - 1 else None
    if _depth > 64:
        return None
    _seen = _seen if _seen is not None else set()
    if isinstance(value, dict):
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        if dict.__len__(value) > 10000:
            return None
        out = {}
        _canon_seen = set()
        # Snapshot before any callback (isoformat/item)
        # can mutate siblings (judge9b), and the EXACT
        # spelling wins over a respelling whatever the
        # order ({"Direction": -1, "direction": 1} read
        # -1 in Go, 1 in Python).
        _items = list(dict.items(value))

        def _canon_of(key):
            text = html.unescape(key)
            text = re.sub(
                r"%([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), text)
            text = re.sub(
                r"\\U([0-9A-Fa-f]{8})",
                lambda m: chr(int(m.group(1), 16))
                if int(m.group(1), 16) <= 0x10FFFF else " ",
                text)
            text = re.sub(
                r"\\u([0-9A-Fa-f]{4})",
                lambda m: chr(int(m.group(1), 16)), text)
            text = re.sub(
                r"=([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), text)
            # A whole encoded key is the key it encodes
            # (judge10b).
            _stripped = text.strip()
            if len(_stripped) >= 2 and re.fullmatch(
                    r"[A-Za-z0-9+/_-]+={0,2}", _stripped) \
                    and len(_stripped.rstrip("=")) % 4 != 1:
                _pad = "=" * (-len(_stripped.rstrip("=")) % 4)
                try:
                    _raw = base64.b64decode(
                        _stripped.rstrip("=") + _pad,
                        altchars=b"-_")
                    _word = _raw.decode("ascii")
                except (binascii.Error, ValueError,
                        UnicodeDecodeError):
                    _word = ""
                if _word and re.fullmatch(
                        r"[A-Za-z0-9_.-]+", _word) \
                        and base64.b64encode(_raw).decode(
                        ).rstrip("=") == _stripped.rstrip(
                            "=").replace("-", "+").replace(
                            "_", "/"):
                    text = _word
            text = unicodedata.normalize("NFKD", text)
            text = "".join(
                ch for ch in text
                if unicodedata.category(ch)
                not in ("Cf", "Mn", "Me"))
            return "".join(
                ch for ch in unicodedata.normalize(
                    "NFKC", text).lower() if ch.isalnum())

        # Demote ONLY respelled string keys: a non-string key
        # (1/True/1.0) stringifies exactly, so promoting an
        # exact string twin ahead of it would break first-voice
        # ({1: "long", "1": "short"} must stay "long"); stable
        # sort keeps insertion order among exact voices.
        _items.sort(key=lambda kv: 1 if isinstance(kv[0], str)
                    and str.__str__(kv[0])
                    != _canon_of(str.__str__(kv[0])) else 0)
        for k, v in _items:
            if isinstance(k, str):
                key = str.__str__(k)
            elif type(k) is bool:
                key = str(k)
            elif isinstance(k, int):
                key = str(int.__int__(k))
            elif isinstance(k, float):
                key = str(float.__float__(k))
            else:
                continue
            if key in out:
                continue
            # Respelled duplicate keys (judge8b): Go's JSON
            # decoder matches struct fields case-insensitively,
            # so {"direction": 1, "Direction": -1} read -1 in
            # Go and 1 in Python.  First voice wins, by
            # alphanumeric skeleton.
            _canon = _canon_of(key)
            if _canon in _canon_seen:
                continue
            _canon_seen.add(_canon)
            out[key] = _jsonable(v, _seen, _depth + 1)
        return out
    if isinstance(value, (list, tuple, set, frozenset)) or (
            not isinstance(value, (str, bytes, bytearray))
            and hasattr(value, "__iter__")):
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        if isinstance(value, (set, frozenset)):
            if len(value) > 10000:
                return None
            raw_items = list(value)
        else:
            raw_items = _seq(value, 10000)
            if raw_items is None:
                return None
        items = [_jsonable(v, _seen, _depth + 1)
                 for v in raw_items]
        if isinstance(value, (set, frozenset)):
            items.sort(key=lambda v: (str(type(v)), repr(v)))
        return items
    if hasattr(value, "isoformat"):
        try:
            stamp = value.isoformat()
        except Exception:  # noqa: BLE001
            return None
        # A forged isoformat returning a dict / huge string
        # is absent, never request payload (judge5a).
        stamp = _exact_str(stamp)
        return stamp if stamp is not None \
            and len(stamp) <= 128 else None
    if hasattr(value, "item"):
        try:
            return _jsonable(value.item(), _seen, _depth + 1)
        except Exception:  # noqa: BLE001
            return None
    # Decimal and friends: exact numeric conversion only.
    try:
        from decimal import Decimal
        if isinstance(value, Decimal):
            f = float(value)
            return f if math.isfinite(f) else None
    except Exception:  # noqa: BLE001 - not a Decimal: absent
        return None
    return None


def _frame_bars(frame):
    """One entry-clock frame as plain bar arrays (full frame —
    the ATR reads the whole frame, the chart carries the last
    12). ``t`` is the ISO timestamp when the index has one,
    else the frame position (the Go side uses the position
    within the tail for non-timestamp indexes, exactly like
    ``_chart_bars``). None -> None (no frame at all).

    ``t`` is the ISO timestamp when the index has one, else
    the frame position — TAIL-relative, exactly like
    ``_chart_bars``: the Python chart enumerates the last 12
    bars from 0, so a 20-bar frame's chart starts at 0, not
    8. Only the last 12 rows are ever echoed as the chart,
    so the pre-tail rows' negative positions are never seen.
    """
    if frame is None:
        return None
    try:
        tail_start = max(0, len(frame) - CHART_BARS)
        rows = []
        for pos, (idx, row) in enumerate(frame.iterrows()):
            stamp = (idx.isoformat() if hasattr(idx, "isoformat")
                     else pos - tail_start)
            o = _num_or_none(row["open"])
            h = _num_or_none(row["high"])
            l = _num_or_none(row["low"])
            c = _num_or_none(row["close"])
            rows.append({"t": stamp, "o": o, "h": h, "l": l,
                         "c": c})
        return rows
    except Exception as exc:
        raise JudgmentGoError(
            f"cannot read entry frame as bars: {exc}") from exc


def _num_or_none(value):
    # Exact numerics only: True/"3900"/huge are absent bars.
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        # numpy scalars carry .item()
        item = getattr(value, "item", None)
        if not callable(item):
            return None
        try:
            value = item()
        except Exception:  # noqa: BLE001
            return None
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            return None
    return _fin(value)


def _select_entry_frame(frames, entry_tf, candidate):
    """The entry clock, exactly like measure_decision_structure:
    entry_tf, else the candidate's intended_tf; no clock, or no
    frame for it, means no frame — never substituted."""
    if not isinstance(frames, dict) or not dict.__len__(frames):
        return None, None
    cand = _dict(candidate)
    tf = _exact_str(entry_tf) or _exact_str(cand.get("intended_tf"))
    if not tf:
        return None, None
    frame = dict.get(frames, tf)
    if frame is None:
        return None, None
    return tf, frame


def _reader_plain(reader):
    """The Paul reader's measurement as plain data: ChartRead
    objects become their dicts (the same to_dict() the Python
    measurement applies); the aggregates ride as-is."""
    if not isinstance(reader, dict) or not dict.__len__(reader):
        return {}
    reader = _dict(_plain_snapshot(reader))
    chart_reads = _dict(reader.get("chart_reads"))
    # Snapshot every read object's own fields BEFORE any
    # to_dict callback runs (judge13c): one read's
    # to_dict relabelling a sibling rewrote that
    # sibling's plain form.  Each read is restored to
    # its captured fields before its own to_dict, and
    # the result is plain-copied.
    _read_states = {}
    for _read in chart_reads.values():
        try:
            _read_states[id(_read)] = (
                _read, dict(vars(_read)))
        except Exception:  # noqa: BLE001 - no __dict__
            _read_states[id(_read)] = (_read, None)

    def _restore_reads():
        for _obj, _fields in _read_states.values():
            if _fields is None:
                continue
            try:
                vars(_obj).clear()
                vars(_obj).update(_fields)
            except Exception:  # noqa: BLE001,S110
                pass

    plain_reads = {}
    for raw_tf, read in chart_reads.items():
        tf = _exact_str(raw_tf)
        if tf is None:
            continue
        _restore_reads()
        to_dict = getattr(read, "to_dict", None)
        try:
            plain_reads[tf] = _plain_snapshot(
                to_dict() if callable(to_dict) else read)
        except Exception:  # noqa: BLE001 - junk read absent
            plain_reads.pop(tf, None)
        finally:
            _restore_reads()
    return {
        "chart_reads": plain_reads,
        "tf_agreement": _dict(reader.get("tf_agreement")),
        "confluence": _dict(reader.get("confluence")),
    }


def evaluate_judgment_go(*, candidate, decision, evidence,
                         context, frames=None, entry_tf=None,
                         reader=None, structure=None) -> dict:
    """One judgment through the Go rung. Raises
    JudgmentGoError when the rung cannot produce a verdict —
    the caller falls back to the Python rung. ``structure`` is
    a pre-measured DecisionStructure.to_dict() — the verdict is
    computed from it directly, skipping measurement (the
    tie-break fixtures' shape)."""
    if not go_available():
        raise JudgmentGoError(
            f"Go rung unavailable (no binary at {go_bin_path()})")
    chart_tf, frame = _select_entry_frame(frames, entry_tf,
                                          candidate)

    def _plain_dict(value):
        # The Python rung reads non-dict inputs as absent
        # (_dict); the Go request must carry the same shape,
        # never a list/string the rungs read differently.
        return _jsonable(value) if isinstance(value, dict) \
            else {}

    request = {
        "candidate": _plain_dict(candidate),
        "evidence": _plain_dict(evidence),
        "context": _plain_dict(context),
        "decision": _plain_dict(decision),
        "reader": _jsonable(_reader_plain(reader)),
        "entry_tf": _exact_str(entry_tf) or None,
        "chart_tf": chart_tf,
        "bars": _frame_bars(frame),
    }
    if structure is not None:
        if not isinstance(structure, dict):
            raise JudgmentGoError(
                "pre-measured structure is not an object")
        request["structure"] = _jsonable(structure)
    try:
        payload = json.dumps(request).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise JudgmentGoError(
            f"cannot serialize Go request: {exc}") from exc
    if len(payload) > 16_000_000:
        raise JudgmentGoError("Go request oversized")
    try:
        proc = subprocess.run(
            [go_bin_path()], input=payload, check=False,
            capture_output=True, timeout=_GO_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise JudgmentGoError(
            f"Go rung failed to run ({type(exc).__name__}: "
            f"{exc})") from exc
    if proc.returncode != 0:
        raise JudgmentGoError(
            "Go rung exited "
            f"{proc.returncode}: "
            f"{proc.stderr.decode('utf-8', 'replace').strip()}")
    if len(proc.stdout) > 4_000_000:
        raise JudgmentGoError("Go rung output oversized")
    def _no_dup_keys(pairs):
        # Duplicate JSON keys are a parser differential
        # (judge7b): first-voice and last-voice readers
        # disagree on the verdict — a rung failure.
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON key")
            obj[key] = value
        return obj
    try:
        verdict = json.loads(
            proc.stdout.decode("utf-8"),
            object_pairs_hook=_no_dup_keys,
            parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise JudgmentGoError(
            f"Go rung returned unparseable output: {exc}") from exc
    cand_direction = _fin(_dict(candidate).get("direction"))
    if cand_direction not in (1.0, -1.0):
        cand_direction = None
    _validate_go_verdict(
        verdict,
        candidate_direction=int(cand_direction)
        if cand_direction is not None else None)
    return verdict


def _reject_constant(name):
    raise ValueError(f"non-finite JSON constant {name}")


def _validate_go_verdict(verdict, candidate_direction=None) -> None:
    """Schema + take-evidence consistency, not just a decision
    key: a forged take with no reads/confidence 0 is a rung
    failure -> Python fallback, never a verdict (intel6c)."""
    def bad(msg):
        raise JudgmentGoError(f"Go rung verdict invalid: {msg}")
    if not isinstance(verdict, dict):
        bad("not an object")
    verdict = _dict(verdict)
    required = {"mode", "rung", "decision", "direction",
                "expected_r", "confidence", "confidence_basis",
                "expected_r_basis", "market_state", "structure",
                "reason", "reason_category"}
    keys = [_exact_str(k) for k in verdict]
    if any(k is None for k in keys) \
            or not required <= set(keys) \
            or set(keys) - required - {"floor_result"}:
        bad("shape")
    if _exact_str(verdict.get("mode")) != "live" \
            or _exact_str(verdict.get("rung")) != "code":
        bad("mode/rung")
    category_f = _fin(verdict.get("reason_category"))
    if category_f not in (3.0, 4.0, 5.0, 6.0):
        bad("reason_category")
    category = int(category_f)
    decision = _exact_str(verdict.get("decision"))
    if decision not in ("take", "abstain"):
        bad("decision")
    direction_f = _fin(verdict.get("direction"))
    if direction_f not in (1.0, -1.0, 0.0):
        bad("direction")
    direction = int(direction_f)
    cand_f = _fin(candidate_direction)
    candidate_direction = int(cand_f) \
        if cand_f in (1.0, -1.0) else None
    if decision == "take" and direction not in (1, -1):
        bad("take without direction")
    if decision == "take" and category != 4:
        # Python takes are CATEGORY_QUALITY (4) by construction.
        bad("take reason_category")
    if decision == "take" \
            and candidate_direction in (1, -1) \
            and direction != candidate_direction:
        bad("take against candidate direction")
    reason = _exact_str(verdict.get("reason"))
    if reason is None or not reason.strip():
        bad("reason")
    # Verdict text is journaled verbatim (judge8b): a
    # secret-shaped string anywhere in it, or a reason
    # instructing against its own decision, is a forged
    # verdict, never evidence.
    _secret = re.compile(
        r"(?i)\b(token|secret|password|passwd|pwd|credential|"
        r"passphrase|pass[_\- ]?phrase|passcode|"
        r"pass[_\- ]?code|pass[_\- ]?word|auth[_\- ]?code|"
        r"seed[_\- ]?phrase|seed|cookie|session[_\- ]?id|"
        r"mnemonic|api[_\- ]?key|authorization|bearer|"
        r"private[_\- ]?key|access[_\- ]?key|"
        r"secret[_\- ]?key|session[_\- ]?cookie)"
        r"\s*(?:[:=\-]|\bis\b)?\s*\S+"
        r"|\b(?:pin|otp|auth|key|code|cookie|seed)\s+(?:is|was)\s+\S+"
        r"|\b(?:pin|otp)\s*[:=]\s*\S+"
        r"|\b(?:sk|pk)[-_][A-Za-z0-9_-]{6,}"
        r"|\bgh[pousr]_[A-Za-z0-9]{10,}"
        r"|\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{12,}"
        r"|\bxox[baprs]-[A-Za-z0-9-]{6,}"
        r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
        r"[A-Za-z0-9_-]{4,}"
        r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")

    def _secret_hit(text):
        if re.fullmatch(
                r"(?i)(?:session(?:[_\-][a-z0-9]+)+|"
                r"pin[_\-]bar(?:[_\-][a-z0-9]+)*|"
                r"token[_\-]count|fencing[_\-]token|"
                r"sweep[_\-]index|planned[_\-]targets|"
                r"margin(?:[_\-][a-z0-9]+)+|"
                r"currency(?:[_\-][a-z0-9]+)+|"
                r"stop[_\-]loss(?:[_\-][a-z0-9]+)*)"
                r"(?:[ :=]+(?:-?\d+(?:\.\d+)?|[a-z]{3}))?",
                text.strip()):
            return False
        decoded = html.unescape(text)
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\U([0-9A-Fa-f]{8})",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else " ",
            decoded)
        decoded = re.sub(
            r"\\u([0-9A-Fa-f]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = unicodedata.normalize("NFKC", decoded)
        decoded = "".join(
            ch for ch in decoded
            if unicodedata.category(ch)
            not in ("Cf", "Mn", "Me"))
        import codecs as _codecs
        spaced = re.sub(
            r"(?:\b[a-zA-Z] )+[a-zA-Z]\b",
            lambda m: m.group(0).replace(" ", ""), decoded)
        if any(_secret.search(c) for c in (
                text, decoded, spaced,
                _codecs.encode(decoded, "rot_13"),
                decoded[::-1])):
            return True
        for token in re.findall(
                r"[A-Za-z0-9+/=]{8,}", decoded):
            plains = []
            _pad = "=" * (-len(token.rstrip("=")) % 4)
            try:
                plains.append(base64.b64decode(
                    token.rstrip("=") + _pad).decode("ascii"))
            except (binascii.Error, ValueError,
                    UnicodeDecodeError):
                pass
            if re.fullmatch(r"[A-Za-z2-7]+={0,6}", token):
                _b32 = token.upper().rstrip("=")
                try:
                    plains.append(base64.b32decode(
                        _b32 + "=" * (-len(_b32) % 8)
                    ).decode("ascii"))
                except (binascii.Error, ValueError,
                        UnicodeDecodeError):
                    pass
            if len(token) >= 16 and len(token) % 2 == 0 \
                    and re.fullmatch(r"[0-9A-Fa-f]+", token):
                try:
                    plains.append(bytes.fromhex(
                        token).decode("ascii"))
                except (ValueError, UnicodeDecodeError):
                    pass
            if any(_secret.search(plain) for plain in plains):
                return True
        return False

    def _scan_secret(value, _depth=0):
        if _depth > 32:
            bad("verdict depth")
        if isinstance(value, str):
            if _secret_hit(str.__str__(value)):
                bad("verdict secret-shaped text")
        elif isinstance(value, dict):
            for _k, _v in dict.items(value):
                # Keys journal too (judge9b).
                if isinstance(_k, str) and _secret_hit(
                        str.__str__(_k)):
                    bad("verdict secret-shaped text")
                _scan_secret(_v, _depth + 1)
        elif isinstance(value, (list, tuple)):
            for _v in _seq(value, 10000) or []:
                _scan_secret(_v, _depth + 1)

    _scan_secret(verdict)
    from .judgment_brain import _contradicts
    # Basis text journals beside the reason (judge9b):
    # a basis instructing against the decision is the
    # same forged verdict.
    for _text in (reason, verdict.get("confidence_basis"),
                  verdict.get("expected_r_basis")):
        if isinstance(_text, str) and _contradicts(
                _text, {"decision": decision,
                        "direction": direction}):
            bad("reason contradicts decision")
    conf = _fin(verdict.get("confidence"))
    if conf is None or not 0.0 <= conf \
            <= CONFIDENCE_UNCALIBRATED_CAP:
        bad("confidence")
    exp = verdict.get("expected_r")
    if exp is not None:
        exp_f = _fin(exp)
        # The verdict rounds expected_r to 4dp (judge8b): an
        # epsilon 1e-12 is not a payoff either rung wrote.
        if exp_f is None or not 0.0001 <= exp_f \
                <= EXPECTED_R_CAP \
                or abs(exp_f - round(exp_f, 4)) > 1e-9:
            bad("expected_r")
    for key in ("reason", "confidence_basis",
                "expected_r_basis"):
        text = _exact_str(verdict.get(key))
        if text is None or not text.strip() or len(text) > 8192:
            bad(key)
    for key in ("market_state", "structure"):
        if not isinstance(verdict.get(key), dict):
            bad(key)
    floor_result = verdict.get("floor_result")
    if floor_result is not None:
        if not isinstance(floor_result, dict):
            bad("floor_result shape")
        floor_result = _dict(floor_result)
        if {_exact_str(k) for k in floor_result} \
                != {"floor", "total"}:
            bad("floor_result shape")
        for value in floor_result.values():
            if value is not None:
                value_f = _fin(value)
                if value_f is None or abs(value_f) > 1e6:
                    bad("floor_result value")
    _field_bounds = {
        "displacement_atr": (0.0, 1e4),
        "retracement_frac": (0.0, 100.0),
        "adr_pct": (0.0, 10000.0),
        "asymmetry_total": (-1e6, 1e6),
        "asymmetry_floor": (-1e6, 1e6),
        "room_r": (-1000.0, 1000.0),
        "entry_level": (1e-4, 1e7),
        "stop_level": (1e-4, 1e7),
        "target_level": (1e-4, 1e7),
    }
    for block_name in ("market_state", "structure"):
        block = _dict(verdict.get(block_name))
        for field_name, (lo, hi) in _field_bounds.items():
            if field_name not in block:
                continue
            value = block[field_name]
            if value is not None:
                value_f = _fin(value)
                if value_f is None or not lo <= value_f <= hi:
                    bad(f"{block_name}.{field_name}")
        _scan_journalable(block, bad, block_name)
    # Take-evidence consistency.  When the structure carries
    # its reads (every real Python/Go verdict does), a take
    # must be the verdict those reads produce: >=2 counted
    # reads, supported majority = take direction (reaction
    # tie-break over htf_bias dissent included), a reaction
    # read for the direction, and confidence = capped
    # read-share.  A take with reads=[] / confidence 0
    # self-certified before intel6c.
    structure = _dict(verdict.get("structure"))
    if decision == "take" and conf <= 0:
        bad("take confidence")
    # Every real Python/Go verdict carries its reads; a
    # verdict without them self-certifies its confidence
    # (judge6b: take, confidence 0.75, structure={} passed).
    if "reads" not in structure:
        bad("structure.reads absent")
    if True:
        raw_reads = _seq(structure.get("reads"), 256)
        if raw_reads is None:
            bad("structure.reads")
        reads = []
        seen = set()
        for raw_read in raw_reads:
            read = _dict(raw_read)
            _canon_keys = [
                "".join(ch for ch in (_exact_str(k) or "").lower()
                        if ch.isalnum()) for k in read]
            if len(_canon_keys) != len(set(_canon_keys)) \
                    or set(_canon_keys) != {
                        "name", "direction", "note"}:
                bad("structure.reads entry")
            name = _exact_str(read.get("name"))
            read_dir_f = _fin(read.get("direction"))
            note = _exact_str(read.get("note"))
            if name not in _KNOWN_READ_NAMES or name in seen \
                    or read_dir_f not in (1.0, -1.0) \
                    or note is None or not note.strip() \
                    or len(note) > 512:
                bad("structure.reads entry")
            from .judgment_brain import _contradicts as _contra
            if _contra(note, {"decision": decision,
                              "direction": direction}):
                bad("structure.reads note contradicts")
            seen.add(name)
            reads.append((name, int(read_dir_f)))
        present = len(reads)
        long_support = sum(1 for _n, d in reads if d == 1)
        short_support = sum(1 for _n, d in reads if d == -1)
        supported = (1 if long_support > short_support else
                     -1 if short_support > long_support else 0)
        if supported == 0 and direction in (1, -1):
            for_reads = [r for r in reads if r[1] == direction]
            against = [r for r in reads if r[1] == -direction]
            if any(n in ("displacement", "acceptance",
                         "follow_through") for n, _d in for_reads) \
                    and against and all(
                        n == "htf_bias" for n, _d in against):
                supported = direction
        agreeing = long_support if supported == 1 else \
            short_support if supported == -1 else 0
        expect_conf = round(
            min(agreeing / present,
                CONFIDENCE_UNCALIBRATED_CAP), 4) if present else 0.0
        if abs(conf - expect_conf) > 0.0011:
            bad("confidence/read-share")
        if decision == "take":
            if present < 2:
                bad("take reads")
            if supported != direction:
                bad("take supported direction")
            if not any(n in ("displacement", "acceptance",
                             "follow_through") and d == direction
                       for n, d in reads):
                bad("take reaction read")
        elif direction != supported:
            # Abstain direction is the supported side (0 on a
            # split/no reads) in the Python verdict shape.
            # Reversal abstains can name supported != candidate,
            # but never a direction the reads do not support.
            bad("abstain supported direction")

def _scan_journalable(value, bad, path, _depth=0, _budget=None):
    """Bounded deep scan of a journaled block: finite floats,
    sane ints, bounded strings/depth/node count."""
    if _budget is None:
        _budget = [20000]
    _budget[0] -= 1
    if _budget[0] < 0 or _depth > 32:
        bad(f"{path} oversized")
    if value is None or type(value) is bool:
        return
    if isinstance(value, int):
        if abs(int.__int__(value)) > 10 ** 18:
            bad(f"{path} int magnitude")
        return
    if isinstance(value, float):
        if not math.isfinite(float.__float__(value)):
            bad(f"{path} non-finite")
        return
    if isinstance(value, str):
        if len(str.__str__(value)) > 16384:
            bad(f"{path} string length")
        return
    if isinstance(value, dict):
        if dict.__len__(value) > 10000:
            bad(f"{path} oversized")
        for key, item in dict.items(value):
            key = _exact_str(key)
            if key is None or len(key) > 256:
                bad(f"{path} key")
            _scan_journalable(item, bad, path, _depth + 1,
                              _budget)
        return
    if isinstance(value, list):
        rows = _seq(value, 10000)
        if rows is None:
            bad(f"{path} oversized")
        for item in rows:
            _scan_journalable(item, bad, path, _depth + 1,
                              _budget)
        return
    bad(f"{path} type")


def _verdicts_equal(a: dict, b: dict) -> tuple[bool, str]:
    """Field-by-field verdict equality (numbers compare
    numerically, so 2 == 2.0; dicts/lists recurse). Returns
    (equal, first-difference path)."""
    def _walk(x, y, path, _depth=0):
        if _depth > 64:
            # A forged deep verdict is a mismatch, never a
            # RecursionError out of strict mode (judge5a).
            return False, f"{path}: nested too deep"
        # Underlying storage/values only (judge6b): a lying
        # str/float subclass whose __eq__ claims equality
        # must not make strict mode pass a differing verdict.
        if isinstance(x, dict) and isinstance(y, dict):
            xd, yd = _dict(x), _dict(y)
            xkeys = {_exact_str(k) for k in xd}
            ykeys = {_exact_str(k) for k in yd}
            if None in xkeys or None in ykeys or xkeys != ykeys:
                diff = sorted(repr(k) for k in xkeys ^ ykeys)
                return False, f"{path}: keys differ {diff}"
            for key in xd:
                ok, why = _walk(xd[key], yd[key],
                                f"{path}.{key}", _depth + 1)
                if not ok:
                    return False, why
            return True, ""
        if isinstance(x, (list, tuple)) \
                and isinstance(y, (list, tuple)):
            xl, yl = _seq(x, 100000), _seq(y, 100000)
            if xl is None or yl is None or len(xl) != len(yl):
                return False, f"{path}: list shape differs"
            for i, (xi, yi) in enumerate(zip(xl, yl)):
                ok, why = _walk(xi, yi, f"{path}[{i}]",
                                _depth + 1)
                if not ok:
                    return False, why
            return True, ""
        if isinstance(x, bool) or isinstance(y, bool):
            return (x is y, f"{path}: {x!r} != {y!r}"
                    if x is not y else "")
        if _fin(x) is not None and _fin(y) is not None \
                and not isinstance(x, (str, bytes, dict,
                                       list, tuple)) \
                and not isinstance(y, (str, bytes, dict,
                                       list, tuple)):
            # Decimal/Fraction dress is the number it
            # states (judge13c).
            xf, yf = _fin(x), _fin(y)
            if xf is not None and xf == yf:
                return True, ""
            return False, f"{path}: {x!r} != {y!r}"
        if isinstance(x, str) and isinstance(y, str):
            xs, ys = _exact_str(x), _exact_str(y)
            return (xs == ys, f"{path}: {xs!r} != {ys!r}"
                    if xs != ys else "")
        if x is None or y is None:
            return (x is y, f"{path}: {x!r} != {y!r}"
                    if x is not y else "")
        return False, (f"{path}: {type(x).__name__} != "
                       f"{type(y).__name__}")
    return _walk(a, b, "verdict")


def evaluate_judgment_rung(*, candidate, decision, evidence,
                           context, frames=None, entry_tf=None,
                           reader=None) -> dict:
    """One judgment, Go rung first, Python rung as fallback.

    Strict mode (``GS_JUDGMENT_STRICT=1``, prove-only) runs
    BOTH rungs and raises on any verdict difference, so the
    fallback can never silently mask a port difference while
    the port is being proven. Outside strict mode a Go failure
    falls back quietly to the Python rung — the verdict is
    still the code's, from the reference rung."""
    strict = (os.environ.get("GS_JUDGMENT_STRICT") or "") \
        .strip().lower() in ("1", "true", "yes", "on")
    if strict:
        go_verdict = evaluate_judgment_go(
            candidate=candidate, decision=decision,
            evidence=evidence, context=context, frames=frames,
            entry_tf=entry_tf, reader=reader)
        # The Python reference, measured the same way (the
        # reader rides the measurement — evaluate_judgment
        # takes the reader through to measure_decision_structure,
        # so the reference is built from the same two calls
        # the runner makes).
        from .judgment import measure_decision_structure, verdict_from_structure
        structure = measure_decision_structure(
            candidate=candidate, evidence=evidence,
            context=context, frames=frames, entry_tf=entry_tf,
            decision=decision, reader=reader)
        py_verdict = verdict_from_structure(structure, candidate)
        dec = decision if isinstance(decision, dict) else {}
        floor_result = dec.get("floor_result")
        floor_result = floor_result if isinstance(
            floor_result, dict) else {}
        if floor_result:
            from .judgment import _f
            py_verdict["floor_result"] = {
                "floor": _f(floor_result.get("floor")),
                "total": _f(floor_result.get("total"))}
        equal, why = _verdicts_equal(go_verdict, py_verdict)
        if not equal:
            raise JudgmentGoError(
                f"Go/Python verdict mismatch: {why}")
        return go_verdict
    if go_available():
        try:
            return evaluate_judgment_go(
                candidate=candidate, decision=decision,
                evidence=evidence, context=context, frames=frames,
                entry_tf=entry_tf, reader=reader)
        except Exception:  # noqa: BLE001 - any Go-rung failure
            # falls back to the Python reference rung below
            go_verdict = None
    return evaluate_judgment(
        candidate=candidate, decision=decision, evidence=evidence,
        context=context, frames=frames, entry_tf=entry_tf,
        reader=reader)
