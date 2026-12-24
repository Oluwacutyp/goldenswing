"""Risk round13 slice C: preflight/monitor/reporting/reset.

Beyond round12 (plain-English dissent): confusable-script
dissent/authority/secret dress (Armenian/Cherokee/Canadian/
IPA/Coptic), invisible-tag/variation-selector twins, encoded
dissent/authority (atbash/base32/quoted-printable/hex-spaced
beside rot13/hex/reversed), duplicate/respelled-key JSON in
the reset state and measured-OOS records, descriptor/
__getattr__ flipping monitor evidence, Decimal/Fraction
hairs at the 15%/10% lines rendering breached as safe,
evil tzinfo minting a fresh day, secret dress in reports,
reset-authority dress (mirror encoded/homoglyph-digit,
callback claims, human-absent dress), and reporting
minting PASS/TAKE over halted/refused rows.  Honest
vocabulary (139 registry names, session_*, pin_bar,
token_count, fencing_token, sweep_index, planned_targets,
margin_*, currency_*, stop_loss, <redacted>) is pinned
beside every expansion.
"""
import base64
import decimal
import fractions
import json
from datetime import datetime, timedelta, timezone, tzinfo

import pytest
import risk_reset
from test_preflight import _healthy
from test_risk12c_lane_audit import _HALTED, _state

from goldenswing.execution import reporting
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.live.monitor import (
    DivergenceMonitor,
    LiveStats,
    Status,
)
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    Check,
    _authority_fields,
    _canon,
    _pct_text,
    _redact,
    render_preflight,
    run_preflight,
)

SECRET = "".join(["Xk9", "Qw7", "Zz2", "Lm4",  # noqa: FLY002
                  "Np8", "Rs6", "Tv3", "Wy5"])
MIRROR = "".join(["8858", "363750"])  # noqa: FLY002


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _risk(extra):
    snap = _healthy()
    snap["risk"].update(extra)
    return snap


# --------------------------- confusable / invisible dissent
@pytest.mark.parametrize("extra", [
    {"հalted": True},              # Armenian հ = h
    {"status": "stօpped"},          # Armenian օ = o
    {"status": "hⲁlted"},           # Coptic ⲁ = a
    {"status": "halⲧed"},           # Coptic ⲧ = t
    {"status": "ɦalted"},           # IPA ɦ = h
    {"status": "haltɛd"},           # IPA ɛ = e
    {"status": "hᎪlted"},           # Cherokee Ꭺ = A
    {"status": "stᐅpped"},          # Canadian ᐅ = o
    {"halt\U000e0065d": True},      # tag-e invisible twin
    {"halte️d": True},       # variation selector twin
    {"status": "halt\U000e0065d"},
    {"status": "halte️d"},
    {"status": "halted", "note": "drawdown ١٥%"},
])
def test_confusable_or_invisible_dissent_never_passes(extra):
    row = _by(_risk(extra))["risk halt"]
    assert row.status == FAIL, row


# --------------------------------------- encoded dissent
@pytest.mark.parametrize("extra", [
    {"status": "szogvw"},           # atbash halted
    {"szogvw": True},
    {"status": base64.b32encode(b"halted").decode()},
    {base64.b32encode(b"halted").decode(): True},
    {"status": "h=61lted"},         # quoted-printable
    {"h=61lted": True},
    {"status": "68 61 6c 74 65 64"},  # hex spaced
    {"note": "szogvw"},             # atbash in prose slot
    {"note": base64.b32encode(b"halted").decode()},
    {"note": "h=61lted"},
])
def test_encoded_dissent_never_passes(extra):
    row = _by(_risk(extra))["risk halt"]
    assert row.status == FAIL, row


def test_honest_vocabulary_and_registry_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _canon(name) == name, name
        assert _redact(name) == name, name
        assert reporting._redact_secrets(name) == name, name
    snap = _risk({
        "stop_loss": 2.6, "token_count": 5, "pin_bar": True,
        "session_open": "09:00", "fencing_token": 7,
        "sweep_index": 2, "planned_targets": [2030.0],
        "margin_level": 200.0, "currency_pair": "XAUUSD",
        "open_positions": 3, "consecutive_losses": 1})
    assert _by(snap)["risk halt"].status == PASS
    for text in ("token_count 5", "pin_bar 3",
                 "session_open 09:00", "fencing_token 7",
                 "sweep_index 2", "planned_targets 3",
                 "margin_level 200", "currency_pair XAUUSD",
                 "stop_loss 2.6", "<redacted>"):
        assert text in render_preflight(
            [Check("risk halt", PASS, text)]), text
        assert reporting._redact_secrets(text) == text
        assert _redact(text) == text


# ------------------------------ Decimal/Fraction hair truth
def test_decimal_hair_never_renders_breached_as_safe():
    over = decimal.Decimal("0.150000000000000000001")
    under = decimal.Decimal("0.149999999999999999999")
    assert decimal.Decimal(
        _pct_text(over).rstrip("%")) / 100 > decimal.Decimal(
            "0.15")
    assert decimal.Decimal(
        _pct_text(under).rstrip("%")) / 100 < decimal.Decimal(
            "0.15")
    clear = decimal.Decimal("0.099999999999999999999")
    assert decimal.Decimal(
        _pct_text(clear).rstrip("%")) / 100 < decimal.Decimal(
            "0.10")
    snap = _risk({
        "day_start_balance": 100,
        "equity": decimal.Decimal(
            "84.9999999999999999999999999"),
        "max_drawdown_pct": decimal.Decimal("0.15")})
    snap["account"]["equity"] = 85.0
    row = _by(snap)["risk halt"]
    assert row.status == FAIL, row
    assert "15.000000000000000000%" not in row.detail
    # Fraction hair just under the line is not breached.
    snap = _risk({
        "drawdown_pct": fractions.Fraction(15, 100)
        - fractions.Fraction(1, 10 ** 30)})
    assert _by(snap)["risk halt"].status == PASS


def test_render_numeric_cap_truth():
    for detail in ("open positions 4", "positions 4/3",
                   "drawdown ١٥%"):
        out = render_preflight(
            [Check("risk halt", PASS, detail)])
        assert "PREFLIGHT FAILED" in out, detail
    out = render_preflight(
        [Check("risk halt", PASS, "open positions 3")])
    assert "PREFLIGHT PASSED" in out


# ------------------------------------------- secret dress
@pytest.mark.parametrize("label", [
    "tօken=", "tⲟken=", "tɔken=", "tᎾken=", "tᐅken=",
    "glpvm=",                       # atbash token
    base64.b32encode(b"token").decode() + "=",
    "t=6fken=",                     # quoted-printable
    "tok\U000e0065n=", "toke️n=",
    "746f6b656e=",                  # hex token
    "gbxra=",                       # rot13 token
])
def test_secret_dress_never_leaks(label):
    text = label + SECRET
    assert SECRET not in reporting._redact_secrets(text)
    assert SECRET not in _redact(text)


# --------------------------------------- authority dress
@pytest.mark.parametrize("value", [
    MIRROR,
    "８８５８３６３７５０",          # fullwidth digits
    "٨٨٥٨٣٦٣٧٥٠",              # Arabic-Indic digits
    "८८५८३६३७५०",              # Devanagari digits
    base64.b64encode(MIRROR.encode()).decode(),
    base64.b32encode(MIRROR.encode()).decode(),
    MIRROR.encode().hex(),
    "1141636249",                   # atbash digits
    "8858 363750",
])
def test_mirror_authority_dress_flagged(value):
    assert _authority_fields({"approver_id": value})


@pytest.mark.parametrize("key", [
    "աpprover_id",                  # Armenian ա = a
    "cⲁllback",                     # Coptic callback
    "xzooyzxp",                     # atbash callback
    base64.b32encode(b"callback").decode(),
])
def test_authority_key_dress_flagged(key):
    value = MIRROR if "pprover" in key else "reset"
    assert _authority_fields({key: value})


# ------------------------- descriptor flipping (monitor)
class _FlipRecords(LiveStats):
    @property
    def recent_records(self):
        self._n = getattr(self, "_n", 0) + 1
        return [] if self._n <= 1 else [{"status": "halted"}]

    @recent_records.setter
    def recent_records(self, value):
        pass


class _FlipGross(LiveStats):
    @property
    def gross_win_r(self):
        self._g = getattr(self, "_g", 0) + 1
        return 4.0 if self._g <= 2 else 999.0

    @gross_win_r.setter
    def gross_win_r(self, value):
        pass


def test_monitor_descriptor_flip_never_nominal(tmp_path):
    monitor = DivergenceMonitor(state_dir=str(tmp_path))
    base = {"trades": 20, "wins": 8, "zones_touched": 30,
            "zones_respected": 26,
            "consecutive_violations": 0, "total_r": 2.0,
            "recent_rs": [0.5] * 8 + [-0.1] * 12}
    assert monitor.check(_FlipRecords(**base))[0] \
        == Status.HALT
    assert monitor.check(_FlipGross(
        **base, gross_loss_r=-2.0))[0] == Status.HALT
    honest = LiveStats(**base, gross_win_r=4.0,
                       gross_loss_r=-2.0)
    assert monitor.check(honest)[0] == Status.NOMINAL


def test_render_descriptor_flip_never_green():
    class FlipRow:
        def __init__(self):
            self.n = 0
            self.name = "risk halt"
            self.detail = "not halted"

        @property
        def status(self):
            self.n += 1
            return PASS if self.n % 2 else FAIL

    out = render_preflight([FlipRow()])
    assert "PREFLIGHT FAILED" in out, out


# --------------------------------------------- evil tzinfo
class _FlipTZ(tzinfo):
    def __init__(self):
        self.n = 0

    def utcoffset(self, dt):
        self.n += 1
        return timedelta(hours=14) if self.n % 2 \
            else timedelta(hours=-12)

    def tzname(self, dt):
        return "EVIL"

    def dst(self, dt):
        return timedelta(0)


class _HugeTZ(tzinfo):
    def utcoffset(self, dt):
        return timedelta(hours=23, minutes=59)

    def tzname(self, dt):
        return "HUGE"

    def dst(self, dt):
        return timedelta(0)


def test_evil_tzinfo_never_mints_fresh_day():
    evil = datetime(2026, 12, 24, 23, 30, tzinfo=_FlipTZ())
    assert reporting._parse_ts(evil) is None
    assert reporting._canon_ts(evil) is None \
        or reporting._canon_ts(evil)[0] != "ts"
    with pytest.raises(ValueError):
        reporting._coerce_day(evil)
    huge = datetime(2026, 12, 24, 1, 0, tzinfo=_HugeTZ())
    assert reporting._parse_ts(huge) is None
    assert reporting._parse_ts(
        "2026-12-24T01:00:00+23:59") is None
    honest = datetime(2026, 12, 24, 12, 0,
                      tzinfo=timezone.utc)
    assert reporting._parse_ts(honest) == honest
    assert reporting._coerce_day(honest).isoformat() \
        == "2026-12-24"


# --------------------------- reporting PASS/TAKE minting
_STATS = {"generated_utc": "2026-12-24", "journal": "j",
          "per_playbook": {}, "book": {}, "open_count": 0}


def _measured(**extra):
    row = {"playbook": "pb", "variant": "v",
           "oos_trades": 100, "oos_total_r": 5.0,
           "oos_pf": 2.0, "status": "PASS", "source": "x"}
    row.update(extra)
    out = reporting.render_report_markdown(_STATS, [row])
    return next(line for line in out.splitlines()
                if "OOS trades" in line)


@pytest.mark.parametrize("extra", [
    {"status": "PⲁSS", "oos_total_r": -5.0, "oos_pf": 0.5},
    {"status": "kzhh", "oos_total_r": -5.0, "oos_pf": 0.5},
    {"status": "✅ TAKE", "halted": True},
    {"verdict": "refused"},
    {"verdict": base64.b32encode(b"loss").decode()},
    {"verdict": "szogvw"},
])
def test_reporting_never_mints_pass_take(extra):
    line = _measured(**extra)
    assert "status unproven" in line, line


def test_reporting_honest_pass_survives():
    assert "— PASS" in _measured()


def test_measured_oos_duplicate_key_json_refused(tmp_path):
    path = tmp_path / "oos.json"
    path.write_text(
        '{"rows": [{"playbook": "pb", "status": "fail",'
        ' "st\\u0061tus": "pass"}]}')
    assert reporting.load_measured_oos(path) == []
    path.write_text(
        '{"rows": [{"playbook": "pb", "status": "fail",'
        ' "stаtus": "pass"}]}')  # Cyrillic twin
    assert reporting.load_measured_oos(path) == []


# -------------------------------------- reset authority
@pytest.mark.parametrize("reason", [
    "mirror approved, operator absent",
    "callback button pressed, manual review required",
    "auto reset by system, human unavailable",
    base64.b64encode(MIRROR.encode()).decode()
    + " approved",
    base64.b32encode(MIRROR.encode()).decode()
    + " approved",
    "٨٨٥٨٣٦٣٧٥٠ approved",
    "nriili approved",              # atbash mirror
    "xzooyzxp approved",            # atbash callback
    "pnyyonpx approved",            # rot13 callback
    "cⲁllback approved",            # Coptic callback
    "8858 363750 approved",
])
def test_reset_authority_dress_never_clears(tmp_path, reason):
    state = _state(tmp_path, dict(_HALTED))
    rc = risk_reset.main([
        "--reason", reason, "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 2, reason
    assert json.loads(state.read_text())["halted"] is True


def test_reset_duplicate_key_json_refused(tmp_path):
    state = tmp_path / "state.json"
    journal = tmp_path / "j.jsonl"
    for text in (
            '{"halted": true, "halted": false}',
            ('{"halted": false, "հalted": true,'
             ' "consecutive_losses": 1}'),
            ('{"halted": false, "szogvw": true,'
             ' "consecutive_losses": 1}')):
        state.write_text(text)
        rc = risk_reset.main([
            "--reason", "operator reviewed",
            "--state", str(state), "--journal", str(journal)])
        assert rc == 2, text
        assert state.read_text() == text


def test_reset_genuine_human_still_clears(tmp_path):
    state = _state(tmp_path, dict(_HALTED))
    rc = risk_reset.main([
        "--reason", "operator reviewed, regime intact",
        "--state", str(state),
        "--journal", str(tmp_path / "j.jsonl")])
    assert rc == 0
    assert json.loads(state.read_text())["halted"] is False


# ------------------------------------------- composed truth
def test_composed_honest_pass_and_halted_numbers():
    assert all(c.status == PASS
               for c in run_preflight(_healthy()))
    snap = _risk({"halted": True,
                  "halt_reason": "drawdown breached",
                  "day_start_balance": 100.0,
                  "equity": 80.0,
                  "peak_drawdown_pct": 0.201,
                  "max_drawdown_pct": 0.15,
                  "halt_causes": ["drawdown"]})
    snap["account"]["equity"] = 80.0
    row = _by(snap)["risk halt"]
    assert row.status == FAIL
    assert "HALT LATCHED" in row.detail
    assert "20.00%" in row.detail
    assert "below 10%" in row.detail
