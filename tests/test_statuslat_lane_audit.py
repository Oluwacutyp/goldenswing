"""Statuslat lane audit: markup/ledger fast paths are exact.

The /status details flake (0.5-0.72s vs the 0.5s bar,
batteries 9-13) traced to per-character _clean_text on every
rendered line, double rendering in the wrap check, generic
deepcopy of the 129-route ledger, and cold lazy imports on
the first details tap. These pins hold the optimized paths
to the exact old semantics."""
from goldenswing.alerts.markup import (
    _clean_text,
    escape_html,
    render_messages,
    split_text,
)
from goldenswing.execution.lifecycle_ledger import LedgerFold, _plain_copy, build_ledger


def test_clean_text_drops_exactly_the_unclean_set():
    assert _clean_text("plain text\tkeep\n") == "plain text\tkeep\n"
    assert _clean_text("a\x00\x07\x0b\x1f\x7fb") == "ab"
    assert _clean_text("a\ud800\udfffb") == "ab"
    # CR/CRLF are line breaks, never dropped word-joiners:
    # "a\rb" rendering as fabricated "ab" is the tg4b defect.
    assert _clean_text("a\rb") == "a\nb"
    assert _clean_text("a\r\nb") == "a\nb"
    assert _clean_text(None) == ""
    assert _clean_text(123) == ""


def test_escape_and_render_parity_shapes():
    assert escape_html("a & <b>") == "a &amp; &lt;b&gt;"
    assert escape_html("plain") == "plain"
    parts = render_messages(
        "📊 MT5 ENGINE STATUS — 🟢 RUNNING\n\n📡 Feed\n"
        "ok `3680.5` **bold** & <tag>\n")
    assert len(parts) == 1
    assert "<code>3680.5</code>" in parts[0]
    assert "<b>bold</b>" in parts[0]
    assert "&amp; &lt;tag&gt;" in parts[0]
    # Monster lines still split within the limit.
    for part in render_messages("&" * 4000):
        assert len(part) <= 4096
    for part in render_messages("`a` " * 2000):
        assert len(part) <= 4096
    assert "".join(split_text("x" * 9000)) == "x" * 9000


def test_plain_copy_is_deep_for_ledger_shapes():
    src = {"a": {"b": [1, {"c": 2}]}, "d": [3]}
    out = _plain_copy(src)
    assert out == src
    out["a"]["b"][1]["c"] = 99
    out["d"].append(4)
    assert src == {"a": {"b": [1, {"c": 2}]}, "d": [3]}


def test_ledger_result_mutation_never_reaches_fold():
    fold = LedgerFold(registered_names=["qm_m5"])
    fold.add_record({
        "type": "evaluation", "playbook": "qm_m5",
        "outcome": "candidate_emitted",
        "decision": {"result": "ordered", "reason_code": "ok"},
        "ts": "2026-11-10T10:00:00+00:00"})
    first = fold.result()
    first["by_route"]["qm_m5"]["evaluated"] = 999
    first["by_route"]["qm_m5"]["outcomes"]["x"] = 1
    second = fold.result()
    assert second["by_route"]["qm_m5"]["evaluated"] == 1
    assert "x" not in second["by_route"]["qm_m5"]["outcomes"]
    assert build_ledger([], registered_names=["qm_m5"])[
        "totals"]["evaluated"] == 0
