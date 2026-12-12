//! Analog forecaster + live scorecard. Mirrors reference/forecast_ref.py.
//!
//! "Find past H1 moments whose market STATE resembles now, and read off what
//! price did over the next H hours (in ATR units); rescale to today's ATR."
//! The output is a real distribution: quantiles of how far price can run up /
//! down / end, the odds of touching any price level, and the odds of a big
//! move (either side). It is walk-forward tested on 2 years of gold: ranges and
//! odds are well calibrated; DIRECTION is only weakly predictable (see README).

use crate::bar::Bar;
use crate::indicators::*;

pub const NF: usize = 8;
pub const WARM: usize = 520;
pub const QS: [f64; 5] = [0.1, 0.25, 0.5, 0.75, 0.9];
pub const HORIZONS: [usize; 3] = [4, 12, 24];
pub const BIG_ATR: f64 = 5.0;
pub const DEFAULT_K: usize = 250;

pub struct FeatureTable {
    pub f: Vec<[f64; NF]>,
    pub atr: Vec<f64>,
}

/// Features per H1 bar: vol regime, squeeze percentile, short trend,
/// 24h momentum, range position, longer trend, hour-of-day (sin, cos).
pub fn build_features(bars: &[Bar], offset_sec: i64) -> FeatureTable {
    let n = bars.len();
    let h: Vec<f64> = bars.iter().map(|b| b.high).collect();
    let l: Vec<f64> = bars.iter().map(|b| b.low).collect();
    let c: Vec<f64> = bars.iter().map(|b| b.close).collect();
    let atr = wilder_atr(bars, 14);
    let med = rolling(&atr, 500, 200, median);
    let sma = rolling(&c, 20, 20, |w| w.iter().sum::<f64>() / w.len() as f64);
    let sd = rolling(&c, 20, 20, |w| {
        let m = w.iter().sum::<f64>() / w.len() as f64;
        (w.iter().map(|x| (x - m) * (x - m)).sum::<f64>() / w.len() as f64).sqrt()
    });
    let bbw: Vec<f64> = (0..n).map(|i| 4.0 * sd[i] / sma[i]).collect();
    let bbw_pct = rolling(&bbw, 500, 200, |w| {
        let last = w[w.len() - 1];
        w.iter().filter(|&&x| last >= x).count() as f64 / w.len() as f64
    });
    let e20 = ema(&c, 20);
    let e50 = ema(&c, 50);
    let e120 = ema(&c, 120);
    let e480 = ema(&c, 480);
    let mn48 = rolling(&l, 48, 48, |w| w.iter().cloned().fold(f64::INFINITY, f64::min));
    let mx48 = rolling(&h, 48, 48, |w| w.iter().cloned().fold(f64::NEG_INFINITY, f64::max));
    let mut f = vec![[f64::NAN; NF]; n];
    for t in 0..n {
        let a = atr[t];
        if !a.is_finite() || t < 24 {
            continue;
        }
        let hour = ((bars[t].time - offset_sec).rem_euclid(86_400) / 3600) as f64;
        let ang = 2.0 * std::f64::consts::PI * hour / 24.0;
        f[t] = [
            (a / med[t]).ln(),
            bbw_pct[t],
            (e20[t] - e50[t]) / a,
            (c[t] - c[t - 24]) / a,
            (c[t] - mn48[t]) / (mx48[t] - mn48[t]).max(1e-9),
            (e120[t] - e480[t]) / a,
            ang.sin(),
            ang.cos(),
        ];
    }
    FeatureTable { f, atr }
}

/// What price did next, in ATR units: [max-up, max-down, net] over `hz` bars.
pub fn outcomes(bars: &[Bar], atr: &[f64], hz: usize) -> Vec<[f64; 3]> {
    let n = bars.len();
    let mut out = vec![[f64::NAN; 3]; n];
    for t in 0..n.saturating_sub(hz) {
        if !atr[t].is_finite() || atr[t] <= 0.0 {
            continue;
        }
        let mut mx = f64::NEG_INFINITY;
        let mut mn = f64::INFINITY;
        for b in &bars[t + 1..=t + hz] {
            if b.high > mx {
                mx = b.high;
            }
            if b.low < mn {
                mn = b.low;
            }
        }
        let c = bars[t].close;
        out[t] = [(mx - c) / atr[t], (c - mn) / atr[t], (bars[t + hz].close - c) / atr[t]];
    }
    out
}

fn interp(q: f64, xs_cw: &[f64], vals: &[f64]) -> f64 {
    let last = xs_cw.len() - 1;
    if q <= xs_cw[0] {
        return vals[0];
    }
    if q >= xs_cw[last] {
        return vals[last];
    }
    let mut i = 0;
    while i + 1 < xs_cw.len() && xs_cw[i + 1] <= q {
        i += 1;
    }
    let (x0, x1) = (xs_cw[i], xs_cw[i + 1]);
    vals[i] + (vals[i + 1] - vals[i]) * (q - x0) / (x1 - x0)
}

/// Weighted quantile (same definition as numpy.interp over centred cum-weights).
pub fn wquant(v: &[f64], w: &[f64], q: f64) -> f64 {
    let mut idx: Vec<usize> = (0..v.len()).collect();
    idx.sort_by(|&a, &b| v[a].partial_cmp(&v[b]).unwrap());
    let tot: f64 = w.iter().sum();
    let mut cum = 0.0;
    let mut cw: Vec<f64> = Vec::with_capacity(v.len());
    let mut xs: Vec<f64> = Vec::with_capacity(v.len());
    for &i in &idx {
        cw.push((cum + 0.5 * w[i]) / tot);
        cum += w[i];
        xs.push(v[i]);
    }
    interp(q, &cw, &xs)
}

#[derive(Clone, Debug)]
pub struct Forecast {
    pub horizon_h: usize,
    pub time: i64,
    pub price: f64,
    pub atr: f64,
    pub n_train: usize,
    pub n_analogs: usize,
    /// quantiles (10/25/50/75/90 %) of the max rise / max fall / net change, in POINTS
    pub up_q: [f64; 5],
    pub dn_q: [f64; 5],
    pub net_q: [f64; 5],
    pub p_net_pos: f64,
    pub p_big: f64,
    pub p_big_base: f64,
    pub big_atr: f64,
    /// (price level, probability price touches it within the horizon)
    pub touch_up: Vec<(f64, f64)>,
    pub touch_dn: Vec<(f64, f64)>,
}

#[allow(clippy::too_many_arguments)]
pub fn forecast(
    bars: &[Bar],
    table: &FeatureTable,
    y: &[[f64; 3]],
    t: usize,
    hz: usize,
    k: usize,
    big_atr: f64,
    levels_up: &[f64],
    levels_dn: &[f64],
) -> Option<Forecast> {
    if t >= bars.len() || t < WARM + hz {
        return None;
    }
    let fq = table.f[t];
    if fq.iter().any(|v| !v.is_finite()) {
        return None;
    }
    let atr_t = table.atr[t];
    if !(atr_t.is_finite() && atr_t > 0.0) {
        return None;
    }
    // training rows: outcome fully known by time t (j + hz <= t): no look-ahead
    let mut rows: Vec<usize> = Vec::new();
    for j in WARM..=(t - hz) {
        if table.f[j].iter().all(|v| v.is_finite()) && y[j].iter().all(|v| v.is_finite()) {
            rows.push(j);
        }
    }
    let m = rows.len();
    if m < 50 {
        return None;
    }
    let mut mu = [0.0_f64; NF];
    let mut sd = [0.0_f64; NF];
    for &j in &rows {
        for d in 0..NF {
            mu[d] += table.f[j][d];
        }
    }
    for d in 0..NF {
        mu[d] /= m as f64;
    }
    for &j in &rows {
        for d in 0..NF {
            let x = table.f[j][d] - mu[d];
            sd[d] += x * x;
        }
    }
    for d in 0..NF {
        sd[d] = (sd[d] / m as f64).sqrt() + 1e-9;
    }
    let mut wts = [1.0_f64; NF];
    wts[NF - 2] = 0.7;
    wts[NF - 1] = 0.7;
    let mut dist: Vec<(f64, usize)> = rows
        .iter()
        .map(|&j| {
            let mut s = 0.0;
            for d in 0..NF {
                let z = (table.f[j][d] - mu[d]) / sd[d];
                let q = (fq[d] - mu[d]) / sd[d];
                s += wts[d] * (z - q) * (z - q);
            }
            (s.sqrt(), j)
        })
        .collect();
    let kk = k.min(m - 1);
    dist.select_nth_unstable_by(kk, |a, b| a.0.partial_cmp(&b.0).unwrap());
    let sel = &dist[..kk];
    let dk = sel.iter().map(|x| x.0).fold(0.0_f64, f64::max) + 1e-9;
    let w: Vec<f64> = sel.iter().map(|x| (-(x.0 / dk).powi(2)).exp()).collect();
    let ups: Vec<f64> = sel.iter().map(|x| y[x.1][0]).collect();
    let dns: Vec<f64> = sel.iter().map(|x| y[x.1][1]).collect();
    let nets: Vec<f64> = sel.iter().map(|x| y[x.1][2]).collect();
    let wsum: f64 = w.iter().sum();

    let mut up_q = [0.0; 5];
    let mut dn_q = [0.0; 5];
    let mut net_q = [0.0; 5];
    for (i, &q) in QS.iter().enumerate() {
        up_q[i] = wquant(&ups, &w, q) * atr_t;
        dn_q[i] = wquant(&dns, &w, q) * atr_t;
        net_q[i] = wquant(&nets, &w, q) * atr_t;
    }
    let mut p_net_pos = 0.0;
    let mut p_big = 0.0;
    for i in 0..kk {
        if nets[i] > 0.0 {
            p_net_pos += w[i];
        }
        if ups[i].max(dns[i]) >= big_atr {
            p_big += w[i];
        }
    }
    let p_big_base = rows.iter().filter(|&&j| y[j][0].max(y[j][1]) >= big_atr).count() as f64
        / m as f64;
    let price = bars[t].close;
    let mut touch_up = Vec::new();
    for &lv in levels_up {
        let d = (lv - price) / atr_t;
        if d > 0.0 {
            let p: f64 = (0..kk).filter(|&i| ups[i] >= d).map(|i| w[i]).sum::<f64>() / wsum;
            touch_up.push((lv, p));
        }
    }
    let mut touch_dn = Vec::new();
    for &lv in levels_dn {
        let d = (price - lv) / atr_t;
        if d > 0.0 {
            let p: f64 = (0..kk).filter(|&i| dns[i] >= d).map(|i| w[i]).sum::<f64>() / wsum;
            touch_dn.push((lv, p));
        }
    }
    Some(Forecast {
        horizon_h: hz,
        time: bars[t].time,
        price,
        atr: atr_t,
        n_train: m,
        n_analogs: kk,
        up_q,
        dn_q,
        net_q,
        p_net_pos: p_net_pos / wsum,
        p_big: p_big / wsum,
        p_big_base,
        big_atr,
        touch_up,
        touch_dn,
    })
}

// ---------------------------------------------------------------- scorecard

#[derive(Clone, Debug)]
pub struct Pending {
    pub time: i64,
    pub hz: usize,
    pub price: f64,
    pub atr: f64,
    pub up_q: [f64; 5],
    pub dn_q: [f64; 5],
    pub net_q: [f64; 5],
    pub p_big: f64,
    pub big_atr: f64,
}

#[derive(Clone, Debug, Default)]
pub struct Score {
    pub n: u64,
    pub cov_up: [u64; 5],
    pub cov_dn: [u64; 5],
    pub cov_net: [u64; 5],
    pub big_hits: u64,
    pub sum_p_big: f64,
    pub brier_big: f64,
    /// since the last width recalibration
    pub recent_n: u64,
    pub recent_up90: u64,
    pub recent_dn90: u64,
}

/// Live accountability: every forecast is stored, then graded against what
/// price actually did. It displays; it never gates anything.
#[derive(Default)]
pub struct Scorecard {
    pub pending: Vec<Pending>,
    pub scores: [Score; 3],
}

impl Scorecard {
    pub fn register(&mut self, f: &Forecast) {
        self.pending.push(Pending {
            time: f.time,
            hz: f.horizon_h,
            price: f.price,
            atr: f.atr,
            up_q: f.up_q,
            dn_q: f.dn_q,
            net_q: f.net_q,
            p_big: f.p_big,
            big_atr: f.big_atr,
        });
        if self.pending.len() > 300 {
            let extra = self.pending.len() - 300;
            self.pending.drain(..extra);
        }
    }

    /// Grade every pending forecast whose horizon has fully elapsed.
    pub fn settle(&mut self, h1: &[Bar]) {
        let last_t = match h1.last() {
            Some(b) => b.time,
            None => return,
        };
        let mut keep: Vec<Pending> = Vec::new();
        for p in self.pending.drain(..) {
            let end = p.time + p.hz as i64 * 3600;
            if last_t < end {
                keep.push(p);
                continue;
            }
            let mut mx = f64::NEG_INFINITY;
            let mut mn = f64::INFINITY;
            let mut close = p.price;
            let mut got_close = false;
            for b in h1.iter().rev().take_while(|b| b.time > p.time) {
                if b.time > end {
                    continue;
                }
                if !got_close {
                    close = b.close;
                    got_close = true;
                }
                if b.high > mx {
                    mx = b.high;
                }
                if b.low < mn {
                    mn = b.low;
                }
            }
            if !got_close {
                continue;
            }
            let up = mx - p.price;
            let dn = p.price - mn;
            let net = close - p.price;
            let slot = match HORIZONS.iter().position(|&h| h == p.hz) {
                Some(s) => s,
                None => continue,
            };
            let s = &mut self.scores[slot];
            s.n += 1;
            for i in 0..5 {
                if up <= p.up_q[i] {
                    s.cov_up[i] += 1;
                }
                if dn <= p.dn_q[i] {
                    s.cov_dn[i] += 1;
                }
                if net <= p.net_q[i] {
                    s.cov_net[i] += 1;
                }
            }
            s.recent_n += 1;
            if up <= p.up_q[4] {
                s.recent_up90 += 1;
            }
            if dn <= p.dn_q[4] {
                s.recent_dn90 += 1;
            }
            let hit = if up.max(dn) >= p.big_atr * p.atr { 1.0 } else { 0.0 };
            s.big_hits += hit as u64;
            s.sum_p_big += p.p_big;
            s.brier_big += (p.p_big - hit) * (p.p_big - hit);
        }
        self.pending = keep;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::synth_h1;

    fn close(a: f64, b: f64, tol: f64) {
        assert!((a - b).abs() <= tol * (1.0 + b.abs()), "{} vs {}", a, b);
    }

    /// The Python reference (validated walk-forward on 2y of real gold) produced
    /// these numbers from the same synthetic series.
    #[test]
    fn matches_python_reference() {
        let bars = synth_h1(900, 2024);
        let table = build_features(&bars, 0);
        close(table.atr[899], 0.9556190671515875, 1e-9);
        let c: Vec<f64> = bars.iter().map(|b| b.close).collect();
        close(ema(&c, 20)[899], 3688.1843100378055, 1e-9);
        let gf = [
            0.053543542232603165,
            0.266,
            -0.673186957627921,
            -1.5344908297026798,
            0.4217774659807111,
            -3.273407578838851,
            0.8660254037844387,
            -0.4999999999999998,
        ];
        for d in 0..NF {
            close(table.f[800][d], gf[d], 1e-7);
        }
        let y = outcomes(&bars, &table.atr, 12);
        let price = bars[800].close;
        let atr = table.atr[800];
        let f = forecast(&bars, &table, &y, 800, 12, 60, 2.0, &[price + 1.5 * atr], &[]).unwrap();
        assert_eq!(f.n_train, 269);
        let up = [0.4368190958005895, 0.6103299200251405, 1.1967248436348585, 2.104209261383849, 2.816426369087442];
        let dn = [0.40731772837799834, 0.7695410038446555, 1.6670296507612228, 2.4869553863223484, 3.3151222431422602];
        let net = [-2.8570969090521983, -1.5172000776638654, -0.49045568319369987, 0.4774112109450381, 1.6152738634643624];
        for i in 0..5 {
            close(f.up_q[i], up[i], 1e-6);
            close(f.dn_q[i], dn[i], 1e-6);
            close(f.net_q[i], net[i], 1e-6);
        }
        close(f.p_net_pos, 0.3676827054695585, 1e-6);
        close(f.p_big, 0.598944892314919, 1e-6);
        close(f.p_big_base, 0.6617100371747212, 1e-9);
        close(f.touch_up[0].1, 0.37088860208979735, 1e-6);
    }

    #[test]
    fn no_lookahead_and_graceful_when_history_short() {
        let bars = synth_h1(300, 5);
        let table = build_features(&bars, 0);
        let y = outcomes(&bars, &table.atr, 12);
        assert!(forecast(&bars, &table, &y, 290, 12, 60, 5.0, &[], &[]).is_none());
    }

    #[test]
    fn quantiles_are_ordered_and_scorecard_grades() {
        let bars = synth_h1(1200, 77);
        let table = build_features(&bars, 0);
        let y = outcomes(&bars, &table.atr, 12);
        let f = forecast(&bars[..1000], &table, &y, 999, 12, 100, 5.0, &[], &[]).unwrap();
        for i in 0..4 {
            assert!(f.up_q[i] <= f.up_q[i + 1]);
            assert!(f.dn_q[i] <= f.dn_q[i + 1]);
            assert!(f.net_q[i] <= f.net_q[i + 1]);
        }
        assert!(f.p_big >= 0.0 && f.p_big <= 1.0);
        let mut sc = Scorecard::default();
        sc.register(&f);
        sc.settle(&bars[..1005]); // horizon not elapsed
        assert_eq!(sc.pending.len(), 1);
        sc.settle(&bars[..1100]); // elapsed
        assert_eq!(sc.pending.len(), 0);
        assert_eq!(sc.scores[1].n, 1);
    }
}
