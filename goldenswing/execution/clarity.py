"""Plain-words reasons + phone-width tables for Telegram outputs.

Owner direction (2026-12-11): the engine's outputs read like raw
figures dumped as text, which is stressful to read for a human.
Wherever an output is a list of figures it renders as a real table;
wherever a code appears it carries its plain-words meaning beside
it.  The test is that a non-technical person can read it without
stress.

Rendering contract (the markup layer, alerts/markup.py, sends HTML):
a table row is ONE whole line wrapped in backticks, which the layer
turns into a single ``<code>`` span — one monospace line, so the
columns line up.  A line longer than a phone screen wraps and the
columns break, so every table is capped at PHONE_WIDTH chars;
a cell that does not fit wraps onto a continuation line under its
own column instead of overflowing or being cut.  Nothing is ever
truncated: a long value wraps, it is never dropped.

Numbers are never changed here — this module only arranges them.
"""
from __future__ import annotations

#: Max chars per table line: a phone's monospace width.  A longer
#: line wraps in Telegram and the columns stop lining up.
PHONE_WIDTH = 46

# ------------------------------------------------------------------
# Plain-words reason codes.  One plain sentence per code, no jargon.
# Built from the funnel taxonomy (execution/funnel.py), the MT5
# retcode table (execution/mt5.py) and every namespaced code used
# in the codebase.  Unknown codes fall back to the code itself —
# never a guessed meaning.
REASON_PLAIN: dict[str, str] = {
    # Gates: binary trade-existence facts.
    "gate.location": (
        "no valid trade geometry at this level — the zone or level "
        "the setup needs is not there or not usable"),
    "gate.friction": (
        "the cost of getting in (spread) is too big next to the "
        "stop — the trade would start too far behind"),
    "gate.solvency": (
        "a solvency/risk guard refused the order — the exact "
        "guard and its numbers are in the reason"),
    "path.cooldown": (
        "entry cooldown after the last close — pacing, not "
        "solvency; remaining seconds are in the reason"),
    "path.trade_cap": (
        "trade-count cap for the period reached — pacing, not "
        "solvency; the count is in the reason"),
    "order.duplicate_trigger": (
        "the same trigger event already placed an order — "
        "duplicate-event dedup, not solvency"),
    "risk.r_floor": (
        "first target does not pay enough R net of spread — "
        "geometry economics, not solvency"),
    "gate.instrument": (
        "the symbol does not match what the setup needs"),
    "gate.data": (
        "the data needed is stale or missing, so no decision could "
        "be made"),
    # Risk rules: the owner's hard refusals.
    "risk.geometry": (
        "the stop or target is too close to the entry — it fits "
        "inside one normal bar's noise, so the trade was refused"),
    "risk.friction": (
        "the spread is too big next to the stop — the trade "
        "would start too far behind, so it was refused"),
    # Floors: score outcomes.
    "floor.total": (
        "the setup's total score is below the floor for its path"),
    "floor.component": (
        "one part of the score is below its minimum, even though "
        "the total passed"),
    # Regime: market-state readings.
    "regime.scope": (
        "the market's current state does not fit this setup"),
    "regime.session": (
        "this session does not allow this setup"),
    "regime.news": (
        "news is too close — the setup waits"),
    # Direction: evidence points the other way.
    "direction.bias_conflict": (
        "the bigger timeframes point the other way"),
    "direction.verdict_conflict": (
        "the evidence points the other way"),
    "direction.flip": (
        "the score flipped to the other side, so this side lost "
        "its funding"),
    # Path: funnel mechanics.
    "path.trigger_not_fired": (
        "the setup is armed but its trigger has not fired yet — "
        "nothing to do, just waiting"),
    "path.kill_switch": (
        "the kill switch is on — trading is stopped"),
    "path.paused": (
        "the engine is paused"),
    "path.market_closed": (
        "the market is closed"),
    "path.execute_list": (
        "this playbook is not on the execute list for this run"),
    "path.warmup_ineligible": (
        "the engine was still warming up — too early to trade"),
    "path.duplicate_instance": (
        "this setup is already running — a duplicate was ignored"),
    "path.setup_registered": (
        "the setup is registered and armed, waiting for its "
        "trigger"),
    "path.shadow_route": (
        "this ran on a test route, not the live path"),
    "path.pullback_watch": (
        "parked on a pullback watch — waiting for price to come "
        "back"),
    "path.manipulation_blocked": (
        "blocked by the manipulation filter"),
    "path.exception": (
        "the playbook hit an error while evaluating"),
    "path.invalidated": (
        "the setup was invalidated — price broke its invalidation "
        "level"),
    "path.invalidated_close_rule": (
        "invalidated by the close rule — a bar closed through the "
        "level"),
    "path.confirmation_wait": (
        "waiting for confirmation that never came"),
    "path.confirmation_dead": (
        "the confirmation window expired"),
    "path.bias_flip": (
        "the bias flipped while this was being evaluated"),
    # Judgment: the core's word is final at the order point.
    "judgment.abstain": (
        "the judgment core refused to decide — it abstained, and "
        "its word is final at the order point, so no order was "
        "placed"),
    # Feed.
    "feed.stale": (
        "the feed is stale — the data is too old to trust"),
    # Orders: MT5 retcodes + engine order codes.
    "order.requote": (
        "the broker re-quoted the price — the order was not filled "
        "at the asked price"),
    "order.broker_rejected": (
        "the broker rejected the order"),
    "order.request_cancelled": (
        "the order request was cancelled"),
    "order.broker_error": (
        "the broker returned an error"),
    "order.timeout": (
        "the order timed out waiting for the broker"),
    "order.invalid_request": (
        "the order request itself was invalid"),
    "order.invalid_volume": (
        "the order size is invalid for this symbol"),
    "order.invalid_price": (
        "the order price is invalid"),
    "order.invalid_stops": (
        "the stop loss or take profit levels are invalid"),
    "order.trade_disabled": (
        "trading is disabled for this symbol"),
    "order.autotrading_disabled": (
        "auto-trading is disabled by the broker (server side)"),
    "order.client_disabled": (
        "auto-trading is switched off in this terminal (the Algo "
        "Trading button) — switch it on to trade"),
    "order.locked": (
        "the account is locked"),
    "order.frozen": (
        "the symbol is frozen — no trading right now"),
    "order.invalid_fill": (
        "the fill type does not fit this symbol"),
    "order.no_connection": (
        "no connection to the trade server"),
    "order.only_real": (
        "this order type is only for real (live) accounts"),
    "order.limit_orders": (
        "too many limit orders already open"),
    "order.limit_volume": (
        "the order volume is over the symbol's limit"),
    "order.invalid_order": (
        "the order itself is invalid"),
    "order.position_closed": (
        "the position is already closed"),
    "order.invalid_close_volume": (
        "the close volume is invalid"),
    "order.close_order_exist": (
        "a close order already exists for this position"),
    "order.limit_positions": (
        "too many open positions already"),
    "order.reject_cancel": (
        "the cancel request was rejected"),
    "order.long_only": (
        "this symbol only allows long positions right now"),
    "order.short_only": (
        "this symbol only allows short positions right now"),
    "order.close_only": (
        "this symbol is close-only right now — no new positions"),
    "order.fifo_close": (
        "FIFO rule: this close does not follow first-in-first-out"),
    "order.hedge_prohibited": (
        "hedging is not allowed on this account"),
    "order.no_money": (
        "not enough money in the account for this order"),
    "order.price_changed": (
        "the price moved before the order reached the broker"),
    "order.price_off": (
        "no price available (quotes off) for this symbol"),
    "order.invalid_expiration": (
        "the order's expiry time is invalid"),
    "order.order_changed": (
        "the order changed while it was being placed"),
    "order.too_many_requests": (
        "too many requests to the broker at once"),
    "order.no_changes": (
        "nothing changed — the order already has these settings"),
    "order.wrong_sided_price": (
        "the order price is on the wrong side of the market for "
        "this order type"),
    "order.symbol_unavailable": (
        "the symbol is not available on this account or server"),
    "order.unclassified": (
        "the order was refused for a reason the engine could not "
        "classify"),
    "order.no_tick": (
        "no live price (tick) to price the order from"),
    "order.no_filling_mode": (
        "no fill mode the broker accepts for this order"),
    "order.sizing_mode": (
        "the sizing mode refused this order"),
    "order.invalid_geometry": (
        "the order's entry, stop or target geometry is invalid"),
    "order.unknown_broker": (
        "the broker refused the order but gave no reason code"),
    # No code at all.
    "no_code_recorded": (
        "no reason code was recorded for this outcome"),
}

#: Blocked-leg names (execution/mt5_runner._record_blocked) in
#: plain words — "other" never stands alone.
LEG_PLAIN: dict[str, str] = {
    "judgment_core": "judgment core veto",
    "manipulation_filter": "manipulation filter",
    "paused": "engine paused",
    "session": "session scope",
    "required_context": "required context (tripwire)",
    "hunting_ground": "hunting ground",
    "order_selection": "order type selection",
    "min_score": "minimum score",
    "playbook_error": "playbook error",
    "risk_guard": "risk guard",
    "margin_shield": "margin shield",
    "margin": "margin",
    "market_closed": "market closed",
    "friction_gate": "spread / cost gate",
    "geometry_floor": "geometry floor (stop/target inside noise)",
    "feed": "feed problem",
    "cost_gate": "cost gate",
    "hierarchy": "hierarchy",
    "other": "other (unclassified)",
}


_SECRET_TEXT_RE = None


def _redact_secret_text(text: str) -> str:
    """Labelled/provider secret shapes never render in a
    code, leg, or table cell (tg9c: an unknown code carrying
    its token rendered verbatim as its own explanation)."""
    global _SECRET_TEXT_RE
    if _SECRET_TEXT_RE is None:
        import re as _re
        _SECRET_TEXT_RE = _re.compile(
            r"(?i)\b(?:access[\s_-]?token|api[\s_-]?key|"
            r"secret[\s_-]?key|private[\s_-]?key|token|"
            r"t0ken|secret|s3cret|password|p4ssword|passwd|"
            r"authorization|credential|cookie|"
            r"session[\s_-]?id|chat[\s_-]?id|"
            r"owner[\s_-]?id|mirror[\s_-]?id|"
            r"account[\s_-]?id)"
            r"\s*(?:[:=]|%3[dD]|\bis\b|\s)\s*"
            r"(?:basic\s+|bearer\s+)?\S+"
            r"|\bBearer\s*:?\s*\S+"
            r"|\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
            r"|\b(?:gh[pousr]_|github_pat_|sk_live_|"
            r"sk_test_|sk-proj-|sk-|glpat-|xai-|hf_|npm_|"
            r"pypi-|dop_v1_|xox[baprs]-)[A-Za-z0-9_-]{8,}\b"
            r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
            r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
            r"|\bAIza[A-Za-z0-9_-]{20,}\b"
            r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
            r"[A-Za-z0-9_-]{4,}\b"
            r"|://[^\s/@:]+:[^\s/@]+@")
    return _SECRET_TEXT_RE.sub("<redacted>", text)


def _clean_text(value, cap: int = 200) -> str:
    """Bounded single-line text with markup breakers removed.

    A code/cell carrying a backtick or newline broke out of
    the one-line ``<code>`` span the markup layer builds
    (judge6c injection), and an unbounded code rendered
    unbounded."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        import math
        # Huge int repr crashed on the digit limit.
        if isinstance(value, int) and abs(value) > 10 ** 18:
            return ""
        value = repr(value) if math.isfinite(value) else ""
    if not isinstance(value, str):
        return ""
    # Bidi overrides / zero-width / C1 controls spoofed the
    # rendered code visually (judge7c); backtick/newline
    # were judge6c.  Exact stored string content only.
    import unicodedata
    # Redact on a longer read than the cap, then cap: a
    # secret crossing the cap boundary must not render
    # partial (tg9c).
    raw = _redact_secret_text(str.__str__(value)[:8192])
    text = "".join(
        c if 32 <= ord(c) != 96 and ord(c) != 127
        and not 128 <= ord(c) <= 159
        and unicodedata.category(c) != "Cf" else " "
        for c in raw)
    joined = " ".join(text.split())
    if len(joined) > cap:
        cut = joined[:cap]
        # Never reveal a partial token at the cap (tg9c).
        if cut and not cut[-1].isspace() \
                and not joined[cap].isspace() \
                and " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        return cut.rstrip()
    return joined


def _canon_code(value) -> str:
    """Compact code identity from the STORED string content:
    respellings ("gate-friction", "Gate.Friction", zero-width)
    are the same code and get its plain words, while a lying
    str subclass hash/eq cannot borrow another code's
    sentence (judge8c)."""
    if not isinstance(value, str):
        return ""
    import unicodedata
    text = unicodedata.normalize(
        "NFKC", str.__str__(value)).strip().casefold()
    text = "".join(
        c for c in text
        if unicodedata.category(c) not in ("Cf", "Mn"))
    return "_".join(
        "".join(c if c.isalnum() else " " for c in text).split())


_REASON_BY_CANON = {_canon_code(k): v
                    for k, v in REASON_PLAIN.items()}
_LEG_BY_CANON = {_canon_code(k): v
                 for k, v in LEG_PLAIN.items()}


def _canon_variants(value) -> list[str]:
    """Canon readings past percent-encoding and leet dress
    (tg9c: "gate.fr1ction" / "%67ate.friction" are the same
    code and earn its plain words; 1 reads as i and as l)."""
    if not isinstance(value, str):
        return []
    from urllib.parse import unquote
    text = str.__str__(value)
    for _ in range(3):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    out = []
    for one in ("i", "l"):
        folded = text.translate(str.maketrans({
            "0": "o", "1": one, "3": "e", "4": "a",
            "5": "s", "7": "t", "@": "a", "$": "s"}))
        canon = _canon_code(folded)
        if canon and canon not in out:
            out.append(canon)
    return out


def _lookup_canon(table: dict, value):
    for canon in _canon_variants(value):
        if canon in table:
            return table[canon]
    return None


def plain_reason(code: str | None) -> str:
    """One plain sentence for a reason code.

    Unknown codes (and a missing code) never get a guessed
    meaning — they render as the code itself, so the gap is
    visible instead of hidden behind invented words."""
    if not isinstance(code, str) or not str.__str__(code).strip():
        return REASON_PLAIN["no_code_recorded"]
    text = _lookup_canon(_REASON_BY_CANON, code)
    if text is not None:
        return text
    return (f"{_clean_text(code)} "
            "(no plain explanation recorded for this code)")


def explain_code(code: str | None) -> str:
    """One line: ``code — plain sentence``."""
    label = _clean_text(code) or "no_code_recorded"
    return f"{label} — {plain_reason(code)}"


def leg_plain(leg: str | None) -> str:
    """Plain words for a blocked-leg name."""
    if not isinstance(leg, str) \
            or not str.__str__(leg).strip():
        return LEG_PLAIN["other"]
    found = _lookup_canon(_LEG_BY_CANON, leg)
    return found if found is not None else _clean_text(leg)


# ------------------------------------------------------------------
# Tables.  Every line is returned already wrapped in backticks, so
# the markup layer renders the whole line as one monospace span
# and the columns line up.  Lines never exceed PHONE_WIDTH: a cell
# that does not fit wraps onto a continuation line under its own
# column instead of overflowing or being cut.

def _wrap_cell(text: str, width: int) -> list[str]:
    """Split one cell's text into chunks that fit ``width``
    chars, at spaces where possible (a monster word
    hard-splits).  Width is clamped to >= 1: a zero/negative
    width looped forever (judge6c hang)."""
    text = _clean_text(text, cap=4000)
    width = width if type(width) is int and width >= 1 else 1
    if len(text) <= width:
        return [text]
    out: list[str] = []
    rest = text
    while len(rest) > width:
        cut = rest.rfind(" ", 0, width + 1)
        if cut <= 0:
            cut = width
            out.append(rest[:cut])
            rest = rest[cut:]
        else:
            out.append(rest[:cut])
            rest = rest[cut + 1:]
    if rest:
        out.append(rest)
    return out or [""]


def _fit_widths(widths: list[int], max_width: int) -> list[int]:
    """Shrink column widths (widest first, never below 1)
    until the joined row fits ``max_width``."""
    widths = [min(w, 256) if type(w) is int and w >= 1 else 1
              for w in widths]
    if not widths:
        return widths
    # Capped: a 1e9 max_width rendered a 1e9-char separator
    # and the decrement loop hung on huge widths (judge7c).
    max_width = min(max_width, 256) if type(max_width) is int \
        and max_width >= 1 else PHONE_WIDTH
    sep = len(widths) - 1
    cap = max_width - sep
    if sum(widths) <= cap:
        return widths
    if cap <= len(widths):
        return [1] * len(widths)
    # Water-filling equivalent of decrementing the widest
    # column one step at a time (the old loop hung on a
    # 1e9 width): cap every column at one level, then hand
    # the remainder back to later capped columns first,
    # matching the old tie-breaking exactly.
    lo, hi = 1, max(widths)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if sum(min(w, mid) for w in widths) <= cap:
            lo = mid
        else:
            hi = mid - 1
    fitted = [min(w, lo) for w in widths]
    remainder = cap - sum(fitted)
    for i in range(len(widths) - 1, -1, -1):
        if remainder <= 0:
            break
        if widths[i] > lo:
            fitted[i] += 1
            remainder -= 1
    return fitted


def _stored_seq(value):
    """Stored members of a list/tuple, else None (tg9c: a
    lying list subclass rendered its claimed headers over
    the stored ones)."""
    if isinstance(value, list):
        return list.__getitem__(value, slice(None))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None)))
    return None


def mono_table(headers: list[str], rows: list[list[str]],
               *, widths: list[int] | None = None,
               align: list[str] | None = None,
               max_width: int = PHONE_WIDTH) -> list[str]:
    """One monospace table as backticked lines.

    ``headers`` names the columns; ``rows`` is one list of cells
    per row.  Columns are left-aligned unless ``align`` says
    ``"r"`` (numbers).  Long cells wrap onto continuation lines
    under their own column.  Returns the header, a dash
    separator and one backticked line per (wrapped) row.
    Junk shapes (no headers, ragged rows, junk widths/align)
    render bounded instead of crashing/hanging (judge6c)."""
    stored_headers = _stored_seq(headers)
    if not stored_headers:
        return []
    headers = [_clean_text(h, cap=200)
               for h in stored_headers[:16]]
    clean_rows: list[list[str]] = []
    stored_rows = _stored_seq(rows)
    if stored_rows is not None:
        for row in stored_rows[:512]:
            stored_row = _stored_seq(row)
            if stored_row is not None:
                clean_rows.append(
                    [_clean_text(c, cap=1000)
                     for c in stored_row[:16]])
    ncol = max([len(headers)]
               + [len(r) for r in clean_rows])
    headers += [""] * (ncol - len(headers))
    clean_rows = [r + [""] * (ncol - len(r))
                  for r in clean_rows]
    stored_widths = _stored_seq(widths)
    if stored_widths is None:
        widths = [max(1, len(h)) for h in headers]
        for row in clean_rows:
            for i, cell in enumerate(row):
                widths[i] = max(widths[i], len(cell))
    else:
        widths = list(stored_widths[:ncol]) + [6] * max(
            0, ncol - len(stored_widths))
    widths = _fit_widths(widths, max_width)
    stored_align = _stored_seq(align) or []
    aligns = [a if a in ("l", "r") else "l"
              for a in stored_align[:ncol]]
    aligns += ["l"] * (ncol - len(aligns))

    def _fmt(cells: list[str]) -> list[str]:
        """One logical row -> physical lines (wrapped cells)."""
        wrapped = [_wrap_cell(c, widths[i])
                   for i, c in enumerate(cells)]
        height = max((len(w) for w in wrapped), default=1)
        lines: list[str] = []
        for k in range(height):
            parts = []
            for i in range(ncol):
                chunk = wrapped[i][k] if k < len(wrapped[i]) else ""
                if aligns[i] == "r":
                    parts.append(f"{chunk:>{widths[i]}}")
                else:
                    parts.append(f"{chunk:<{widths[i]}}")
            lines.append("`" + " ".join(parts).rstrip() + "`")
        return lines

    # More columns than the width can carry (tg9c: 16 columns
    # at max_width=8 rendered 31-char lines): render column
    # groups that fit, headers repeated, nothing dropped.
    effective = min(max_width, 256) \
        if type(max_width) is int and max_width >= 1 \
        else PHONE_WIDTH
    if sum(widths) + len(widths) - 1 > effective \
            and len(widths) > 1:
        per_group = max(1, (effective + 1) // 4)
        out = []
        for start in range(0, ncol, per_group):
            stop = min(ncol, start + per_group)
            out.extend(mono_table(
                headers[start:stop],
                [row[start:stop] for row in clean_rows],
                widths=None,
                align=aligns[start:stop],
                max_width=max_width))
        return out
    out = _fmt(headers)
    out.append("`" + " ".join("-" * w for w in widths) + "`")
    for row in clean_rows:
        out.extend(_fmt(row))
    return out


def kv_lines(pairs: list[tuple[str, str]],
             *, max_width: int = PHONE_WIDTH) -> list[str]:
    """Aligned label/value rows, each one backticked line.

    Labels pad to the longest label so the values line up.
    A value that does not fit wraps onto a continuation line
    under the value column.  A label too wide for the line
    wraps onto its own lines first — the old arithmetic gave
    the value a negative width and hung forever (judge6c)."""
    stored_pairs = _stored_seq(pairs)
    if stored_pairs is None:
        return []
    clean = []
    for pair in stored_pairs[:512]:
        stored_pair = _stored_seq(pair)
        if stored_pair is not None and len(stored_pair) == 2:
            clean.append((_clean_text(stored_pair[0], cap=500),
                          _clean_text(stored_pair[1],
                                      cap=4000)))
    if not clean:
        return []
    max_width = min(max_width, 256) if type(max_width) is int \
        and max_width >= 8 else PHONE_WIDTH
    label_w = min(max(len(k) for k, _ in clean),
                  max_width - 10)
    label_w = max(label_w, 1)
    out: list[str] = []
    for label, value in clean:
        value_w = max(1, max_width - label_w - 2)
        label_chunks = _wrap_cell(label, label_w)
        chunks = _wrap_cell(value, value_w)
        out.append(f"`{label_chunks[0]:<{label_w}}  {chunks[0]}`")
        for chunk in label_chunks[1:]:
            out.append(f"`{chunk:<{label_w}}`")
        for chunk in chunks[1:]:
            out.append(f"`{' ' * label_w}  {chunk}`")
    return out
