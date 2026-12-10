//! The relation layer: how the nine analysts' reads fit together.
//!
//! Evidence (reference/relations_research.py, 2y of gold, discovery half vs
//! untouched test half): lower-timeframe reversal signals traded AGAINST the
//! higher-timeframe bias lost ~0.4 ATR per trade in BOTH halves; nothing else
//! was reliably significant. So the one hard rule here is: the D1+H4 anchor
//! decides which side the desks may trade.

use crate::analyst::ChartState;
use crate::tf::Tf;

#[derive(Clone, Debug)]
pub struct Relations {
    /// +1 / -1 when D1 and H4 agree (each |bias| > 0.15), else 0 (no trade side)
    pub anchor: i8,
    pub anchor_strength: f64,
    /// weighted mean bias across all timeframes, -1..1
    pub alignment: f64,
    pub bias: [f64; 9],
}

pub fn relate(st: &[Option<ChartState>]) -> Relations {
    let mut bias = [f64::NAN; 9];
    for tf in Tf::ALL {
        if let Some(s) = &st[tf.index()] {
            bias[tf.index()] = s.bias;
        }
    }
    let d = bias[Tf::D1.index()];
    let h4 = bias[Tf::H4.index()];
    let (anchor, anchor_strength) =
        if d.is_finite() && h4.is_finite() && d * h4 > 0.0 && d.abs() > 0.15 && h4.abs() > 0.15 {
            (if d > 0.0 { 1 } else { -1 }, (d.abs() + h4.abs()) / 2.0)
        } else {
            (0, 0.0)
        };
    let weights = [0.5, 0.5, 1.0, 1.5, 1.5, 2.0, 2.0, 3.0, 3.0]; // M1 M3 M5 M15 M30 H1 H2 H4 D1
    let (mut num, mut den) = (0.0, 0.0);
    for i in 0..9 {
        if bias[i].is_finite() {
            num += weights[i] * bias[i];
            den += weights[i];
        }
    }
    Relations {
        anchor,
        anchor_strength,
        alignment: if den > 0.0 { num / den } else { 0.0 },
        bias,
    }
}

/// Nearest liquidity level in direction `d` at least `min_dist` away, among `tfs`.
pub fn nearest_target(
    st: &[Option<ChartState>],
    d: i8,
    price: f64,
    min_dist: f64,
    tfs: &[Tf],
) -> Option<(f64, Tf, &'static str)> {
    let mut best: Option<(f64, Tf, &'static str)> = None;
    for &tf in tfs {
        if let Some(s) = &st[tf.index()] {
            let levels = if d > 0 { &s.above } else { &s.below };
            for l in levels {
                let dist = (l.price - price) * d as f64;
                if dist >= min_dist {
                    let better = match best {
                        None => true,
                        Some((p, _, _)) => dist < (p - price) * d as f64,
                    };
                    if better {
                        best = Some((l.price, tf, l.kind));
                    }
                }
            }
        }
    }
    best
}

/// Protective stop beyond the last opposite swing of `tf` (else 1.5 ATR),
/// clamped to [min_mult, max_mult] ATR; None when the swing stop is too far.
pub fn stop_for(
    st: &[Option<ChartState>],
    d: i8,
    tf: Tf,
    price: f64,
    min_mult: f64,
    max_mult: f64,
) -> Option<f64> {
    let s = st[tf.index()].as_ref()?;
    let atr = s.atr;
    let df = d as f64;
    let swing = if d > 0 {
        s.pivot_low.map(|p| p.1).filter(|&p| p < price)
    } else {
        s.pivot_high.map(|p| p.1).filter(|&p| p > price)
    };
    let mut sl = match swing {
        Some(p) => p - df * 0.15 * atr,
        None => price - df * 1.5 * atr,
    };
    let dist = (price - sl).abs();
    if dist < min_mult * atr {
        sl = price - df * min_mult * atr;
    } else if dist > max_mult * atr {
        return None;
    }
    Some(sl)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::states_all;

    #[test]
    fn anchor_needs_d1_and_h4_to_agree() {
        let up = states_all(0.5, 4000.0);
        let r = relate(&up);
        assert_eq!(r.anchor, 1);
        assert!(r.alignment > 0.4);
        let mut mixed = states_all(0.5, 4000.0);
        mixed[Tf::H4.index()].as_mut().unwrap().bias = -0.5;
        assert_eq!(relate(&mixed).anchor, 0);
        let mut weak = states_all(0.5, 4000.0);
        weak[Tf::D1.index()].as_mut().unwrap().bias = 0.1;
        assert_eq!(relate(&weak).anchor, 0);
        let down = states_all(-0.5, 4000.0);
        assert_eq!(relate(&down).anchor, -1);
        let none: Vec<Option<ChartState>> = vec![None; 9];
        assert_eq!(relate(&none).anchor, 0);
    }

    #[test]
    fn stop_and_target_helpers() {
        let st = states_all(0.5, 4000.0);
        // M15 ATR 5: pivot_low = 3990 -> stop 3990 - 0.75 = 3989.25 (dist 10.75 = 2.15 ATR, ok)
        let sl = stop_for(&st, 1, Tf::M15, 4000.0, 1.2, 3.5).unwrap();
        assert!((sl - 3989.25).abs() < 1e-9, "{sl}");
        // swing stop beyond the max multiple is refused
        assert!(stop_for(&st, 1, Tf::M15, 4000.0, 0.5, 1.0).is_none());
        // nearest pool above: H1 (atr 10) eq_high at 4080; H4 (atr 20) at 4160
        let (lv, tf, kind) = nearest_target(&st, 1, 4000.0, 15.0, &[Tf::H1, Tf::H4]).unwrap();
        assert_eq!((lv, tf, kind), (4080.0, Tf::H1, "eq_high"));
        let (lv, _, _) = nearest_target(&st, 1, 4000.0, 100.0, &[Tf::H1, Tf::H4]).unwrap();
        assert_eq!(lv, 4160.0);
        let (lv, _, _) = nearest_target(&st, -1, 4000.0, 15.0, &[Tf::H1]).unwrap();
        assert_eq!(lv, 3920.0);
    }
}
