//! Deterministic synthetic data shared by tests (compiled only for tests).
//! The generator is mirrored in reference/golden.py.

use crate::bar::Bar;

pub const START: i64 = 86_400 * 20_000;

pub struct Lcg(pub u64);

impl Lcg {
    pub fn f(&mut self) -> f64 {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        ((self.0 >> 33) as f64) / ((1u64 << 31) as f64)
    }
}

/// n hourly bars, 3 random draws per bar (close, high, low) - same as golden.py.
pub fn synth_h1(n: usize, seed: u64) -> Vec<Bar> {
    let mut rng = Lcg(seed);
    let mut px = 3700.0_f64;
    let mut out = Vec::with_capacity(n);
    for k in 0..n {
        let o = px;
        let c = o + (rng.f() - 0.5) * 2.0;
        let h = o.max(c) + rng.f() * 0.5;
        let l = o.min(c) - rng.f() * 0.5;
        px = c;
        out.push(Bar {
            time: START + k as i64 * 3600,
            open: o,
            high: h,
            low: l,
            close: c,
            tick_vol: 100.0,
            spread: 10.0,
        });
    }
    out
}

/// Hand-built chart state for tests.
pub fn state(
    tf: crate::tf::Tf,
    bias: f64,
    event: &'static str,
    range_pos: f64,
    atr: f64,
    close: f64,
) -> crate::analyst::ChartState {
    crate::analyst::ChartState {
        tf,
        time: START,
        close,
        atr,
        atr_pct: 0.5,
        bbw_pct: 0.5,
        regime: "normal",
        trend: if bias > 0.15 { "up" } else if bias < -0.15 { "down" } else { "range" },
        ema_sep: bias * 2.0,
        momentum: bias * 3.0,
        range_pos,
        pivot_high: Some((START, close + 2.0 * atr)),
        pivot_low: Some((START, close - 2.0 * atr)),
        event,
        fresh: event != "NONE",
        above: vec![crate::analyst::Level { price: close + 8.0 * atr, count: 2, kind: "eq_high" }],
        below: vec![crate::analyst::Level { price: close - 8.0 * atr, count: 2, kind: "eq_low" }],
        fvgs: Vec::new(),
        bias,
    }
}

/// A full set of nine states, all with the same bias (tests then tweak a few).
pub fn states_all(bias: f64, close: f64) -> Vec<Option<crate::analyst::ChartState>> {
    use crate::tf::Tf;
    Tf::ALL
        .iter()
        .map(|&tf| {
            let atr = match tf {
                Tf::D1 => 40.0,
                Tf::H4 => 20.0,
                Tf::H2 => 15.0,
                Tf::H1 => 10.0,
                Tf::M30 => 7.0,
                Tf::M15 => 5.0,
                Tf::M5 => 3.0,
                Tf::M3 => 2.0,
                Tf::M1 => 1.0,
            };
            Some(state(tf, bias, "NONE", 0.5, atr, close))
        })
        .collect()
}
