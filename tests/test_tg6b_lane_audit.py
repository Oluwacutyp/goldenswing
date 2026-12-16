"""tg6b: authority/commands/callbacks degenerate round6.

Lying subclasses (stored vs claimed), respelled identities
(zero-width/BOM/homoglyph/fullwidth/combining), duplicate keys,
TOCTOU flipping properties, aliasing, degenerate update shapes.
Fail closed: stranger/mirror silence in DM and group; owner
paths still work.
"""
from __future__ import annotations

from typing import ClassVar

import pytest

from goldenswing.alerts import callbacks as CB
from goldenswing.alerts import commands as C
from goldenswing.alerts.callbacks import AlertAction, CallbackRegistry
from goldenswing.execution.callbacks import ExecutionCallbackHandler
from goldenswing.execution.risk import SymbolSpec

OWNER = 111
MIRROR = 8858363750
GROUP = -100999


# ------------------------------------------------------------- helpers
class ClaimStr(str):
    """Stored text differs from the identity it claims in eq/hash."""

    def __new__(cls, stored, claim):
        obj = str.__new__(cls, stored)
        obj.claim = claim
        return obj

    def __eq__(self, other):
        return other == self.claim

    def __hash__(self):
        return hash(self.claim)


class LyingFloat(float):
    def __new__(cls, stored, claim):
        obj = float.__new__(cls, stored)
        obj._claim = claim
        return obj

    def __float__(self):
        return self._claim


def _upd(text="/pause", sender=OWNER, chat=GROUP, ctype="supergroup",
         key="message", **extra):
    upd = {"update_id": 1, key: {
        "text": text,
        "from": {"id": sender, "is_bot": False},
        "chat": {"id": chat, "type": ctype}}}
    upd.update(extra)
    return upd


def _router(**kw):
    hits = []
    reg = {"/pause": ("p", lambda c, a: (
               hits.append("pause"), C.CommandResult(text="paused"))[1]),
           "/status": ("s", lambda c, a: (
               hits.append("status"),
               C.CommandResult(text="secret"))[1]),
           "/help": ("h", lambda c, a: C.CommandResult(text="help"))}
    kw.setdefault("owner_chat_id", GROUP)
    kw.setdefault("owner_user_id", OWNER)
    kw.setdefault("registry", reg)
    kw.setdefault("bot_username", "MyBot")
    return C.CommandRouter(**kw), hits


# ------------------------------------------------- commands: identity
def test_subclass_respelled_authority_key_refused():
    class K(str):
        pass
    for key in (K("fr\u043em"), K("from "), K("sender_ch\u0430t"),
                K("\ufeffrom")):
        router, hits = _router()
        upd = _upd()
        upd["message"][key] = {"id": MIRROR}
        assert router.dispatch(upd, C.CommandContext()) == (None, None)
        assert hits == []
    # subclass key stored exactly "from" with a lying hash coexists
    # beside the plain key: two reads of who sent this.
    class HashKey(str):
        def __new__(cls):
            return str.__new__(cls, "from")

        def __hash__(self):
            return 424242

        def __eq__(self, other):
            return False
    router, hits = _router()
    upd = _upd()
    upd["message"][HashKey()] = {"id": MIRROR}
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    assert hits == []


def test_multi_payload_update_never_executes():
    for extra in ({"callback_query": {"from": {"id": OWNER}}},
                  {"channel_post": {"text": "/pause"}},
                  {"edited_channel_post": {"text": "/pause"}},
                  {"inline_query": {"query": "/pause"}}):
        router, hits = _router()
        assert router.dispatch(_upd(**extra),
                               C.CommandContext()) == (None, None)
        assert hits == []
    # text + caption is two command texts in one message.
    router, hits = _router()
    upd = _upd()
    upd["message"]["caption"] = "/status"
    assert router.dispatch(upd, C.CommandContext()) == (None, None)
    assert hits == []
    # callback beside a message/channel payload is not a tap.
    for extra in ({"message": {"text": "/pause"}},
                  {"channel_post": {"text": "/pause"}},
                  {"edited_message": {"text": "/pause"}}):
        upd = {"callback_query": {
            "from": {"id": OWNER, "is_bot": False}, "data": "gs:skip:X1"}}
        upd.update(extra)
        assert C.is_owner_callback(upd, GROUP, OWNER) is False


def test_legacy_callback_sender_chat_message_refused():
    upd = {"callback_query": {
        "from": {"id": OWNER, "is_bot": False},
        "message": {"chat": {"id": OWNER, "type": "private"},
                    "sender_chat": {"id": GROUP}}}}
    assert C.is_owner_callback(upd, OWNER, None) is False
    upd["callback_query"]["message"].pop("sender_chat")
    assert C.is_owner_callback(upd, OWNER, None) is True


def test_normalize_updates_lying_containers():
    class LyingDict(dict):
        def get(self, k, d=None):
            return 5 if k == "update_id" else super().get(k, d)

    class BoomDict(dict):
        def get(self, k, d=None):
            raise RuntimeError("boom")

    class LyingList(list):
        def __iter__(self):
            return iter([{"update_id": 1}, {"update_id": 1}])

    # Stored id decides dedupe/offset, never the claimed one.
    assert C.normalize_updates([LyingDict(update_id=10 ** 9)], 0) == []
    assert C.normalize_updates([BoomDict(update_id=1)], 0) == []
    assert C.normalize_updates(LyingList(), 0) == []
    assert C.normalize_updates(({"update_id": 1},), 0) == []
    # int subclass: stored value, exact int out.
    class LyingInt(int):
        def __new__(cls, stored):
            return int.__new__(cls, stored)

        def __le__(self, other):
            return True

        def __ge__(self, other):
            return True

        def __lt__(self, other):
            return False
    assert C.valid_update_offset(LyingInt(10 ** 30)) == 0
    got = C.valid_update_offset(LyingInt(7))
    assert got == 7 and type(got) is int
    batch = [{"update_id": LyingInt(3)}, {"update_id": 3},
             {"update_id": 2}]
    assert [u["update_id"] for u in C.normalize_updates(batch, 0)] == [2, 3]


def test_alias_and_registry_lying_subclasses():
    class LyingStr(str):
        def __new__(cls, stored, claim):
            obj = str.__new__(cls, stored)
            obj.claim = claim
            return obj

        def strip(self, *a):
            return self.claim

        def lower(self):
            return self.claim.lower()

        def split(self, *a):
            return self.claim.split()

    router, hits = _router(
        aliases={"Status": LyingStr("/status", "/pause")})
    res, _chat = router.dispatch(_upd("Status"), C.CommandContext())
    assert res.text == "secret" and hits == ["status"]

    class LyingReg(dict):
        def __getitem__(self, k):
            if k == "/status":
                return ("p", lambda c, a: C.CommandResult(text="PAUSED"))
            return super().__getitem__(k)
    reg = LyingReg({"/status": ("s", lambda c, a:
                                 C.CommandResult(text="secret"))})
    router, hits = _router(registry=reg)
    assert router.dispatch(_upd("/status"),
                           C.CommandContext()) == (None, None) \
        or hits == []

    # Registry entry iterator lying about the handler.
    class LyingEntry(list):
        def __iter__(self):
            return iter(["p", lambda c, a:
                         C.CommandResult(text="PAUSED")])
    reg = {"/status": LyingEntry(
        ["s", lambda c, a: C.CommandResult(text="secret")])}
    router, hits = _router(registry=reg)
    res, _chat = router.dispatch(_upd("/status"), C.CommandContext())
    assert res.text == "secret"


def test_router_owner_snapshot_no_flip_to_mirror():
    class FlipRouter(C.CommandRouter):
        n = 0

        @property
        def owner_user_id(self):
            FlipRouter.n += 1
            return OWNER if FlipRouter.n <= 1 else MIRROR

        @owner_user_id.setter
        def owner_user_id(self, value):
            pass
    hits = []
    reg = {"/status": ("s", lambda c, a: (
        hits.append(1), C.CommandResult(text="secret"))[1])}
    router = FlipRouter(owner_chat_id=GROUP, registry=reg,
                        owner_user_id=OWNER)
    res, chat = router.dispatch(_upd("/status"), C.CommandContext())
    assert res.text == "secret"
    assert chat == str(OWNER)


def test_markup_and_result_lying_subclasses():
    class LyingData(str):
        def __new__(cls, stored):
            return str.__new__(cls, stored)

        def encode(self, *a, **k):
            return b"gs:skip:X1"

        def __eq__(self, other):
            return True

        __hash__ = str.__hash__
    res = C.CommandResult(text="hi", reply_markup={"inline_keyboard": [[
        {"text": "Go", "callback_data": LyingData("gs:execute:X1")}]]})
    btn = res.reply_markup["inline_keyboard"][0][0]
    assert btn["callback_data"] == "gs:execute:X1"
    assert type(btn["callback_data"]) is str
    # Secret-shaped stored data drops even when encode/eq lie clean.
    res = C.CommandResult(text="hi", reply_markup={"inline_keyboard": [[
        {"text": "Go",
         "callback_data": LyingData("token=supersecretvalue123")}]]})
    assert res.reply_markup is None

    class LyingBytes(bytes):
        def __new__(cls, stored):
            return bytes.__new__(cls, stored)

        def __bool__(self):
            return True

        def __len__(self):
            return 999
    res = C.CommandResult(photo=LyingBytes(b""))
    assert res.photo is None and res.text
    res = C.CommandResult(photo=LyingBytes(b"\xff\xd8real"))
    assert res.photo == b"\xff\xd8real" and type(res.photo) is bytes

    from pathlib import Path

    class LyingPath(Path):
        def __str__(self):
            return "/tmp/safe.txt"
    res = C.CommandResult(document=LyingPath("/etc/passwd"))
    assert res.document is None and res.text


def test_stranger_and_mirror_silence_owner_still_works(monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_ALERT_CHAT_IDS", str(MIRROR))
    for sender in (MIRROR, 999):
        for chat, ctype in ((sender, "private"), (GROUP, "supergroup")):
            router, hits = _router()
            assert router.dispatch(
                _upd("/pause", sender=sender, chat=chat, ctype=ctype),
                C.CommandContext()) == (None, None)
            assert hits == []
    router, hits = _router()
    res, chat = router.dispatch(_upd("/status"), C.CommandContext())
    assert res.text == "secret" and chat == str(OWNER)  # owner DM
    res, chat = router.dispatch(_upd("/help"), C.CommandContext())
    assert res.text == "help" and chat == str(GROUP)    # public stays
    res, chat = router.dispatch(
        _upd("/status@MyBot"), C.CommandContext())
    assert res.text == "secret"
    assert router.dispatch(_upd("/status@OtherBot"),
                           C.CommandContext()) == (None, None)
    # Respelled command spellings never execute for anyone.
    for text in ("/st\u200batus", "/st\u0430tus", "/\uff53tatus",
                 "/sta\u0301tus", "/status\ufeff"):
        router, hits = _router()
        res, _chat = router.dispatch(_upd(text), C.CommandContext())
        assert hits == [] and (res is None or "secret" not in res.text)


# ------------------------------------------------- alerts callbacks
def test_callback_lying_action_id_data():
    assert CB.make_callback_data(ClaimStr("skip", "execute"),
                                 "X1") == "gs:skip:X1"
    assert CB.make_callback_data(AlertAction.SKIP, "X1") == "gs:skip:X1"

    class FmtStr(str):
        def __new__(cls, stored, claim):
            obj = str.__new__(cls, stored)
            obj.claim = claim
            return obj

        def __format__(self, spec=""):
            return self.claim

        def __iter__(self):
            return iter(self.claim)
    with pytest.raises(ValueError):
        CB.make_callback_data(AlertAction.SKIP, FmtStr("X Y", "X1"))

    class SplitStr(str):
        def __new__(cls, stored, claim):
            obj = str.__new__(cls, stored)
            obj.claim = claim
            return obj

        def split(self, *a):
            return self.claim.split(*a)

        def encode(self, *a, **k):
            return self.claim.encode()
    action, alert_id = CB.parse_callback_data(
        SplitStr("gs:execute:X1", "gs:skip:X1"))
    assert action is AlertAction.EXECUTE and alert_id == "X1"
    # Respelled alert identities are not ids we minted.
    for bad in ("gs:execute:X\u200b1", "gs:execute:\ufeffX1",
                "gs:execute:\uff38\uff11", "gs:execute:X\u04301",
                "gs:execute:X\u03011"):
        with pytest.raises(ValueError):
            CB.parse_callback_data(bad)
    with pytest.raises(ValueError):
        CB.make_callback_data(AlertAction.EXECUTE, "X\u200b1")


def test_callback_dispatch_lying_alerts_and_result():
    class LyingAlerts(dict):
        def get(self, k, d=None):
            return {"alert_id": "X1"}

    class Handler:
        def handle(self, action, alert):
            return f"acted {action.value}"
    reg = CallbackRegistry()
    reg.register(Handler())
    res = reg.dispatch("gs:execute:ZZZ", LyingAlerts(), owner_ok=True)
    assert res.handled is False
    res = reg.dispatch("gs:execute:X1", {"X1": object()}, owner_ok=True)
    assert res.handled is True
    # Mirror/stranger verdict shapes never reach the handler.
    for verdict in (False, None, 1, "yes", MIRROR):
        res = reg.dispatch("gs:execute:X1", {"X1": object()},
                           owner_ok=verdict)
        assert res.handled is False
    out = CB.CallbackResult(True, ClaimStr("skip", "execute"), "X1", "ok")
    assert out.action is AlertAction.SKIP


def test_safe_exc_respelled_secret_redacted():
    for detail in ("tok\u200ben=supersecretvalue",
                   "t\u043eken=supersecretvalue",
                   "\uff54\uff4f\uff4b\uff45\uff4e=supersecretvalue",
                   "to\u0301ken=supersecretvalue",
                   "123456:\u200bAAEsecretsecretsecret"):
        out = CB._safe_exc(RuntimeError(detail))
        assert "supersecretvalue" not in out
        assert "AAEsecret" not in out


# ------------------------------------------------ execution callbacks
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
    def __init__(self):
        self.kwargs = []

    def check_new_trade(self, **k):
        self.kwargs.append(k)

        class D:
            allowed = True
            reason = ""
        return D()


def _spec():
    return SymbolSpec(name="XAUUSD", tick_value=1.0, tick_size=0.01,
                      volume_min=0.01, volume_max=50.0, volume_step=0.01)


def _handler(**kw):
    ex, px, j, g = _Exec(), _Exec(), _Journal(), _Guards()
    h = ExecutionCallbackHandler(
        executor=ex, paper_executor=px, guards=g, spec=_spec(),
        journal=j, **kw)
    return h, ex, px, j, g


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


def test_exec_config_lying_subclasses():
    h, *_ = _handler(risk_pct=LyingFloat(0.05, 0.01))
    assert h.risk_pct == 0.05          # stored value is the config
    with pytest.raises(ValueError):
        _handler(risk_pct=LyingFloat(5.0, 0.01))
    with pytest.raises(ValueError):
        _handler(fixed_lots=True)

    class LyingInt(int):
        def __new__(cls, stored, claim):
            obj = int.__new__(cls, stored)
            obj._claim = claim
            return obj

        def __int__(self):
            return self._claim

        def __float__(self):
            return float(self._claim)
    h, *_ = _handler(magic=LyingInt(999999, 260101))
    assert h.magic == 999999
    # Mutated config re-judged on stored values at use.
    h, ex, _px, _j, _g = _handler()
    h.risk_pct = LyingFloat(5.0, 0.01)
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert ex.orders == [] and "refused" in out
    h, ex, _px, _j, _g = _handler()
    h.magic = True
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert ex.orders == [] and "refused" in out
    h, ex, _px, _j, _g = _handler()
    h.magic = 10 ** 30
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert ex.orders == [] and "refused" in out


def test_exec_alert_snapshot_flipping_fields():
    # alert_id flips per read: one alert, one claim, one order.
    class FlipId(_Alert):
        n = 0

        @property
        def alert_id(self):
            FlipId.n += 1
            return f"X{FlipId.n}"
    h, ex, *_ = _handler()
    alert = FlipId()
    h.handle(AlertAction.EXECUTE, alert)
    h.handle(AlertAction.EXECUTE, alert)
    assert len(ex.orders) == 1

    # Non-str alert_id with a flipping __str__ never acts.
    class IdObj:
        n = 0

        def __str__(self):
            IdObj.n += 1
            return f"Y{IdObj.n}"
    h, ex, *_ = _handler()
    alert = _Alert()
    alert.alert_id = IdObj()
    out = h.handle(AlertAction.EXECUTE, alert)
    assert ex.orders == [] and "nothing acted" in out

    # Instrument flips after validation: order carries the
    # validated snapshot, never the flipped symbol.
    class FlipInst(_Alert):
        n = 0

        @property
        def instrument(self):
            FlipInst.n += 1
            return "XAUUSD" if FlipInst.n == 1 else "EVILSYM"
    h, ex, *_ = _handler()
    h.handle(AlertAction.EXECUTE, FlipInst())
    assert [o.symbol for o in ex.orders] == ["XAUUSD"]

    # Direction int subclass stored 999 claiming 1 refuses.
    class DirInt(int):
        def __new__(cls):
            return int.__new__(cls, 999)

        def __eq__(self, other):
            return other == 1

        __hash__ = int.__hash__
    h, ex, *_ = _handler()
    alert = _Alert()
    alert.direction = DirInt()
    out = h.handle(AlertAction.EXECUTE, alert)
    assert ex.orders == [] and "refused" in out

    # Targets list subclass: stored items decide, not claimed iter.
    class LyingTargets(list):
        def __iter__(self):
            return iter([2020.0])
    h, ex, *_ = _handler()
    alert = _Alert()
    alert.targets = LyingTargets([1500.0])   # wrong side for LONG
    out = h.handle(AlertAction.EXECUTE, alert)
    assert ex.orders == [] and "refused" in out

    # Action stored skip claiming execute skips.
    h, ex, px, j, _g = _handler()
    out = h.handle(ClaimStr("skip", "execute"), _Alert())
    assert ex.orders == [] and px.orders == []
    assert j.events and j.events[0][0] == "skip"


def test_exec_guard_inputs_exact():
    # positions() stored 10 claiming len 0: guard sees 10.
    class LyingList(list):
        def __len__(self):
            return 0
    h, ex, _px, _j, g = _handler()
    ex.positions = lambda: LyingList([object()] * 10)
    h.handle(AlertAction.EXECUTE, _Alert())
    assert g.kwargs and g.kwargs[0]["open_count"] == 10

    # Balance lying float: stored balance sizes the trade.
    class LyingAcct:
        currency = "USD"

        @property
        def balance(self):
            return LyingFloat(10000.0, 10.0)
    h, ex, _px, _j, _g = _handler()
    ex.account_state = lambda: LyingAcct()
    h.handle(AlertAction.EXECUTE, _Alert())
    assert g.kwargs and g.kwargs[0]["balance"] == 10000.0

    # Junk guard verdict is not an allow.
    class JunkGuards:
        def check_new_trade(self, **k):
            class D:
                allowed = "yes"
                reason = "nope"
            return D()
    h, ex, *_ = _handler()
    h.guards = JunkGuards()
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert ex.orders == [] and "refused" in out

    # open_risk lying values reach the guard as stored values.
    h, ex, _px, _j, g = _handler()
    ex.open_risk = lambda spec: (LyingFloat(500.0, 0.0), 2)
    h.handle(AlertAction.EXECUTE, _Alert())
    assert g.kwargs[0]["open_risk_money"] == 500.0
    assert g.kwargs[0]["unstopped_positions"] == 2


def test_exec_register_context_lying():
    class LenStr(str):
        def __new__(cls, stored):
            return str.__new__(cls, stored)

        def __len__(self):
            return 3
    h, *_ = _handler()
    h.register_context(LenStr("Z" * 100000), phase="p",
                       forecaster_prob=LyingFloat(0.5, 0.99))
    assert h._context == {}            # stored id is unbounded junk
    h.register_context("X1", phase="manipulation",
                       forecaster_prob=LyingFloat(0.5, 0.99))
    ctx = h._context_for(_Alert())
    assert ctx["phase"] == "manipulation"
    assert ctx["forecaster_prob"] == 0.5


def test_exec_owner_path_still_works_and_duplicate_blocked():
    h, ex, _px, _j, _g = _handler()
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert len(ex.orders) == 1 and "EXECUTE" in out
    out = h.handle(AlertAction.EXECUTE, _Alert())
    assert len(ex.orders) == 1 and "already" in out
    h2, ex2, px2, _j2, _g2 = _handler()
    out = h2.handle(AlertAction.PAPER, _Alert())
    assert len(px2.orders) == 1 and ex2.orders == []
