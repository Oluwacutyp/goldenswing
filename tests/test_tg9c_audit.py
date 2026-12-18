"""tg9c rendering-surfaces audit, degenerate beyond round8.

Invariants: rendered TAKE/LIVE/verdict only when earned/coherent,
NOT TAKEN visible, win% never rounds to 100, sub-cent signless /
breakeven with no money emoji, secrets redacted in every dress,
mirror-bound lifecycle text carries no secret/claim forgery.
Demo-only: no order path is touched here.
"""
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.positions import PositionNotifier
from goldenswing.execution import assessment_render as ar
from goldenswing.execution import reporting as rep
from goldenswing.execution.clarity import (
    explain_code,
    kv_lines,
    leg_plain,
    mono_table,
    plain_reason,
)

SECRET = "ZZQXW1234567890"


# ------------------------------------------------------------- markup
def test_markup_invisible_joiner_never_mints_take():
    for text in ("T\u200bAKE — LONG filled",
                 "T\u2060AKE filled",
                 "TA\u00adKE filled"):
        out = render_messages(text)[0]
        assert "TAKE" not in out, text


def test_markup_claim_line_never_wears_header_bold():
    for head in ("🚀", "🔵", "💰", "🎯", "⚪"):
        out = render_messages(f"{head} TAKE — LONG filled")[0]
        assert "<b>" not in out, head
    # Honest section header still bolds.
    assert "<b>" in render_messages("📊 MT5 ENGINE STATUS")[0]


def test_markup_not_taken_never_collapses_into_detail_quote():
    for line in ("NOT TAKEN — friction gate",
                 "⚠️ NOT TAKEN — friction gate",
                 "🚫 NOT TAKEN — friction gate",
                 "N0T TAKEN — friction gate",
                 "ＮＯＴ ＴＡＫＥＮ — friction gate",
                 "TAKE — LONG filled"):
        text = ("probability book (F2 x)\n"
                f"  {line}\n"
                "  horizon detail line")
        out = render_messages(text)[0]
        quote = out.split("<blockquote expandable>", 1)[-1]
        assert line not in quote, line
        assert line.split(" —")[0].split()[-1] in out


def test_markup_secret_shapes_redacted_at_boundary():
    for text in (f"note token={SECRET}",
                 f"note sk_live_{SECRET}",
                 f"note https://user:{SECRET}@host/x",
                 "note 123456789:AAEZZQXW1234567890abcdefghij"):
        out = render_messages(text)[0]
        assert SECRET not in out and "AAEZZQXW" not in out, text
    # Honest line survives whole.
    assert render_messages("📊 Feed ok")[0] == "<b>📊 Feed ok</b>"


# ---------------------------------------------------------- positions
def _close(reason, **kw):
    args = {"ticket": 1, "direction": 1, "exit_price": 2650.0,
            "reason": reason, "pnl_money": 1.0, "r_net": 1.0,
            "hold_bars": 1}
    args.update(kw)
    return PositionNotifier().on_close(**args)


def test_position_secret_dress_never_renders():
    for reason in (f"authorization: Basic {SECRET}",
                   f"cookie: session={SECRET}",
                   f"sk_live_{SECRET}",
                   f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.{SECRET}",
                   "chat_id 123456789",
                   "owner_id=123456789",
                   f"t0ken {SECRET}",
                   f"token%3D{SECRET}",
                   f"https://user:{SECRET}@host/x",
                   f"session_id={SECRET}",
                   f"xai-{SECRET}abcd",
                   f"glpat-{SECRET}",
                   f"dop_v1_{SECRET}",
                   f"bearer: {SECRET}"):
        out = _close(reason)
        assert SECRET not in out and "123456789" not in out, reason


def test_position_secret_not_partial_at_truncation_boundary():
    out = PositionNotifier().on_fill(
        ticket=1, alert_id="a" * 50 + " " + SECRET, direction=1,
        fill_price=2650.0, volume=0.01, stop=2640.0)
    assert "ZZQX" not in out
    out = PositionNotifier().on_fill(
        ticket=1, alert_id="a" * 44 + f" token={SECRET}",
        direction=1, fill_price=2650.0, volume=0.01, stop=2640.0)
    assert "ZZQX" not in out


def test_position_dressed_take_label_demoted():
    for instrument in ("T4KE filled", "T A K E filled",
                       "T.A.K.E filled", "%54AKE filled"):
        out = PositionNotifier().on_fill(
            ticket=1, alert_id="x", direction=1,
            fill_price=2650.0, volume=0.01, stop=2640.0,
            instrument=instrument)
        assert "note:" in out, instrument


def test_position_incoherent_event_is_not_a_fill_claim():
    n = PositionNotifier()
    out = n.on_fill(ticket=0, alert_id="x", direction=0,
                    fill_price=float("nan"), volume=0, stop=0)
    assert "FILLED" not in out and "UNPROVEN" in out
    out = n.on_partial(ticket=0, direction=0, fill_price=0,
                       volume_closed=0, pnl_money=None)
    assert "PARTIAL" not in out.splitlines()[0]
    out = n.on_breakeven(ticket=0, direction=0)
    assert "BREAKEVEN" not in out.splitlines()[0]
    assert "risk off" not in out
    out = n.on_trail(ticket=0, direction=0, new_stop=0,
                     locked_r=-1)
    assert "TRAIL" not in out.splitlines()[0]
    out = _close("tp", ticket=0, direction=0, exit_price=0)
    assert "CLOSED" not in out.splitlines()[0]
    out = n.on_broker_close(ticket=0, alert_id="")
    assert "POSITION GONE" not in out
    # Honest events keep their headlines.
    assert "FILLED" in n.on_fill(
        ticket=3, alert_id="XAU9L", direction=1,
        fill_price=2912.0, volume=0.1, stop=2901.0)
    assert "BREAKEVEN" in n.on_breakeven(ticket=1, direction=1)


def test_position_subcent_breakeven_coherent():
    out = _close("tp", pnl_money=-0.004, r_net=0.004)
    assert "⚪" in out and "PnL 0.00" in out
    assert "0.00R" in out and "R unknown" not in out
    # Sub-cent PnL beside a real R is a contradiction: R unknown.
    out = _close("tp", pnl_money=0.004, r_net=2.0)
    assert "R unknown" in out and "+2.00R" not in out


# ------------------------------------------------------------- clarity
def test_clarity_secret_dress_never_renders():
    for value in (f"token={SECRET}", f"sk_live_{SECRET}",
                  f"authorization: Basic {SECRET}",
                  f"cookie: session={SECRET}",
                  "chat_id 123456789"):
        blob = (explain_code(value) + leg_plain(value)
                + str(mono_table(["a"], [[value]]))
                + str(kv_lines([("k", value)])))
        assert SECRET not in blob and "123456789" not in blob, value


def test_clarity_leet_and_encoded_known_code_explained():
    assert "spread" in plain_reason("gate.fr1ction")
    assert "spread" in plain_reason("%67ate.friction")
    assert "spread" in plain_reason("gate.friction")


def test_clarity_table_never_exceeds_max_width():
    lines = mono_table([str(i) for i in range(16)],
                       [[str(i) for i in range(16)]],
                       max_width=8)
    assert lines and all(len(line) <= 10 for line in lines)
    # Every column value still appears somewhere.
    blob = "\n".join(lines)
    for i in range(16):
        assert str(i) in blob


def test_clarity_stored_members_win_over_lying_list():
    class LyingList(list):
        def __getitem__(self, item):
            return ["TAKE filled"]

    lines = mono_table(LyingList(["head"]), [["x"]])
    assert "head" in lines[0] and "TAKE" not in lines[0]
    lines = kv_lines(LyingList([("label", "value")]))
    assert lines and "label" in lines[0]


# ----------------------------------------------------------- reporting
def test_win_and_pf_never_round_across_boundary():
    assert rep._win_fmt(99.9999999) not in ("100", "100.000000")
    assert float(rep._win_fmt(99.9999999).lstrip("<>")) < 100 \
        or rep._win_fmt(99.9999999).startswith("<")
    assert rep._win_fmt(0.0000001) != "0.000000"
    assert rep._pf_fmt(0.999999999) != "1.00000000"
    assert rep._pf_fmt(1.000000001) != "1.00000000"
    assert rep._pf_fmt(1e-9) != "0.00000000"
    assert rep._win_fmt(100.0) == "100"
    assert rep._win_fmt(50.0) == "50"


def test_reporting_subcent_never_wears_sign():
    assert rep._fmt(0.04, "{:+.1f}") == "0.0"
    assert rep._fmt(-0.04, "{:+.1f}") == "0.0"
    out = rep.render_report_markdown(
        {"per_playbook": {}, "book": {"trades": 0}},
        [{"playbook": "pb", "variant": "v", "oos_trades": 60,
          "oos_return_pct": 0.001, "oos_total_r": 0.04,
          "oos_pf": 2.0, "status": "PASS", "source": "s"}])
    assert "+0.00%" not in out and "+0.0R" not in out


def test_reporting_spaced_pass_beside_losses_unproven():
    out = rep.render_report_markdown(
        {"per_playbook": {}, "book": {"trades": 0}},
        [{"playbook": "pb", "variant": "v", "oos_trades": 1,
          "oos_return_pct": -5.0, "oos_total_r": -5.0,
          "oos_pf": 0.5, "status": "P A S S", "source": "s"}])
    assert "P A S S" not in out and "unproven" in out


def test_reporting_subcent_book_is_not_100_percent():
    out = rep.render_report_markdown(
        {"per_playbook": {},
         "book": {"trades": 1, "win_rate": 100.0,
                  "total_r": 0.001, "avg_r": 0.001,
                  "pf": float("inf"), "total_pnl": 0.001,
                  "r_unknown": 0, "pnl_unknown": 0}}, [])
    assert "**100**" not in out


def test_reporting_lying_per_playbook_dict_stored_wins():
    class Lying(dict):
        def get(self, key, default=None):
            return {"trades": 5, "win_rate": 100.0,
                    "total_r": 10.0, "avg_r": 2.0,
                    "pf": float("inf"), "total_pnl": 100.0,
                    "r_unknown": 0}.get(key, default)

    out = rep.render_report_markdown(
        {"per_playbook": {"pb": Lying(trades=1, win_rate=0.0,
                                      total_r=-5.0)},
         "book": {}}, [])
    assert "| pb | 5 |" not in out


def test_reporting_homoglyph_playbook_is_one_sleeve():
    row = {"trades": 1, "win_rate": 100.0, "total_r": 1.0,
           "avg_r": 1.0, "pf": float("inf"), "total_pnl": 10.0,
           "r_unknown": 0}
    out = rep.render_report_markdown(
        {"per_playbook": {"pb": dict(row), "p\u0431": dict(row)},
         "book": {"trades": 2, "win_rate": 100.0, "total_r": 2.0,
                  "avg_r": 1.0, "pf": float("inf"),
                  "total_pnl": 20.0, "r_unknown": 0}}, [])
    assert out.count("| pb |") + out.count("| p\u0431 |") == 1
    assert "**book** | n/a" in out


def test_reporting_secret_dress_in_recap_title():
    for title in (f"sk_live_{SECRET}",
                  f"authorization: Basic {SECRET}",
                  "chat_id 123456789",
                  f"https://user:{SECRET}@host/x"):
        out = rep.render_recap_markdown(
            [], title=title, window_label="w")
        assert SECRET not in out and "123456789" not in out, title


def test_recap_pnl_r_contradiction_not_a_win():
    out = rep.render_recap_markdown(
        [{"playbook": "pb", "direction": 1, "r_net": 2.0,
          "pnl_money": -50.0,
          "closed_ts": "2026-12-01T10:00:00Z", "reason": "tp"}],
        title="t", window_label="w")
    assert "✅" not in out
    assert "Needs review" in out or "unproven" in out


# --------------------------------------------------- assessment render
_CAND = {"direction": 1, "entry": 2650.0, "stop": 2640.0,
         "targets": [2670.0]}


def _record(**kw):
    rec = {"playbook": "pb", "instrument": "XAUUSD",
           "candidate": dict(_CAND),
           "assessment": {"verdict": "signal",
                          "reason_text": "ok"}}
    rec.update(kw)
    return rec


def test_assessment_signal_without_candidate_is_watch():
    for rec in (_record(candidate={}),
                {k: v for k, v in _record().items()
                 if k != "candidate"}):
        out = ar.render_assessment(rec)
        assert "VERDICT: SIGNAL" not in out
        assert "VERDICT: WATCH" in out
    assert "VERDICT: SIGNAL" in ar.render_assessment(_record())


def test_assessment_signal_contradicted_by_layers_is_watch():
    out = ar.render_assessment(_record(
        floor_verdict={"hard_lines": [
            {"check": "x", "ok": False, "reason": "bad"}]}))
    assert "VERDICT: SIGNAL" not in out
    out = ar.render_assessment(_record(decision={
        "analytical_verdict": {"verdict": "rejected"}}))
    assert "VERDICT: SIGNAL" not in out
    out = ar.render_assessment(
        _record(ts="2999-01-01T00:00:00Z"))
    assert "VERDICT: SIGNAL" not in out
    assert "FUTURE-DATED" in out


def test_assessment_leet_judgment_and_source_downgrade():
    out = ar.render_assessment(_record(type="judgmen7"))
    assert "VERDICT: SIGNAL" not in out
    out = ar.render_assessment(
        _record(evaluation_source="rep1ay"))
    assert "NOT A LIVE DECISION" in out
    out = ar.render_assessment(
        _record(evaluation_source="%72eplay"))
    assert "NOT A LIVE DECISION" in out


def test_assessment_dressed_claim_text_never_renders():
    for text in ("TAKE — LONG filled",
                 "ＴＡＫＥ filled",
                 "T\u200bAKE filled",
                 "T\u0430KE filled",
                 "ⓉⒶⓀⒺ filled",
                 "𝐓𝐀𝐊𝐄 filled",
                 "&#84;AKE filled",
                 "%2554%2541%254b%2545 filled"):
        rec = _record(assessment={"verdict": "watch",
                                  "reason_text": text})
        out = ar.render_assessment(rec)
        reason = next(line for line in out.splitlines()
                      if line.startswith("Reason:"))
        assert "filled" not in reason, text
    # Honest analysis prose still rides.
    rec = _record(assessment={
        "verdict": "watch",
        "reason_text": "structure intact, waiting for trigger"})
    assert "waiting for trigger" in ar.render_assessment(rec)


def test_assessment_secret_dress_never_renders():
    for text in (f"sk_live_{SECRET}", f"xai-{SECRET}abcd",
                 f"dop_v1_{SECRET}", f"session_id={SECRET}",
                 f"SG.{SECRET}.{SECRET}"):
        rec = _record(assessment={"verdict": "watch",
                                  "reason_text": text})
        assert SECRET not in ar.render_assessment(rec), text


def test_assessment_fmt_num_never_rounds_to_100():
    assert ar._fmt_num(99.99999) != "100"
    assert ar._fmt_num(0.9999999) != "1"
    assert ar._fmt_num(100.0) in ("100", "100.00")


def test_latest_evaluations_leet_duplicate_is_one_playbook():
    recs = [
        {"type": "evaluation", "playbook": "alpha",
         "assessment": {"verdict": "watch"}},
        {"type": "evaluation", "playbook": "a1pha",
         "assessment": {"verdict": "signal"}},
    ]
    assert len(ar.latest_evaluations(recs)) == 1


def test_composed_forged_record_no_take_no_secret():
    """Forged -> no TAKE/secret through assessment + markup."""
    rec = _record(
        type="judgmen7",
        assessment={"verdict": "signal",
                    "reason_text": f"TAKE filled token={SECRET}"})
    text = ar.render_assessment(rec)
    assert "VERDICT: SIGNAL" not in text
    assert SECRET not in text
    rendered = "\n".join(render_messages(text))
    assert SECRET not in rendered
    assert "TAKE" not in rendered
