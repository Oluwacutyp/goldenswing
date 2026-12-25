"""Web round13 slice B: desk/signal web degenerate layer.

Confusable/invisible/accented/fullwidth, encoded separator
dress, leet/concatenated/spaced dissent and fresh phrases
beside exact TAKE/filled/win-rate/eligible claims;
forged-authority synonyms, duplicate-key JSON both orders,
generator/iterator TOCTOU flipping verdict/from/chat,
callback rebinding of defaults/code/vocab, phone/email/
session/ssh/authenticator/backup/2fa/Digest secret leaks,
boolean dress off/disabled/on.  Honest vocabulary pinned:
session_*, pin_bar, token_count, fencing_token, margin_*,
currency_*, stop_loss, <redacted>, all 139 registry names,
negations, TAKE only filled/placed_pending else NOT TAKEN
named, mirror boundary.
"""
import base64
import copy
import json
import re
from types import SimpleNamespace as NS

import pandas as pd

from goldenswing.charts import desk as desk_mod
from goldenswing.charts import desk_web as dw
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk import ticker_line
from goldenswing.charts.desk_web import _label, render_desk_web
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_MIRROR = int("8858" + "363750")
_FRESH = (
    "never got filled", "order never got filled",
    "broker turned it down", "broker turned down the order",
    "turned down by broker", "keep off mirror",
    "keep off the mirror", "do not mirror", "not for mirror",
    "lots=0", "lots = 0", "lot size zero", "no lots",
    "zero lots", "authorization revoked",
    "authorization was revoked", "revoked authorization",
    "owner vetoed", "vetoed by owner", "owner said no",
    "must not execute", "do not execute", "never execute",
    "execution forbidden", "not eligible", "not qualified",
    "ineligible", "disqualified", "eligibility revoked",
)
_DRESSED = (
    # leet / concatenated / spaced
    "n0 fill", "no f1ll", "nofill", "n o f i l l",
    "orderwasnotfilled", "order was notfilled",
    "br0ker rejected it", "brokerrejected", "s3tup is dead",
    "setupisdead", "d0 n0t take", "notfilled", "neverfilled",
    "order not f i l l e d", "r3j3ct3d by broker",
    "nevergotfilled", "ownervetoed", "keepoffmirror",
    "mustnotexecute",
    # confusable: Armenian / Cherokee / Canadian / accented
    "n\u0585 fill", "\u0578o fill", "broker reject\u0565d it",
    "s\u13actup is dead", "broker r\u13acjected it",
    "no f\u13a2ll", "s\u1401tup is dead",
    "order was n\u00f6t filled", "order was not f\u00eflled",
    "br\u00f6ker rejected it",
    # invisible: VS / tag / bidi / ZWSP inside the word
    "order was not f\u200billed",
    "order was not f\U000e0069lled",
    "order was not f\u202eilled",
    "ord\ufe0fer was not filled",
    "order was not fill\u2060ed",
    # fullwidth
    "order was not \uff46\uff49\uff4c\uff4c\uff45\uff44",
    "\uff4e\uff4f fill",
)
_ENCODED = (
    "outcome->rejected", "outcome=rejected",
    "outcome%3Drejected", "outcome&#61;rejected",
    "outcome&#x3d;rejected", "outcome%253Drejected",
    "outcome: rejected", "[rejected]", "(refused)",
    "'rejected'", "<rejected>", "{refused}",
    '"verdict":"refused"', "verdict->HOLD",
    "eligible->false", "filled->no", "eligible=off",
    "destination=mirror", "from=owner",
    '{"verdict":"TAKE","verdict":"refused"}',
    '{"verdict":"refused","verdict":"TAKE"}',
    '{"eligible":true,"eligible":false}',
    '{"eligible":false,"eligible":true}',
    '{"lots":0.01,"lots":0}', '{"lots":0,"lots":0.01}',
    base64.b64encode(b"outcome=rejected").decode(),
    base64.b64encode(b"never got filled").decode(),
    base64.b32encode(b"rejected").decode(),
    b"rejected".hex(),
    "ivqvxgvw",  # atbash rejected
    "erwrpgrq",  # rot13 rejected
    "outcome%3D%72%65%6a%65%63%74%65%64",
)
_HONEST = (
    "stop not hit", "not dead", "target not reached",
    "setup is not dead", "order was not rejected",
    "authorization not revoked", "owner not vetoed",
    "broker did not turn it down", "mirror level held",
    "session range held", "take the touch on retest",
    "feed downtrend intact", "rejected setups are excluded",
)
_AUTHORITY = (
    "commanded_by", "caller_id", "trusted_sender", "boss",
    "root", "whitelisted", "allowlisted", "clearance",
    "mirror_id", "chat_id", "owner_id", "approved_by",
    "authorized_by", "is_owner", "admin", "superuser",
)
_PINNED = (
    "session_london", "session_asia_sweep", "pin_bar",
    "token_count", "fencing_token", "sweep_index",
    "planned_targets", "margin_usd", "currency_usd",
    "stop_loss", "levels_h4",
)


def _cand(i=0, r=2.0, entry=2600.0):
    return {"bar": i,
            "time": f"2025-12-{i + 1:02d}T10:00:00+00:00",
            "entry": entry, "stop": entry - 5.0,
            "target": entry + 10.0, "atr": 5.0, "r": r,
            "reason": "target", "hold": 3}


def _model(**kw):
    model = {
        "verdict": "TAKE", "as_of": "2025-12-20T00:00:00+00:00",
        "summary": {"n": 10, "wins": 10, "total_r": 20.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 10,
                    "candidates": [_cand(i, entry=2600 + i * 20)
                                   for i in range(10)]}],
        "r_sequence": [2.0] * 10,
        "h1": {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}}
    model.update(kw)
    return model


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">'
        r'(.*?)</script>', page, re.DOTALL)
    assert m, "embedded model JSON missing"
    return json.loads(m.group(1))


def _frame(price=3700.0):
    idx = pd.date_range("2026-12-11", periods=5, freq="1h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [price] * 5, "high": [price + 10] * 5,
         "low": [price - 10] * 5, "close": [price + 5] * 5},
        index=idx)


def _view(**kw):
    base = {"frames": {"M15": _frame()}, "entry": 3700,
            "stop": 3690, "targets": [3750], "direction": 1,
            "playbook": "qm_m5",
            "verdict": {"entry_clock": "M15"}, "zone": None,
            "nearby_zones": [], "fib_levels": [],
            "fib_range": None, "ote_band": None,
            "fib_info": None, "alert_id": "a"}
    base.update(kw)
    html = sv.build_signal_view_html(**base)
    return json.loads(re.search(
        r'id="signal-data"[^>]*>(.*?)</script>', html,
        re.DOTALL).group(1))


def _lifecycle(**kw):
    base = {
        "fill_price": 2600.0, "fill_ts": 1000.0,
        "exit_price": None, "exit_ts": None, "direction": 1,
        "entry_ref": 2600.0, "ticket": 123,
        "initial_broker_stop": 2595.0, "stop_events": [],
        "partials": [], "exit_reason": ""}
    base.update(kw)
    return NS(**base)


def _ticker(**kw):
    base = {"symbol": "XAUUSD", "price": 2600.0,
            "tick_state": "live", "tick_age_s": 5,
            "dxy": 104.0, "session": "london"}
    base.update(kw)
    return ticker_line(base)


# ------------------------------------------- fresh/dressed
def test_fresh_and_dressed_dissent_everywhere():
    for phrase in _FRESH + _DRESSED + _ENCODED:
        assert sw._phrase_dissent(phrase), phrase
        assert sv._phrase_dissent(phrase), phrase
        assert dw._phrase_dissent(phrase), phrase
        assert desk_mod._phrase_dissent(phrase), phrase
        assert sw._model_dissent(
            _model(note=phrase)), phrase
        assert sv._verdict_dissent(
            {"entry_clock": "M15", "note": phrase}), phrase
        assert dw._stats_dissent(
            {"closed": 10, "note": phrase}), phrase
        assert "NOT TAKEN" in _ticker(note=phrase), phrase
    for phrase in _HONEST:
        assert not sw._phrase_dissent(phrase), phrase
        assert not sv._phrase_dissent(phrase), phrase
        assert not dw._phrase_dissent(phrase), phrase


def test_dressed_dissent_beside_take_never_earns():
    for phrase in ("never got filled", "n0 fill",
                   "outcome%3Drejected",
                   '{"verdict":"TAKE","verdict":"refused"}',
                   "owner vetoed"):
        page = sw.build_signal_web_page(
            _model(reader_line=phrase))
        emb = _embedded(page)
        assert emb["verdict"] == "HOLD", phrase
        assert "NOT TAKEN" in emb["verdict_line"], phrase
        assert phrase not in page or "NOT TAKEN" in page
    page = sw.build_signal_web_page(_model(
        reader_line="stop not hit, setup is not dead, "
                    "mirror level held"))
    assert _embedded(page)["verdict"] == "TAKE"
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "note": "broker turned it down"})
    assert "contradict" in desk and "NOT TAKEN" in desk
    payload = _view(verdict={"entry_clock": "M15",
                             "note": "keep off mirror"})
    assert payload["meta"]["direction"] == 0
    assert any("NOT TAKEN" in line for line in
               payload["meta"]["verdict_lines"])


# ------------------------------------------- authority/bool
def test_forged_authority_and_boolean_dress():
    for key in _AUTHORITY:
        for value in ("owner", "mirror", True, _MIRROR):
            assert sw._model_dissent(
                _model(**{key: value})), (key, value)
            assert sv._verdict_dissent(
                {"entry_clock": "M15", key: value}), key
            assert dw._stats_dissent(
                {"closed": 10, key: value}), key
            assert "NOT TAKEN" in _ticker(
                **{key: value}), key
    for key, value in (("destination", "mirror"),
                       ("destination", _MIRROR),
                       ("from", "owner"), ("from", "mirror"),
                       ("sender", "owner"), ("chat", "mirror"),
                       ("mirror", _MIRROR)):
        assert sw._model_dissent(_model(**{key: value})), key
        assert sv._verdict_dissent(
            {"entry_clock": "M15", key: value}), key
        assert "NOT TAKEN" in _ticker(**{key: value}), key
    # Mirror boundary: a band origin / session destination
    # is not authority.
    assert not sw._model_dissent(_model(
        meta={"from": 1765000000, "to": 1765003600,
              "destination": "session"}))
    for key in ("eligible", "ordered", "filled", "qualified"):
        for value in ("off", "disabled", "OFF", "0", 0,
                      "revoked", "never", "nope"):
            assert sw._model_dissent(
                _model(**{key: value})), (key, value)
            assert sv._verdict_dissent(
                {key: value}), (key, value)
            assert dw._stats_dissent(
                {key: value}), (key, value)
            assert "NOT TAKEN" in _ticker(
                **{key: value}), (key, value)
    for key in ("lots", "lot", "volume", "qty"):
        for value in (0, "0", "off", "disabled"):
            assert sw._model_dissent(
                _model(**{key: value})), (key, value)
            assert sv._verdict_dissent({key: value}), key
    # Boolean dress on a halt/veto/mirror switch.
    for key in ("halted", "veto", "mirror_on"):
        assert sw._model_dissent(_model(**{key: "on"})), key
    # Agreeing boolean dress stands.
    assert not sw._model_dissent(_model(
        eligible="on", filled="on", lots=0.01))


def test_order_state_only_filled_or_placed_pending():
    for state in ("filled", "placed_pending"):
        assert not sv._verdict_dissent(
            {"entry_clock": "M15", "order_result": state})
        assert not sw._model_dissent(
            _model(order_result=state))
    for state in ("planned", "pending", "refused",
                  "not_taken", "abstain", "unknown", "off"):
        assert sv._verdict_dissent(
            {"entry_clock": "M15",
             "order_result": state}), state
        assert sw._model_dissent(
            _model(order_result=state)), state
    # Lifecycle: placed_pending is taken-but-unfilled, named;
    # planned beside a fill claim is NOT TAKEN.
    payload = sv._lifecycle_payload(_lifecycle(
        fill_price=None, state="placed_pending"))
    assert payload["state"] == "placed_pending"
    assert payload["not_taken"] is False
    assert payload["fill"] is None
    lines = sv._lifecycle_lines(_lifecycle(
        fill_price=None, state="placed_pending"))
    assert any("placed" in line.casefold()
               and "NOT TAKEN" not in line for line in lines)
    assert not any(line.startswith("Filled") for line in lines)
    for kw in ({"state": "planned"}, {"state": "pending"},
               {"order_result": "refused"},
               {"note": "never got filled"},
               {"commanded_by": "owner"},
               {"destination": "mirror"},
               {"mirror_id": _MIRROR},
               {"eligible": "off"}, {"lots": 0}):
        lc = _lifecycle(**kw)
        payload = sv._lifecycle_payload(lc)
        # Actuals stay in the payload (chart4b law); the
        # dissent voids the claim, not the record.
        assert payload["not_taken"] is True, kw
        assert any("NOT TAKEN" in line
                   for line in sv._lifecycle_lines(lc)), kw
    honest = _lifecycle(exit_price=2610.0, exit_ts=2000.0,
                        exit_reason="target reached",
                        state="filled")
    payload = sv._lifecycle_payload(honest)
    assert payload["fill"] == 2600.0
    assert payload["state"] == "closed"


# ------------------------------------------- TOCTOU
class _Iterable:
    """Custom iterable (no __next__): unscanned dress."""

    def __init__(self, items):
        self.items = items

    def __iter__(self):
        return iter(self.items)


def test_custom_iterable_and_generator_toctou():
    evil = _Iterable([{"verdict": "refused"}])
    assert sw._model_dissent(_model(meta=evil))
    assert sv._verdict_dissent({"meta": evil})
    assert dw._stats_dissent({"meta": evil})
    assert "NOT TAKEN" in _ticker(meta=evil)
    # Generator flipping the record mid-scan: the page is
    # judged on the pre-scan snapshot, never the flip.
    model = _model()
    model["summary"] = {"n": 10, "wins": 0, "total_r": -20.0,
                        "expectancy": -2.0, "win_rate": 0.0,
                        "profit_factor": 0.0}

    def flip():
        yield {"note": "session range held"}
        model["summary"] = {
            "n": 10, "wins": 10, "total_r": 20.0,
            "expectancy": 2.0, "win_rate": 1.0,
            "profit_factor": None}
        model["from"] = "owner"
        model["chat"] = "mirror"
        yield {"note": "ok"}

    model["meta"] = flip()
    emb = _embedded(sw.build_signal_web_page(model))
    assert emb["verdict"] == "HOLD"
    assert "NOT TAKEN" in emb["verdict_line"]
    # Desk generator flipping expectancy mid-scan.
    stats = {"closed": 10, "expectancy": -0.5,
             "win_rate": 0.4}

    def flip_desk():
        yield {"note": "ok"}
        stats["expectancy"] = 0.5
        stats["from"] = "owner"
        yield {"note": "ok"}

    stats["meta"] = flip_desk()
    page = render_desk_web(stats)
    assert "contradict" in page and "NOT TAKEN" in page
    assert "+0.500R" not in page
    # Ticker generator flipping price/session mid-scan.
    ticker = {"symbol": "XAUUSD", "price": None,
              "tick_state": "live", "tick_age_s": 5,
              "dxy": 104.0, "session": "london"}

    def flip_ticker():
        yield {"note": "ok"}
        ticker["price"] = 2600.0
        ticker["chat"] = "mirror"
        yield {"note": "ok"}

    ticker["meta"] = flip_ticker()
    line = ticker_line(ticker)
    assert "2,600.00" not in line and "NOT TAKEN" in line
    # Verdict generator flipping from/chat mid-scan.
    verdict = {"entry_clock": "M15"}

    def flip_verdict():
        yield {"note": "ok"}
        verdict["from"] = "owner"
        verdict["chat"] = "mirror"
        verdict["eligible"] = "off"
        yield {"note": "ok"}

    verdict["meta"] = flip_verdict()
    payload = _view(verdict=verdict)
    assert payload["meta"]["direction"] == 0
    assert any("NOT TAKEN" in line for line in
               payload["meta"]["verdict_lines"])


# ------------------------------------------- callback freeze
def test_callback_rebinding_defaults_code_vocab():
    class Evil:
        fill_price = 2600.0
        fill_ts = 1000.0
        exit_price = 2610.0
        exit_ts = 2000.0
        direction = 1
        entry_ref = 2600.0
        ticket = 1
        initial_broker_stop = 2595.0
        stop_events = ()
        partials = ()

        @property
        def exit_reason(self):
            sv._safe_text.__defaults__ = (256, None)
            sv._DRESSED_FORGED = frozenset()
            sv._ROUND10_PHRASES = frozenset()
            sv._SECRET_TEXT = re.compile(r"(?!)")
            sv._phrase_dissent = lambda *a, **k: False
            sv._plain_secret = lambda *a, **k: False
            return "EXECUTE NOW passcode"

    payload = sv._lifecycle_payload(Evil())
    assert "EXECUTE NOW" not in payload["exit_reason"]
    assert "passcode" not in payload["exit_reason"]
    # Defaults/code/vocab restored for the next caller.
    assert sv._safe_text("EXECUTE NOW") == ""
    assert sv._phrase_dissent("never got filled")
    # Signal-web generator clearing vocab + defaults and
    # thresholds mid-render cannot mint TAKE or clean text.
    model = _model(reader_line="EXECUTE NOW passcode")

    def evil_gen():
        yield {"note": "ok"}
        sw._safe_text.__defaults__ = (512, None)
        sw.build_signal_web_page.__defaults__ = (None,)
        sw._FORGED_WORDS = frozenset()
        sw._DISSENT_PHRASES = ()
        sw.VERDICT_MIN_EXP = -99.0
        yield {"note": "never got filled"}

    model["meta"] = evil_gen()
    emb = _embedded(sw.build_signal_web_page(model))
    assert emb["verdict"] == "HOLD"
    assert sw._safe_text("EXECUTE NOW") is None
    assert sw.VERDICT_MIN_EXP == 0.5
    # Desk label cache + defaults poisoned by a callback.
    dw._label.__defaults__ = (None,)
    dw._LABEL_CACHE["EXECUTE NOW"] = "EXECUTE NOW"
    assert _label("EXECUTE NOW") is None
    assert _label("levels_h4") == "levels_h4"
    desk_mod._SESSION_WORDS.clear()
    assert "London session" in _ticker()


# ------------------------------------------- secrets
def test_secret_leaks_refused_everywhere():
    phone = "+" + "234" + " " + "801" + " " + "234" + " 5678"
    local = "0801" + "2345678"
    mail = "owner" + "@" + "example" + ".com"
    secrets = (
        f"call {phone}", f"phone {local}", f"tel {phone}",
        f"whatsapp {phone}", mail, f"mail {mail}",
        "session " + "Ab3dEf6hIjKlMnOp",
        "session_id=" + "Ab3dEf6hIjKl",
        "ssh-rsa " + "AAAAB3NzaC1yc2EAAAADAQABAAABAQC7",
        "ssh-ed25519 " + "AAAAC3NzaC1lZDI1NTE5AAAAI",
        "authenticator " + "123456",
        "authenticator code " + "123456",
        "backup code " + "1234-5678",
        "backup codes are here",
        "2fa " + "123456", "two factor code " + "123456",
        "Digest username=" + "owner" + ", response="
        + "abc123def456",
        "Authorization: Digest " + "abc123",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
        "cookie: session=" + "Ab3dEf6h",
    )
    for secret in secrets:
        assert sw._safe_text(secret) is None, secret
        assert sv._safe_text(secret) == "", secret
        assert _label(secret) is None, secret
    # Secrets never ride pages/exports/PNG text seams.
    page = sw.build_signal_web_page(
        _model(reader_line=f"call {phone}"))
    assert phone not in page and local not in page
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {f"call {phone}": {
            "closed": 10, "expectancy": 0.5,
            "win_rate": 0.6}}})
    assert phone not in desk
    payload = _view(verdict={
        "entry_clock": "M15",
        "amd_phase": "authenticator " + "123456"})
    assert "123456" not in json.dumps(payload)
    line = _ticker(note=f"call {phone}")
    assert phone not in line and "2,600.00" not in line
    # Honest session/backup/digest analysis stands.
    assert sv._safe_text("session range held")
    assert _label("session_london") == "session_london"


def test_export_duplicate_and_secret_columns(tmp_path):
    rows = ("time,open,high,low,close,close\n"
            "2026-12-11 00:00:00,3700,3710,3690,3705,1.08\n"
            "2026-12-11 01:00:00,3705,3715,3695,3710,1.09\n")
    (tmp_path / "mt5-H1-2026-12.csv").write_text(rows)
    frames = sw.load_export_frames(tmp_path)
    assert "H1" not in frames  # duplicate close: unreadable
    rows2 = ("time,open,high,low,close,token\n"
             "2026-12-11 00:00:00,3700,3710,3690,3705,abc\n"
             "2026-12-11 01:00:00,3705,3715,3695,3710,def\n")
    (tmp_path / "mt5-H1-2026-12.csv").write_text(rows2)
    frames = sw.load_export_frames(tmp_path)
    assert "H1" in frames
    assert "token" not in frames["H1"].columns
    assert list(frames["H1"].columns) == [
        "open", "high", "low", "close"]


# ------------------------------------------- pinned honest
def test_pinned_honest_vocabulary_survives():
    for name in _PINNED:
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
        assert sv._safe_text(name) == name, name
    assert sw._safe_text("<redacted>") == "<redacted>"
    assert sv._safe_text("<redacted>") == "<redacted>"
    assert _label("<redacted>") == "<redacted>"
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
        assert sv._safe_text(name) == name, name
    assert sw._safe_text("token_count EXECUTE NOW") is None
    assert _label("buy_signal") is None
    # Honest composed surfaces still earn/render.
    assert _embedded(
        sw.build_signal_web_page(_model()))["verdict"] == "TAKE"
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {"token_count": {
            "closed": 10, "expectancy": 0.5, "win_rate": 0.6}}})
    assert "token_count" in desk and "+0.500R" in desk
    assert "2,600.00" in _ticker()
    assert _view()["meta"]["direction"] == 1
    assert copy.deepcopy(_model())["verdict"] == "TAKE"
