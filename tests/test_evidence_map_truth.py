"""Evidence-map truth guards (evidence lane, 2026-12-12).

Computed, not pinned: keys must equal the registry, every
desk-native authority clock must equal the spec's native_tf,
every row carries a note, and no row may claim UNVALIDATED /
SHADOW — measured earners register live, stale wording is a
defect (qm_m15/qm_m15_daily said UNVALIDATED after the
qmlevels lane measured them).
"""
import re

from goldenswing.execution import playbook_registry as reg
from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE


def _specs():
    out = {}
    for name in ("NATIVE_SPECS", "ROSTER_SPECS", "AUCTION_SPECS",
                 "RANGE_SPECS", "REVERSION_SPECS", "SESSION_SPECS",
                 "TREND_SPECS", "VOL_SPECS"):
        for spec in getattr(reg, name):
            out[spec.name] = spec
    return out


def test_evidence_keys_equal_registry():
    assert set(PLAYBOOK_EVIDENCE) == set(reg.PLAYBOOK_NAMES)
    assert len(PLAYBOOK_EVIDENCE) == len(reg.PLAYBOOK_NAMES)


def test_authority_clock_matches_spec():
    for name, spec in _specs().items():
        authority = PLAYBOOK_EVIDENCE[name]["authority"]
        match = re.search(r"desk-native (M\d+|H\d+|D1) route",
                          authority)
        if match:
            assert match.group(1) == spec.native_tf, name
        if spec.route == "h1_roster":
            assert "h1_trigger" in authority, name


def test_every_row_has_note_and_no_stale_claims():
    for name, row in PLAYBOOK_EVIDENCE.items():
        assert row["notes"].strip(), name
        assert "UNVALIDATED" not in row["notes"], name
        assert "SHADOW" not in row["authority"], name
