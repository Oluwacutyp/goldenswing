"""Respelled-dupe guard vs the producer's own vocabulary.

Round16 identity compacts included ambiguous transform
readings (caesar/reversed/atbash/rot13) of every segment,
so honest MTF columns collided with each other: m1_ret20
beside w1_ret20 share shift readings neither states, and
evaluate_fresh refused its own frame.  Ambiguous
transforms match closed vocabularies only; arbitrary-name
identity is plain plus unambiguous readings, and a dupe
must claim a sibling's plain identity.
"""
import base64

from goldenswing.forecast.fresh_pipeline import _respelled_dupes
from goldenswing.forecast.trading import _respelled_dupes as _trading_dupes

_MTF_COLS = [
    f"{tf}_{suffix}"
    for tf in ("m1", "m3", "m5", "m15", "m30",
               "h1", "h2", "h4", "d1", "w1")
    for suffix in ("ret1", "ret5", "ret20", "atr_n",
                   "atr_pct", "trend", "pos",
                   "range_pos", "body")
] + [
    "swing_range_pos_120", "swing_range_pos_240",
    "swing_range_pos_480", "dist_swing_low_atr",
    "range_width_atr_480",
]


def test_producer_mtf_vocabulary_is_not_a_dupe():
    assert _respelled_dupes(_MTF_COLS) is False
    assert _trading_dupes(_MTF_COLS) is False


def test_plain_respelled_twin_still_refused():
    assert _respelled_dupes(["h1_trend", "h1-trend"]) is True
    assert _trading_dupes(["h1_trend", "h1-trend"]) is True
    assert _respelled_dupes(["h1_trend", "h1_trend"]) is True


def test_encoded_twin_still_refused():
    twin = base64.b64encode(b"h1_trend").decode()
    assert _respelled_dupes(["h1_trend", twin]) is True
    assert _trading_dupes(["h1_trend", twin]) is True


def test_honest_neighbours_survive():
    assert _respelled_dupes(["ens_up", "ens_dn"]) is False
    assert _respelled_dupes(["m1_pos", "w1_pos"]) is False
