import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.live.revival import (
    body_stop_level,
    find_breaker,
    godce_allow,
    has_bodybreak,
    has_engulfing,
    marco_entry,
    ote_zone,
    retest_edge_limit,
)

NAN, INF = float("nan"), float("inf")

def test_ote_degenerate_raises():
    for args in [(4000,4020,0),(4000,4020,2),(NAN,4020,1),(4000,INF,1),
                 (-4020,-4000,1),(4020,4000,1),(4000,4020,-1)]:
        with pytest.raises(ValueError):
            ote_zone(*args)
    assert ote_zone(4000,4020,1)[2] == pytest.approx(4006.0)

def test_direction_zero_never_short():
    assert all(math.isnan(x) for x in retest_edge_limit(4010,4000,0))
    assert all(math.isnan(x) for x in marco_entry(4000,3990,0,10))
    o=np.array([105.,100.]); c=np.array([100.,106.])
    assert math.isnan(body_stop_level(o,c,0,0,10))
    assert has_bodybreak(o,c,0,0,1,0) is False
    h=np.array([106.,107.]); l=np.array([99.,99.])
    assert has_engulfing(o,h,l,c,1,0) is False

def test_nan_atr_never_stop():
    assert all(math.isnan(x) for x in marco_entry(4000,3990,1,NAN))
    assert all(math.isnan(x) for x in marco_entry(4000,3990,1,-10))
    o=np.array([105.]); c=np.array([100.])
    assert math.isnan(body_stop_level(o,c,0,1,NAN))
    assert math.isnan(body_stop_level(o,c,0,1,-10))
    assert body_stop_level(o,c,0,1,10) == 98.5

def test_breaker_no_negative_wrap_or_corrupt():
    o=np.array([4005.]*4); h=np.array([4006.]*4)
    l=np.array([4009.,4009.,3995.,3995.]); c=np.array([4005.,4005.,3999.,3999.])
    assert find_breaker(o,h,l,c,0,3,4010,4000,1)["violation_idx"]==2
    assert find_breaker(o,h,l,c,-3,3,4010,4000,1) is None
    assert find_breaker(o,h,l,c,0,3,4000,4010,1) is None
    assert find_breaker(o,h,l,np.array([4005.,4005.,-INF,3999.]),0,3,4010,4000,1)["violation_idx"]==3

def test_bodybreak_negative_start_no_wrap():
    o=np.array([105.,100.]); c=np.array([100.,106.])
    assert has_bodybreak(o,c,0,-5,1,1) is False
    assert has_bodybreak(o,c,0,0,10**9,1) is True

def test_godce_degenerate_fail_open_not_crash():
    assert godce_allow(0,None)==(False,"invalid_direction")
    df=pd.DataFrame({"close":[1.]*20})
    assert godce_allow(1,df)==(True,"godce_no_data")
    df=pd.DataFrame({"open":[1.]*20,"high":[2.]*20,"low":[0.5]*20,"close":[NAN]*20})
    assert godce_allow(1,df)==(True,"godce_no_data")
