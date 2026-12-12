//! Three desks, each trading its own timeframes on its own clock. They are
//! independent (own trigger, own stop logic, own position slot) but all obey
//! the D1+H4 anchor from `relations` - the one cross-timeframe rule the data
//! supports. Entry rules below are DESIGN, not proven edge: the live scorecard
//! (per-desk R) is the judge.

use crate::analyst::ChartState;
use crate::forecast::Forecast;
use crate::relations::{nearest_target, stop_for, Relations};
use crate::tf::Tf;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum DeskId {
    Swing,
    Intraday,
    Scalp,
}

pub const DESKS: [DeskId; 3] = [DeskId::Swing, DeskId::Intraday, DeskId::Scalp];

impl DeskId {
    pub fn name(self) -> &'static str {
        match self {
            DeskId::Swing => "swing",
            DeskId::Intraday => "intraday",
            DeskId::Scalp => "scalp",
        }
    }
    pub fn code(self) -> &'static str {
        match self {
            DeskId::Swing => "S",
            DeskId::Intraday => "I",
            DeskId::Scalp => "C",
        }
    }
    /// the timeframe whose bar close wakes this desk
    pub fn trigger_tf(self) -> Tf {
        match self {
            DeskId::Swing => Tf::H2,
            DeskId::Intraday => Tf::M15,
            DeskId::Scalp => Tf::M5,
        }
    }
    pub fn max_hold_secs(self) -> i64 {
        match self {
            DeskId::Swing => 72 * 3600,
            DeskId::Intraday => 12 * 3600,
            DeskId::Scalp => 3600,
        }
    }
    fn forecast_hz(self) -> usize {
        match self {
            DeskId::Swing => 24,
            DeskId::Intraday => 12,
            DeskId::Scalp => 4,
        }
    }
}

#[derive(Clone, Debug)]
pub struct Plan {
    pub desk: DeskId,
    pub dir: i8,
    pub entry: f64,
    pub sl: f64,
    pub tp: f64,
    pub rr: f64,
    pub trigger_time: i64,
    pub why: String,
    /// nearest liquidity pool target (<= 6R away), if any
    pub pool_tp: Option<f64>,
    /// volatility regime of the trigger timeframe (for learning buckets)
    pub regime: &'static str,
}

impl Plan {
    pub fn risk(&self) -> f64 {
        (self.entry - self.sl).abs()
    }
}

fn st(states: &[Option<ChartState>], tf: Tf) -> Option<&ChartState> {
    states[tf.index()].as_ref()
}

fn breaks_in_dir(ev: &str, d: i8) -> bool {
    if d > 0 {
        ev == "BOS_UP" || ev == "CHOCH_UP"
    } else {
        ev == "BOS_DOWN" || ev == "CHOCH_DOWN"
    }
}

#[allow(clippy::too_many_arguments)]
fn build_plan(
    desk: DeskId,
    d: i8,
    price: f64,
    sl: f64,
    states: &[Option<ChartState>],
    tgt_tfs: &[Tf],
    min_rr: f64,
    fallback_rr: f64,
    fcs: &[Forecast],
    regime: &'static str,
    trigger_time: i64,
    why: String,
) -> Option<Plan> {
    let df = d as f64;
    let risk = (price - sl).abs();
    if risk <= 0.0 {
        return None;
    }
    let mut tp = price + df * fallback_rr * risk;
    let mut tag = "rr";
    let mut pool_tp: Option<f64> = None;
    if let Some((lv, _tf, kind)) = nearest_target(states, d, price, min_rr * risk, tgt_tfs) {
        if (lv - price).abs() <= 6.0 * risk {
            tp = lv;
            tag = kind;
            pool_tp = Some(lv);
        }
    }
    // keep the target inside what the forecaster says is reachable (75th pct of max excursion)
    if let Some(f) = fcs.iter().find(|f| f.horizon_h == desk.forecast_hz()) {
        let reach = if d > 0 { f.up_q[3] } else { f.dn_q[3] };
        if (tp - price).abs() > reach {
            tp = price + df * reach;
            tag = "forecast_reach";
        }
    }
    let rr = (tp - price).abs() / risk;
    if rr < min_rr {
        return None;
    }
    Some(Plan {
        desk,
        dir: d,
        entry: price,
        sl,
        tp,
        rr,
        trigger_time,
        why: format!("{} | stop {:.2} target {:.2} ({}) RR {:.1}", why, sl, tp, tag, rr),
        pool_tp,
        regime,
    })
}

pub fn evaluate(
    desk: DeskId,
    states: &[Option<ChartState>],
    rel: &Relations,
    fcs: &[Forecast],
    price: f64,
    utc_hour: u32,
    spread: f64,
) -> Option<Plan> {
    let d = rel.anchor;
    if d == 0 {
        return None;
    }
    let df = d as f64;
    match desk {
        DeskId::Swing => {
            let h2 = st(states, Tf::H2)?;
            if h2.bias * df < 0.15 {
                return None;
            }
            let loc_ok = if d > 0 { h2.range_pos < 0.8 } else { h2.range_pos > 0.2 };
            if !loc_ok {
                return None;
            }
            let sl = stop_for(states, d, Tf::H4, price, 1.0, 3.0)?;
            build_plan(
                desk, d, price, sl, states, &[Tf::D1, Tf::H4], 1.5, 2.5, fcs, h2.regime, h2.time,
                format!("D1+H4 anchor {:+}, H2 bias {:+.2}, not extended", d, h2.bias),
            )
        }
        DeskId::Intraday => {
            let h1 = st(states, Tf::H1)?;
            let m15 = st(states, Tf::M15)?;
            if h1.bias * df < 0.1 || !breaks_in_dir(m15.event, d) || !m15.fresh || m15.momentum * df <= 0.0 {
                return None;
            }
            let loc_ok = if d > 0 { h1.range_pos < 0.85 } else { h1.range_pos > 0.15 };
            if !loc_ok || spread > 0.2 * m15.atr {
                return None;
            }
            let sl = stop_for(states, d, Tf::M15, price, 1.2, 3.5)?;
            build_plan(
                desk, d, price, sl, states, &[Tf::H1, Tf::H4], 1.5, 2.0, fcs, m15.regime, m15.time,
                format!("anchor {:+}, H1 bias {:+.2}, M15 {}", d, h1.bias, m15.event),
            )
        }
        DeskId::Scalp => {
            if !(7..17).contains(&utc_hour) {
                return None;
            }
            let h1 = st(states, Tf::H1)?;
            let m5 = st(states, Tf::M5)?;
            let m1 = st(states, Tf::M1)?;
            if !breaks_in_dir(m5.event, d)
                || !m5.fresh
                || m5.bias * df < 0.1
                || m1.bias * df <= 0.0
                || h1.bias * df < 0.05
                || spread > 0.2 * m5.atr
            {
                return None;
            }
            let sl = stop_for(states, d, Tf::M5, price, 1.0, 2.5)?;
            build_plan(
                desk, d, price, sl, states, &[Tf::M15, Tf::H1], 1.4, 1.6, fcs, m5.regime, m5.time,
                format!("anchor {:+}, H1 {:+.2}, M5 {}, M1 {:+.2}", d, h1.bias, m5.event, m1.bias),
            )
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::relations::relate;
    use crate::testutil::states_all;

    fn set(states: &mut [Option<ChartState>], tf: Tf, f: impl Fn(&mut ChartState)) {
        f(states[tf.index()].as_mut().unwrap());
    }

    #[test]
    fn intraday_trades_with_anchor_on_m15_break() {
        let mut s = states_all(0.5, 4000.0);
        set(&mut s, Tf::M15, |c| { c.event = "BOS_UP"; c.fresh = true; });
        let rel = relate(&s);
        let p = evaluate(DeskId::Intraday, &s, &rel, &[], 4000.0, 10, 0.2).expect("plan");
        assert_eq!(p.dir, 1);
        assert!(p.sl < 4000.0 && p.tp > 4000.0);
        assert!(p.rr >= 1.5);
        // against the anchor: M15 breaks DOWN while anchor is up -> no trade
        let mut s2 = states_all(0.5, 4000.0);
        set(&mut s2, Tf::M15, |c| { c.event = "BOS_DOWN"; c.fresh = true; });
        assert!(evaluate(DeskId::Intraday, &s2, &relate(&s2), &[], 4000.0, 10, 0.2).is_none());
        // no anchor (D1 and H4 disagree) -> no trade at all
        let mut s3 = states_all(0.5, 4000.0);
        set(&mut s3, Tf::H4, |c| c.bias = -0.5);
        set(&mut s3, Tf::M15, |c| { c.event = "BOS_UP"; c.fresh = true; });
        assert!(evaluate(DeskId::Intraday, &s3, &relate(&s3), &[], 4000.0, 10, 0.2).is_none());
        // wide spread blocks it
        assert!(evaluate(DeskId::Intraday, &s, &rel, &[], 4000.0, 10, 5.0).is_none());
    }

    #[test]
    fn short_side_mirrors_and_scalp_respects_session() {
        let mut s = states_all(-0.5, 4000.0);
        set(&mut s, Tf::M5, |c| { c.event = "BOS_DOWN"; c.fresh = true; });
        let rel = relate(&s);
        let p = evaluate(DeskId::Scalp, &s, &rel, &[], 4000.0, 9, 0.1).expect("scalp plan");
        assert_eq!(p.dir, -1);
        assert!(p.sl > 4000.0 && p.tp < 4000.0);
        assert!(evaluate(DeskId::Scalp, &s, &rel, &[], 4000.0, 22, 0.1).is_none()); // outside session
    }

    #[test]
    fn swing_skips_when_extended() {
        let mut s = states_all(0.5, 4000.0);
        let rel = relate(&s);
        assert!(evaluate(DeskId::Swing, &s, &rel, &[], 4000.0, 10, 0.2).is_some());
        set(&mut s, Tf::H2, |c| c.range_pos = 0.95);
        assert!(evaluate(DeskId::Swing, &s, &rel, &[], 4000.0, 10, 0.2).is_none());
    }
}
