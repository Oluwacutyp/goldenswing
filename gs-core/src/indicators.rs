//! Numeric building blocks. Mirrors reference/forecast_ref.py exactly.

use crate::bar::Bar;

/// Wilder ATR: seeded with the simple mean of the first `n` true ranges.
/// NaN until index n-1.
pub fn wilder_atr(bars: &[Bar], n: usize) -> Vec<f64> {
    let len = bars.len();
    let mut out = vec![f64::NAN; len];
    if n == 0 || len < n {
        return out;
    }
    let mut tr: Vec<f64> = Vec::with_capacity(len);
    for i in 0..len {
        let b = &bars[i];
        if i == 0 {
            tr.push(b.high - b.low);
        } else {
            let pc = bars[i - 1].close;
            tr.push((b.high - b.low).max((b.high - pc).abs()).max((b.low - pc).abs()));
        }
    }
    let nf = n as f64;
    let mut a: f64 = tr[..n].iter().sum::<f64>() / nf;
    out[n - 1] = a;
    for i in n..len {
        a = (a * (nf - 1.0) + tr[i]) / nf;
        out[i] = a;
    }
    out
}

/// EMA with alpha = 2/(n+1), seeded with the first value.
pub fn ema(x: &[f64], n: usize) -> Vec<f64> {
    let a = 2.0 / (n as f64 + 1.0);
    let mut out: Vec<f64> = Vec::with_capacity(x.len());
    for (i, &v) in x.iter().enumerate() {
        if i == 0 {
            out.push(v);
        } else {
            let p = out[i - 1];
            out.push(a * v + (1.0 - a) * p);
        }
    }
    out
}

pub fn median(v: &[f64]) -> f64 {
    let mut s = v.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let n = s.len();
    if n == 0 {
        return f64::NAN;
    }
    if n % 2 == 1 {
        s[n / 2]
    } else {
        (s[n / 2 - 1] + s[n / 2]) / 2.0
    }
}

/// Rolling window of up to `w` values ending at t (NaNs skipped); `f` is
/// applied when at least `minp` finite values are present and x[t] is finite.
pub fn rolling<F: Fn(&[f64]) -> f64>(x: &[f64], w: usize, minp: usize, f: F) -> Vec<f64> {
    let n = x.len();
    let mut out = vec![f64::NAN; n];
    let mut win: Vec<f64> = Vec::with_capacity(w);
    for t in 0..n {
        if !x[t].is_finite() {
            continue;
        }
        let start = (t + 1).saturating_sub(w);
        win.clear();
        win.extend(x[start..=t].iter().copied().filter(|v| v.is_finite()));
        if win.len() >= minp {
            out[t] = f(&win);
        }
    }
    out
}

/// Percentile rank (0..1) of the LAST finite value among the last `w`
/// finite values; NaN if fewer than `minp`.
pub fn pct_rank_last(x: &[f64], w: usize, minp: usize) -> f64 {
    let n = x.len();
    if n == 0 || !x[n - 1].is_finite() {
        return f64::NAN;
    }
    let start = n.saturating_sub(w);
    let win: Vec<f64> = x[start..].iter().copied().filter(|v| v.is_finite()).collect();
    if win.len() < minp {
        return f64::NAN;
    }
    let last = x[n - 1];
    win.iter().filter(|&&v| last >= v).count() as f64 / win.len() as f64
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bar(h: f64, l: f64, c: f64) -> Bar {
        Bar { time: 0, open: c, high: h, low: l, close: c, tick_vol: 1.0, spread: 0.0 }
    }

    #[test]
    fn atr_of_constant_range_is_that_range() {
        let bars: Vec<Bar> = (0..40).map(|_| bar(11.0, 9.0, 10.0)).collect();
        let a = wilder_atr(&bars, 14);
        assert!(a[12].is_nan());
        assert!((a[13] - 2.0).abs() < 1e-12);
        assert!((a[39] - 2.0).abs() < 1e-12);
    }

    #[test]
    fn ema_of_constant_is_constant_and_median_works() {
        let e = ema(&[5.0; 30], 20);
        assert!(e.iter().all(|v| (v - 5.0).abs() < 1e-12));
        assert_eq!(median(&[3.0, 1.0, 2.0]), 2.0);
        assert_eq!(median(&[4.0, 1.0, 2.0, 3.0]), 2.5);
    }

    #[test]
    fn rolling_and_rank() {
        let x: Vec<f64> = (1..=10).map(|v| v as f64).collect();
        let s = rolling(&x, 3, 3, |w| w.iter().sum::<f64>());
        assert!(s[1].is_nan());
        assert_eq!(s[2], 6.0);
        assert_eq!(s[9], 27.0);
        assert_eq!(pct_rank_last(&x, 10, 5), 1.0);
        assert_eq!(pct_rank_last(&[5.0, 1.0, 2.0, 3.0], 4, 2), 0.75);
    }
}
