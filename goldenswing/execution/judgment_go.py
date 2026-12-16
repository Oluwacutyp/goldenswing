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

import json
import math
import os
import subprocess
import sys

from .judgment import (
    CHART_BARS,
    CONFIDENCE_UNCALIBRATED_CAP,
    EXPECTED_R_CAP,
    evaluate_judgment,
)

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
        path = go_bin_path()
        _GO_AVAILABLE = os.path.isfile(path) and os.access(
            path, os.X_OK)
    return _GO_AVAILABLE


def _jsonable(value, _seen=None, _depth=0):
    """The request as plain JSON data: numpy scalars -> Python
    scalars, pandas Timestamps -> ISO strings, NaN/Inf/huge
    ints -> None, sets -> sorted lists, Decimal -> float,
    circular refs -> None (never RecursionError into the
    fallback), dict keys stringified with FIRST voice winning
    on collision (1/'1'/True must not silently overwrite)."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int):
        return value if abs(value) <= 2 ** 63 - 1 else None
    if _depth > 64:
        return None
    _seen = _seen if _seen is not None else set()
    if isinstance(value, dict):
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        out = {}
        for k, v in value.items():
            key = k if isinstance(k, str) else str(k)
            if key in out:
                continue
            out[key] = _jsonable(v, _seen, _depth + 1)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        items = [_jsonable(v, _seen, _depth + 1) for v in value]
        if isinstance(value, (set, frozenset)):
            items.sort(key=lambda v: (str(type(v)), repr(v)))
        return items
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:  # noqa: BLE001
            return None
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
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _select_entry_frame(frames, entry_tf, candidate):
    """The entry clock, exactly like measure_decision_structure:
    entry_tf, else the candidate's intended_tf; no clock, or no
    frame for it, means no frame — never substituted."""
    if not isinstance(frames, dict) or not frames:
        return None, None
    cand = candidate if isinstance(candidate, dict) else {}
    tf = entry_tf or cand.get("intended_tf")
    if not isinstance(tf, str) or not tf:
        return None, None
    frame = frames.get(tf)
    if frame is None:
        return None, None
    return tf, frame


def _reader_plain(reader):
    """The Paul reader's measurement as plain data: ChartRead
    objects become their dicts (the same to_dict() the Python
    measurement applies); the aggregates ride as-is."""
    if not isinstance(reader, dict) or not reader:
        return {}
    chart_reads = reader.get("chart_reads")
    chart_reads = chart_reads if isinstance(
        chart_reads, dict) else {}
    plain_reads = {}
    for tf, read in chart_reads.items():
        if not isinstance(tf, str):
            continue
        to_dict = getattr(read, "to_dict", None)
        try:
            plain_reads[tf] = (to_dict() if callable(to_dict)
                               else read)
        except Exception:  # noqa: BLE001 - junk read absent
            plain_reads.pop(tf, None)
    tf_ag = reader.get("tf_agreement")
    conf = reader.get("confluence")
    return {
        "chart_reads": plain_reads,
        "tf_agreement": tf_ag if isinstance(tf_ag, dict) else {},
        "confluence": conf if isinstance(conf, dict) else {},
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
    request = {
        "candidate": _jsonable(candidate or {}),
        "evidence": _jsonable(evidence or {}),
        "context": _jsonable(context or {}),
        "decision": _jsonable(decision or {}),
        "reader": _jsonable(_reader_plain(reader)),
        "entry_tf": entry_tf,
        "chart_tf": chart_tf,
        "bars": _frame_bars(frame),
    }
    if structure is not None:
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
    try:
        verdict = json.loads(
            proc.stdout.decode("utf-8"),
            parse_constant=_reject_constant)
    except ValueError as exc:
        raise JudgmentGoError(
            f"Go rung returned unparseable output: {exc}") from exc
    _validate_go_verdict(verdict)
    return verdict


def _reject_constant(name):
    raise ValueError(f"non-finite JSON constant {name}")


def _validate_go_verdict(verdict) -> None:
    """Schema, not just a decision key: NaN confidence /
    1e308 expected_r / junk direction from the Go rung is a
    rung failure -> Python fallback, never a verdict."""
    def bad(msg):
        raise JudgmentGoError(f"Go rung verdict invalid: {msg}")
    if not isinstance(verdict, dict):
        bad("not an object")
    # The full verdict shape the Python rung emits (intel5c:
    # a minimal {decision, direction, reason, confidence,
    # expected_r} dict with mode/reason_category "evil"
    # validated as a verdict).  floor_result is the one
    # optional extra.
    required = {"mode", "rung", "decision", "direction",
                "expected_r", "confidence", "confidence_basis",
                "expected_r_basis", "market_state", "structure",
                "reason", "reason_category"}
    if not required <= set(verdict) \
            or set(verdict) - required - {"floor_result"}:
        bad("shape")
    if verdict.get("mode") != "live" \
            or verdict.get("rung") != "code":
        bad("mode/rung")
    category = verdict.get("reason_category")
    if isinstance(category, bool) \
            or category not in (3, 4, 5, 6):
        bad("reason_category")
    if verdict.get("decision") not in ("take", "abstain"):
        bad("decision")
    direction = verdict.get("direction")
    if isinstance(direction, bool) \
            or direction not in (1, -1, 0):
        bad("direction")
    # The Python rung never emits these shapes (judge4b): a
    # take with no direction, or a reasonless verdict, is a
    # rung failure -> Python fallback, never a take.
    if verdict["decision"] == "take" and direction not in (1, -1):
        bad("take without direction")
    reason = verdict.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        bad("reason")
    conf = verdict.get("confidence")
    if isinstance(conf, bool) \
            or not isinstance(conf, (int, float)) \
            or not math.isfinite(float(conf)) \
            or not 0.0 <= float(conf) \
            <= CONFIDENCE_UNCALIBRATED_CAP:
        # The read-share confidence is capped at 0.75 by
        # construction; 1.0 is a forged certainty.
        bad("confidence")
    exp = verdict.get("expected_r")
    if exp is not None and (isinstance(exp, bool)
                            or not isinstance(exp, (int, float))
                            or not math.isfinite(float(exp))
                            or not 0.0 < float(exp)
                            <= EXPECTED_R_CAP):
        # Geometric payoff is positive and capped at 20R;
        # a negative/zero expected_r (even on an abstain)
        # is a shape the Python rung never emits.
        bad("expected_r")
    for key in ("reason", "confidence_basis",
                "expected_r_basis"):
        if not isinstance(verdict[key], str) \
                or not verdict[key].strip() \
                or len(verdict[key]) > 8192:
            bad(key)
    for key in ("market_state", "structure"):
        if not isinstance(verdict[key], dict):
            bad(key)


def _verdicts_equal(a: dict, b: dict) -> tuple[bool, str]:
    """Field-by-field verdict equality (numbers compare
    numerically, so 2 == 2.0; dicts/lists recurse). Returns
    (equal, first-difference path)."""
    def _walk(x, y, path):
        if isinstance(x, dict) and isinstance(y, dict):
            if set(x) != set(y):
                diff = sorted(repr(k) for k in set(x) ^ set(y))
                return False, f"{path}: keys differ {diff}"
            for key in x:
                ok, why = _walk(x[key], y[key],
                                f"{path}.{key}")
                if not ok:
                    return False, why
            return True, ""
        if isinstance(x, list) and isinstance(y, list):
            if len(x) != len(y):
                return False, f"{path}: len {len(x)} != {len(y)}"
            for i, (xi, yi) in enumerate(zip(x, y)):
                ok, why = _walk(xi, yi, f"{path}[{i}]")
                if not ok:
                    return False, why
            return True, ""
        if isinstance(x, bool) or isinstance(y, bool):
            return (x is y, f"{path}: {x!r} != {y!r}"
                    if x is not y else "")
        if isinstance(x, (int, float)) \
                and isinstance(y, (int, float)):
            if x == y:
                return True, ""
            # NaN never equals (both NaN is still a match
            # failure in Python — but a NaN verdict field is
            # a port bug either way; report it plainly).
            return False, f"{path}: {x!r} != {y!r}"
        if x == y:
            return True, ""
        return False, f"{path}: {x!r} != {y!r}"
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
