"""Audit P6 demo — command latency + ack-then-result, end to end.

Drives REAL commands through the REAL Telegram poller
(`MT5Runner._poll_telegram_commands`, the same path the live
engine uses), with the test harness's fake transport standing
in for the Bot API:

1. ``/status`` (fast): answered directly, no ack — and a
   ``command_latency`` record lands in the journal with a real
   number.
2. A slow job (a real handler that takes 3s — longer than the
   2.0s ack threshold): the operator gets an acknowledgement
   FIRST (naming the command and the live state), the result
   only AFTER the handler returns, and a second latency
   record with outcome ``acked_then_answered``.

The slow handler is registered in-process for this demo run
only; it is not a shipped command. The journal lives in a
temp dir — no real data is touched.

Usage: python scripts/command_latency_demo.py
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


from goldenswing.alerts.commands import CommandResult
from goldenswing.execution.mt5_commands import MT5_COMMANDS
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec

OWNER = "12345"


class FakeExecutor:
    def __init__(self):
        self._positions: list = []
        self._pendings: list = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def account_state(self):
        return {"equity": 10000.0}

    def pending_orders(self, symbol=None):
        return list(self._pendings)


class FakeSender:
    def __init__(self):
        self.texts: list[str] = []
        self.markups: list = []
        self.documents: list = []

    def send_text(self, text, silent=False, reply_markup=None):
        self.texts.append(text)
        self.markups.append(reply_markup)
        return SimpleNamespace(delivered=True, detail="ok")

    def send_document(self, path, caption=None):
        self.documents.append((str(path), caption))
        return SimpleNamespace(delivered=True, detail="ok")


class FakeApi:
    """Captures Bot API calls; serves one queued update per poll."""

    def __init__(self, updates):
        self.updates = list(updates)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method, payload):
        self.calls.append((method, payload))
        if method == "getUpdates":
            if self.updates:
                return {"result": [self.updates.pop(0)]}
            return {"result": []}
        return {"ok": True, "result": {}}


def _update(text, update_id=1):
    return {"update_id": update_id,
            "message": {"message_id": 1,
                        "chat": {"id": OWNER, "type": "private"},
                        "from": {"id": int(OWNER)},
                        "text": text}}


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        poll_interval_seconds=0,
        news_pause_enabled=False)
    runner = MT5Runner(cfg, executor=FakeExecutor())
    runner.feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0,
        poll_status=lambda: {"ok": True})
    return runner


def _poll_with(runner, api):
    runner.senders = [FakeSender()]
    runner._tg_api = api
    runner._tg_synced = True
    runner._tg_offset = 0
    runner._last_poll = 0.0
    runner._poll_telegram_commands()


def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def _latency_records(path):
    """Strict-JSON latency records, streamed bounded: duplicate
    keys (last-wins forged the record type), NaN/Infinity and
    1e999 (inf without spelling it) are not evidence."""
    def reject_constant(token):
        raise ValueError(token)

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(key)
            obj[key] = value
        return obj

    def bounded_float(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(token)
        return value

    def bounded_int(token):
        if len(token.lstrip("-")) > 18:
            raise ValueError(token)
        return int(token)

    out = []
    _abs = path if path.is_absolute() else Path.cwd() / path
    if not path.is_file() or path.is_symlink() or any(
            a.is_symlink() for a in _abs.parents):
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        while True:
            line = fh.readline(1_000_001)
            if not line:
                break
            if len(line) > 1_000_000:
                while line and not line.endswith("\n"):
                    line = fh.readline(1_000_001)
                continue
            line = line.strip()
            if not line:
                continue
            try:
                rec = _no_lone_surrogates(json.loads(
                    line, parse_constant=reject_constant,
                    object_pairs_hook=no_duplicates,
                    parse_float=bounded_float,
                    parse_int=bounded_int))
            except ValueError:
                continue
            if type(rec) is dict \
                    and rec.get("type") == "command_latency":
                # Known fields only: extra secret-shaped
                # fields rode the printed demo records (9c).
                out.append({k: rec[k] for k in (
                    "type", "command", "outcome",
                    "latency_s", "ts", "seq") if k in rec})
    return out


def _slow_demo_handler(ctx, args):
    """A real slow job: takes 3s, then returns its result."""
    time.sleep(3.0)
    return CommandResult(
        text="demo result: the slow job finished — "
             "this text was sent only after the work was done.")


def _wait_for(predicate, wait_s: float) -> bool:
    """The dispatcher is async past the ack threshold: poll for
    the evidence instead of asserting in the same instant.
    A NaN/inf wait is no wait at all — deadline arithmetic on
    NaN never expires and the demo would hang forever."""
    if type(wait_s) not in (int, float) \
            or not 0 <= wait_s <= 3600 \
            or not math.isfinite(float(wait_s)):
        # Bound before float(): a huge int OverflowError'd the
        # conversion instead of reading as no wait.
        return bool(predicate())
    deadline = time.monotonic() + float(wait_s)
    while True:
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return predicate()
        time.sleep(0.01)


def _record_for(recs, command, outcome):
    for rec in recs:
        if type(rec) is not dict \
                or type(rec.get("command")) is not str \
                or rec.get("command") != command \
                or type(rec.get("outcome")) is not str \
                or rec.get("outcome") != outcome:
            continue
        latency = rec.get("latency_s")
        if type(latency) not in (int, float) \
                or not 0 <= latency <= 3600 \
                or not math.isfinite(float(latency)):
            continue
        return rec
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile16)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(wait_s: float = 15.0, argv=None) -> int:
    """Exit 0 only on evidence: a fast reply + ``answered``
    latency record, an ack naming the slow command, its result
    after the work, and an ``acked_then_answered`` record.
    Anything missing is a failed demo, exit 1 — never a
    green print over zero evidence."""
    _ap = _Parser(allow_abbrev=False,
        description="Command latency + ack demo.")
    _ap.parse_args(_argv_guard(
        _ap, argv if argv is not None else []))
    if type(wait_s) not in (int, float) \
            or not 0 < wait_s <= 120 \
            or not math.isfinite(float(wait_s)):
        print("wait_s must be finite in (0, 120]")
        return 2
    failures: list[str] = []
    # The demo's owner is the fake OWNER: an ambient real chat
    # id/token in the environment must neither break the demo
    # (commands from OWNER ignored) nor be exercised by it.
    _prev_env = {k: os.environ.get(k) for k in
                 ("GS_TELEGRAM_CHAT_ID", "GS_TELEGRAM_BOT_TOKEN",
                  "GS_TELEGRAM_OWNER_ID",
                  "GS_TELEGRAM_ALERT_CHAT_IDS",
                  "GS_TELEGRAM_BOT_USERNAME")}
    os.environ["GS_TELEGRAM_CHAT_ID"] = OWNER
    for _var in ("GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_OWNER_ID",
                 "GS_TELEGRAM_ALERT_CHAT_IDS",
                 "GS_TELEGRAM_BOT_USERNAME"):
        os.environ.pop(_var, None)
    try:
        return _main_inner(wait_s, failures)
    finally:
        for key, value in _prev_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _main_inner(wait_s, failures) -> int:
    tmp = Path(tempfile.mkdtemp(prefix="gs-p6-demo-"))
    runner = _runner(tmp)
    journal_path = runner.cfg.journal_path
    print("== 1. fast command: /status ==")
    api = FakeApi([_update("/status")])
    t0 = time.monotonic()
    _poll_with(runner, api)

    def _fast_done():
        return bool(runner.senders[0].texts) and _record_for(
            _latency_records(journal_path), "/status",
            "answered") is not None

    if not _wait_for(_fast_done, wait_s):
        failures.append("fast /status: no reply + answered "
                        "latency record")
    print(f"   reply sent: {len(runner.senders[0].texts)} message(s)")
    recs = _latency_records(journal_path)
    print(f"   journal latency records: {recs}")
    print(f"   wall time: {time.monotonic() - t0:.3f}s")

    print("== 2. slow command: /p6demo (3s handler, ack first) ==")
    _prev_p6demo = MT5_COMMANDS.get("/p6demo")
    MT5_COMMANDS["/p6demo"] = ("demo slow command (P6 only)",
                               _slow_demo_handler)
    try:
        runner._command_router = None
        api2 = FakeApi([_update("/p6demo")])
        t0 = time.monotonic()
        _poll_with(runner, api2)
        acks = [p for m, p in api2.calls if m == "sendMessage"]
        ack_before_result = bool(acks) and not any(
            "demo result" in t for t in runner.senders[0].texts)
        if not acks:
            failures.append("slow /p6demo: no ack was sent")
        elif not any("/p6demo" in str(a.get("text", ""))
                     for a in acks):
            failures.append("slow /p6demo: ack does not name "
                            "the command")
        elif not ack_before_result:
            failures.append("slow /p6demo: result arrived "
                            "before/without the ack")

        def _slow_done():
            return any("demo result" in t
                       for t in runner.senders[0].texts) \
                and _record_for(_latency_records(journal_path),
                                "/p6demo",
                                "acked_then_answered") is not None

        if not _wait_for(_slow_done, wait_s):
            failures.append("slow /p6demo: no result + "
                            "acked_then_answered latency record")
        elapsed = time.monotonic() - t0
        acks = [p for m, p in api2.calls if m == "sendMessage"]
        print(f"   ack calls: {len(acks)}")
        for ack in acks:
            print(f"   ack text: {ack.get('text')!r}")
        print(f"   result texts: {runner.senders[0].texts}")
        recs = _latency_records(journal_path)
        print(f"   journal latency records: {recs}")
        slow_rec = _record_for(recs, "/p6demo",
                               "acked_then_answered")
        if slow_rec is not None \
                and float(slow_rec["latency_s"]) < 2.0:
            failures.append("slow /p6demo: latency record "
                            f"{slow_rec['latency_s']}s does not "
                            "cover the 3s handler")
        print(f"   wall time: {elapsed:.3f}s")
    finally:
        # Restore, never delete: /p6demo may have been a real
        # registered command before the demo borrowed the name.
        if _prev_p6demo is None:
            MT5_COMMANDS.pop("/p6demo", None)
        else:
            MT5_COMMANDS["/p6demo"] = _prev_p6demo
        runner._command_router = None
    print("== 3. /status latency section (operator-visible) ==")
    try:
        from goldenswing.execution.mt5_commands import _mt5_status
        res = _mt5_status(runner._command_context(), [])
        shown = []
        for line in (res.text or "").splitlines():
            if "commands:" in line or "Command latency" in line \
                    or "/status" in line and "mean=" in line:
                shown.append(line)
                print(f"   {line}")
        if not shown:
            failures.append("/status shows no command-latency "
                            "section")
    except Exception as exc:  # noqa: BLE001 - demo verdict, not a crash
        failures.append(f"/status latency section failed: {exc}")
    print(f"journal: {journal_path}")
    if failures:
        for failure in failures:
            print(f"DEMO FAILED: {failure}")
        return 1
    print("demo ok: ack + latency outcomes proven")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(argv=sys.argv[1:]))
