"""perf13 audit: matplotlib must not load at cold start.

Importing the runner (alerts -> charts) used to drag matplotlib in
at module load (~0.8s) although it is only the fallback render
rung.  The lazy loader must keep it unloaded until a render, and
renders must still produce PNGs.
"""
import subprocess
import sys


def test_runner_import_does_not_load_matplotlib():
    code = ("import sys; import goldenswing.execution.mt5_runner; "
            "print('matplotlib' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code],
                         check=False, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "False"


def test_lazy_render_still_produces_png():
    from goldenswing.charts import render_daily_recap, render_desk_card

    assert render_daily_recap({})[:8] == b"\x89PNG\r\n\x1a\n"
    assert render_desk_card({})[:8] == b"\x89PNG\r\n\x1a\n"
