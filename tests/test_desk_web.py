"""Desk web surface: verdict-first, honest empties, own font."""
from goldenswing.charts.desk_web import render_desk_web

STATS = {
    "evaluated": 120, "proposed": 30, "rejected": 80,
    "absorbed": 5, "held": 5, "participation_rate": 0.25,
    "expectancy": 0.142, "win_rate": 0.55, "closed": 20,
    "by_risk_class": {
        "LOW": {"closed": 12, "expectancy": 0.31,
                "win_rate": 0.67},
        "HIGH": {"closed": 0, "expectancy": 0.0,
                 "win_rate": 0.0}},
    "by_playbook": {
        "qm_m5": {"closed": 20, "expectancy": 0.142,
                  "win_rate": 0.55}},
    "missed": 3, "justified": 9,
}


def test_verdict_first_with_real_numbers():
    page = render_desk_web(STATS, day="2026-12-12")
    assert "Desk expectancy +0.142R over 20 closed" in page
    assert page.index("verdict") < page.index("Expectancy by")
    assert "25%" in page and "qm_m5" in page
    assert "Powered by Peacethefirst" in page


def test_zero_rows_collapsed():
    page = render_desk_web(STATS)
    assert "<td>HIGH</td>" not in page


def test_no_closes_says_so_plainly():
    page = render_desk_web({"closed": 0, "evaluated": 4})
    assert "No closed trades yet" in page
    assert "Expectancy by" not in page


def test_own_surface_font_and_offline():
    page = render_desk_web(STATS)
    assert "Sora" in page
    assert "http://" not in page and "https://" not in page
