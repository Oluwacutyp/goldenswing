"""fvg_limit_h4 registration (weakest lane 2026-12-12).

Measured gate-passing on real export: H4 +0.077R n=79 halves
+0.006/+0.147; H1/M15 negative.  Same pipeline, H4 clock.
"""
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES, spec_for
from goldenswing.playbooks.fvg_limit import FVGLimitH4Playbook, FVGLimitPlaybook


def test_fvg_limit_h4_registered_native_h4():
    assert "fvg_limit_h4" in PLAYBOOK_NAMES
    spec = spec_for("fvg_limit_h4")
    assert spec.native_tf == "H4"
    assert spec.playbook_class is FVGLimitH4Playbook


def test_h4_subclass_same_pipeline_own_name():
    pb = FVGLimitH4Playbook()
    assert isinstance(pb, FVGLimitPlaybook)
    assert pb.name == "fvg_limit_h4"
    assert FVGLimitPlaybook().name == "fvg_limit"
