"""Owner live 2026-12-14: TAKE killzone_open SHORT 3719.9/3730.6
and TAKE inversion SHORT 3670.7/3699.4, zone 3667.9-3671.5,
validity stop 3676.2 entry 3668.2 — signals never got taken.
TAKE must mean order attempted/placed or named refusal in alert."""
import inspect
from pathlib import Path

from goldenswing.execution import mt5_runner as R
from goldenswing.execution.mt5 import select_order_type

SRC = Path(R.__file__).read_text()


def test_owner_payloads_order_selection_named():
    # killzone: price at validity entry, entry 51.7 above = resting
    # sell limit far from price, not a taken trade.
    kind, level, why = select_order_type(
        direction=-1, price=3668.2, entry_ref=3719.9,
        zone={"bottom": 3667.9, "top": 3671.5}, atr=20.0,
        intent_family="limit")
    assert kind == "limit" and level == 3719.9 and why
    # inversion: price above zone top+tol = zone failed invalid.
    kind2, _, why2 = select_order_type(
        direction=-1, price=3680.0, entry_ref=3670.7,
        zone={"bottom": 3667.9, "top": 3671.5}, atr=20.0,
        intent_family="limit")
    assert kind2 == "invalid" and "zone failed" in why2


def test_take_card_sent_after_dispatch_with_outcome():
    card = SRC.index('✅ TAKE')
    dispatch = SRC.index("self._place_live_order(\n                    pb, sig, stats, verdict=verdict,")
    assert card > dispatch, "TAKE alert fires before order attempt"
    assert "NOT TAKEN" in SRC


def test_announce_covers_layer_and_rejected():
    src = inspect.getsource(R.MT5Runner._announce_assessment) \
        if hasattr(R, "MT5Runner") else SRC[SRC.index(
            "def _announce_assessment"):SRC.index(
            "def _emit_trigger_event")]
    assert "layer_no_order" in src and "rejected" in src


def test_validity_incoherence_named():
    assert "validity geometry differs" in SRC
