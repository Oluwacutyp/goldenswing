"""Round-5 design pass: coverage section presentation only.

Pins: numbers unchanged (exact model values in the HTML),
shares/widths are proportions of those numbers, absent sessions
collapse (tracker blind cell + one line, no table row), zero
coverage shows no KPI/category/table theatre.
"""
import re

from goldenswing.charts.signal_web import (
    _PAGE_TEMPLATE,
    _coverage_section,
)
from goldenswing.execution.coverage_depth import candidate_sessions


def _cov():
    return {"sessions": [
        {"session": "asia", "plain": "Asia", "candidates": 7,
         "finished": 7, "total_r": 14.5, "expectancy": 2.071,
         "present": True},
        {"session": "london", "plain": "London", "candidates": 3,
         "finished": 2, "total_r": -1.0, "expectancy": -0.5,
         "present": True},
        {"session": "overlap",
         "plain": "London/New York overlap", "candidates": 0,
         "finished": 0, "total_r": 0.0, "expectancy": None,
         "present": False},
        {"session": "newyork", "plain": "New York",
         "candidates": 0, "finished": 0, "total_r": 0.0,
         "expectancy": None, "present": False},
        {"session": "off", "plain": "off-hours", "candidates": 0,
         "finished": 0, "total_r": 0.0, "expectancy": None,
         "present": False},
        {"session": "unknown", "plain": "session not stamped",
         "candidates": 0, "finished": 0, "total_r": 0.0,
         "expectancy": None, "present": False}],
        "absent_sessions": ["overlap", "newyork", "off"],
        "candidates": 10,
        "verdict_line": "10 candidates, none in overlap."}


def test_numbers_unchanged_and_kpi_sums():
    html = _coverage_section({"coverage": _cov()})
    # Exact model numbers, original formatting.
    for needle in ("+14.50R", "-1.00R", "+2.07R", "-0.50R",
                   ">7 ", ">3 ", "2 of 5", ">10<", ">9<", ">3<",
                   "blind there on this replay"):
        assert needle in html, needle
    # Shares are proportions of the same numbers: 7/10, 3/10.
    assert "(70%)" in html and "(30%)" in html
    widths = [float(w) for w in
              re.findall(r'class="catbar".*?</div>', html, re.DOTALL)
              and re.findall(r'<i style="width:([\d.]+)%', html)]
    assert widths == [70.0, 30.0]
    assert abs(sum(widths) - 100.0) < 0.2


def test_deltabar_scales_to_max_and_sides_by_sign():
    html = _coverage_section({"coverage": _cov()})
    bars = re.findall(
        r'deltabar.*?style="(left|right):50%;width:([\d.]+)%',
        html)
    # Asia +14.5 is the max -> half-track; London -1 -> 50/14.5.
    assert bars[0] == ("left", "50.0")
    assert bars[1][0] == "right"
    assert abs(float(bars[1][1]) - 50.0 / 14.5) < 0.1


def test_absent_sessions_collapse_no_table_row():
    html = _coverage_section({"coverage": _cov()})
    body = html.split("<tbody>")[1].split("</tbody>")[0]
    assert body.count("<tr>") == 2
    assert "off-hours" not in body
    # ...but named in the tracker (blind cells) + absent line.
    assert html.count('class="cell blind"') == 3
    assert "No candidate constructed in" in html


def test_zero_coverage_no_theatre():
    cov = candidate_sessions([])
    html = _coverage_section({"coverage": cov})
    assert "empty" in html
    assert "cov-kpis" not in html
    assert "catbar" not in html
    assert "<table" not in html
    assert html.count('class="cell blind"') == 5


def test_no_coverage_named_absence():
    assert "no measurement" in _coverage_section({})


def test_template_carries_design_css_and_credit():
    for needle in (".catbar", ".tracker", ".deltabar",
                   ".cov-kpis", "Tremor CategoryBar",
                   "KPI Stat Card"):
        assert needle in _PAGE_TEMPLATE, needle
    # Per-surface font unchanged (serif display, not Games/Arena).
    assert '"Iowan Old Style"' in _PAGE_TEMPLATE
