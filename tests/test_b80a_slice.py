"""Battery80 slice A regressions: the round12 plain-phrase
scan ate its own verb as the value (so a cleaned
"password is <redacted>" still refused the purge save and
the real secret stayed on disk), the alert redactor ate a
secret filename's extension as a value (erasing the label
the mirror/bundle filename judges read), and honest-ident
masking hid split labels (pass_word) and provider tokens
(ghp_<value>) from the chart/web free-text scan."""
from goldenswing.alerts import telegram as tg
from goldenswing.alerts.model import redact_alert_secrets
from goldenswing.charts import desk_web as dw
from goldenswing.charts import signal_view as sv
from goldenswing.charts import signal_web as sw
from goldenswing.state_io import secret_bearing

SECRET = "".join(  # noqa: FLY002 - runtime-assembled fixture
    ["xK9", "fQ2", "mZ7", "pL4", "wR8", "tY3", "nB6"])
PROVIDER = "_".join(["ghp", "hunter2hunter2"])  # noqa: FLY002


def test_phrase_placeholder_survives_real_value_refuses():
    for text in ("password is <redacted>",
                 "password is: <redacted>",
                 "passcode is <redacted>",
                 "cvv is <redacted>", "iban is <redacted>",
                 "password is"):
        assert not secret_bearing(text), text
        assert not secret_bearing({"halt_reason": text}), text
    for text in (f"password is {SECRET}",
                 f"password is: {SECRET}",
                 f"passcode is {SECRET}", "cvv is 123"):
        assert secret_bearing(text), text


def test_secret_filename_label_survives_for_judges():
    for name in ("passphrase.png", "seedphrase.png",
                 "cvv.txt", "iban.txt", "mnemonic.txt",
                 "otp.txt", "seed_phrase.png"):
        # The name itself is not redacted away...
        assert redact_alert_secrets(name) == name, name
        # ...so the filename judge still blocks the mirror.
        assert tg._mirror_blocked_filename(name), name
    # A real value component still redacts whole.
    assert redact_alert_secrets("passcode-hunter2") \
        == "<redacted>"
    assert redact_alert_secrets("passphrase hunter2x") \
        == "passphrase <redacted>"
    assert not tg._mirror_blocked_filename("chart.png")


def test_split_label_and_provider_token_never_ride():
    for junk in ("pass_word abc12345", "pass_code abc12345",
                 PROVIDER):
        assert sv._safe_text(junk) == "", junk
        assert sw._safe_text(junk) is None, junk
        assert dw._label(junk) is None, junk
    # Honest pinned/registry identifiers still ride.
    for ok in ("token_count 5", "fencing_token 3",
               "pin_bar formed", "session_london levels",
               "sweep_index 2", "planned_targets 3",
               "live_band retest held"):
        assert sv._safe_text(ok) == ok, ok
        assert sw._safe_text(ok) == ok, ok
