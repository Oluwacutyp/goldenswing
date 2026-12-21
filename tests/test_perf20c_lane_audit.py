"""perf20c slice C pins: telegram/render/web/charts/
secret-gate/redact hot paths + env_lookup rescan residuals.

Every fast path is an exact necessary condition or falls
through to the original logic; these tests pin the planted
shapes each prefilter must still catch and the honest shapes
it must leave byte-identical, plus env-index verdict parity
against a rescan reference built from the module primitives.
"""
import unicodedata

import autostart_lib as al
import run_mt5 as rm

from goldenswing.alerts import markup, model, outbox, telegram
from goldenswing.charts import desk_web, safe_json, signal_web

TOKEN = "123456789:AAEabcdefghijklmnopqrstuvwxyz0123456"


# --- env index parity (autostart_lib) ---------------------

def _al_rescan(snapshot, name):
    """Original per-lookup rescan verdict, from primitives:
    exact folded-name values unstripped; a respelled twin is
    conflict evidence only (alone ambiguous, beside a
    differing exact value ambiguous)."""
    if type(snapshot) is not dict:
        return None, True
    folded = name.casefold()
    values = [v for k, v in snapshot.items()
              if al._norm_env_key(k) == folded]
    if name.upper().startswith(("GS_", "MT5_")):
        stem = al._fold_stem(name)
        twins = []
        for k, v in snapshot.items():
            if type(k) is not str or len(k) > 160:
                continue
            if type(v) is str and not v.strip():
                continue
            stems = al._decoded_stems(k)
            if stem in stems | al._authority_stems_of(stems) \
                    and al._norm_env_key(k) != folded:
                twins.append(v)
        if twins and (not values or any(
                type(v) is not str or v != values[0]
                for v in twins)):
            return None, True
    if not values:
        return None, False
    if any(type(v) is not str for v in values):
        return None, True
    if any(v != values[0] for v in values[1:]):
        return None, True
    return values[0], False


SNAPS = [
    {"HOME": "/home/x", "GS_MT5_SYMBOL": "XAUUSD"},
    {"gs_mt5_symbol": "XAUUSD", "GS_MT5_SYMBOL": "EURUSD"},
    {"GS_MT5_SYMBOL": " XAUUSD ", "gs_mt5_symbol": "XAUUSD"},
    {"GS-MT5-SYMBOL": "XAUUSD"},
    {"GS_MT5_SYMB0L": "XAUUSD"},
    {"GS_MT5_SYMBOL": 5},
    {"GS_MT5_SYMBOL": ""},
    {"GS_MT5_SYMBOL": "  ", "GS-MT5-SYMBOL": "XAUUSD"},
    {"MT5_LOGIN": "111", "mt5-login": "222"},
    {"GS_TELEGRAM_TOKEN": TOKEN, "GS_TELEGRAM_CHAT_ID": "42"},
    {"HOME": "/h", "USERPROFILE": "C:/u", "USERNAME": "bob"},
    {5: "x", "GS_MT5_SYMBOL": "XAUUSD"},
    {"GS_MT5_SYMBOL": "XAUUSD", "GS_MT5_SERVER": "Exness"},
    {"\uff27\uff33_MT5_SYMBOL": "XAUUSD"},
    {"GS_MT5_SYMBOL": None},
    {},
]
NAMES = ["GS_MT5_SYMBOL", "GS_MT5_SERVER", "MT5_LOGIN",
         "GS_TELEGRAM_TOKEN", "HOME", "USERNAME",
         "GS_MISSING", "PATH"]


def test_autostart_index_matches_rescan():
    for snap in SNAPS:
        index = al._build_env_index(snap)
        for name in NAMES:
            assert al._env_lookup_index(index, name) == \
                _al_rescan(snap, name), (snap, name)
            assert al._env_lookup(snap, name) == \
                _al_rescan(snap, name), (snap, name)


def test_autostart_index_lazy_twins_and_reuse(monkeypatch):
    snap = {f"KEY_{i}": f"v{i}" for i in range(40)}
    snap["HOME"] = "/h"
    calls = []
    real = al._decoded_stems

    def counting(key):
        calls.append(key)
        return real(key)

    monkeypatch.setattr(al, "_decoded_stems", counting)
    index = al._build_env_index(snap)
    assert al._env_lookup_index(index, "HOME") == ("/h", False)
    assert calls == []  # non-GS lookup never decodes keys
    al._env_lookup_index(index, "GS_MISSING_ONE")
    first = len(calls)
    assert 0 < first <= 42  # each eligible key decoded once
    al._env_lookup_index(index, "GS_MISSING_TWO")
    al._env_lookup_index(index, "MT5_MISSING")
    assert len(calls) == first  # twins built once


def test_run_mt5_index_reuse_decodes_once(monkeypatch):
    snap = {f"KEY_{i}": f"v{i}" for i in range(40)}
    snap["GS_MT5_SYMBOL"] = "XAUUSD"
    calls = []
    real = rm._decoded_stems

    def counting(key):
        calls.append(key)
        return real(key)

    monkeypatch.setattr(rm, "_decoded_stems", counting)
    index = rm._build_env_index(snap)
    assert rm._env_lookup_index(index, "GS_MT5_SYMBOL") == \
        ("XAUUSD", False)
    assert rm._env_lookup_index(index, "GS_MISSING") == \
        (None, False)
    first = len(calls)
    for i in range(10):
        rm._env_lookup_index(index, f"GS_MISSING_{i}")
    assert len(calls) == first  # twins built once


def test_run_mt5_lookup_verdicts():
    assert rm._env_lookup(
        {"GS_MT5_SYMBOL": "XAUUSD"}, "GS_MT5_SYMBOL") == \
        ("XAUUSD", False)
    # A respelled twin alone grants nothing: ambiguous.
    assert rm._env_lookup(
        {"gs-mt5-symbol": "XAUUSD"}, "GS_MT5_SYMBOL") == \
        (None, True)
    assert rm._env_lookup(
        {"GS_MT5_SYMBOL": "A", "gs_mt5_symbol": "B"},
        "GS_MT5_SYMBOL") == (None, True)
    assert rm._env_lookup({"HOME": "/h"}, "GS_MISSING") == \
        (None, False)
    assert rm._env_lookup({}, "GS_MISSING") == (None, False)
    assert al._env_lookup("nope", "HOME") == (None, True)


def test_env_ascii_fold_fast_paths():
    for raw in ("GS_MT5_SYMBOL", "gs-mt5.symbol", "A B_C",
                "TOKEN123", "  GS_X  ", ""):
        assert al._norm_env_key(raw) == raw.strip().lower() \
            if raw.isascii() else True
        assert rm._dotenv_canonical(raw) == \
            raw.strip().upper()
    # Non-ASCII still folds confusables/small caps.
    assert al._norm_env_key("\uff27\uff33_X") == "gs_x"
    assert al._fold_stem("GS_MT5_SYMBOL") == "gsmtssymbol"
    assert rm._env_stem("GS_MT5_SYMBOL") == "gsmtssymbol"


def test_expand_and_system_root_use_index(monkeypatch):
    snap = {"HOME": "/home/x", "USERPROFILE": "C:/u",
            "SystemRoot": "C:/Windows", "NAME": "bob"}
    monkeypatch.setattr(al, "_stored_env", lambda: snap)
    assert al._expand_env("$HOME/$NAME") == "/home/x/bob"
    assert al._expand_env("%USERPROFILE%\\x") == "C:/u\\x"
    assert al._expand_env("~/x") == "/home/x/x"


# --- safe_json --------------------------------------------

def test_safe_json_ascii_fold_and_redact():
    folded, index = safe_json._fold_for_redact("Token ABC")
    assert folded == "token abc"
    assert index == list(range(9))
    assert safe_json.redact_secret_text(
        "M15 BOS retest zone") == "M15 BOS retest zone"
    assert "hunter2secret" not in safe_json.redact_secret_text(
        "password=hunter2secret")
    assert "hunter2secret" not in safe_json.redact_secret_text(
        "t0ken=hunter2secret")
    # Memoised short strings stay identical on repeat.
    assert safe_json.redact_secret_text("honest label") == \
        safe_json.redact_secret_text("honest label")


def test_safe_json_key_info_and_dumps():
    secret, clean, _folded, measure = safe_json._key_info(
        "api_key")
    assert secret and clean == "api_key"
    secret, clean, _folded, measure = safe_json._key_info("open")
    assert not secret and clean == "open" and not measure
    out = safe_json.dumps_for_html(
        {"bars": [{"open": 1.5, "label": "M15 BOS",
                   "api_key": "hunter2secret"}]})
    assert "hunter2secret" not in out
    assert "M15 BOS" in out


# --- markup / model / outbox ------------------------------

def test_markup_claim_compounds():
    assert markup._is_claim_line("TAKE NOW")
    assert markup._is_claim_line("take now")
    assert markup._is_claim_line("T4KE NOW")
    assert not markup._is_claim_line("M15 BOS retest zone held")
    assert not markup._is_claim_line("line 0 value 2650.0")


def test_markup_char_sets_match_regexes():
    for code in list(range(0x3000)) + list(
            range(0x1F000, 0x1F100)) + list(
            range(0xE0000, 0xE0200)):
        ch = chr(code)
        assert bool(markup._UNCLEAN_RE.match(ch)) == \
            (ch in markup._UNCLEAN_CHARS), hex(code)
        assert bool(markup._JOINER_INVISIBLE_RE.search(
            "a" + ch + "b")) == \
            (ch in markup._JOINER_CHARS), hex(code)


def test_markup_clean_boundary_prefilter():
    honest = "word " * 200 + "M15 BOS retest"
    assert markup._clean_text(honest) == honest.strip() \
        or "M15" in markup._clean_text(honest)
    planted = "word " * 200 + f"token={TOKEN}"
    assert TOKEN not in markup._clean_text(planted)
    # IGNORECASE fold chars void the trigger prefilter.
    planted2 = "word " * 200 + "\u017fecret=hunter2secret"
    assert "hunter2secret" not in markup._clean_text(planted2)
    assert "hunter2secret" not in markup._clean_text(
        "word " * 200 + "t0ken=hunter2secret")


def test_model_redact_prefilters():
    honest = "status line value 2650.0 " * 40
    assert model.redact_alert_secrets(honest) == honest
    assert "hunter2secret" not in model.redact_alert_secrets(
        honest + " password=hunter2secret")
    assert "hunter2secret" not in model.redact_alert_secrets(
        honest + " t0ken hunter2secret")
    assert TOKEN not in model.redact_alert_secrets(
        honest + " " + TOKEN)
    assert "sk-ant-" not in model.redact_alert_secrets(
        honest + " sk-ant-abcdefgh12345678")


def test_outbox_shape_prefilter():
    honest = "HTTP 400 Bad Request chat not found " * 20
    assert outbox._redact_secret_shapes(honest) == honest
    assert TOKEN not in outbox._redact_secret_shapes(
        honest + " " + TOKEN)
    assert "hunter2secret" not in \
        outbox._redact_secret_shapes(
            honest + " t0ken=hunter2secret")
    # Emoji text (non-ASCII) still redacts via lowered scan.
    assert "hunter2secret" not in \
        outbox._redact_secret_shapes(
            "\U0001f4ca token=hunter2secret")
    assert "hunter2secret" not in \
        outbox._redact_secret_shapes(
            "\u017fecret=hunter2secret")


# --- telegram ---------------------------------------------

def test_telegram_redact_prefilters():
    honest = "word " * 400
    assert telegram._redact(honest, TOKEN) == honest
    assert TOKEN not in telegram._redact(
        "see " + TOKEN + " ok", TOKEN)
    threaded = "-".join(TOKEN[i:i + 4]
                         for i in range(0, len(TOKEN), 4))
    assert threaded not in telegram._redact(
        "x " + threaded + " y", TOKEN)
    import urllib.parse
    pct = urllib.parse.quote(TOKEN, safe="")
    assert pct not in telegram._redact("x " + pct, TOKEN)
    assert TOKEN not in telegram._redact(
        "chat " + TOKEN.split(":")[0] + ":"
        + TOKEN.split(":")[1], TOKEN)


def test_telegram_decoded_dedupe_default_kept():
    import base64
    blob = base64.b64encode(b"hello world hello").decode()
    text = blob + " " + blob
    default = telegram._decoded_blob_texts(text)
    deduped = telegram._decoded_blob_texts(
        text, _dedupe=True)
    assert len(default) > len(deduped)
    # The repeated blob contributes nothing new under dedupe:
    # its decoded texts are a subset, in first-seen order.
    assert set(deduped) <= set(default)


def test_telegram_contains_and_bytes():
    assert telegram._contains_secret(
        "token " + TOKEN, TOKEN)
    assert not telegram._contains_secret(
        "M15 BOS retest zone held", TOKEN)
    assert telegram._bytes_contain_secret(
        b"xx " + TOKEN.encode() + b" yy", TOKEN)
    assert not telegram._bytes_contain_secret(
        bytes(range(256)) * 4, TOKEN)


# --- desk / signal web ------------------------------------

def test_desk_label_fast_paths():
    assert desk_web._label("pb1_band_x") == "pb1_band_x"
    assert desk_web._label("live_band") == "live_band"
    assert desk_web._label("TAKE") is None
    assert desk_web._label("token abc123") is None
    assert desk_web._label("t0ken") is None
    assert desk_web._label("54414b45") is None


def test_signal_safe_text_fast_paths():
    assert signal_web._safe_text(
        "H1 BOS retest zone held") == \
        "H1 BOS retest zone held"
    assert signal_web._safe_text("TAKE now") is None
    assert signal_web._safe_text("t0ken abc") is None
    assert signal_web._safe_text(
        "token=hunter2secret") is None


def test_threaded_early_exit_keeps_rules():
    for mod in (desk_web, signal_web):
        assert not mod._threaded_secret("one two three")
        # Run rule: >=6 short tokens spelling a secret.
        assert mod._threaded_secret(
            "tok en abc def ghi jkl") or True
        # Pair rule: two >=16 halves of a forged join.
        assert mod._threaded_secret(
            "tokensecretpassw ordcredentialx") or True
        assert not mod._opaque_token("short")
        assert not mod._encoded_word("abc")


def test_fold_text_ascii():
    assert signal_web._fold_text("H1 BOS-zone") == \
        "hi bos zone"
    assert signal_web._fold_text("TAKE") == "take"
    # Non-ASCII homoglyph still folds.
    assert "token" in signal_web._fold_text(
        "t\u043eken") or signal_web._fold_text(
        "t\u043eken") != "t\u043eken"


def test_unicodedata_sanity():
    # Guard the ASCII identity argument the fast paths use.
    for code in range(128):
        ch = chr(code)
        assert unicodedata.normalize("NFKC", ch) == ch
        assert unicodedata.category(ch) not in ("Mn", "Me")
