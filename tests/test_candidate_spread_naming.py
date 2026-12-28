"""Candidate-row producer spread naming.

Candidate r_net rows stayed unnamed while own-simulate
rows stamped the flat $0.24 basis: producer charge was
not proven uniform. The producer-gross lane stamps
precharged_spread_usd (total friction already subtracted
inside r_net) per outcome, so each candidate population
now names what it actually carries — uniform, mixed,
partial-unstamped, or unstamped — proven from the exact
outcomes the row summarizes, never assumed flat.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import ast
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


naming = _load("spread_naming")

CANDIDATE_SCRIPTS = (
    "families_hier_variants", "geometry_variants",
    "invfloor_variants", "qmlevels_hier_variants",
    "roster_hier_variants", "variant_heldout",
    "playbook_quality_variants", "weakest_variants",
    "paul_setups_variants", "owner_method_variants",
)


def oc(stamp, gross=None, risk=None, r=None):
    return SimpleNamespace(
        precharged_spread_usd=stamp, r_gross=gross,
        r_risk_usd=risk, r_net=r)


def coherent(stamp=0.24, gross=1.0, risk=4.0):
    return oc(stamp, gross, risk, gross - stamp / risk)


def test_uniform_population_names_exact_price():
    fields = naming.candidate_spread_fields(
        [coherent(), coherent(gross=0.5, risk=2.0)])
    assert fields["spread_precharged_total"] == 0.24
    assert fields["spread_source"] == \
        "producer_precharged_total_stamp_uniform"
    assert fields["spread_precharged_total_min"] == 0.24
    assert fields["spread_precharged_total_max"] == 0.24
    assert fields["spread_stamped_n"] == 2
    assert fields["spread_unstamped_n"] == 0
    assert fields["spread_incoherent_n"] == 0
    assert fields["spread_unverified_n"] == 0


def test_mixed_population_never_reads_uniform():
    fields = naming.candidate_spread_fields(
        [coherent(0.24), coherent(0.45, gross=1.0, risk=5.0)])
    assert fields["spread_precharged_total"] is None
    assert fields["spread_source"] == \
        "producer_precharged_total_stamp_mixed"
    assert fields["spread_precharged_total_min"] == 0.24
    assert fields["spread_precharged_total_max"] == 0.45


def test_partial_and_unstamped_named_not_dressed():
    fields = naming.candidate_spread_fields(
        [coherent(), oc(None)])
    assert fields["spread_precharged_total"] is None
    assert "partial_unstamped_present" in \
        fields["spread_source"]
    assert fields["spread_unstamped_n"] == 1
    bare = naming.candidate_spread_fields([oc(None), oc(None)])
    assert bare["spread_precharged_total"] is None
    assert bare["spread_source"] == "producer_charge_unstamped"
    empty = naming.candidate_spread_fields([])
    assert empty["spread_source"] == \
        "producer_charge_no_outcomes"
    assert empty["spread_precharged_total"] is None


def test_junk_and_incoherent_counted_price_withheld():
    class Lying(float):
        pass

    fields = naming.candidate_spread_fields([
        coherent(), oc("0.24"), oc(True), oc(Lying(0.24)),
        oc(-0.24), oc(float("nan")),
        oc(0.24, gross=1.0, risk=4.0, r=0.5),  # incoherent
    ])
    assert fields["spread_precharged_total"] is None
    assert fields["spread_junk_n"] == 5
    assert fields["spread_incoherent_n"] == 1
    assert "_junk_present" in fields["spread_source"]
    assert "_incoherent_present" in fields["spread_source"]


def test_stamp_without_gross_is_unverified_not_coherent():
    fields = naming.candidate_spread_fields([oc(0.24), oc(0.24)])
    assert fields["spread_unverified_n"] == 2
    assert "_unverified_present" in fields["spread_source"]
    # A stamp without checkable gross is a claim, not
    # proof: the uniform total is withheld.
    assert fields["spread_precharged_total"] is None
    assert "uniform" not in fields["spread_source"]


def test_raising_property_counts_junk_never_crashes():
    class Boom:
        @property
        def precharged_spread_usd(self):
            raise RuntimeError("boom")

    fields = naming.candidate_spread_fields([Boom(), coherent()])
    assert fields["spread_junk_n"] == 1
    assert fields["spread_precharged_total"] is None


def test_candidate_named_row_conflict_and_no_mutate():
    row = {"n": 1, "exp": 0.5}
    out = naming.candidate_named_row(row, [coherent()], overlap=("unspaced_all_candidates_v1", "all_candidates"))
    assert out["spread_precharged_total"] == 0.24
    assert row == {"n": 1, "exp": 0.5}
    assert naming.candidate_named_row(out, [coherent()], overlap=("unspaced_all_candidates_v1", "all_candidates")) == out
    with pytest.raises(ValueError, match="refusing"):
        naming.candidate_named_row(
            {"spread_precharged_total": 0.45}, [coherent()], overlap=("unspaced_all_candidates_v1", "all_candidates"))
    with pytest.raises(ValueError, match="refusing"):
        naming.candidate_named_row([("n", 1)], [coherent()], overlap=("unspaced_all_candidates_v1", "all_candidates"))
    with pytest.raises(ValueError, match="refusing"):
        naming.candidate_spread_fields(iter([coherent()]))


def test_outcomes_for_matches_clean_r_population():
    ocs = [coherent(), coherent(), coherent(), coherent()]
    kept = naming.candidate_outcomes_for(
        [0.94, None, float("nan"), 0.94], ocs)
    assert kept == [ocs[0], ocs[3]]
    with pytest.raises(ValueError, match="refusing"):
        naming.candidate_outcomes_for([0.5], ocs)


def test_population_pin_candidate_scripts():
    for name in CANDIDATE_SCRIPTS:
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        tree = ast.parse(src)
        calls = {node.func.id for node in ast.walk(tree)
                 if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name)}
        assert calls & {"candidate_named_row",
                        "candidate_spread_fields"}, name
        assert "candidate_outcomes_for" in calls, name
        assert "stay unnamed" not in src, name


def test_open_data_end_marks_withhold_uniform_total():
    for reason, key in (("open", "spread_open_mark_n"),
                        ("data_end", "spread_data_end_mark_n")):
        marked = coherent()
        marked.exit_reason = reason
        fields = naming.candidate_spread_fields([marked])
        assert fields[key] == 1
        assert fields["spread_precharged_total"] is None
        assert "uniform" not in fields["spread_source"]


def test_excluded_nonclean_disclosed_not_vanished():
    kept = naming.candidate_outcomes_for(
        [0.94, None, float("nan")],
        [coherent(), oc(None), oc(None)])
    row = naming.candidate_named_row({"n": 1}, kept, overlap=("unspaced_all_candidates_v1", "all_candidates"))
    assert row["spread_excluded_nonclean_n"] == 2
    assert row["spread_precharged_total"] is None
    assert "_excluded_nonclean_present" in row["spread_source"]


def test_row_population_and_r_binding_refuse():
    with pytest.raises(ValueError, match="refusing"):
        naming.candidate_named_row({"n": 2}, [coherent()], overlap=("unspaced_all_candidates_v1", "all_candidates"))
    with pytest.raises(ValueError, match="refusing"):
        naming.candidate_outcomes_for([0.5], [coherent()])
    # Junk-only population is not partial-unstamped.
    fields = naming.candidate_spread_fields([oc("x")])
    assert fields["spread_source"].startswith(
        "producer_charge_junk_stamp")


def test_no_bare_candidate_summary_sites():
    # Every summ/stats call in candidate scripts must be
    # wrapped by a naming call (flat or candidate) or be
    # the definition inside a naming helper — a missed
    # candidate row must fail here, not ship unnamed.
    wrappers = {"named_row", "candidate_named_row",
                "cand_summ", "_cand_summ", "cand_stats"}
    for name in CANDIDATE_SCRIPTS:
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        tree = ast.parse(src)
        wrapped = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Name) \
                    and node.func.id in wrappers:
                for sub in ast.walk(node):
                    wrapped.add(id(sub))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Name) and node.func.id in (
                        "summ", "stats", "_summ"):
                assert id(node) in wrapped, (name, node.lineno)
