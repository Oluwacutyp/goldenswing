"""Fresh-level remeasure lane (2026-12-16).

Play6b fixed fresh_level_setups: a touch between the HTF swing
bar and its fractal confirmation already spent the level, but
the collector searched only after confirmation and called the
level fresh.  That changes the registered shape's funnel, so
the registered +0.155R (n=32) number is stale until re-measured
causally on the real export through the live class.

Causal remeasure (scripts/remeasure_fresh_level.py, real MT5
export, full history via widened scan tail, $0.24 spread,
stop-first, halves by trade order, wire exp>0 + both halves>0
+ n>=30): n=28, +0.055R, PF 1.094, halves -0.122/+0.232,
wire=FAIL.  Removing only the pre-confirmation touch check
reproduces the registered +0.155R PF 1.29 n=32 halves
+0.078/+0.231 exactly — the 4 removed trades were levels
already touched before confirmation (not fresh) and carried
+3.43R of the old total.  No predeclared alternative approach
(bias/trigger/collector variants in the script) wires either.
The playbook stays registered live demo (additive, no shadow,
nothing removed); deregistration is an owner/parent call.
"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _script():
    path = ROOT / "scripts" / "remeasure_fresh_level.py"
    spec = importlib.util.spec_from_file_location(
        "remeasure_fresh_level", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_measured_string_is_causal_remeasure():
    from goldenswing.playbooks.paul_setups import FreshLevelH4Playbook
    measured = FreshLevelH4Playbook.measured
    assert "causal remeasure 2026-12-16" in measured
    assert "+0.055R" in measured
    assert "PF 1.094" in measured
    assert "n=28" in measured
    assert "halves -0.122/+0.232" in measured
    assert "wire=FAIL" in measured
    # The stale number may be named only as superseded, never
    # presented as the current measured expectancy.
    assert "superseded" in measured


def test_evidence_notes_carry_causal_remeasure():
    from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
    notes = PLAYBOOK_EVIDENCE["fresh_level_h4"]["notes"]
    assert "Causal remeasure 2026-12-16" in notes
    assert "+0.055R" in notes
    assert "n=28" in notes
    assert "wire=FAIL" in notes
    assert "superseded" in notes


def test_fresh_level_stays_registered_additive():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    names = [s.name for s in PLAYBOOK_REGISTRY]
    assert "fresh_level_h4" in names
    assert len(names) == len(set(names)) == 139


def test_remeasure_script_variants_and_junk_argv():
    mod = _script()
    # Current live shape is the headline variant; the other
    # predeclared approaches are named, never silently dropped.
    assert mod.VARIANTS[0][0] == "current"
    labels = [v[0] for v in mod.VARIANTS]
    assert len(labels) == len(set(labels))
    for want in ("ema_setup_close", "counter_setup_close",
                 "ha_ha_m5", "h4_m5_bos", "ema_m5_bos",
                 "h4_m1_bos", "ema_m1_bos", "counter_m1_bos",
                 "fresh_poc_h4", "fresh_poc_ema"):
        assert want in labels
    # Junk argv refuses, never measures nothing and exits 0.
    assert mod.main([]) == 2
    # --help is help (rc0, house convention), junk flags refuse.
    assert mod.main(["--help"]) == 0
    assert mod.main(["--bogus"]) == 2
    assert mod.main(["/nonexistent", "no_such_variant"]) == 2


def test_remeasure_summarize_wire_rule():
    mod = _script()
    s = mod.summarize([1.5, -1.0] * 15)
    assert s["n"] == 30 and s["wire"] is True
    s = mod.summarize([0.5] * 28)
    assert s["wire"] is False  # n < 30, however positive
    s = mod.summarize([float("nan")] + [0.5] * 30)
    assert s["wire"] is False and s["invalid"] == 1
