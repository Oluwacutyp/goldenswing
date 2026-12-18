"""Professional desk /status overview for an actively
managed trade under opposing-zone rules.

One output, all data points together, no missing fields.
Plain text, one section per block, no JSON dump, human
readable — like a professional desk.

``build_snapshot`` assembles the snapshot from the machine's
own objects (narrative state, management plan, zones,
footprint).  Feed / margin / journal come from the runner
(they are live data, passed in as dicts).  ``format_trade_status``
renders the snapshot.  Every field has an "n/a" fallback —
the formatter never crashes on a partial snapshot — but a
complete snapshot renders every field in the spec.

Sections:
1. REGIME + STATE MACHINE
2. ZONES (persistent 3-year store)
3. TRADE STATE (trade, size, SL, TPs, current, footprint,
   management, pending orders)
4. FEED + EXECUTION (feed, margin, journal)

Wiring (round 3): the runner's ``trade_desk_line()`` builds the
snapshot from its live narrative state + live broker position +
account vitals and renders it with :func:`format_trade_desk` —
verdict-first, only rows with something to say, ``None`` when flat
so /status details omits the section entirely. Feed / journal /
zone-cache / pending-order rows are NOT repeated there: the /status
hub and details already own those (Feed, Today, Structural Zones,
Pending Orders) — one mechanism per fact, no parallel system.
:func:`format_trade_status` remains the complete-spec renderer
(every field, n/a fallbacks) for callers that want the full desk
sheet; the live surface uses the compact desk.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal
from fractions import Fraction

STATE_NAMES = {
    0: "IDLE", 1: "HTF_ZONE_APPROACH", 2: "LIQUIDITY_SWEEP",
    3: "INDUCEMENT_DISPLACEMENT", 4: "LTF_CONFIRMATION",
    5: "ENTRY", 6: "MANAGEMENT", 7: "EXIT",
}


def _finite(value) -> float | None:
    """Exact finite numeric or None — bool/str/nan/inf are
    absent reads, never rendered as numbers."""
    # Stored value only: a subclass __float__ can lie, and
    # float(10**400) OverflowError'd the whole render.  Numpy
    # scalars (live ATR/price reads) stay readable.
    if type(value) in (int, float):
        try:
            v = float(value)
        except OverflowError:
            return None
    elif isinstance(value, float):
        v = float.__float__(value)
    elif isinstance(value, int) and not isinstance(value, bool):
        try:
            v = float(int.__int__(value))
        except OverflowError:
            return None
    elif isinstance(value, Decimal):
        try:
            v = float(Decimal.__str__(value))
        except (ValueError, OverflowError):
            return None
    elif isinstance(value, Fraction):
        num = Fraction.numerator.fget(value)
        den = Fraction.denominator.fget(value)
        if num.bit_length() > 8192 or den.bit_length() > 8192:
            return None
        v = num / den
    elif _numpy_base(value) is not None:
        item = _numpy_base(value).item(value)
        if type(item) not in (int, float):
            return None
        v = float(item)
    else:
        return None
    return (v + 0.0) if math.isfinite(v) else None


def _numpy_base(value):
    for cls in type(value).__mro__:
        if cls.__module__ == "numpy" and cls.__name__ != "bool_":
            return cls
    return None


_SECRET_RE = re.compile(
    r"(?i)(bearer\s+\S+|sk-[A-Za-z0-9_\-]{8,}"
    r"|(?:api[_\- ]?key|token|password|passwd|secret)"
    r"\s*[:=]\s*\S+)")


def _copy_value(value, depth=0):
    """Bounded deep copy of stored containers (size9b):
    build_snapshot aliased nested plan/min_lot dicts, so a
    caller mutation after the snapshot rewrote the desk."""
    if depth > 8:
        return None
    if isinstance(value, dict):
        return {k: _copy_value(v, depth + 1)
                for k, v in list(dict.items(value))[:512]}
    if type(value) in (list, tuple):
        return [_copy_value(v, depth + 1)
                for v in list(value)[:512]]
    return value


def _dict(value) -> dict:
    # Stored items only: a dict subclass can forge keys/values
    # through overridden keys()/__getitem__ (dict(value) reads
    # through them); dict.items reads the stored mapping.
    if not isinstance(value, dict):
        return {}
    try:
        return _copy_value(value)
    except Exception:  # noqa: BLE001 — unreadable = absent
        return {}


def _v(value, fmt="{:.1f}", default="n/a"):
    v = _finite(value)
    if v is None:
        return default
    try:
        return fmt.format(v)
    except Exception:  # noqa: BLE001 - corrupt value renders n/a
        return default


def _money(value):
    v = _finite(value)
    if v is None or abs(v) > 1e15:
        return "n/a"
    sign = "+" if v >= 0 else "-"
    if v != 0 and abs(v) < 10000 \
            and abs(v * 100 - round(v * 100)) > 1e-9:
        amt = f"{abs(v):.6f}".rstrip("0").rstrip(".")
        return f"{sign}${amt}"
    return f"{sign}${abs(v):.2f}"


def _r(value):
    v = _finite(value)
    if v is None:
        return "n/a"
    return f"{v:+.1f}R" if v >= 0 else f"{v:.1f}R"


def _direction(value) -> int | None:
    """Exactly ±1 or absent — True/1.9 are not a side."""
    # Exact int only: 1.0 and an __eq__-forging subclass both
    # read as a side (LONG) before.
    return value if type(value) is int and value in (1, -1) \
        else None

def _lots_text(value) -> str:
    """Broker lots or n/a (size9b): 0.01 rendered 0.0,
    -5/1e308/0.015 rendered as fact."""
    v = _finite(value)
    if v is None or v < 0.01 or v > 50 \
            or abs(v * 100 - round(v * 100)) > 1e-9:
        return "n/a"
    return f"{v:.2f}"


def _price_text(value) -> str:
    v = _finite(value)
    if v is None or v <= 0 or v > 1e6:
        return "n/a"
    return f"{v:.2f}".rstrip("0").rstrip(".") \
        if abs(v * 100 - round(v * 100)) <= 1e-9 else f"{v:.1f}"


def _bounded(value, lo, hi):
    v = _finite(value)
    return v if v is not None and lo <= v <= hi else None


_SEPARATORS = re.compile(
    r"[\x00-\x1f\x7f\u0085\u2028\u2029\u202a-\u202e"
    r"\u2066-\u2069\u200b-\u200f\ufeff]+")


def _text(value, default="n/a") -> str:
    """One clean line or the default: exact str (stored text,
    never a lying __str__), separators/bidi/control folded so
    a field cannot forge status rows, length capped."""
    if type(value) is str:
        text = _SECRET_RE.sub(
            "[redacted]",
            _SEPARATORS.sub(" ", value).strip())[:300]
        return text if text else default
    if type(value) is bool:
        return str(value)
    if type(value) is int and abs(value) < 10 ** 15:
        return str(value)
    v = _finite(value)
    return str(v) if v is not None else default


def _targets(trade: dict) -> list:
    targets = trade.get("targets")
    if type(targets) not in (list, tuple):
        return []
    return list(targets)


def _zone_line(label: str, zone) -> str:
    zone = _dict(zone)
    if not zone:
        return f"{label}: none"
    tier = _text(zone.get("tier"))
    return (f"{label}: {_text(zone.get('tf'))} "
            f"{_v(zone.get('level'))} "
            f"(score {_v(zone.get('score'), '{:.0f}')} tier {tier}, "
            f"touches {_v(zone.get('touches'), '{:.0f}')}, "
            f"displacement {_v(zone.get('displacement_atr'))} ATR, "
            f"age {_v(zone.get('age_d1'), '{:.1f}')}d, "
            f"{_text(zone.get('mitigation_status'))}, "
            f"last tested {_text(zone.get('last_tested'))}, "
            f"last pattern {_text(zone.get('last_pattern'))})")


def build_snapshot(*, narrative=None, management=None,
                   entry_zone=None, opposing=None,
                   tp_adjustment=None, footprint=None,
                   feed=None, margin=None, journal=None,
                   zone_cache=None, sandwich=None,
                   nearest_zones=None, pending_orders=None,
                   current=None, trade=None,
                   min_lot=None) -> dict:
    """Assemble a snapshot.  ``narrative`` is a NarrativeState
    (or its payload dict); everything else is an optional
    dict.  Missing pieces stay None and render as n/a."""
    snap: dict = {"trade": _dict(trade),
                  "current": _dict(current),
                  "feed": _dict(feed),
                  "margin": _dict(margin),
                  "journal": _dict(journal),
                  "footprint": _dict(footprint),
                  "zone_cache": _dict(zone_cache),
                  "pending_orders": _dict(pending_orders)}
    st = narrative
    if st is not None and not isinstance(st, dict):
        try:
            st = st.payload()
        except Exception:  # noqa: BLE001 - unreadable narrative is absent
            st = {}
    st = _dict(st)
    snap["regime"] = st.get("regime", "unknown")
    snap["regime_since"] = st.get("regime_since")
    snap["regime_lock_remaining_h1"] = st.get(
        "regime_lock_remaining_h1")
    snap["breakout_confirm_count"] = st.get(
        "breakout_confirm_count")
    snap["regime_state_file"] = st.get("regime_state_file")
    snap["regime_state_last_saved"] = st.get(
        "regime_state_last_saved")
    snap["regime_state_version"] = st.get("regime_state_version")
    snap["state"] = st.get("state")
    snap["state_since"] = st.get("state_since")
    snap["state_narrative"] = st.get("state_narrative")
    narrative = st.get("narrative")
    snap["narrative_log"] = [_text(x, "") for x in narrative[:50]] \
        if type(narrative) in (list, tuple) else []
    snap["management"] = _dict(management) or _dict(st.get("management"))
    snap["entry_zone"] = _dict(entry_zone) or _dict(st.get("zone"))
    snap["opposing"] = _dict(opposing) or _dict(st.get("opposing"))
    snap["tp_adjustment"] = _dict(tp_adjustment)
    snap["sandwich"] = _dict(sandwich)
    snap["nearest_zones"] = [_dict(z) for z in nearest_zones[:50]
                             if isinstance(z, dict)] \
        if type(nearest_zones) in (list, tuple) else []
    plan = _dict(snap["trade"].get("plan"))
    snap["min_lot"] = _dict(min_lot) or _dict(plan.get("min_lot"))
    # Trade basics from the narrative entry when the caller
    # did not pass an explicit trade dict.
    entry = _dict(st.get("entry"))
    if entry and not snap["trade"]:
        snap["trade"] = {
            "direction": st.get("direction"),
            "entry_type": entry.get("entry_type"),
            "entry_price": entry.get("price"),
            "stop": entry.get("stop"),
            "targets": entry.get("targets"),
            "invalidation": entry.get("invalidation"),
            "plan": _dict(entry.get("plan")),
        }
    return snap


def format_trade_status(snap: dict) -> str:
    """Render the complete desk overview (plain text).
    Total on junk snapshots: corrupt fields render n/a."""
    s = _dict(snap)
    lines = ["===== GOLDENSWING — ACTIVE TRADE DESK =====", ""]
    # 1. REGIME + STATE MACHINE
    lines.append("--- 1. REGIME + STATE MACHINE ---")
    lines.append(f"Regime: {_text(s.get('regime'))}")
    lines.append(f"Regime since: {_text(s.get('regime_since'))}")
    lines.append("Regime lock remaining: "
                 f"{_v(s.get('regime_lock_remaining_h1'), '{:.0f}')} H1 bars")
    lines.append("Breakout confirm count: "
                 f"{_v(s.get('breakout_confirm_count'), '{:.0f}')}/2")
    lines.append("Regime state: persisted "
                 f"({_text(s.get('regime_state_file'))}, last saved "
                 f"{_text(s.get('regime_state_last_saved'))}, "
                 f"version {_v(s.get('regime_state_version'), '{:.0f}')})")
    st = s.get("state")
    st_name = STATE_NAMES.get(st, "n/a") \
        if type(st) is int \
        else _text(st)
    lines.append(f"State: STATE {_text(st)} {_text(st_name)}")
    lines.append(f"State since: {_text(s.get('state_since'))}")
    _log = s.get("narrative_log")
    _log_txt = " ".join(_text(x, "") for x in _log[:50]) \
        if type(_log) in (list, tuple) else ""
    lines.append("Narrative: "
                 f"{_text(s.get('state_narrative'), '') or _text(_log_txt, '') or 'n/a'}")
    lines.append("")
    # 2. ZONES
    lines.append("--- 2. ZONES (persistent 3-year store) ---")
    lines.append(_zone_line("Entry zone", s.get("entry_zone")))
    opp = _dict(s.get("opposing"))
    adj = _dict(s.get("tp_adjustment"))
    if opp:
        lines.append(_zone_line("Opposing zone", opp))
        lines.append(f"Opposing distance: "
                     f"{_r(adj.get('opposing_r'))} "
                     f"({_v(adj.get('opposing_distance_price'))} price, "
                     f"{_v(adj.get('opposing_distance_atr'))} ATR)")
        lines.append(f"Opposing TP adjustment: "
                     f"{_text(adj.get('log'))}")
    else:
        lines.append("Opposing zone: none")
    nearest = [z for z in s.get("nearest_zones") or []
               if isinstance(z, dict)] \
        if type(s.get("nearest_zones")) in (list, tuple) else []
    if nearest:
        lines.append("Nearest MAJOR zones:")
        for i, z in enumerate(nearest[:3], 1):
            lines.append(f"  {i}. {_zone_line('', z).replace(': ', '', 1)}"
                         f" — distance {_v(z.get('distance_atr'))} ATR")
    else:
        lines.append("Nearest MAJOR zones: n/a")
    zc = _dict(s.get("zone_cache"))
    lines.append(f"Zone cache: {_v(zc.get('active'), '{:.0f}')} active zones, "
                 f"{_v(zc.get('nearby'), '{:.0f}')} nearby, last refresh "
                 f"{_text(zc.get('last_refresh'))}, query p95 "
                 f"{_v(zc.get('query_p95_ms'))}ms")
    sw = _dict(s.get("sandwich"))
    if sw.get("present") is True:
        lines.append(f"Zone sandwich: demand "
                     f"{_v(sw.get('demand_level'))} vs supply "
                     f"{_v(sw.get('supply_level'))}, distance "
                     f"{_v(sw.get('distance_atr'))} ATR, style "
                     "RANGE_SCALP")
    elif sw.get("mid_range") is True:
        lines.append("Zone sandwich: none (mid-range, no zone, "
                     "no trade)")
    else:
        lines.append("Zone sandwich: none")
    lines.append("")
    # 3. TRADE STATE
    lines.append("--- 3. TRADE STATE ---")
    tr = _dict(s.get("trade"))
    direction = _direction(tr.get("direction"))
    d_txt = "LONG" if direction == 1 else (
        "SHORT" if direction == -1 else "n/a")
    mgmt = _dict(s.get("management"))
    plan = _dict(tr.get("plan"))
    style = tr.get("style") or mgmt.get("style") or "n/a"
    lines.append(f"Trade: {d_txt} {_lots_text(tr.get('lots'))} @ "
                 f"{_price_text(tr.get('entry_price'))}, "
                 f"entry type {_text(tr.get('entry_type'))}, "
                 f"entry time {_text(tr.get('entry_time'))}, "
                 f"fill {_text(tr.get('fill_status'))}, "
                 f"style {_text(style)}")
    # Sizing formula, rendered with its live inputs (owner ruling
    # 2026-10-24): the authorized risk is k x equity x C, C held
    # at 1.0 — no honest confidence field exists at order time.
    _risk_pct = _bounded(tr.get("risk_pct"), 0.0, 1e6)
    _k = (_risk_pct or 0.0) / 100.0
    _eq = _bounded(_dict(s.get("margin")).get("equity"),
                   0.0, 1e15) or 0.0
    _mult_raw = mgmt.get("size_mult")
    if _mult_raw is None:
        _mult_raw = plan.get("size_mult")
    _mult = _bounded(_mult_raw, 0.0, 1.0)
    _mult_txt = (f"{_mult:.2f}".rstrip("0").rstrip(".")
                 if _mult else "n/a")
    _risk_usd = _bounded(tr.get("risk_usd"), 0.0, 1e15)
    lines.append(f"Size: lots {_lots_text(tr.get('lots'))}, "
                 f"multiplier {_mult_txt}x, "
                 f"reason {_text(tr.get('size_reason', mgmt.get('confirm_kind')))}, "
                 f"$ risk {_money(_risk_usd)} "
                 f"(k {_k:g} x ${_eq:.2f} equity x C 1.0)")
    # Min-lot floor: the min order is 0.01 lots; SL is
    # invalidation, never shrunk to fit a risk target.
    ml = _dict(s.get("min_lot"))
    if ml:
        from .min_lot import describe_min_lot
        try:
            lines.append(describe_min_lot(ml, equity=_eq))
        except Exception:  # noqa: BLE001 - junk decision renders n/a
            lines.append("Risk: min lot n/a")
    lines.append(f"SL: {_v(tr.get('stop'))} "
                 f"({_v(tr.get('sl_distance_atr'))} ATR, "
                 f"{_r(tr.get('sl_distance_r'))}), basis "
                 f"{_text(tr.get('sl_basis'), 'min(sweep, FVG, CHoCH) - buffer')}, "
                 f"moved: {_text(tr.get('sl_moved'))}, "
                 f"trailing level {_v(tr.get('trailing_level'))}")
    # TPs: prefer the management plan (it carries the adjusted
    # ladder); fall back to the entry plan targets.
    tp_rows = []
    for i, key in enumerate(("tp1", "tp2", "tp3"), 1):
        _tg = _targets(tr)
        price = mgmt.get(key) if mgmt.get(key) is not None \
            else _tg[i - 1] if i - 1 < len(_tg) else None
        tp_rows.append((i, price,
                        mgmt.get(f"tp{i}_r"),
                        mgmt.get(f"tp{i}_pct"),
                        _text(tr.get(f"tp{i}_status"), "pending"),
                        _text(tr.get(f"tp{i}_adjustment"), "")))
    for i, price, r_mult, pct, status, adj_reason in tp_rows:
        if price is None and i == 3 and adj.get("tp3") is None \
                and opp:
            lines.append(f"TP{i}: NONE (removed, opposing "
                         f"{_text(opp.get('tier'), '')})")
            continue
        _pct = _finite(pct)
        pct_txt = f"{_pct * 100:.0f}%" if _pct is not None \
            else "n/a"
        extra = f" ({adj_reason})" if adj_reason else ""
        if i == 2 and adj.get("moved") is True:
            extra = (f" (moved from "
                     f"+{_v(tr.get('tp2_original_r'))}R, "
                     f"{_text(adj.get('log'), '')})")
        lines.append(f"TP{i}: {_v(price)} {_r(r_mult)} {pct_txt} "
                     f"{status}{extra}")
    cur = _dict(s.get("current"))
    lines.append(f"Current: price {_v(cur.get('price'))}, "
                 f"distance to SL {_v(cur.get('distance_to_sl'))}, "
                 f"to TP1 {_v(cur.get('distance_to_tp1'))}, "
                 f"to TP2 {_v(cur.get('distance_to_tp2'))}, "
                 f"to opposing {_v(cur.get('distance_to_opposing'))}, "
                 f"unrealized P&L {_money(cur.get('pnl_usd'))} "
                 f"({_r(cur.get('pnl_r'))}), R multiple "
                 f"{_r(cur.get('r_multiple'))}, time in trade "
                 f"{_text(cur.get('time_in_trade'))}, time stop "
                 f"remaining {_v(cur.get('time_stop_remaining_h1'), '{:.0f}')} H1 bars")
    fp = _dict(s.get("footprint"))
    lines.append(f"Footprint: score {_v(fp.get('score'), '{:.0f}')} "
                 f"({_text(fp.get('classification'))}), "
                 f"SMT {_text(fp.get('smt'))}, "
                 f"AMD {_text(fp.get('amd'))}, "
                 f"Judas {_text(fp.get('judas'))}, "
                 f"CTA {_text(fp.get('cta'))}, "
                 f"retail trap {_text(fp.get('retail_trap'))}")
    lines.append(f"Management: breakeven {_text(mgmt.get('breakeven', tr.get('breakeven')))}, "
                 f"trailing {_text(mgmt.get('trailing', tr.get('trailing')))}, "
                 f"partials taken {_text(tr.get('partials_taken'))}, "
                 f"runner {_text(mgmt.get('runner', tr.get('runner')))}, "
                 f"invalidation { _v(tr.get('invalidation'))}, "
                 f"next action: {_text(tr.get('next_action', mgmt.get('next_action')))}")
    po = _dict(s.get("pending_orders"))
    lines.append(f"Pending orders: audit {_text(po.get('audit_status'))}, "
                 f"tickets {_text(po.get('tickets'))}, "
                 f"expiry {_text(po.get('expiry_bars'))} bars, "
                 f"decay {_text(po.get('decay_bars'))} bars")
    lines.append("")
    # 4. FEED + EXECUTION
    lines.append("--- 4. FEED + EXECUTION ---")
    fd = _dict(s.get("feed"))
    lines.append(f"Feed: {_text(fd.get('status'))}, last tick "
                 f"{_text(fd.get('last_tick'))}, last bars "
                 f"{_text(fd.get('last_bars'))}")
    lines.append(f"D1 bias: structure {_text(fd.get('d1_bias_structure'))}, "
                 f"EMA {_text(fd.get('d1_bias_ema'))}, "
                 f"hold {_text(fd.get('d1_hold_state'))}")
    lines.append(f"H4 bias: {_text(fd.get('h4_bias'))}, macro "
                 f"alignment {_text(fd.get('macro_alignment'))}")
    mg = _dict(s.get("margin"))
    lines.append(f"Margin: equity {_money(mg.get('equity'))}, "
                 f"used {_money(mg.get('margin_used'))}, free "
                 f"{_money(mg.get('free_margin'))}, shield "
                 f"{_text(mg.get('shield'))}")
    jn = _dict(s.get("journal"))
    lines.append(f"Journal: last entry {_text(jn.get('last_entry'))}, "
                 f"trades today {_v(jn.get('trades_today'), '{:.0f}')}, "
                 f"daily P&L {_money(jn.get('daily_pnl'))}, "
                 f"daily {_r(jn.get('daily_r'))}")
    return "\n".join(lines)


def _desk_zone_line(label: str, zone) -> str:
    """Zone line with only the fields the zone actually carries —
    the compact desk never pads with n/a (unlike _zone_line, which
    serves the complete-spec renderer)."""
    zone = _dict(zone)
    bits = []
    if zone.get("tf"):
        bits.append(_text(zone["tf"], ""))
    if _finite(zone.get("level")) is not None:
        bits.append(_v(zone.get("level")))
    detail = []
    if _finite(zone.get("score")) is not None:
        detail.append(f"score {_v(zone.get('score'), '{:.0f}')}")
    if zone.get("tier"):
        detail.append(f"tier {_text(zone['tier'], '')}")
    if _finite(zone.get("touches")) is not None:
        detail.append(f"touches {_v(zone.get('touches'), '{:.0f}')}")
    if _finite(zone.get("displacement_atr")) is not None:
        detail.append(
            f"displacement {_v(zone.get('displacement_atr'))} ATR")
    if _finite(zone.get("age_d1")) is not None:
        detail.append(f"age {_v(zone.get('age_d1'), '{:.1f}')}d")
    if zone.get("mitigation_status"):
        detail.append(_text(zone["mitigation_status"], ""))
    if zone.get("last_tested"):
        detail.append(f"last tested {_text(zone['last_tested'], '')}")
    if zone.get("last_pattern"):
        detail.append(f"last pattern {_text(zone['last_pattern'], '')}")
    line = f"{label}: " + " ".join(bits)
    if detail:
        line += " (" + ", ".join(detail) + ")"
    return line


def format_trade_desk(snap: dict) -> str | None:
    """Compact live desk: verdict first, only rows with something
    to say. ``None`` when there is no active narrative trade — the
    caller omits the section instead of printing an empty desk.
    No n/a padding: a field the live objects do not carry simply
    does not appear."""
    s = _dict(snap)
    tr = _dict(s.get("trade"))
    direction = _direction(tr.get("direction"))
    _open = any(_finite(tr.get(k)) is not None
                for k in ("lots", "entry_price", "stop"))
    if direction is None and not _open \
            and not _dict(s.get("management")):
        return None
    cur = _dict(s.get("current"))
    mgmt = _dict(s.get("management"))
    st = s.get("state")
    st_name = STATE_NAMES.get(st) \
        if type(st) is int \
        else _text(st, "") or None
    d_txt = "LONG" if direction == 1 else (
        "SHORT" if direction == -1 else "trade")
    verdict = f"Verdict: {d_txt}"
    if _lots_text(tr.get("lots")) != "n/a":
        verdict += f" {_lots_text(tr.get('lots'))}"
    if _price_text(tr.get("entry_price")) != "n/a":
        verdict += f" @ {_price_text(tr.get('entry_price'))}"
    if _finite(cur.get("price")) is not None:
        verdict += f", now {_v(cur.get('price'))}"
    if _finite(cur.get("pnl_r")) is not None:
        verdict += f" ({_r(cur.get('pnl_r'))}"
        if _finite(cur.get("pnl_usd")) is not None:
            verdict += f", {_money(cur.get('pnl_usd'))}"
        verdict += ")"
    if st_name:
        verdict += f" — state {st_name}"
    if mgmt.get("next_action"):
        verdict += f"; next: {_text(mgmt['next_action'], '')}"
    lines = [verdict]
    # Regime + state machine — only the facts the machine holds.
    regime_bits = []
    if s.get("regime") and s.get("regime") != "unknown":
        regime_bits.append(f"regime {_text(s['regime'], '')}")
    if _finite(s.get("regime_lock_remaining_h1")) is not None:
        regime_bits.append(
            "lock "
            f"{_v(s.get('regime_lock_remaining_h1'), '{:.0f}')} H1 bars")
    if _finite(s.get("breakout_confirm_count")) is not None:
        regime_bits.append(
            "breakout confirm "
            f"{_v(s.get('breakout_confirm_count'), '{:.0f}')}/2")
    if regime_bits:
        lines.append("Regime: " + ", ".join(regime_bits))
    _log = s.get("narrative_log")
    narrative = _text(s.get("state_narrative"), "") or (
        " ".join(_text(x, "") for x in _log[:50])
        if type(_log) in (list, tuple) else "")
    if narrative:
        lines.append(f"Narrative: {narrative}")
    if _dict(s.get("entry_zone")):
        lines.append(_desk_zone_line(
            "Entry zone", _dict(s.get("entry_zone"))))
    opp = _dict(s.get("opposing"))
    adj = _dict(s.get("tp_adjustment"))
    if opp:
        line = _desk_zone_line("Opposing zone", opp)
        if _finite(adj.get("opposing_r")) is not None:
            line += f" — {_r(adj.get('opposing_r'))} away"
        lines.append(line)
        if adj.get("log"):
            lines.append(
                f"Opposing TP adjustment: {_text(adj['log'], '')}")
    sw = _dict(s.get("sandwich"))
    if sw.get("present") is True:
        lines.append(
            f"Zone sandwich: demand {_v(sw.get('demand_level'))} vs "
            f"supply {_v(sw.get('supply_level'))}, distance "
            f"{_v(sw.get('distance_atr'))} ATR, style RANGE_SCALP")
    # Trade geometry: SL + the TP ladder the plan actually carries.
    if _finite(tr.get("stop")) is not None:
        sl = f"SL: {_v(tr.get('stop'))}"
        if tr.get("sl_moved"):
            sl += f" (moved: {_text(tr['sl_moved'], '')})"
        if _finite(tr.get("trailing_level")) is not None:
            sl += f", trailing {_v(tr.get('trailing_level'))}"
        lines.append(sl)
    for i, key in enumerate(("tp1", "tp2", "tp3"), 1):
        price = mgmt.get(key)
        if price is None:
            targets = _targets(tr)
            price = targets[i - 1] if i - 1 < len(targets) else None
        if _finite(price) is None:
            continue
        row = f"TP{i}: {_v(price)}"
        if _finite(mgmt.get(f"tp{i}_r")) is not None:
            row += f" {_r(mgmt.get(f'tp{i}_r'))}"
        pct = _finite(mgmt.get(f"tp{i}_pct"))
        if pct is not None:
            row += f" {pct * 100:.0f}%"
        if tr.get(f"tp{i}_status"):
            row += f" {_text(tr[f'tp{i}_status'], '')}"
        lines.append(row)
    mgmt_bits = []
    for label, key in (("breakeven", "breakeven"),
                       ("trailing", "trailing"),
                       ("runner", "runner"),
                       ("style", "style")):
        value = mgmt.get(key, tr.get(key))
        if value:
            mgmt_bits.append(f"{label} {_text(value, '')}")
    if _finite(tr.get("invalidation")) is not None:
        mgmt_bits.append(f"invalidation {_v(tr.get('invalidation'))}")
    if mgmt.get("next_action"):
        mgmt_bits.append(
            f"next action: {_text(mgmt['next_action'], '')}")
    if mgmt_bits:
        lines.append("Management: " + ", ".join(mgmt_bits))
    fp = _dict(s.get("footprint"))
    if _finite(fp.get("score")) is not None:
        lines.append(
            f"Footprint: score {_v(fp.get('score'), '{:.0f}')}"
            + (f" ({_text(fp['classification'], '')})"
               if fp.get("classification") else ""))
    ml = _dict(s.get("min_lot"))
    if ml:
        from .min_lot import describe_min_lot
        try:
            lines.append(describe_min_lot(
                ml, equity=_finite(
                    _dict(s.get("margin")).get("equity")) or 0.0))
        except Exception:  # noqa: BLE001 - junk decision renders n/a
            lines.append("Risk: min lot n/a")
    return "\n".join(lines)
