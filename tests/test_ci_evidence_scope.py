"""CI evidence scope pins (verification slice).

AST-derived, import-free: the registry census and the connected
routes are read as data, so this pin cannot be satisfied by import
side effects. Scope truth: 139 registered playbooks + 2 connected
order routes (hot_scalp, arrival_zone) = 141 live order paths.
Any "139 live" claim that omits the +2 undercounts the surface.
"""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORDER_HASH = "3f6074393fb11dcfd4c4dbb770ecfb4c4df3a6efd890c59c1f291c44d1b5dbd9"
SORTED_HASH = "c35278f52f7ad2fee6d75e3e9f78d44fd4c41ebbb5e13fa3e177a7627f97676b"


def _assign(path, name):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    for node in tree.body:
        target = getattr(node, "target", None)
        if isinstance(node, ast.AnnAssign) and getattr(target, "id", "") == name:
            return node.value
    raise AssertionError(f"{name} not found in {path}")


def _registry_names():
    value = _assign("goldenswing/execution/playbook_registry.py",
                    "PLAYBOOK_REGISTRY")
    return [elt.args[0].value for elt in value.elts]


def test_census_139_plus_2_connected_equals_141():
    names = _registry_names()
    assert len(names) == 139
    assert len(set(names)) == 139
    assert hashlib.sha256("\n".join(names).encode()).hexdigest() == ORDER_HASH
    assert hashlib.sha256(
        "\n".join(sorted(names)).encode()).hexdigest() == SORTED_HASH
    connected = ast.literal_eval(_assign(
        "goldenswing/execution/book_evaluation.py", "CONNECTED_GROUPS"))
    routes = [route for _key, _label, group in connected for route in group]
    assert routes == ["hot_scalp", "arrival_zone"]
    assert not set(routes) & set(names)
    assert len(names) + len(routes) == 141


def test_readme_scopes_139_plus_2():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "139 playbooks" in readme
    assert "hot_scalp" in readme and "arrival_zone" in readme
    assert "141" in readme


def test_forecast_verdict_artifact_is_blocked_and_consistent():
    artifact = json.loads((ROOT / "docs/forecast-gate-verdict.json")
                          .read_text(encoding="utf-8"))
    assert artifact["gate_set_version"] == "p5-gates-v1"
    assert artifact["live_allowed"] is False
    assert artifact["status"] == "blocked"
    assert artifact["measured"]["friction_hit_rate"] == 0.388
    assert artifact["measured"]["stability"] == "fail"
    # Unstated gate values stay null (unmeasured in this artifact),
    # never invented to complete the table.
    assert artifact["measured"]["oos_auc_up"] is None
    assert artifact["measured"]["calibration_ece"] is None
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "0.388" in readme and "live_allowed" in readme
    assert "docs/forecast-gate-verdict.json" in readme
