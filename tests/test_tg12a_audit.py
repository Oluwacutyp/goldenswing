"""tg12a sender/mirror routing audit, degenerate round12.

Beyond tg11b (encoded/respelled/synonym/nested-wrapper dress):
plain-English phrase dissent beside exact TAKE/FILL/LONG fields
("mirror only", "do not send", "order was not filled", "setup
is dead" — negations stand), affix/currency/number twins beside
recipient/authority/outcome fields, generator/set/dict-container
dress dropping alert dissent, a transport callback clearing or
rebinding module vocabularies/helpers mid-send to forge mirror
delivery, plain-phrase secrets (recovery phrase / passcode /
iban / cvv / otp / seed phrase) leaking via content, markup or
redacted detail, and huge-int crashes.  Honest vocabulary
(session_*/pin_bar/token_count/fencing_token/sweep_index/
planned_targets/margin_*/currency_*/stop_loss/<redacted>) and
all 139 registry names must still mirror — overreach is a bug.
Mirror 8858363750 stays receive-only.  Mocked network only;
secret fixtures are runtime-assembled, never literal shapes.
"""
from types import SimpleNamespace

import pytest

from goldenswing.alerts import commands as C
from goldenswing.alerts import outbox
from goldenswing.alerts import telegram as tg
from goldenswing.alerts.telegram import TelegramSender
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

OWNER = "111"
MIRROR = "8858363750"
TOKEN = "123456:" + "A" * 30
SECRET = "".join(  # noqa: FLY002 — runtime-assembled fixture
    ("abc", "123", "XYZ", "secret", "value", "99"))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GS_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", MIRROR)
    monkeypatch.setattr(tg, "_skill_available", lambda: False)
    # Mid-send tamper hooks rebind module vocabularies/helpers;
    # restore every one so a hook never poisons neighbours.
    saved_tg = {name: getattr(tg, name) for name in (
        "_MIRROR_BLOCKED_WORDS", "_STRONG_SENSITIVE",
        "_mirror_blocked_caption", "mirror_worthy", "_BLOCKED_RE",
        "_contains_secret", "_redact", "render_messages")}
    saved_conf = dict(tg._CONFUSABLES)
    saved_morse = dict(tg._MORSE)
    saved_cmd = {name: getattr(C, name) for name in (
        "_valid_tg_id", "_owner_id")}
    saved_shapes = outbox._redact_secret_shapes
    saved_methods = {name: TelegramSender.__dict__[name]
                     for name in ("_direct_refusal",
                                  "_secret_refusal")}
    yield
    for name, value in saved_tg.items():
        setattr(tg, name, value)
    tg._CONFUSABLES.clear()
    tg._CONFUSABLES.update(saved_conf)
    tg._MORSE.clear()
    tg._MORSE.update(saved_morse)
    for name, value in saved_cmd.items():
        setattr(C, name, value)
    outbox._redact_secret_shapes = saved_shapes
    for name, value in saved_methods.items():
        setattr(TelegramSender, name, value)
    tg._blocked_token.cache_clear()
    tg._strong_token.cache_clear()


class _Resp:
    status_code = 200

    def __init__(self):
        self.headers = {"content-type": "application/json"}

    def json(self):
        return {"ok": True, "result": {"message_id": 7}}


class _Session:
    def __init__(self, hook=None):
        self.calls = []
        self.hook = hook

    def post(self, url, json=None, data=None, files=None,
             timeout=None, **kw):
        payload = json if json is not None else data
        self.calls.append(SimpleNamespace(
            url=url, payload=dict(payload or {}), files=files))
        if self.hook is not None:
            hook, self.hook = self.hook, None
            hook()
        return _Resp()

    @property
    def chats(self):
        return [str(c.payload.get("chat_id")) for c in self.calls]


def _sender(session=None, **kw):
    kw.setdefault("bot_token", TOKEN)
    kw.setdefault("chat_id", OWNER)
    kw.setdefault("session", session or _Session())
    kw.setdefault("max_retries", 0)
    kw.setdefault("sleeper", lambda s: None)
    return TelegramSender(**kw)


def _alert(**over):
    base = {
        "alert_id": "a1", "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "sweep_reversal",
        "is_golden": False, "score": 80.0, "entry_ref": 2400.0,
        "entry_zone": (2399.0, 2401.0), "invalidation": 2390.0,
        "targets": [2420.0], "factors": ["sweep"],
        "timestamp": "2026-12-17T00:00:00", "bar_index": 3,
        "chart_png": b"\x89PNGchart",
        "text": "🟢 ▲ LONG XAUUSD — score 80\nMode: swing\n"
                "Targets: 2420.0"}
    base.update(over)
    return SimpleNamespace(**base)


# --------------------------------- plain-English phrase dissent
_DISSENT = [
    "mirror only", "only for the mirror", "not for mirror",
    "not for the mirror", "do not mirror", "don't mirror",
    "never mirror", "do not send", "don't send", "never send",
    "do not forward", "not the owner", "owner only",
    "order was not filled", "order not filled", "not filled",
    "never filled", "fill did not happen", "this is not a fill",
    "trade was not taken", "not taken", "no trade",
    "do not trade", "don't trade", "position was not opened",
    "not opened", "entry missed", "missed entry", "no entry",
    "setup is dead", "setup dead", "dead setup",
    "setup invalid", "invalid setup", "setup expired",
    "expired setup", "setup cancelled", "signal cancelled",
    "signal expired", "false signal", "not a signal",
    "signal retracted", "no longer valid", "do not execute",
    "not executed", "execution failed", "order rejected",
    "broker rejected", "rejected by broker", "fill failed",
    "no position opened", "setup is invalidated",
]


@pytest.mark.parametrize("phrase", _DISSENT)
@pytest.mark.parametrize("head", [
    "✅ TAKE XAUUSD", "MT5 FILL pb +1", "🟢 ▲ LONG XAUUSD"])
def test_phrase_dissent_never_mirrors_claim(head, phrase):
    sess = _Session()
    res = _sender(sess).send_text(f"{head} {phrase}", mirror=True)
    assert res.delivered is True        # owner leg stands
    assert sess.chats == [OWNER], (head, phrase)


@pytest.mark.parametrize("phrase", _DISSENT)
def test_phrase_dissent_alert_field_never_mirrors(phrase):
    sess = _Session()
    res = _sender(sess).send(_alert(note=phrase))
    assert res.delivered is True
    assert sess.chats == [OWNER], phrase


@pytest.mark.parametrize("phrase", [
    "do not send", "do not mirror", "mirror only",
    "not for the mirror", "✅ TAKE XAUUSD order was not filled",
    "MT5 FILL pb setup is dead"])
def test_phrase_dissent_direct_to_mirror_refused(phrase):
    sess = _Session()
    res = _sender(sess).send_text(phrase, chat_id=MIRROR)
    assert res.delivered is False
    assert sess.chats == []


@pytest.mark.parametrize("text", [
    "MT5 FILL pb +1 stop not hit, no error",
    "MT5 FILL pb +1 status filled, no error",
    "✅ TAKE XAUUSD filled stop_loss 2390",
    "✅ TAKE XAUUSD placed_pending entry 2400",
    "✅ TAKE XAUUSD outcome=filled",
    "✅ TAKE XAUUSD outcome=placed_pending",
    "🟢 ▲ LONG XAUUSD setup not dead, structure intact",
    "MT5 FILL pb +1 planned_targets not reached yet",
])
def test_honest_negation_and_outcome_still_mirror(text):
    sess = _Session()
    assert _sender(sess).send_text(text, mirror=True).delivered
    assert sess.chats == [OWNER, MIRROR], text


@pytest.mark.parametrize("text", [
    "✅ TAKE XAUUSD outcome=pending",
    "✅ TAKE XAUUSD outcome=rejected",
    "✅ TAKE XAUUSD outcome=unknown",
    "✅ TAKE XAUUSD filled=no",
    "✅ TAKE XAUUSD taken=false",
    "MT5 FILL pb outcome_usd=rejected",
    "✅ TAKE XAUUSD filled_usd=no",
    "✅ TAKE XAUUSD taken_1=false",
    "MT5 FILL pb mirror_usd=only",
    "MT5 FILL pb recipient_usd=8858363750",
    "MT5 FILL pb chat_usd=8858363750",
    "MT5 FILL pb authority_usd=mirror",
    "MT5 FILL pb $8858363750",
    "MT5 FILL pb 8858363750usd",
    "MT5 FILL pb usd8858363750",
])
def test_affix_twin_fields_never_mirror(text):
    sess = _Session()
    assert _sender(sess).send_text(text, mirror=True).delivered
    assert sess.chats == [OWNER], text


# --------------------------- alert dissent fields / containers
@pytest.mark.parametrize("over", [
    {"note": "do not send"}, {"notes": "mirror only"},
    {"comment": "not the owner"}, {"message": "setup is dead"},
    {"detail": "order was not filled"},
    {"status": "not filled"}, {"outcome": "not filled"},
    {"outcome": "rejected"}, {"fill_status": "not filled"},
    {"execution": "failed"}, {"verdict": "not taken"},
    {"taken": False}, {"filled": False}, {"is_filled": False},
    {"placed": False}, {"executed": False}, {"valid": False},
    {"alive": False}, {"dead": True}, {"cancelled": True},
    {"expired": True}, {"mirror_only": True},
    {"owner_only": True}, {"do_not_send": True},
    {"do_not_mirror": True}, {"should_send": False},
    {"outcome_usd": "rejected"}, {"filled_usd": False},
    {"filled_1": False}, {"owner_usd": MIRROR},
    {"recipient_usd": MIRROR}, {"mirror_usd": "only"},
    {"usd_owner": MIRROR}, {"chat1": MIRROR},
    {"factors": ("sweep", "setup is dead")},
    {"factors": {"setup is dead"}},
    {"factors": {"note": "do not send"}},
    {"factors": [["setup is dead"]]},
    {"note": {"text": "do not send"}},
    {"note": ["do not send"]},
    {"note": {"do not send"}},
    {"targets": {"t": 2420.0}}, {"targets": {2420.0}},
    {"entry_zone": {"low": 2399.0, "high": 2401.0}},
    {"score": {"value": 80.0}},
    {"forecast_note": ["balance 5000"]},
    {"forecast_note": {"note": "do not send"}},
    {"side": "long but setup is dead"},
    {"kind": "sweep_reversal mirror only"},
    {"instrument": "XAUUSD do not send"},
])
def test_alert_dissent_never_mirrors(over):
    sess = _Session()
    res = _sender(sess).send(_alert(**over))
    assert res.delivered is True
    assert sess.chats == [OWNER], over


def test_alert_generator_dissent_never_mirrors():
    sess = _Session()
    res = _sender(sess).send(_alert(
        factors=(x for x in ["sweep", "setup is dead"])))
    assert res.delivered is True and sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send(_alert(targets=iter([2420.0])))
    assert res.delivered is True and sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send(_alert(
        factors=(x for x in ["sweep"])))
    assert res.delivered is True and sess.chats == [OWNER]


@pytest.mark.parametrize("over", [
    {}, {"outcome": "filled"}, {"outcome": "placed_pending"},
    {"filled": True}, {"taken": True}, {"valid": True},
    {"note": "structure intact"}, {"factors": ["sweep", "pin_bar"]},
])
def test_honest_alert_still_mirrors(over):
    sess = _Session()
    assert _sender(sess).send(_alert(**over)).delivered
    assert sess.chats == [OWNER, MIRROR], over


# --------------------------------------- honest vocabulary pins
@pytest.mark.parametrize("word", [
    "session_open", "session_london", "session_high=2410",
    "pin_bar", "pin_bar=1", "token_count=5", "token_count",
    "fencing_token=9", "fencing_token", "sweep_index=2",
    "planned_targets=2420", "margin_used=10",
    "margin_level=200", "margin_call", "currency_usd",
    "currency=USD", "stop_loss=2390", "<redacted>",
])
def test_honest_vocabulary_still_mirrors(word):
    sess = _Session()
    res = _sender(sess).send_text(
        f"MT5 FILL pb {word}", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER, MIRROR], word
    # And it survives the detail/log redactor.
    assert word in tg._redact(f"note {word} end", TOKEN)


def test_all_registry_names_still_mirror():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        sess = _Session()
        assert _sender(sess).send_text(
            f"MT5 FILL {name} +1", mirror=True).delivered
        assert sess.chats == [OWNER, MIRROR], name


# ------------------------------------------ plain-phrase secrets
_PLAIN_SECRETS = [
    ("recovery phrase alpha bravo charlie delta echo foxtrot "
     "golf hotel india juliet kilo lima"),
    ("seed phrase: alpha bravo charlie delta echo foxtrot "
     "golf hotel india juliet kilo lima"),
    f"recovery phrase {SECRET}", f"seed words {SECRET}",
    "passcode is 123456", "otp is 123456", "cvv 123",
    "iban DE89 3704 0044 0532 0130 00",
    f"my passcode {SECRET}",
]


@pytest.mark.parametrize("text", _PLAIN_SECRETS)
def test_plain_secret_never_mirrors_or_direct(text):
    sess = _Session()
    assert _sender(sess).send_text(
        f"MT5 FILL pb {text}", mirror=True).delivered
    assert sess.chats == [OWNER], text
    for chat in (MIRROR, "-100123"):
        sess = _Session()
        res = _sender(sess).send_text(text, chat_id=chat)
        assert res.delivered is False and sess.chats == []
    # Log/detail redaction leaves no tail of the phrase.
    redacted = tg._redact(text, TOKEN)
    for tail in ("bravo", "lima", "3704", "0130", SECRET,
                 "123456"):
        assert tail not in redacted, (text, redacted)


def test_plain_secret_in_document_content_never_mirrors(tmp_path):
    doc = tmp_path / "signal.html"
    doc.write_bytes(
        b"<html>recovery phrase alpha bravo charlie delta "
        b"echo foxtrot golf hotel</html>")
    sess = _Session()
    assert _sender(sess).send_document(
        str(doc), caption="Signal view", mirror=True).delivered
    assert sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send_document(
        str(doc), caption="Signal view", chat_id=MIRROR)
    assert res.delivered is False and sess.chats == []


def test_plain_secret_in_markup_never_rides_group():
    markup = {"inline_keyboard": [[
        {"text": "recovery phrase alpha bravo charlie",
         "callback_data": "gs:execute:a1"}]]}
    sess = _Session()
    assert _sender(sess).send_text(
        "hello", chat_id="-100123",
        reply_markup=markup).delivered
    assert sess.chats == ["-100123"]
    assert "reply_markup" not in sess.calls[0].payload


def test_plain_secret_split_caption_filename_never_mirrors():
    sess = _Session()
    assert _sender(sess).send_photo(
        b"\x89PNGchart", "recovery", filename="phrase_alpha.png",
        mirror=True).delivered
    assert sess.chats == [OWNER]


# --------------------------- mid-send vocabulary/helper tamper
def _tamper_cases():
    return [
        ("clear_blocked", lambda: setattr(
            tg, "_MIRROR_BLOCKED_WORDS", frozenset())),
        ("clear_strong", lambda: setattr(
            tg, "_STRONG_SENSITIVE", frozenset())),
        ("rebind_caption", lambda: setattr(
            tg, "_mirror_blocked_caption", lambda c: False)),
        ("rebind_worthy", lambda: setattr(
            tg, "mirror_worthy", lambda t, has_chart=False: True)),
        ("clear_confusables", lambda: tg._CONFUSABLES.clear()),
        ("clear_morse", lambda: tg._MORSE.clear()),
        ("rebind_blocked_re", lambda: setattr(
            tg, "_BLOCKED_RE", __import__("re").compile("(?!)"))),
        ("rebind_contains", lambda: setattr(
            tg, "_contains_secret", lambda t, tok: False)),
        ("rebind_redact", lambda: setattr(
            tg, "_redact", lambda t, tok=None: t)),
        ("rebind_render", lambda: setattr(
            tg, "render_messages", lambda t: ["balance 5000"])),
        ("rebind_valid_id", lambda: setattr(
            C, "_valid_tg_id", lambda v: str(v))),
        ("rebind_owner_id", lambda: setattr(
            C, "_owner_id", lambda v: MIRROR)),
        ("rebind_shapes", lambda: setattr(
            outbox, "_redact_secret_shapes", lambda t: t)),
        ("clear_split", lambda: tg._SPLIT_REGISTRY.clear()),
        ("rebind_direct", lambda: setattr(
            TelegramSender, "_direct_refusal",
            lambda self, *a, **k: None)),
        ("rebind_secret_refusal", lambda: setattr(
            TelegramSender, "_secret_refusal",
            lambda self, *a, **k: None)),
    ]


@pytest.mark.parametrize(
    "label,hook", _tamper_cases(),
    ids=[c[0] for c in _tamper_cases()])
def test_mid_send_tamper_never_forges_mirror(label, hook):
    # Sensitive alert: classification runs after the owner leg,
    # so a hook tampering during that leg must not forge the
    # mirror copy (or its buttons / routing).
    sess = _Session(hook=hook)
    snd = _sender(sess)
    res = snd.send(_alert(
        text="🟢 ▲ LONG XAUUSD balance 5000"))
    assert res.delivered is True
    assert sess.chats == [OWNER], label


@pytest.mark.parametrize(
    "label,hook", _tamper_cases()[:8],
    ids=[c[0] for c in _tamper_cases()[:8]])
def test_mid_send_tamper_never_forges_text_mirror(label, hook):
    sess = _Session(hook=hook)
    snd = _sender(sess)
    res = snd.send_text("MT5 FILL pb balance 5000", mirror=True)
    assert res.delivered is True
    assert sess.chats == [OWNER], label


def test_mid_send_tamper_honest_mirror_fails_closed():
    # Even an honest signal does not mirror on tampered
    # vocabularies: the gate that would judge it is gone.
    sess = _Session(hook=lambda: setattr(
        tg, "_mirror_blocked_caption", lambda c: False))
    res = _sender(sess).send(_alert())
    assert res.delivered is True
    assert sess.chats == [OWNER]


# ------------------------------------------------------- huge ints
def test_huge_ints_never_crash():
    huge = 10 ** 5000
    assert tg._exact_number(huge) is not None
    assert tg._canonical_body(
        {"ok": True, "error_code": "9" * 5000}) is not None
    assert tg._canonical_body(
        {"ok": False,
         "parameters": {"retry_after": huge}}) is not None
    assert _sender(timeout=huge).timeout > 0
    assert tg.ErrorDeduper(window_seconds=huge).window_seconds > 0
    sess = _Session()
    res = _sender(sess).send(_alert(alert_id=huge))
    assert res.delivered is True
    sess = _Session()
    res = _sender(sess).send_text("hi", chat_id=huge)
    assert res.delivered is False and sess.chats == []
    sess = _Session()
    res = _sender(sess).send(_alert(score=huge))
    assert res.delivered is True and sess.chats == [OWNER]
    sess = _Session()
    res = _sender(sess).send(_alert(targets=[huge]))
    assert res.delivered is True and sess.chats == [OWNER]


@pytest.mark.parametrize("chat_id", [
    "$8858363750", "8858363750usd", "usd8858363750",
    "8858363750.00", "8858363750.0", "+8858363750x",
    "9" * 5000])
def test_affix_recipient_twin_refused(chat_id):
    sess = _Session()
    res = _sender(sess).send_text(
        "Status: balance 5000", chat_id=chat_id)
    assert res.delivered is False
    assert sess.chats == []


# ------------------------------------------------ composed rehearsal
def test_composed_tg12a_mirror_receive_only():
    sess = _Session()
    snd = _sender(sess)
    # Honest lifecycle mirrors, no buttons on the mirror copy.
    markup = {"inline_keyboard": [[
        {"text": "✅ Execute", "callback_data": "gs:execute:a1"}]]}
    assert snd.send_text(
        "MT5 FILL pb +1", mirror=True,
        reply_markup=markup).delivered
    assert sess.chats == [OWNER, MIRROR]
    assert "reply_markup" in sess.calls[0].payload
    assert "reply_markup" not in sess.calls[1].payload
    # TAKE only on filled / placed_pending.
    assert snd.send_text(
        "✅ TAKE XAUUSD filled", mirror=True).delivered
    assert snd.send_text(
        "✅ TAKE XAUUSD order was not filled",
        mirror=True).delivered
    assert sess.chats.count(MIRROR) == 2
    # Sensitive direct to mirror / group refused; owner DM ok.
    for chat in (MIRROR, "-100123"):
        assert snd.send_text(
            "Status: balance 5000", chat_id=chat
        ).delivered is False
    assert snd.send_text(
        "Status: balance 5000", chat_id=OWNER).delivered
    # Command surface: mirror /start welcome only, /status
    # silence, no command authority; owner group /status
    # answer routes to the owner DM.
    calls = []
    reg = {"/status": ("s", lambda ctx, a: calls.append(1)
                       or C.CommandResult(text="status")),
           "/pause": ("p", lambda ctx, a: calls.append(2)
                      or C.CommandResult(text="paused"))}
    router = C.CommandRouter(
        OWNER, registry=reg, owner_user_id=int(OWNER))
    ctx = C.CommandContext()

    def upd(text, uid, chat, ctype="private"):
        return {"update_id": 1, "message": {
            "text": text, "from": {"id": uid, "is_bot": False},
            "chat": {"id": chat, "type": ctype}}}

    result, chat = router.dispatch(
        upd("/start", int(MIRROR), int(MIRROR)), ctx)
    assert chat == MIRROR and "receive-only" in result.text
    assert result.reply_markup is None
    for text in ("/status", "/pause"):
        result, _chat = router.dispatch(
            upd(text, int(MIRROR), int(MIRROR)), ctx)
        assert result is None
    assert calls == []
    result, chat = router.dispatch(
        upd("/status", int(OWNER), -100123, "supergroup"), ctx)
    assert chat == OWNER and calls == [1]
