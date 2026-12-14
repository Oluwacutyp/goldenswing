"""Alerts/commands degenerate audit (alert2 lane).

Defects pinned failing-first:
1. Lone-surrogate callback data crashed byte-length checks
   (next_button_rows, mt5 confirm keyboard, mt5 callback parse,
   gs callback make, reply_markup validation) instead of being
   refused/dropped like every other junk shape.
2. Text that is only unsendable characters (lone surrogates /
   C0 controls) rendered to an empty part and reported
   delivered=True — a fabricated delivery.
3. Narrator floor printed ``score nan``/``inf`` and claimed
   buyers/sellers in control for direction 0/junk.
4. fmt_code rendered ``nan``/``inf``/``None`` as values.
5. A transport exception string carries the request URL —
   with the bot token in it — into SendResult.detail (journal /
   owner message).  The token must be redacted.
6. Unknown-command echo was unbounded and carried surrogates.
"""
from typing import ClassVar

import pytest

from goldenswing.alerts.callbacks import (
    AlertAction,
    make_callback_data,
    parse_callback_data,
)
from goldenswing.alerts.commands import (
    CommandContext,
    CommandResult,
    CommandRouter,
    fmt_code,
    next_button_rows,
)
from goldenswing.alerts.narrator import narrate
from goldenswing.alerts.telegram import TelegramSender, _markup_json
from goldenswing.execution.mt5_commands import (
    mt5_confirm_keyboard,
    parse_mt5_callback,
)

SURR = "\ud800"


def test_surrogate_callback_shapes_refused_not_crash():
    assert next_button_rows(f"/sta{SURR}tus") == [
        [{"text": "« Back to Status",
          "callback_data": "mt5:cmd:/status"}]]
    kb = mt5_confirm_keyboard(SURR)
    assert kb["inline_keyboard"][0][0]["callback_data"] == \
        "mt5:cmd:/status"
    assert parse_mt5_callback(f"mt5:confirm:{SURR}") is None
    with pytest.raises(ValueError):
        make_callback_data(AlertAction.SKIP, SURR)
    with pytest.raises(ValueError):
        parse_callback_data(f"gs:skip:{SURR}")
    assert _markup_json({"inline_keyboard": [[
        {"text": "x", "callback_data": f"mt5:{SURR}"}]]}) is None


class _Resp:
    status_code = 200
    headers: ClassVar[dict] = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}


class _Session:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, data=None, files=None,
             timeout=None):
        self.calls.append((url, json or data or {}))
        return _Resp()


def _sender(session):
    return TelegramSender(bot_token="tok", chat_id="111",
                          session=session, sleeper=lambda s: None)


def test_unsendable_only_text_not_delivered():
    session = _Session()
    sender = _sender(session)
    for text in (SURR, "\x00\x01\x02", f" {SURR} "):
        result = sender.send_text(text)
        assert result.delivered is False, text
    assert session.calls == []
    # Photo fallback with unsendable-only caption: same honesty.
    result = sender.send_photo(None, caption=SURR)
    assert result.delivered is False
    assert session.calls == []


def test_narrator_never_prints_nonfinite_score_or_fake_side():
    for score in (float("nan"), float("inf"), -float("inf")):
        text = narrate({"factors": [], "direction": 1,
                        "score": score})
        assert "nan" not in text and "inf" not in text
    for direction in (0, 2, "long", None, True):
        text = narrate({"factors": ["confirm: bullish engulfing"],
                        "direction": direction, "score": 50})
        assert "buyers in control" not in text
        assert "sellers in control" not in text


def test_fmt_code_unknown_for_nonfinite_and_none():
    assert fmt_code(None) == "`unknown`"
    assert fmt_code(float("nan")) == "`unknown`"
    assert fmt_code(float("inf")) == "`unknown`"
    assert fmt_code("4,176.4") == "`4,176.4`"
    assert fmt_code(0) == "`0`"


def test_transport_error_redacts_bot_token():
    class _Boom:
        def post(self, url, json=None, data=None, files=None,
                 timeout=None):
            raise ConnectionError(
                f"HTTPSConnectionPool url: {url} failed")

    sender = TelegramSender(bot_token="SECRETTOKEN123",
                            chat_id="111", session=_Boom(),
                            max_retries=0, sleeper=lambda s: None)
    result = sender.send_text("hello")
    assert result.delivered is False
    assert "SECRETTOKEN123" not in result.detail


def test_unknown_command_echo_bounded_and_clean():
    router = CommandRouter(
        owner_chat_id="111", owner_user_id="111",
        registry={"/status": ("s", lambda c, a: CommandResult(
            text="ok"))})
    upd = {"message": {"text": "/" + "x" * 5000 + SURR,
                       "from": {"id": 111}, "chat": {"id": 111}}}
    result, _chat = router.dispatch(upd, CommandContext())
    assert result is not None
    assert len(result.text) < 200
    assert SURR not in result.text
