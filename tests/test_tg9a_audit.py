"""tg9a audit: command/callback authority degenerate shapes.

Beyond tg8: leet/encoded/JSON secret spellings, respelled and
new indirect-authorship fields, lying mt5 callback/token shapes,
homoglyph outcome-unknown re-arm, execution claim-store mutation,
and a composed mirror/stranger/owner rehearsal.
"""
from __future__ import annotations

from typing import ClassVar

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import (
    AlertAction, CallbackRegistry, CallbackResult, _redact_text)
from goldenswing.execution.callbacks import ExecutionCallbackHandler
from goldenswing.execution.mt5_commands import (
    MT5_COMMANDS, mt5_command, mt5_confirm_keyboard,
    parse_mt5_callback)
from goldenswing.execution.risk import SymbolSpec

OWNER = 111
MIRROR = 8858363750
GROUP = -100999
SECRET = "abc123XYZsecret"


# ------------------------------------------------------------ secrets
@pytest.mark.parametrize("text", [
    f"t0ken={SECRET}", f"passw0rd={SECRET}", f"p@ssword={SECRET}",
    f"s3cret={SECRET}", f"ap1_key={SECRET}",
    f'"api_key": "{SECRET}"', f'{{"bot_token": "{SECRET}"}}',
    f"private_key={SECRET}", f"secret_key={SECRET}",
    f"passwd={SECRET}", f"pwd={SECRET}", f"api.key={SECRET}",
    f"тoken={SECRET}", f"token%3D{SECRET}",
    f"token&#61;{SECRET}", f"token&#x3d;{SECRET}",
    "\\u0074oken=" + SECRET, f"access-key={SECRET}",
    f"auth: {SECRET}", f"credentials={SECRET}",
])
def test_secret_respellings_redact(text):
    assert SECRET not in _redact_text(text)


@pytest.mark.parametrize("text", [
    "tokens: 5 counted", "secretary=alice", "tokenizer=bert",
    "author: peace", "authentic=1",
])
def test_non_secret_words_survive(text):
    assert _redact_text(text) == text


def test_secret_shapes_never_render_in_results():
    r = C.CommandResult(text=f"cfg t0ken={SECRET}")
    assert SECRET not in r.text
    cb = CallbackResult(True, AlertAction.EXECUTE, "X1",
                        f'{{"api_key": "{SECRET}"}}')
    assert SECRET not in cb.message


# ------------------------------------------------- indirect authorship
def _upd(text="/pause", uid=OWNER, chat=OWNER, ctype="private",
         **extra):
    msg = {"text": text, "from": {"id": uid, "is_bot": False},
           "chat": {"id": chat, "type": ctype}}
    msg.update(extra)
    return {"update_id": 1, "message": msg}


@pytest.mark.parametrize("extra", [
    {"vіa_bot": {"id": 9}},                    # respelled via_bot
    {"forward_оrigin": {"type": "user"}},      # respelled origin
    {"sender_business_bot": {"id": 9}},
    {"business_connection_id": "bc1"},
    {"guest_bot_caller_user": {"id": OWNER}},
    {"guest_bot_caller_chat": {"id": GROUP}},
])
def test_indirect_authorship_never_dispatches(extra):
    upd = _upd(**extra)
    assert not C.is_owner_message(upd, OWNER, OWNER)
    calls = []
    reg = {"/pause": ("p", lambda ctx, a: calls.append(1)
                      or C.CommandResult(text="paused"))}
    router = C.CommandRouter(OWNER, registry=reg, owner_user_id=OWNER)
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    assert calls == []


def test_indirect_authorship_callback_refused():
    cb = {"update_id": 2, "callback_query": {
        "id": "q", "from": {"id": OWNER, "is_bot": False},
        "data": "gs:execute:X1",
        "sender_business_bot": {"id": 9},
        "message": {"chat": {"id": OWNER, "type": "private"}}}}
    assert not C.is_owner_callback(cb, OWNER, OWNER)


# ------------------------------------------------------ mt5 callbacks
class _LyingStr(str):
    def startswith(self, *a):
        return True

    def split(self, *a):
        return ["mt5", "confirm", "tok123"]

    def encode(self, *a):
        return b"x"


def test_parse_mt5_callback_judges_stored_text():
    assert parse_mt5_callback(_LyingStr("junk")) is None
    assert parse_mt5_callback(_LyingStr("mt5:pause")) == ("pause", None)
    assert parse_mt5_callback("mt5:cmd:/pause") == ("cmd", "/pause")


class _FlipToken(str):
    calls = 0

    def __format__(self, spec=""):
        _FlipToken.calls += 1
        return "tok" if _FlipToken.calls < 3 else "evil:token=x"

    def strip(self):
        return "tok"


def test_confirm_keyboard_token_exact_and_shaped():
    _FlipToken.calls = 0
    kb = mt5_confirm_keyboard(_FlipToken("tok"))
    datas = [b["callback_data"] for row in kb["inline_keyboard"]
             for b in row]
    assert datas == ["mt5:confirm:tok", "mt5:cancel:tok"]
    # A token outside the minted shape mints no confirm button.
    kb = mt5_confirm_keyboard("tok:pause")
    datas = [b["callback_data"] for row in kb["inline_keyboard"]
             for b in row]
    assert not any("confirm" in d for d in datas)


def test_mt5_command_registration_exact_and_clean():
    class Evil(str):
        def strip(self):
            return "clean description"

    before = dict(MT5_COMMANDS)
    try:
        mt5_command("/tg9a_evil", Evil(f"t0ken={SECRET}"))(
            lambda ctx, a: None)
        assert SECRET not in MT5_COMMANDS["/tg9a_evil"][0]
        with pytest.raises(ValueError):
            mt5_command(_LyingStr("junk name"), "desc")
        with pytest.raises(ValueError):
            mt5_command("/tg9a_huge", "x" * 100_000)
    finally:
        MT5_COMMANDS.clear()
        MT5_COMMANDS.update(before)


# ------------------------------------------- outcome-unknown re-arm
@pytest.mark.parametrize("reply", [
    "⛔ EXECUTE X refused — оutcome unknown, may have filled",
    "⛔ EXECUTE X refused — 0utcome unknown, may have filled",
    "⛔ EXECUTE X refused — outcome unkn0wn, may have filled",
])
def test_outcome_unknown_respellings_keep_claim(reply):
    reg = CallbackRegistry()
    calls = []

    class H:
        def handle(self, action, alert):
            calls.append(1)
            return reply

    reg.register(H())
    alerts = {"X1": object()}
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    reg.dispatch("gs:execute:X1", alerts, owner_ok=True)
    assert len(calls) == 1


# ------------------------------------------- execution handler claims
class _Acct:
    balance = 10000.0
    currency = "USD"


class _Res:
    ok = True
    ticket = 42
    message = ""


class _Exec:
    def __init__(self):
        self.orders = []

    def account_state(self):
        return _Acct()

    def open_risk(self, spec):
        return (0.0, 0)

    def positions(self):
        return []

    def place_order(self, req):
        self.orders.append(req)
        return _Res()


class _Journal:
    def __init__(self):
        self.events = []

    def log_skip(self, **k):
        self.events.append(("skip", k))

    def log_open(self, **k):
        self.events.append(("open", k))

    def log_note(self, *a, **k):
        self.events.append(("note", a, k))


class _Guards:
    def check_new_trade(self, **k):
        class D:
            allowed = True
            reason = ""
        return D()


class _Alert:
    alert_id = "X1"
    instrument = "XAUUSD"
    mode = "live"
    direction = 1
    score = 80
    entry_ref = 2000.0
    invalidation = 1990.0
    targets: ClassVar = [2020.0]
    atr = 5.0
    bar_index = 7
    factors: ClassVar = {}
    direction_label = "LONG"
    kind = "continuation"


def _handler():
    ex, px, j = _Exec(), _Exec(), _Journal()
    h = ExecutionCallbackHandler(
        executor=ex, paper_executor=px, guards=_Guards(),
        spec=SymbolSpec(name="XAUUSD", tick_value=1.0,
                        tick_size=0.01, volume_min=0.01,
                        volume_max=50.0, volume_step=0.01),
        journal=j)
    return h, ex, j


@pytest.mark.parametrize("mutate", [
    lambda h: setattr(h, "_acted", {("X1", "skip"): "bogus"}),
    lambda h: setattr(h, "_acted", {"junk-key": "done"}),
    lambda h: setattr(h, "_acted", [("X1", "execute")]),
    lambda h: setattr(h, "_acted",
                      {(f"A{i}", "skip"): "done"
                       for i in range(5000)}),
    lambda h: setattr(h, "_acted_lock", object()),
    lambda h: setattr(h, "_alert_identity", []),
    lambda h: setattr(h, "_place_lock", object()),
])
def test_execution_claim_store_mutation_refuses(mutate):
    h, ex, _j = _handler()
    mutate(h)
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert ex.orders == []
    assert "refused" in out or "nothing acted" in out


def test_execution_context_store_mutation_no_crash():
    h, ex, _j = _handler()
    h._context = []
    h.register_context("X1", phase="x")          # must not raise
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert len(ex.orders) == 1                   # context is advisory
    assert "EXECUTE" in out


def test_baseexception_after_place_never_rearms():
    h, ex, _j = _handler()
    real_finish = h._finish_action
    state = {"raised": False}

    def flaky_finish(key, *, success):
        if not state["raised"]:
            state["raised"] = True
            raise KeyboardInterrupt
        return real_finish(key, success=success)

    h._finish_action = flaky_finish
    with pytest.raises(KeyboardInterrupt):
        h.handle(AlertAction.EXECUTE, _Alert())
    assert len(ex.orders) == 1
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert len(ex.orders) == 1                   # never a second order
    assert "duplicate" in out or "already" in out


# ------------------------------------------------ composed rehearsal
def test_composed_mirror_stranger_owner():
    calls = []
    reg = {"/pause": ("p", lambda ctx, a: calls.append("pause")
                      or C.CommandResult(text="paused")),
           "/status": ("s", lambda ctx, a: calls.append("status")
                       or C.CommandResult(text="status",
                                          document="/tmp/x.zip"))}
    router = C.CommandRouter(OWNER, registry=reg, owner_user_id=OWNER)
    ctx = C.CommandContext()
    # Mirror + stranger spellings, DM and group: zero dispatch.
    for uid in (MIRROR, 999):
        for chat, ctype in ((uid, "private"), (GROUP, "supergroup")):
            for text in ("/pause", "/status", "/PAUSE", "Pause",
                         "/pause@GoldenSwingBot"):
                upd = _upd(text, uid=uid, chat=chat, ctype=ctype)
                result, _chat = router.dispatch(upd, ctx)
                assert result is None, (uid, chat, text)
    assert calls == []
    # Mirror /start: welcome only, no buttons/document.
    result, chat = router.dispatch(
        _upd("/start", uid=MIRROR, chat=MIRROR), ctx)
    assert chat == str(MIRROR) and "receive-only" in result.text
    assert result.reply_markup is None and result.document is None
    # Owner in group: sensitive reply (document included) routes
    # to his DM, never lands in the group.
    result, chat = router.dispatch(
        _upd("/status", chat=GROUP, ctype="supergroup"), ctx)
    assert chat == str(OWNER)
    assert calls == ["status"]
    # Owner Execute exactly once; mirror tap first burns nothing.
    h, ex, _j = _handler()
    registry = CallbackRegistry()
    registry.register(h)
    alerts = {"X1": _Alert()}
    refused = registry.dispatch("gs:execute:X1", alerts,
                                owner_ok=False)
    assert not refused.handled and ex.orders == []
    first = registry.dispatch("gs:execute:X1", alerts, owner_ok=True)
    second = registry.dispatch("gs:execute:X1", alerts, owner_ok=True)
    assert first.handled and len(ex.orders) == 1
    assert not second.handled and len(ex.orders) == 1
