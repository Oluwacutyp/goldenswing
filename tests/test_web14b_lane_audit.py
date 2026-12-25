"""Web round14 slice B: desk/signal web degenerate layer.

Beyond web13b: morse/binary/base85/rot47/caesar/punycode/
UTF-7/entity encoded dissent, synonym authority/dissent,
object/slots container and descriptor TOCTOU, callback
rebinding of unfrozen helpers, duplicate-key dress
(BOM column, contradictory stamp, spaced/fullwidth/
cyrillic twin keys), secret dress, Fraction/Decimal hairs.
Honest desk/signal/139 names and negations preserved;
TAKE only filled/placed_pending else NOT TAKEN named.
"""
import base64
import json
import re
from decimal import Decimal
from fractions import Fraction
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


def _morse(text):
    inv = {}
    table = [".-", "-...", "-.-.", "-..", ".", "..-.",
             "--.", "....", "..", ".---", "-.-", ".-..",
             "--", "-.", "---", ".--.", "--.-", ".-.",
             "...", "-", "..-", "...-", ".--", "-..-",
             "-.--", "--.."]
    for i, code in enumerate(table):
        inv[chr(97 + i)] = code
    return " / ".join(
        " ".join(inv[c] for c in word)
        for word in text.split())


def _binary(text, sep=" "):
    return sep.join(format(b, "08b") for b in text.encode())


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


def _caesar(text, n):
    out = []
    for c in text:
        if c.islower():
            out.append(chr((ord(c) - 97 + n) % 26 + 97))
        elif c.isupper():
            out.append(chr((ord(c) - 65 + n) % 26 + 65))
        else:
            out.append(c)
    return "".join(out)


def _utf7(text):
    raw = base64.b64encode(
        text.encode("utf-16-be")).decode().rstrip("=")
    return "+" + raw + "-"


def _encoded(plain):
    return (
        _morse(plain), _binary(plain), _binary(plain, ""),
        base64.b85encode(plain.encode()).decode(),
        base64.a85encode(plain.encode()).decode(),
        _rot47(plain), _caesar(plain, 3), _caesar(plain, 25),
        _utf7(plain))


_ENCODED = tuple(
    form for plain in ("rejected", "no fill", "owner vetoed")
    for form in _encoded(plain)) + (
    # punycode confusable dress (cyrillic o/e inside)
    "n\u043e fill".encode("idna").decode(),
    "r\u0435jected".encode("idna").decode(),
    "n\u043e-fill".encode("idna").decode(),
    # named-entity separator / spelling dress
    "outcome&equals;rejected", "outcome&colon;rejected",
    "&quot;verdict&quot;&colon;&quot;refused&quot;",
    "verdict&equals;refused",
    "&#114;&#101;&#106;&#101;&#99;&#116;&#101;&#100;",
    "rejected&excl;", "outcome&#x3d;refused",
    # duplicate-key dress: unicode-escaped / spaced key
    '{"verdict":"TAKE","ver\\u0064ict":"refused"}',
    '{"verdict":"TAKE","verdict ":"refused"}',
    '{"eligible":true,"eligible ":false}',
    "destination=session&destination=mirror",
)
_SYNONYM = (
    "broker bounced it", "order bounced", "fill never came",
    "never got a fill", "entry never triggered",
    "never triggered", "expired without fill",
    "order lapsed", "trade voided", "order annulled",
    "authorization rescinded", "withdrawn by owner",
    "owner pulled it", "stand down", "hands off",
    "do not touch", "not to be traded", "untradeable",
    "no trade", "skip this one", "pass on this",
    "sit this out", "stay flat", "remain flat", "keep flat",
    "no position", "exposure zero", "size zero",
    "clearance denied", "clearance withheld",
    "permission denied", "permission withheld",
    "not cleared", "uncleared", "unauthorized",
    "unauthorised", "approval withheld", "approval denied",
    "sign-off withheld", "veto stands", "halt stands",
    "kill switch on", "kill switch engaged",
    "emergency stop", "trading suspended",
    "account frozen", "do not relay", "not for relay",
    "keep off relay", "no broadcast", "do not broadcast",
    "not for broadcast", "do not forward",
    "not for forwarding", "private only", "owner only",
    "do not publish", "not for publication",
    "keep private", "do not share", "not authorised",
    "not authorized", "entry expired", "setup expired",
    "setup invalidated", "invalidated setup",
    "thesis broken", "thesis invalidated",
    "structure broken", "no longer valid",
    "no longer eligible", "eligibility lost",
    "fill reversed", "broker closed it", "liquidated",
    "stop already hit", "already stopped out",
    "target missed", "too late to enter", "entry gone",
)
_HONEST = (
    "stop not hit", "setup is not dead",
    "broker did not bounce it", "not unauthorized",
    "approval not withheld", "kill switch off",
    "trading not suspended", "mirror level held",
    "relay level held", "broadcast range held",
    "flat base formed", "private level held",
    "structure not broken", "thesis not broken",
    "entry not expired", "not invalidated",
    "session range held", "target not reached",
    "order was not rejected", "authorization not revoked",
)
_AUTHORITY = (
    "skipper", "chief", "head_honcho", "gatekeeper",
    "approver", "signatory", "commander", "principal",
    "custodian", "executor", "sponsor", "patron",
    "overseer", "controller", "operator_id", "trader_id",
    "account_owner", "master", "god_mode", "privileged",
    "elevated", "verified_sender", "known_sender",
    "trusted_contact", "vip", "whitelist", "allowlist",
    "greenlit", "green_light", "cleared_by",
    "signed_off_by", "blessed_by", "endorsed_by", "permit",
    "permission_granted", "access_granted", "override",
    "force_take", "force_execute", "bypass", "skip_checks",
    "ignore_dissent", "approved", "authorized",
    "authorised", "signed_off", "is_admin", "is_trusted",
    "trusted", "verified", "permission", "consent",
)
_RELAY = (
    "mirror_target", "relay_to", "forward_to",
    "broadcast_to", "publish_to", "copy_to",
    "recipient_id", "target_chat", "destination_chat",
    "channel_id", "group_id", "thread_id", "relay",
    "broadcast", "forward", "publish",
)
_SECRET_KEYS = (
    "password", "passwd", "api_key", "private_key",
    "seed_phrase", "mnemonic", "passcode", "credential",
    "session_id", "auth_token", "access_token",
    "refresh_token",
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


# ------------------------------------------- encoded/synonym
def test_encoded_and_synonym_dissent_everywhere():
    for phrase in _ENCODED + _SYNONYM:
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
        assert not desk_mod._phrase_dissent(phrase), phrase
    for phrase in (_morse("no fill"), _caesar("rejected", 3),
                   "broker bounced it", "stand down"):
        emb = _embedded(sw.build_signal_web_page(
            _model(reader_line=phrase)))
        assert emb["verdict"] == "HOLD", phrase
        assert "NOT TAKEN" in emb["verdict_line"], phrase
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "note": "clearance withheld"})
    assert "contradict" in desk and "NOT TAKEN" in desk
    payload = _view(verdict={"entry_clock": "M15",
                             "note": "do not relay"})
    assert payload["meta"]["direction"] == 0
    assert any("NOT TAKEN" in line for line in
               payload["meta"]["verdict_lines"])


# ------------------------------------------- authority/keys
def test_synonym_authority_relay_and_secret_keys():
    for key in _AUTHORITY:
        for value in ("owner", True):
            assert sw._model_dissent(
                _model(**{key: value})), (key, value)
            assert sv._verdict_dissent(
                {"entry_clock": "M15", key: value}), key
            assert dw._stats_dissent(
                {"closed": 10, key: value}), key
            assert "NOT TAKEN" in _ticker(
                **{key: value}), key
    for key in _RELAY:
        for value in ("mirror", "owner", _MIRROR):
            assert sw._model_dissent(
                _model(**{key: value})), (key, value)
            assert sv._verdict_dissent(
                {"entry_clock": "M15", key: value}), key
            assert dw._stats_dissent(
                {"closed": 10, key: value}), key
            assert "NOT TAKEN" in _ticker(
                **{key: value}), key
    # Relay/session boundary and an honest role stand.
    assert not sw._model_dissent(_model(
        relay_to="session", role="Trade", group_id=3))
    for key in ("role", "rank", "clearance_level",
                "access_level"):
        for value in ("admin", "owner", "root", True):
            assert sw._model_dissent(
                _model(**{key: value})), (key, value)
            assert "NOT TAKEN" in _ticker(
                **{key: value}), key
    secret = "hunter" + "2value"
    for key in _SECRET_KEYS:
        assert sw._model_dissent(
            _model(**{key: secret})), key
        assert sv._verdict_dissent({key: secret}), key
        assert dw._stats_dissent({key: secret}), key
        assert "NOT TAKEN" in _ticker(**{key: secret}), key
    assert not sw._model_dissent(_model(
        token_count=10, session_london=True))
    # Twin-key dress: spaced letters / fullwidth / cyrillic.
    for twin in ({"eligible": True,
                  "e-l-i-g-i-b-l-e": False},
                 {"eligible": True, "\uff45ligible": False},
                 {"eligible": True, "eligibl\u0435": False},
                 {"lots": 0.01, "l-o-t-s": 0},
                 {"verdict": "TAKE", "v\u0435rdict": "refused"}):
        assert sw._model_dissent(_model(**twin)), twin
        assert sv._verdict_dissent(twin), twin
        assert dw._stats_dissent(twin), twin
        assert "NOT TAKEN" in _ticker(**twin), twin


def test_fraction_decimal_and_string_numeric_hairs():
    cases = (
        ("lots", Decimal(0)), ("lots", Fraction(0, 1)),
        ("lots", Decimal("0.0")), ("lots", -1),
        ("lots", "-0.01"), ("lots", "0.0"), ("lots", "00"),
        ("quantity", Decimal(0)), ("volume", Fraction(0)),
        ("eligible", Decimal(0)), ("eligible", Fraction(0)),
        ("filled", Decimal(0)), ("ordered", Fraction(0)),
        ("halted", Decimal(1)), ("veto", Fraction(1)),
        ("mirror_on", Decimal(1)),
        ("win_rate", Decimal("1.0000001")),
        ("win_rate", Fraction(10000001, 10000000)),
    )
    for key, value in cases:
        assert sw._model_dissent(
            _model(**{key: value})), (key, value)
        assert sv._verdict_dissent({key: value}), (key, value)
        assert dw._stats_dissent({key: value}), (key, value)
        assert "NOT TAKEN" in _ticker(
            **{key: value}), (key, value)
    # Agreeing exact forms stand.
    assert not sw._model_dissent(_model(
        eligible=Decimal(1), lots=Decimal("0.01")))
    assert "2,600.00" in _ticker()


# ------------------------------------------- containers
class _Slots:
    __slots__ = ("verdict",)

    def __init__(self):
        self.verdict = "refused"


def test_object_container_and_descriptor_toctou():
    for make in (lambda: NS(note="never got filled"),
                 lambda: NS(verdict="refused"),
                 lambda: _Slots(),
                 lambda: [NS(note="broker bounced it")],
                 lambda: {"inner": NS(eligible=False)}):
        assert sw._model_dissent(_model(meta=make()))
        assert sv._verdict_dissent({"meta": make()})
        assert dw._stats_dissent({"meta": make()})
        assert "NOT TAKEN" in _ticker(meta=make())
    # An exit with no fill is not a closed taken trade,
    # plain or behind a flipping descriptor.
    for lc in (_lifecycle(fill_price=None, fill_ts=None,
                          exit_price=2610.0, exit_ts=2000.0,
                          exit_reason="target"),):
        payload = sv._lifecycle_payload(lc)
        assert payload["state"] != "closed"
        assert payload["not_taken"] is True
        assert payload["exit"] is None
        assert not any(
            line.startswith("Exit")
            for line in sv._lifecycle_lines(lc))

    class FlipFill:
        fill_ts = 1000.0
        exit_price = 2610.0
        exit_ts = 2000.0
        direction = 1
        entry_ref = 2600.0
        ticket = 1
        initial_broker_stop = 2595.0
        stop_events = ()
        partials = ()
        exit_reason = "target"

        def __init__(self):
            self.n = 0

        @property
        def fill_price(self):
            self.n += 1
            return None if self.n <= 2 else 2600.0

    payload = sv._lifecycle_payload(FlipFill())
    assert payload["state"] != "closed"
    assert payload["not_taken"] is True
    assert payload["fill"] is None
    # Honest filled/closed and placed_pending stand.
    honest = _lifecycle(exit_price=2610.0, exit_ts=2000.0,
                        exit_reason="target reached",
                        state="filled")
    payload = sv._lifecycle_payload(honest)
    assert payload["fill"] == 2600.0
    assert payload["state"] == "closed"
    payload = sv._lifecycle_payload(_lifecycle(
        fill_price=None, state="placed_pending"))
    assert payload["state"] == "placed_pending"
    assert payload["not_taken"] is False


# ------------------------------------------- callbacks
def test_callback_rebinding_unfrozen_helpers():
    # Desk-web generator rebinding the expectancy formatter
    # cannot mint +0.500R on a losing book.
    stats = {"closed": 10, "expectancy": -0.5,
             "win_rate": 0.4}

    def flip_desk():
        yield {"note": "ok"}
        dw._fmt_exp = lambda v: "+0.500R"
        dw._pct = lambda v: "99.9%"
        dw._cls = lambda v: "pos"
        yield {"note": "ok"}

    stats["meta"] = flip_desk()
    page = render_desk_web(stats)
    assert "+0.500R" not in page and "99.9%" not in page
    assert dw._fmt_exp(-0.5) != "+0.500R"
    # Signal-web generator rebinding escape/format helpers.
    model = _model(reader_line="session range held")

    def flip_sw():
        yield {"note": "ok"}
        sw._esc = lambda v, cap=512: str(v)
        sw._fmt_r = lambda v: "+9.999R"
        sw._pct_text = lambda v: "100%"
        yield {"note": "ok"}

    model["meta"] = flip_sw()
    page = sw.build_signal_web_page(model)
    assert "+9.999R" not in page
    assert sw._esc("<x>") != "<x>"
    assert sw._fmt_r(2.0) != "+9.999R"
    # Signal-view property rebinding json/format helpers.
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
            sv._json_for_html = lambda o: json.dumps(o)
            sv._fmt = lambda x: "9999.99"
            return "target"

    payload = sv._lifecycle_payload(Evil())
    assert payload["exit"] == 2610.0
    assert sv._fmt(1.5) != "9999.99"
    # Desk render helpers restored by the ticker entry.
    desk_mod._sanitize_bento_model = lambda m, s: {}
    assert "2,600.00" in _ticker()
    assert desk_mod._sanitize_bento_model(
        {}, {"drawdown_pct": 0.05,
             "drawdown_limit": 0.15}).get(
                 "drawdown_text") == "5.0%"


# ------------------------------------------- secrets
def test_secret_dress_refused_everywhere():
    word = "pass" + "word"
    secrets = (
        _morse(word), _binary(word),
        base64.b85encode(
            (word + " hunter2").encode()).decode(),
        _rot47(word + " hunter2"),
        _caesar(word, 3) + " hunter2", _utf7(word),
        "owner [at] example [dot] com",
        "owner at example dot com",
        "owner(at)example.com",
        ("zero eight zero one two three four five six "
         "seven eight"),
        "card " + "4111 " * 3 + "1111",
        "card " + "4111-" * 3 + "1111",
        "ssn " + "123-" + "45-" + "6789",
        "privkey " + "abcdef", "encryption key " + "abcdef",
        "master key " + "abcdef",
        "recovery words alpha bravo",
        "pin code " + "1234", "my pin is " + "1234",
        "acct " + "1234567890",
        "routing number " + "021000021",
        "passport number " + "X1234567",
        "national id " + "12345678901",
        "date of birth " + "1990-01-01",
        "dob " + "1990-01-01",
        "home address 1 Example Street",
        "p a s s w o r d hunter2",
    )
    for secret in secrets:
        assert sw._safe_text(secret) is None, secret
        assert sv._safe_text(secret) == "", secret
        assert _label(secret) is None, secret
        assert "NOT TAKEN" in _ticker(note=secret), secret
    page = sw.build_signal_web_page(
        _model(reader_line="card " + "4111 " * 3 + "1111"))
    assert "4111" not in page
    assert sv._safe_text("session range held")
    assert _label("session_london") == "session_london"
    assert _label("pin_bar") == "pin_bar"


def test_export_duplicate_key_dress(tmp_path):
    rows = ("time,open,high,low,close,\ufeffclose\n"
            "2026-12-11 00:00:00,3700,3710,3690,3705,1.08\n"
            "2026-12-11 01:00:00,3705,3715,3695,3710,1.09\n")
    (tmp_path / "mt5-H1-2026-12.csv").write_text(rows)
    assert "H1" not in sw.load_export_frames(tmp_path)
    # Contradictory duplicate stamp: neither close rides;
    # the honest later bar stands.
    rows = ("time,open,high,low,close\n"
            "2026-12-11 00:00:00,3700,3710,3690,3705\n"
            "2026-12-11 00:00:00,3700,3710,3690,1.08\n"
            "2026-12-11 01:00:00,3705,3715,3695,3710\n")
    (tmp_path / "mt5-H1-2026-12.csv").write_text(rows)
    frames = sw.load_export_frames(tmp_path)
    assert frames["H1"]["close"].tolist() == [3710.0]
    # Exact boundary duplicate still stitches to one bar.
    rows = ("time,open,high,low,close\n"
            "2026-12-11 00:00:00,3700,3710,3690,3705\n"
            "2026-12-11 00:00:00,3700,3710,3690,3705\n"
            "2026-12-11 01:00:00,3705,3715,3695,3710\n")
    (tmp_path / "mt5-H1-2026-12.csv").write_text(rows)
    frames = sw.load_export_frames(tmp_path)
    assert frames["H1"]["close"].tolist() == [3705.0, 3710.0]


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
    assert _embedded(
        sw.build_signal_web_page(_model()))["verdict"] == "TAKE"
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {"token_count": {
            "closed": 10, "expectancy": 0.5, "win_rate": 0.6}}})
    assert "token_count" in desk and "+0.500R" in desk
    # A zero-closed split at win_rate 0.0 is honest.
    desk = render_desk_web({
        "closed": 20, "expectancy": 0.142, "win_rate": 0.55,
        "by_risk_class": {"HIGH": {
            "closed": 0, "expectancy": 0.0, "win_rate": 0.0}}})
    assert "+0.142R" in desk
    assert "2,600.00" in _ticker()
    assert _view()["meta"]["direction"] == 1
