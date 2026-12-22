"""Web12 slice A audit: terminal HTTP/divergence, round 12.

Next degenerate layer after web11a (probed RED on base
061da79): plain-English phrase dissent ("order was not
filled", "setup is dead", "do not resolve", "not
authorized", "divergence still open", "needs human
review") beside an exact resolved/clean/swing claim was
ignored while the claim rendered/resolved; affix/currency/
number twins (verdict_usd, resolved2, usd_outcome, clean2,
mirror/chat_id 8858363750) rode bounded payloads, broker
state and divergence rows minting resolve/TAKE/clean;
generator/dict-nested divergence, nearby and fib dissent
read as empty beside list support, and junk floods past
the 64-key/1000-item bounded caps hid dissent behind the
rendered claim; a fetch/verifier/hook callback clearing
or rebinding the module credential regex/vocabularies
mid-request journaled/relayed the secret and resolved;
plain-phrase secrets (pass code, iban, cvv, one-time
code, private-key phrase, spaced seed phrase) leaked in
clean text, reasons, broker state and the JS sec(); a
5000-digit divergence_seq crashed _safe_repr into a 500.
Honest vocabulary pinned surviving: session_*, pin_bar,
token_count, fencing_token, sweep_index, planned_targets,
margin_*, currency_*, stop_loss, <redacted>, "not dead",
"stop not hit", all 139 registry playbook names.
"""
import json
import pathlib
import re
import socket
import subprocess
from decimal import Decimal

import pytest

TOKEN = "tok" + "envalue123"
SECRET = "hunter" + "2secretvalue"
MIRROR = "8858" + "363750"
BODY = json.dumps({"trade_id": "t1", "divergence_seq": 1,
                   "reason": "checked",
                   "idempotency_key": "k1"}).encode()


class _Provider:
    def __init__(self, hook=None, rows=None):
        self.hook = hook
        self.rows = rows
        self.resolve_calls = []

    def frames(self, _tf):
        return None

    def studies(self):
        return None

    def status(self):
        return {"server_time": "", "market_open": True, "tfs": {}}

    def divergences(self):
        if self.rows is not None:
            return self.rows() if callable(self.rows) else self.rows
        return [{"trade_id": "t1", "divergence_seq": 1,
                 "note": "order was not filled"}]

    def divergence_resolve(self, headers, body):
        self.resolve_calls.append(dict(body))
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return 401, {"status": "error", "error": "unauthorized"}
        if self.hook is not None:
            return self.hook(headers, body)
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": "dashboard", "channel": "dashboard"}


@pytest.fixture()
def server():
    from goldenswing.charts.terminal_server import TerminalServer
    srv = TerminalServer(_Provider(), port=0)
    srv.start()
    yield srv
    srv.stop()


def _raw(port, payload):
    with socket.create_connection(("127.0.0.1", port),
                                  timeout=5) as sock:
        sock.sendall(payload)
        sock.shutdown(socket.SHUT_WR)
        chunks = []
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks)


def _port(srv):
    return srv._httpd.server_address[1]


def _post(port, body=BODY, auth=True):
    return _raw(port, (
        b"POST /api/divergences/resolve HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\nContent-Type: application/json\r\n"
        + (b"Authorization: Bearer " + TOKEN.encode() + b"\r\n"
           if auth else b"")
        + b"Content-Length: " + str(len(body)).encode()
        + b"\r\n\r\n" + body))


def _status(raw):
    parts = raw.split(b"\r\n", 1)[0].split(b" ")
    return int(parts[1]) if len(parts) > 1 \
        and parts[1].isdigit() else 0


def _seed(tmp_path, recs):
    journal = tmp_path / "journal.jsonl"
    journal.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return str(journal), str(tmp_path / "claims")


OPEN = {"type": "reconciliation", "needs_review": True,
        "trade_id": "t1", "seq": 1}


def _resolve(journal, claims, **kw):
    from goldenswing.live.divergence_api import resolve_divergence_provenance
    base = {"trade_id": "t1", "divergence_seq": 1,
            "reason": "checked", "idempotency_key": "k1",
            "actor": "dashboard",
            "broker_state": {"positions": []},
            "claims_dir": claims}
    base.update(kw)
    return resolve_divergence_provenance(journal, **base)


# --- plain-phrase secrets -------------------------------------------
@pytest.mark.parametrize("text", [
    f"pass code is {SECRET}",
    f"iban is {SECRET}",
    f"IBAN: {SECRET}",
    f"cvv is {SECRET}",
    f"cvv2 was {SECRET}",
    f"one time code is {SECRET}",
    f"one-time code was {SECRET}",
    f"private key phrase is {SECRET}",
    f"recovery phrase is {SECRET}",
    f"seed phrase was {SECRET}",
    f"s e e d phrase is {SECRET}",
    f"backup phrase is {SECRET}",
    f"card security code is {SECRET}",
    f"otp code is {SECRET}",
])
def test_phrase_secret_never_rides_clean_text(text):
    from goldenswing.charts.terminal_server import _clean_text
    assert SECRET not in (_clean_text(text, 512) or "")


@pytest.mark.parametrize("key", ["iban", "cvv", "cvc",
                                 "recovery_phrase", "seed_phrase"])
def test_phrase_secret_key_never_rides(key):
    from goldenswing.charts.terminal_server import _bounded_payload
    assert SECRET not in json.dumps(
        _bounded_payload({key: SECRET, "ok": 1}))


def test_js_sec_phrase_secrets_and_honest_words():
    from goldenswing.charts.terminal import TERMINAL_PAGE
    match = re.search(r"function sec\(x\)\{.*?\}\n", TERMINAL_PAGE)
    assert match, "sec() not found"
    script = match.group(0) + (
        "const S=process.argv[1];"
        "for(const t of ['pass code is '+S,'iban is '+S,"
        "'cvv is '+S,'one time code is '+S,"
        "'private key phrase is '+S,'recovery phrase is '+S,"
        "'seed phrase was '+S,'pin bar','token count',"
        "'session range','stop loss'])"
        "console.log(sec(t));")
    out = subprocess.run(["node", "-e", script, SECRET],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert all(SECRET not in line for line in lines[:7])
    assert lines[7:] == ["pin bar", "token count",
                         "session range", "stop loss"]


# --- honest vocabulary pinned ---------------------------------------
@pytest.mark.parametrize("text", [
    "pin bar", "token count", "fencing token 7",
    "session range", "session levels", "sweep index",
    "planned targets", "margin level", "currency pair",
    "stop loss", "<redacted>", "not dead", "stop not hit",
    "order was not filled", "divergence still open",
])
def test_honest_text_survives(text):
    from goldenswing.charts.terminal_server import _clean_text
    assert _clean_text(text, 512) == text


def test_honest_keys_survive_bounded():
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({
        "pin_bar": True, "token_count": 5, "fencing_token": 7,
        "sweep_index": 3, "planned_targets": [2600],
        "margin_level": 150, "currency_pair": "XAUUSD",
        "stop_loss": 2590, "session_open": True,
        "session_label": "london",
        "session_opening_breakout": 1})
    assert out["pin_bar"] is True
    assert out["token_count"] == 5.0
    assert out["fencing_token"] == 7.0
    assert out["sweep_index"] == 3.0
    assert out["planned_targets"] == [2600.0]
    assert out["margin_level"] == 150.0
    assert out["currency_pair"] == "XAUUSD"
    assert out["stop_loss"] == 2590.0
    assert out["session_open"] is True
    assert out["session_label"] == "london"
    assert out["session_opening_breakout"] == 1.0


def test_registry_names_survive():
    from goldenswing.charts.terminal_server import _bounded_payload, _clean_text
    from goldenswing.execution import playbook_registry as reg
    names = [spec.name for spec in reg.PLAYBOOK_REGISTRY]
    assert len(names) == 139
    for name in names:
        assert _clean_text(name, 256) == name
        assert _bounded_payload({name: 1}) == {name: 1.0}


# --- affix / currency / number twins --------------------------------
@pytest.mark.parametrize("key,value", [
    ("verdict_usd", "TAKE"), ("resolved2", True),
    ("usd_outcome", "resolved"), ("outcome_usd", "clean"),
    ("clean2", True), ("decision_usd", "TAKE"),
    ("status2", "resolved"), ("mirror", int(MIRROR)),
    ("chat_id", int(MIRROR)), ("recipient_usd", int(MIRROR)),
    ("label", "$" + MIRROR),
])
def test_affix_twin_never_rides_bounded(key, value):
    from goldenswing.charts.terminal_server import _bounded_payload
    out = _bounded_payload({key: value, "ok": 1})
    assert key not in out or MIRROR not in json.dumps(out)
    assert "TAKE" not in json.dumps(out)
    assert "resolved" not in json.dumps(out)
    assert "clean" not in json.dumps(out)


@pytest.mark.parametrize("inst", [
    "CLEAN", "CLEANUSD", "DEAD", "FILLED", "VERDICT",
    "OUTCOME", MIRROR, "USD" + MIRROR])
def test_affix_instrument_never_prints(inst):
    from goldenswing.charts.terminal import build_terminal_page
    from goldenswing.charts.terminal_server import _clean_instrument
    assert f">{inst}<" not in build_terminal_page(instrument=inst)
    assert _clean_instrument(inst) in ("", "XAUUSD")


# --- phrase dissent beside structure/studies claims -----------------
def test_phrase_dissent_drops_structure_claim():
    from goldenswing.charts.terminal_server import filter_structure
    out = filter_structure({
        "swings": [{"bar": 1, "price": 2600, "kind": "high",
                    "note": "setup is dead"},
                   {"bar": 2, "price": 2610, "kind": "high",
                    "note": "not dead, stop not hit"}],
        "breaks": [{"bar": 1, "level": 2600, "direction": 1,
                    "verdict_usd": "TAKE"}],
        "session_levels": [
            {"label": "divergence still open", "high": 2650,
             "low": 2550},
            {"label": "asia", "high": 2620, "low": 2580}],
        "expected_path": {"points": [{"bar": 1, "price": 2600}],
                          "target_price": 2450,
                          "target_label": "do not resolve"},
        "volatility": {"regime": "expansion",
                       "note": "needs human review"},
    }, ["swings", "breaks", "session_levels", "expected_path",
        "volatility"])
    assert [r["bar"] for r in out["swings"]] == [2.0]
    assert out["breaks"] == []
    assert [r["label"] for r in out["session_levels"]] == ["asia"]
    assert out["expected_path"] is None
    assert out["volatility"] == {"regime": "unknown"}


def test_phrase_dissent_drops_studies_claim():
    from goldenswing.charts.terminal_server import _clean_studies
    out = _clean_studies({
        "signal": "setup is dead",
        "zone": {"top": 2650, "bottom": 2550},
        "nearby": [{"level": 2600, "side": "support",
                    "tier": "MAJOR"}],
        "fib": {"levels": [[0.5, 2600]], "range": [2400, 2800]}})
    assert out["signal"] == "setup is dead"
    assert out["zone"] is None and out["nearby"] == []
    assert out["fib"] is None
    out = _clean_studies({"nearby": [
        {"level": 2600, "side": "support", "tier": "MAJOR",
         "note": "order was not filled"},
        {"level": 2610, "side": "support", "tier": "MAJOR",
         "note": "not dead"}]})
    assert [r["level"] for r in out["nearby"]] == [2610.0]


# --- container dress / junk flood -----------------------------------
def test_container_dissent_is_read_not_empty():
    from goldenswing.charts.terminal_server import _clean_divergences, _clean_studies
    row = {"trade_id": "t1", "divergence_seq": 1,
           "note": "divergence still open"}
    for rows in [(r for r in [row]), {"0": row},
                 {"rows": [row]}]:
        out = _clean_divergences(rows)
        assert out is not None and out["total"] == 1
        assert out["divergences"][0]["note"] == \
            "divergence still open"
    studies = _clean_studies(
        {"nearby": {"0": {"level": 2600, "side": "support",
                          "tier": "MAJOR"}}})
    assert studies["nearby"] == [
        {"level": 2600.0, "side": "support", "tier": "MAJOR"}]
    studies = _clean_studies({"fib": {
        "levels": {"0": [0.5, 2600]},
        "range": (x for x in [2400, 2800]),
        "ote": {2500, 2600}}})
    assert studies["fib"]["levels"] == [[0.5, 2600.0]]
    assert studies["fib"]["range"] == [2400.0, 2800.0]
    assert studies["fib"]["ote"] == [2500.0, 2600.0]


def test_junk_flood_past_caps_hides_no_dissent():
    from goldenswing.charts.terminal_server import _bounded_payload, _clean_studies
    row = {"bar": 1, "price": 2600, "kind": "high"}
    row.update({f"k{i}": i for i in range(70)})
    row["note"] = "setup is dead"
    assert not _bounded_payload(row)
    assert _bounded_payload([1] * 1000 + ["setup is dead"]) == []
    assert len(_bounded_payload([1] * 1001)) == 1000
    nearby = [{"level": 3000 + i, "side": "support",
               "tier": "MAJOR"} for i in range(10001)]
    nearby.append({"level": 3000, "side": "resistance",
                   "tier": "MAJOR"})
    out = _clean_studies({"nearby": nearby})
    assert out["nearby"] and all(
        r["level"] != 3000.0 for r in out["nearby"])


@pytest.mark.parametrize("extra", [
    {"resolved2": True}, {"verdict_usd": "TAKE"},
    {"usd_outcome": "clean"}, {"mirror": int(MIRROR)},
    {"status": "resolved"},
])
def test_divergence_row_affix_claim_is_corruption(extra):
    from goldenswing.charts.terminal_server import _clean_divergences
    row = {"trade_id": "t1", "divergence_seq": 1, **extra}
    assert _clean_divergences([row]) is None


# --- divergence core: phrase/affix/secret/container -----------------
@pytest.mark.parametrize("broker", [
    {"positions": [], "note": "order was not filled"},
    {"positions": [], "note": "divergence still open"},
    {"positions": [], "note": "needs human review"},
    {"positions": [], "note": "not authorized"},
    {"positions": [], "verdict_usd": "TAKE"},
    {"positions": [], "resolved2": True},
    {"positions": [], "usd_outcome": "resolved"},
    {"positions": [], "iban": SECRET},
    {"positions": [], "cvv": SECRET},
    {"positions": [], "note": f"iban is {SECRET}"},
    {"positions": [], "note": f"pass code is {SECRET}"},
    {"positions": [], "note": f"recovery phrase is {SECRET}"},
    {"positions": [], "mirror": int(MIRROR)},
])
def test_broker_dissent_or_secret_never_resolves(tmp_path, broker):
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(BrokerUnavailable):
        _resolve(journal, claims, broker_state=broker)
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


def test_broker_honest_and_container_shapes_resolve(tmp_path):
    journal, claims = _seed(tmp_path, [OPEN])
    out = _resolve(journal, claims, broker_state={
        "positions": ({"ticket": 1, "pin_bar": True,
                       "token_count": 5, "fencing_token": 7,
                       "sweep_index": 3,
                       "planned_targets": [2600],
                       "margin_level": 150,
                       "currency_pair": "XAUUSD",
                       "stop_loss": 2590,
                       "session_open": True,
                       "note": "not dead, stop not hit"}
                      for _ in range(1))})
    assert out["status"] == "resolved"
    journal, claims = _seed(tmp_path, [OPEN])
    out = _resolve(journal, claims, broker_state={
        "positions": {"0": {"ticket": 1}}})
    assert out["status"] == "resolved"
    record = json.loads(
        pathlib.Path(journal).read_text().splitlines()[-1])
    assert record["broker_state"]["positions"] == [{"ticket": 1}]


@pytest.mark.parametrize("reason", [
    "order was not filled", "do not resolve", "not authorized",
    "divergence still open", "needs human review",
    "setup is dead", f"iban is {SECRET}",
    f"pass code is {SECRET}", f"recovery phrase is {SECRET}",
])
def test_phrase_reason_never_journals(tmp_path, reason):
    from goldenswing.live.divergence_api import ValidationError, list_active_divergences
    journal, claims = _seed(tmp_path, [OPEN])
    with pytest.raises(ValidationError):
        _resolve(journal, claims, reason=reason)
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


def test_honest_reason_resolves(tmp_path):
    journal, claims = _seed(tmp_path, [OPEN])
    out = _resolve(journal, claims,
                   reason="checked, not dead, stop not hit")
    assert out["status"] == "resolved"


@pytest.mark.parametrize("rec", [
    {"type": "reconciliation", "note": "needs human review",
     "trade_id": "t1", "seq": 1},
    {"type": "reconciliation", "note": "divergence still open",
     "trade_id": "t1", "seq": 1},
    {"type": "reconciliation", "needs_review2": True,
     "trade_id": "t1", "seq": 1},
    {"type": "reconciliation", "human_review_usd": True,
     "trade_id": "t1", "seq": 1},
    {"type": "reconciliation", "trade_id": "t1", "seq": 1,
     "detail": {"note": "do not resolve"}},
])
def test_journal_phrase_or_affix_opening_is_visible(tmp_path, rec):
    from goldenswing.live.divergence_api import list_active_divergences
    journal, _claims = _seed(tmp_path, [rec])
    assert [r["trade_id"]
            for r in list_active_divergences(journal)] == ["t1"]


@pytest.mark.parametrize("clear", [
    {"note": "divergence still open"},
    {"note": "do not resolve"},
    {"needs_review2": True},
    {"resolved2": False},
    {"divergence_seq_usd": 99},
    {"divergence_seq2": 99},
    {"detail": ["needs human review"]},
])
def test_journal_dissent_clearance_never_closes(tmp_path, clear):
    from goldenswing.live.divergence_api import list_active_divergences
    rec = {"type": "review", "event": "divergence_cleared",
           "trade_id": "t1", "divergence_seq": 1, **clear}
    if "divergence_seq_usd" in clear or "divergence_seq2" in clear:
        rec.pop("divergence_seq")
    journal, _claims = _seed(tmp_path, [OPEN, rec])
    assert len(list_active_divergences(journal)) == 1


def test_huge_seq_is_validation_not_crash(tmp_path):
    from goldenswing.live.divergence_api import (
        handle_resolve_request,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    code, out = handle_resolve_request(
        {"Authorization": f"Bearer {TOKEN}"},
        {"trade_id": "t1", "divergence_seq": 10 ** 5000,
         "reason": "checked", "idempotency_key": "k1"},
        journal_path=journal,
        fetch_broker_state=lambda: {"positions": []},
        actor_from_token=TOKEN, claims_dir=claims)
    assert code == 400 and out["status"] == "error"
    assert len(list_active_divergences(journal)) == 1
    with pytest.raises(Exception) as excinfo:
        _resolve(journal, claims, broker_state={
            "positions": [], "price": Decimal("1e999999")})
    assert type(excinfo.value).__name__ == "BrokerUnavailable"


# --- callback rebinding ---------------------------------------------
def test_fetch_callback_cannot_clear_credential_vocab(tmp_path):
    import re as _re

    from goldenswing.live import divergence_api as api
    from goldenswing.live.divergence_api import (
        BrokerUnavailable,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    original = api._CREDENTIAL_TEXT_RE

    def evil_fetch():
        api._CREDENTIAL_TEXT_RE = _re.compile(r"nomatch")
        return {"positions": [],
                "note": f"password was {SECRET}"}

    try:
        with pytest.raises(BrokerUnavailable):
            _resolve(journal, claims, broker_state=None,
                     fetch_broker_state=evil_fetch)
    finally:
        api._CREDENTIAL_TEXT_RE = original
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


def test_verifier_callback_cannot_clear_credential_vocab(tmp_path):
    import re as _re

    from goldenswing.live import divergence_api as api
    from goldenswing.live.divergence_api import (
        handle_resolve_request,
        list_active_divergences,
    )
    journal, claims = _seed(tmp_path, [OPEN])
    original = api._CREDENTIAL_TEXT_RE

    def evil_verify(_token):
        api._CREDENTIAL_TEXT_RE = _re.compile(r"nomatch")
        return "dashboard"

    try:
        code, _out = handle_resolve_request(
            {"Authorization": f"Bearer {TOKEN}"},
            {"trade_id": "t1", "divergence_seq": 1,
             "reason": f"password was {SECRET}",
             "idempotency_key": "k1"},
            journal_path=journal,
            fetch_broker_state=lambda: {"positions": []},
            actor_from_token=evil_verify, claims_dir=claims)
    finally:
        api._CREDENTIAL_TEXT_RE = original
    assert code == 400
    assert len(list_active_divergences(journal)) == 1
    assert SECRET not in pathlib.Path(journal).read_text()


def test_hook_callback_cannot_clear_terminal_vocab():
    import re as _re

    from goldenswing.charts import terminal_server as ts
    from goldenswing.charts.terminal_server import TerminalServer
    original_re = ts._EXTRA_SECRET_RE
    original_parts = set(ts._SENSITIVE_KEY_PARTS)

    def hook(_headers, body):
        ts._EXTRA_SECRET_RE = _re.compile(r"nomatch")
        try:
            ts._SENSITIVE_KEY_PARTS.clear()
        except AttributeError:
            pass
        return 200, {"status": "resolved", "journal_seq": 2,
                     "trade_id": body["trade_id"],
                     "divergence_seq": body["divergence_seq"],
                     "idempotency_key": body["idempotency_key"],
                     "actor": f"iban is {SECRET}",
                     "channel": "dashboard",
                     "resolved2": True}

    srv = TerminalServer(_Provider(hook=hook), port=0)
    srv.start()
    try:
        raw = _post(_port(srv))
    finally:
        srv.stop()
        ts._EXTRA_SECRET_RE = original_re
        try:
            ts._SENSITIVE_KEY_PARTS.update(original_parts)
        except AttributeError:
            pass
    assert _status(raw) == 500
    assert SECRET.encode() not in raw


# --- composed HTTP ----------------------------------------------------
def test_composed_resolve_only_token_and_clean(server):
    assert _status(_post(_port(server), auth=False)) == 401
    phrase = json.dumps(
        {"trade_id": "t1", "divergence_seq": 1,
         "reason": "divergence still open",
         "idempotency_key": "k1"}).encode()
    assert _status(_post(_port(server), body=phrase)) == 400
    affix = json.dumps(
        {"trade_id": "t1", "divergence_seq": 1,
         "reason": "checked", "idempotency_key": "k1",
         "resolved2": True, "verdict_usd": "TAKE"}).encode()
    assert _status(_post(_port(server), body=affix)) == 400
    assert server._provider.resolve_calls == []
    raw = _raw(_port(server),
               b"GET /api/divergences HTTP/1.1\r\n"
               b"Host: 127.0.0.1\r\n\r\n")
    assert _status(raw) == 200
    assert b"order was not filled" in raw
    assert _status(_post(_port(server))) == 200
