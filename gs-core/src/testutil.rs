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
