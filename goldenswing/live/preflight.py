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

import math
import re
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
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) \
            and value.is_integer():
        return int(value)
    return None


def _finite(value) -> float | None:
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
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


def _materialize(value, cap: int = 10000) -> list | None:
    """List/tuple/set/generator -> list, capped.  A generator
    snapshot field read as unreadable (FAIL/WARN) or, in render,
    as "no checks ran" — iterable input is real input.  Strings
    and dicts are not sequences here."""
    if isinstance(value, (str, bytes, dict)):
        return None
    try:
        if isinstance(value, (list, tuple, set, frozenset)):
            items = list(value)
            return items if len(items) <= cap else None
        if hasattr(value, "__next__") and hasattr(value, "__iter__"):
            items = []
            for item in value:
                items.append(item)
                if len(items) > cap:
                    return None
            return items
    except Exception:  # noqa: BLE001 — a raising generator is
        return None     # unreadable input, never a crashed render
    return None


def _str_list(value) -> list[str] | None:
    """A list of names.  A bare string is ONE name (never
    iterated by character); junk elements make it unreadable."""
    if isinstance(value, str):
        return [value] if value else []
    items = _materialize(value)
    if items is not None and all(isinstance(v, str) for v in items):
        return items
    return None


def _section(snap: dict, key: str) -> dict | None:
    value = snap.get(key)
    if value is None:
        return {}
    return value if isinstance(value, dict) else None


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
    frames = snap.get("frame_bars")
    if not isinstance(frames, dict):
        return [Check("timeframes", FAIL,
                      "frame bar counts unreadable — warm state "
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
        name = row.get("playbook") if isinstance(row, dict) else None
        # A warmed row with no readable playbook name proves
        # nothing about WHICH playbook warmed.
        if not isinstance(row, dict) \
                or row.get("warmed") is not True \
                or not isinstance(name, str) or not name.strip():
            not_warmed.append(name if isinstance(name, str)
                              and name.strip() else "?")
    names = [row.get("playbook").strip().lower() for row in report
             if isinstance(row, dict)
             and isinstance(row.get("playbook"), str)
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
    return [Check("warmup", PASS, f"{len(report)}/{len(report)} warmed")]


def _risk_checks(snap: dict) -> list[Check]:
    """Stale halt latch class: engine up, halt latched from a
    previous day/session, silently taking nothing."""
    risk = _section(snap, "risk")
    if risk is None:
        return [Check("risk halt", FAIL,
                      "risk state unreadable — halt state "
                      "cannot be proven")]
    halted = _flag(risk.get("halted"))
    if halted is True:
        reason = risk.get("halt_reason")
        detail = (f"HALT LATCHED: "
                  f"{reason if isinstance(reason, str) and reason else '?'} "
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
                       f"{start:.2f}, current drawdown {dd:.1%}")
            if peak is not None:
                detail += f", peak drawdown {peak:.1%}"
            causes = _materialize(risk.get("halt_causes"))
            if causes is not None and "drawdown" in causes and limit:
                detail += (f"; clears automatically when "
                           f"drawdown recovers below "
                           f"{max(0.0, limit - 0.05):.0%} "
                           f"(limit {limit:.0%}) or at the "
                           f"trading-day roll")
        return [Check("risk halt", FAIL, detail)]
    # Current drawdown past the limit with no halt latched is
    # the streak-at-cap inconsistency in equity form: the guard
    # should have latched and did not (config4b: day start 100,
    # equity 50, limit 15% read PASS).  Only judged when every
    # input is present and sane; absent fields prove nothing.
    _start = _finite(risk.get("day_start_balance"))
    _equity = _finite(risk.get("equity"))
    _limit = _finite(risk.get("max_drawdown_pct"))
    # Present-but-corrupt drawdown inputs read PASS (modes5c):
    # a 0 limit, a negative/string day start, or junk equity
    # beside a sane start+limit all skipped the drawdown
    # judgement entirely.  Absent/None is honestly unknown
    # (day start anchors on first equity read); corrupt is not.
    for _key, _val in (("day_start_balance", _start),
                       ("equity", _equity),
                       ("max_drawdown_pct", _limit)):
        if risk.get(_key) is not None and _val is None:
            return [Check("risk halt", WARN,
                          f"{_key} unreadable/corrupt — "
                          "halt proximity unproven")]
    if _start is not None and _start <= 0:
        return [Check("risk halt", WARN,
                      "day_start_balance corrupt (<= 0) — "
                      "halt proximity unproven")]
    if _limit is not None and not 0 < _limit <= 1:
        return [Check("risk halt", WARN,
                      "max_drawdown_pct unreadable/corrupt — "
                      "halt proximity unproven")]
    if _start and _start > 0 and _equity is not None \
            and _limit and (_start - _equity) / _start >= _limit:
        return [Check(
            "risk halt", FAIL,
            f"drawdown {(_start - _equity) / _start:.1%} at/over "
            f"the {_limit:.0%} limit but no halt latched — "
            "guard state inconsistent")]
    if halted is None:
        # Absent read PASS beside a sane streak/cap (modes5c):
        # no halt flag is no halt proof, present or not.
        return [Check("risk halt", WARN,
                      "halt flag unreadable/absent — halt "
                      "state unproven")]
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
    return [Check("risk halt", PASS,
                  f"not halted, loss streak {streak}")]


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
    recipients = _str_list(snap.get("alert_recipients"))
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
    # PASS on junk (config4b).  Duplicates double-send.
    if any(not re.fullmatch(r"-?[1-9]\d{0,18}", r)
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


_KNOWN_SENDER_MODES = {"live", "skill", "outbox", "custom"}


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
    if snap.get("owner_gate_set") is not True:
        return [Check("telegram", WARN,
                      "owner gate unset — commands may gate out")]
    return [Check("telegram", PASS, f"sender modes: {', '.join(modes)}")]


def _parse_stamp(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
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
    if not isinstance(last, str) or not last.strip():
        return [Check("autostart", FAIL,
                      "autostart journal present but EMPTY — "
                      "self-install never journaled a tick")]
    last = last.strip()
    # Content, not just presence: a journal whose last line is
    # a failure, or only about Devon, proves nothing about
    # GoldenSwing survival — both read PASS before.
    body = last.split(" ", 1)[1] if " " in last else last
    if body.startswith("Devon:") or last.startswith("Devon:"):
        return [Check("autostart", FAIL,
                      "autostart journal last line is Devon-only "
                      f"({last[:80]}) — GoldenSwing task "
                      "survival unproven")]
    # Negation/death words read PASS (modes5c): "tasks NOT
    # present", "watchdog stopped, tasks present".  The one
    # legit death line is the recovery spawn that follows it.
    _neg = re.sub(r"was dead\s*[—-]\s*started detached", "",
                  last, flags=re.IGNORECASE)
    if re.search(r"\bnot\s+(present|running|alive|installed|"
                 r"registered)\b|\bno\s+(watchdog|task|tick|"
                 r"supervisor)\b|\b(dead|stopped|disabled|"
                 r"exited|crashed|missing|absent|killed)\b",
                 _neg, re.IGNORECASE):
        return [Check("autostart", FAIL,
                      f"autostart journal last line reports "
                      f"not-alive: {last[:120]}")]
    if re.search(r"\bfail\w*\b|\braised\b|\berror\b|"
                 r"\bunknown\b|refusing to start",
                 last, re.IGNORECASE):
        return [Check("autostart", FAIL,
                      f"autostart journal last line reports "
                      f"failure: {last[:120]}")]
    if not re.search(r"goldenswing|watchdog|task|tick|alive|"
                     r"present|installed|register|spawn|"
                     r"supervisor", last, re.IGNORECASE):
        # A fresh line about nothing ("hello world") is not a
        # watchdog tick — content must name the survival proof.
        return [Check("autostart", FAIL,
                      "autostart journal last line names no "
                      f"watchdog/task proof: {last[:120]}")]
    # The watchdog journals every 5-minute tick; a journal whose
    # last line is old means the tasks are gone/disabled even
    # though the file exists — presence alone is not survival.
    # Freshness is only judged when the snapshot carries a clock:
    # without one an unparseable stamp proves nothing either way.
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
    if fx is None or fx.get("registered") is not True:
        return [Check("export_fx", FAIL, "/export_fx not registered")]
    if fx.get("parse_ok") is not True:
        return [Check("export_fx", FAIL,
                      f"arg parse broken: {fx.get('parse_error')}")]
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
        if len({d.strip().lower() for d in disabled}) \
                != len(disabled) \
                or any(not d.strip() for d in disabled):
            return [Check("registry", FAIL,
                          f"{executing}/{total} executing; "
                          f"disabled list carries duplicates/"
                          f"blanks — roster truth unproven")]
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
    if not out:
        out.append(Check("account", PASS,
                         f"demo, equity {equity}"))
    return out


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
)


def run_preflight(snap: dict) -> list[Check]:
    if not isinstance(snap, dict):
        return [Check("preflight", FAIL,
                      "startup snapshot unreadable — no check "
                      "could run")]
    checks: list[Check] = []
    for name, fn in _CHECKS:
        try:
            checks.extend(fn(snap))
        except Exception as exc:  # noqa: BLE001 - loud, never silent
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
        text = value if isinstance(value, str) else str(value)
    except Exception:  # noqa: BLE001 — evil __str__
        return "?"
    text = re.sub(
        r"[\x00-\x1f\x7f\u0085\u2028\u2029\u202a-\u202e"
        r"\u2066-\u2069\u200b-\u200f\ufeff]+", " ", text).strip()
    return text[:cap]


def render_preflight(checks, *, code_version: str = "") -> str:
    rows: list[Check] = []
    materialized = _materialize(checks)
    if materialized is not None:
        for c in materialized:
            try:
                name = getattr(c, "name", None)
                status = getattr(c, "status", None)
                detail = getattr(c, "detail", "")
            except Exception:  # noqa: BLE001 — raising property
                rows.append(Check("?", FAIL,
                                  "check row unreadable"))
                continue
            rows.append(Check(
                _clean_text(name, 80) if isinstance(name, str)
                and _clean_text(name, 80) else "?",
                # Exact str only: an object whose __eq__ claims
                # "PASS" forged a green headline (config4b).
                status if type(status) is str
                and status in (PASS, WARN, FAIL) else FAIL,
                _clean_text(detail)))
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
    if isinstance(code_version, str) \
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
