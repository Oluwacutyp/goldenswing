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
"""
from __future__ import annotations

from dataclasses import dataclass

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""


def _tf_checks(snap: dict) -> list[Check]:
    """Empty-TF starvation class (2026-12-12 live seam): a warm
    TF that fetched empty starved its clock all session."""
    expected = snap.get("expected_tfs") or []
    frames = snap.get("frame_bars") or {}
    if not expected:
        return [Check("timeframes", WARN,
                      "no expected TF list recorded at warm start")]
    out = []
    missing = [tf for tf in expected if not frames.get(tf)]
    if missing:
        out.append(Check(
            "timeframes", FAIL,
            f"empty/missing warm history: {', '.join(missing)} — "
            "those clocks starve until recovery on first close"))
    thin = [f"{tf}={frames[tf]}" for tf in expected
            if 0 < (frames.get(tf) or 0) < 50]
    if thin:
        out.append(Check("timeframes", WARN,
                         f"thin warm history: {', '.join(thin)}"))
    if not out:
        out.append(Check(
            "timeframes", PASS,
            " ".join(f"{tf}={frames.get(tf, 0)}" for tf in expected)))
    return out


def _warmup_checks(snap: dict) -> list[Check]:
    report = snap.get("warm_report")
    if report is None:
        return [Check("warmup", WARN, "no warm report recorded")]
    if not report:
        return [Check("warmup", FAIL,
                      "warm report EMPTY — 0 playbooks warmed; "
                      "the roster never ran")]
    not_warmed = [r["playbook"] for r in report if not r.get("warmed")]
    if not_warmed:
        return [Check("warmup", FAIL,
                      f"{len(report) - len(not_warmed)}/{len(report)} "
                      f"warmed; NOT warmed: {', '.join(not_warmed)}")]
    return [Check("warmup", PASS, f"{len(report)}/{len(report)} warmed")]


def _risk_checks(snap: dict) -> list[Check]:
    """Stale halt latch class: engine up, halt latched from a
    previous day/session, silently taking nothing."""
    risk = snap.get("risk") or {}
    if risk.get("halted"):
        return [Check("risk halt", FAIL,
                      f"HALT LATCHED: {risk.get('halt_reason') or '?'} "
                      "— engine takes nothing until cleared")]
    streak = risk.get("consecutive_losses")
    cap = risk.get("max_consecutive_losses")
    if streak is not None and cap and streak >= cap - 1:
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
    recipients = snap.get("alert_recipients") or []
    if not recipients:
        return [Check("mirror scoping", WARN,
                      "predicate ok but NO alert recipients "
                      "configured (GS_TELEGRAM_ALERT_CHAT_IDS)")]
    return [Check("mirror scoping", PASS,
                  f"signals/lifecycle only → {', '.join(recipients)}; "
                  "recipient must /start the bot once or Telegram "
                  "refuses delivery")]


def _telegram_checks(snap: dict) -> list[Check]:
    modes = snap.get("sender_modes") or []
    if not modes:
        return [Check("telegram", FAIL,
                      "no sender configured — alerts and command "
                      "replies silently dropped")]
    if all(m == "outbox" for m in modes):
        return [Check("telegram", FAIL,
                      "sender in outbox mode only — nothing reaches "
                      "the phone (token/chat id missing?)")]
    if not snap.get("owner_gate_set"):
        return [Check("telegram", WARN,
                      "owner gate unset — commands may gate out")]
    return [Check("telegram", PASS, f"sender modes: {', '.join(modes)}")]


def _autostart_checks(snap: dict) -> list[Check]:
    auto = snap.get("autostart") or {}
    if auto.get("opted_out"):
        return [Check("autostart", WARN,
                      "GS_AUTOSTART_SELF_INSTALL=0 — restart/RDP "
                      "drop will NOT self-recover")]
    if not auto.get("applicable", True):
        return [Check("autostart", WARN,
                      "not a Windows box — tasks n/a here")]
    if not auto.get("log_present"):
        return [Check("autostart", FAIL,
                      "no autostart journal — self-install never ran "
                      "or failed before journaling")]
    # The watchdog journals every 5-minute tick; a journal whose
    # last line is old means the tasks are gone/disabled even
    # though the file exists — presence alone is not survival.
    last = str(auto.get("last_line") or "")
    stamp = last.split(" ", 1)[0]
    now_iso = snap.get("now_iso")
    try:
        from datetime import datetime
        age_s = (datetime.fromisoformat(
            str(now_iso).replace("Z", "+00:00"))
            - datetime.fromisoformat(
                stamp.replace("Z", "+00:00"))).total_seconds()
    except (ValueError, TypeError, AttributeError):
        age_s = None
    if age_s is not None and age_s > 3600:
        return [Check("autostart", WARN,
                      f"autostart journal STALE — last tick "
                      f"{age_s / 3600:.1f}h ago ({last[:80]}); "
                      "watchdog tasks may be gone or disabled")]
    return [Check("autostart", PASS,
                  f"journal present; last: {last}")]


def _export_fx_checks(snap: dict) -> list[Check]:
    fx = snap.get("export_fx") or {}
    if not fx.get("registered"):
        return [Check("export_fx", FAIL, "/export_fx not registered")]
    if not fx.get("parse_ok"):
        return [Check("export_fx", FAIL,
                      f"arg parse broken: {fx.get('parse_error')}")]
    return [Check("export_fx", PASS,
                  "/export_fx registered, args parse "
                  f"({fx.get('symbols', '?')} symbols)")]


def _registry_checks(snap: dict) -> list[Check]:
    reg = snap.get("registry") or {}
    total, executing = reg.get("total"), reg.get("executing")
    if total is None or executing is None:
        return [Check("registry", WARN, "registry counts unavailable")]
    if executing == 0:
        return [Check("registry", FAIL,
                      f"0/{total} playbooks executing — engine "
                      "takes nothing")]
    disabled = reg.get("disabled") or []
    if disabled:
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
    acct = snap.get("account") or {}
    mode, equity = acct.get("trade_mode"), acct.get("equity")
    out = []
    if mode == 2:
        out.append(Check("account", WARN,
                         "LIVE account (trade_mode=2), not demo"))
    elif mode != 0:
        out.append(Check("account", WARN,
                         f"trade_mode={mode} (expected 0=demo)"))
    if equity is None:
        out.append(Check("account", WARN,
                         "equity unknown — account read incomplete"))
    elif equity <= 0:
        out.append(Check("account", FAIL, f"equity {equity}"))
    if not out:
        out.append(Check("account", PASS,
                         f"demo, equity {equity}"))
    return out


def run_preflight(snap: dict) -> list[Check]:
    checks: list[Check] = []
    for fn in (_tf_checks, _warmup_checks, _risk_checks,
               _mirror_checks, _telegram_checks, _autostart_checks,
               _export_fx_checks, _registry_checks, _account_checks):
        try:
            checks.extend(fn(snap))
        except Exception as exc:  # noqa: BLE001 - loud, never silent
            checks.append(Check(fn.__name__.strip("_").replace(
                "_checks", ""), FAIL, f"check itself broke: {exc!r}"))
    return checks


def render_preflight(checks: list[Check], *, code_version: str = "") -> str:
    fails = [c for c in checks if c.status == FAIL]
    warns = [c for c in checks if c.status == WARN]
    passes = [c for c in checks if c.status == PASS]
    verdict = ("🔴 PREFLIGHT FAILED" if fails else
               "🟡 PREFLIGHT PASSED WITH WARNINGS" if warns else
               "🟢 PREFLIGHT PASSED")
    lines = [(f"{verdict} — {len(passes)} pass, {len(warns)} warn, "
              f"{len(fails)} fail")]
    if code_version:
        lines.append(f"code: {code_version}")
    for c in fails + warns:
        lines.append(f"{'🔴' if c.status == FAIL else '🟡'} "
                     f"{c.name}: {c.detail}")
    if passes:
        lines.append("✅ " + " · ".join(
            f"{c.name} ({c.detail})" if c.detail else c.name
            for c in passes))
    return "\n".join(lines)
