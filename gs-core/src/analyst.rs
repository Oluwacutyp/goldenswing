//! One analyst per timeframe. Each reads ONLY its own timeframe's closed bars
//! and produces a full chart state: trend, structure events, liquidity pools,
//! fair-value gaps, volatility regime, momentum. Analysts never wait on each
//! other (they run in parallel); relating them is the next layer's job.

use crate::bar::Bar;
use crate::indicators::*;
use crate::tf::Tf;

pub const WINDOW: usize = 700;

#[derive(Clone, Debug)]
pub struct Level {
    pub price: f64,
    pub count: u32,
    pub kind: &'static str,
}

#[derive(Clone, Debug)]
pub struct Fvg {
    pub bullish: bool,
    pub lo: f64,
    pub hi: f64,
    pub time: i64,
}

#[derive(Clone, Debug)]
pub struct ChartState {
    pub tf: Tf,
    pub time: i64,
    pub close: f64,
    pub atr: f64,
    pub atr_pct: f64,
    pub bbw_pct: f64,
    pub regime: &'static str,
    pub trend: &'static str,
    pub ema_sep: f64,
    pub momentum: f64,
    pub range_pos: f64,
    pub pivot_high: Option<(i64, f64)>,
    pub pivot_low: Option<(i64, f64)>,
    pub event: &'static str,
    /// the break happened on THIS bar (previous close was not already beyond the swing)
    pub fresh: bool,
    pub above: Vec<Level>,
    pub below: Vec<Level>,
    pub fvgs: Vec<Fvg>,
    /// -1..+1 descriptive lean of this timeframe (trend + EMA separation + momentum)
    pub bias: f64,
}

/// Confirmed swing points: strictly higher than the n bars before, at least
/// as high as the n bars after (mirrored for lows). Returns (index, price).
pub fn pivots(bars: &[Bar], n: usize) -> (Vec<(usize, f64)>, Vec<(usize, f64)>) {
    let len = bars.len();
    let mut hs = Vec::new();
    let mut ls = Vec::new();
    if len < 2 * n + 1 {
        return (hs, ls);
    }
    for i in n..(len - n) {
        let hi = bars[i].high;
        let lo = bars[i].low;
        let left_h = bars[i - n..i].iter().all(|b| hi > b.high);
        let right_h = bars[i + 1..=i + n].iter().all(|b| hi >= b.high);
        if left_h && right_h {
            hs.push((i, hi));
        }
        let left_l = bars[i - n..i].iter().all(|b| lo < b.low);
        let right_l = bars[i + 1..=i + n].iter().all(|b| lo <= b.low);
        if left_l && right_l {
            ls.push((i, lo));
        }
    }
    (hs, ls)
}

/// Cluster nearby prices (within `tol`); clusters of 2+ are "equal" pools.
pub fn group_levels(prices: &[f64], tol: f64) -> Vec<(f64, u32)> {
    let mut p: Vec<f64> = prices.iter().copied().filter(|x| x.is_finite()).collect();
    p.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let mut out: Vec<(f64, u32)> = Vec::new();
    let mut i = 0;
    while i < p.len() {
        let first = p[i];
        let mut sum = first;
        let mut cnt = 1u32;
        let mut j = i + 1;
        while j < p.len() && p[j] - first <= tol {
            sum += p[j];
            cnt += 1;
            j += 1;
        }
        out.push((sum / cnt as f64, cnt));
        i = j;
    }
    out
}

/// Unfilled fair-value gaps in the last `lookback` bars (>= 0.3 ATR).
pub fn find_fvgs(bars: &[Bar], atr: f64, lookback: usize) -> Vec<Fvg> {
    let n = bars.len();
    let start = n.saturating_sub(lookback);
    let mut bull: Vec<Fvg> = Vec::new();
    let mut bear: Vec<Fvg> = Vec::new();
    let min_size = 0.3 * atr;
    let mut i = start + 2;
    while i < n {
        let (b0, b2) = (&bars[i - 2], &bars[i]);
        if b2.low > b0.high && b2.low - b0.high >= min_size {
            let (lo, hi) = (b0.high, b2.low);
            if !bars[i + 1..].iter().any(|b| b.low <= lo) {
                bull.push(Fvg { bullish: true, lo, hi, time: bars[i - 1].time });
            }
        }
        if b2.high < b0.low && b0.low - b2.high >= min_size {
            let (lo, hi) = (b2.high, b0.low);
            if !bars[i + 1..].iter().any(|b| b.high >= hi) {
                bear.push(Fvg { bullish: false, lo, hi, time: bars[i - 1].time });
            }
        }
        i += 1;
    }
    let keep = |v: Vec<Fvg>| -> Vec<Fvg> {
        let skip = v.len().saturating_sub(4);
        v.into_iter().skip(skip).collect()
    };
    let mut out = keep(bull);
    out.extend(keep(bear));
    out
}

pub fn analyse(tf: Tf, all: &[Bar]) -> Option<ChartState> {
    if all.len() < 40 {
        return None;
    }
    let bars = if all.len() > WINDOW { &all[all.len() - WINDOW..] } else { all };
    let n = bars.len();
    let atr_series = wilder_atr(bars, 14);
    let a = atr_series[n - 1];
    if !a.is_finite() || a <= 0.0 {
        return None;
    }
    let c: Vec<f64> = bars.iter().map(|b| b.close).collect();
    let last = bars[n - 1];
    let close = last.close;

    let atr_pct = pct_rank_last(&atr_series, 500, 30);
    let sma = rolling(&c, 20, 20, |w| w.iter().sum::<f64>() / w.len() as f64);
    let sd = rolling(&c, 20, 20, |w| {
        let m = w.iter().sum::<f64>() / w.len() as f64;
        (w.iter().map(|x| (x - m) * (x - m)).sum::<f64>() / w.len() as f64).sqrt()
    });
    let bbw: Vec<f64> = (0..n).map(|i| 4.0 * sd[i] / sma[i]).collect();
    let bbw_pct = pct_rank_last(&bbw, 500, 30);
    let regime = if bbw_pct < 0.2 {
        "squeeze"
    } else if atr_pct > 0.8 {
        "expansion"
    } else {
        "normal"
    };

    let e20 = ema(&c, 20);
    let e50 = ema(&c, 50);
    let ema_sep = (e20[n - 1] - e50[n - 1]) / a;
    let momentum = if n > 10 { (c[n - 1] - c[n - 11]) / a } else { f64::NAN };
    let w48 = &bars[n.saturating_sub(48)..];
    let hi48 = w48.iter().map(|b| b.high).fold(f64::NEG_INFINITY, f64::max);
    let lo48 = w48.iter().map(|b| b.low).fold(f64::INFINITY, f64::min);
    let range_pos = (close - lo48) / (hi48 - lo48).max(1e-9);

    let (ph, pl) = pivots(bars, 3);
    let last_two = |v: &Vec<(usize, f64)>| -> Option<(f64, f64)> {
        if v.len() >= 2 {
            Some((v[v.len() - 2].1, v[v.len() - 1].1))
        } else {
            None
        }
    };
    let trend = match (last_two(&ph), last_two(&pl)) {
        (Some((h1, h2)), Some((l1, l2))) => {
            if h2 > h1 && l2 > l1 {
                "up"
            } else if h2 < h1 && l2 < l1 {
                "down"
            } else {
                "range"
            }
        }
        _ => "range",
    };
    let pivot_high = ph.last().map(|&(i, p)| (bars[i].time, p));
    let pivot_low = pl.last().map(|&(i, p)| (bars[i].time, p));
    let event = match (pivot_high, pivot_low) {
        (Some((_, hp)), _) if close > hp => {
            if trend == "up" { "BOS_UP" } else { "CHOCH_UP" }
        }
        (_, Some((_, lp))) if close < lp => {
            if trend == "down" { "BOS_DOWN" } else { "CHOCH_DOWN" }
        }
        _ => "NONE",
    };

    let prev_close = if n >= 2 { bars[n - 2].close } else { close };
    let fresh = match (event, pivot_high, pivot_low) {
        (e, Some((_, hp)), _) if e.ends_with("_UP") => prev_close <= hp,
        (e, _, Some((_, lp))) if e.ends_with("_DOWN") => prev_close >= lp,
        _ => false,
    };

    // liquidity: equal highs/lows (pools) and single swings, plus the last bar's extremes
    let tol = 0.25 * a;
    let hi_prices: Vec<f64> = ph.iter().rev().take(12).map(|p| p.1).collect();
    let lo_prices: Vec<f64> = pl.iter().rev().take(12).map(|p| p.1).collect();
    let mut above: Vec<Level> = group_levels(&hi_prices, tol)
        .into_iter()
        .filter(|&(p, _)| p > close)
        .map(|(p, k)| Level {
            price: p,
            count: k,
            kind: if k >= 2 { "eq_high" } else { "swing_high" },
        })
        .collect();
    let mut below: Vec<Level> = group_levels(&lo_prices, tol)
        .into_iter()
        .filter(|&(p, _)| p < close)
        .map(|(p, k)| Level {
            price: p,
            count: k,
            kind: if k >= 2 { "eq_low" } else { "swing_low" },
        })
        .collect();
    if last.high > close {
        above.push(Level { price: last.high, count: 1, kind: "prev_high" });
    }
    if last.low < close {
        below.push(Level { price: last.low, count: 1, kind: "prev_low" });
    }
    above.sort_by(|x, y| x.price.partial_cmp(&y.price).unwrap());
    below.sort_by(|x, y| y.price.partial_cmp(&x.price).unwrap());
    above.truncate(8);
    below.truncate(8);

    let fvgs = find_fvgs(bars, a, 150);

    let trend_term = match trend {
        "up" => 0.2,
        "down" => -0.2,
        _ => 0.0,
    };
    let mom_term = if momentum.is_finite() { 0.3 * (momentum / 2.0).tanh() } else { 0.0 };
    let bias = (0.5 * ema_sep.tanh() + mom_term + trend_term).clamp(-1.0, 1.0);

    Some(ChartState {
        tf,
        time: last.time,
        close,
        atr: a,
        atr_pct,
        bbw_pct,
        regime,
        trend,
        ema_sep,
        momentum,
        range_pos,
        pivot_high,
        pivot_low,
        event,
        fresh,
        above,
        below,
        fvgs,
        bias,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mk(h: f64, l: f64) -> Bar {
        Bar { time: 0, open: l, high: h, low: l, close: h, tick_vol: 1.0, spread: 0.0 }
    }

    #[test]
    fn pivots_found_with_confirmation() {
        let highs = [10.0, 11.0, 12.0, 11.0, 10.0, 11.0, 13.0, 11.0, 10.0];
        let lows = [9.0, 10.0, 11.0, 10.0, 9.0, 10.0, 12.0, 10.0, 9.0];
        let bars: Vec<Bar> = (0..9).map(|i| mk(highs[i], lows[i])).collect();
        let (h, l) = pivots(&bars, 2);
        assert_eq!(h, vec![(2, 12.0), (6, 13.0)]);
        assert_eq!(l, vec![(4, 9.0)]);
    }

    #[test]
    fn equal_levels_cluster() {
        let g = group_levels(&[105.0, 100.0, 100.1], 0.25);
        assert_eq!(g.len(), 2);
        assert!((g[0].0 - 100.05).abs() < 1e-9 && g[0].1 == 2);
        assert_eq!(g[1], (105.0, 1));
    }

    #[test]
    fn bullish_fvg_detected_until_filled() {
        let mut bars = vec![mk(10.0, 9.0), mk(13.0, 10.0), mk(14.0, 12.0)];
        let f = find_fvgs(&bars, 1.0, 50);
        assert_eq!(f.len(), 1);
        assert!(f[0].bullish && f[0].lo == 10.0 && f[0].hi == 12.0);
        bars.push(mk(12.5, 9.5)); // trades back through the gap bottom
        assert!(find_fvgs(&bars, 1.0, 50).is_empty());
    }

    #[test]
    fn rising_zigzag_is_an_uptrend_with_a_bullish_lean() {
        let bars: Vec<Bar> = (0..200)
            .map(|k| {
                let c = 100.0 + 0.3 * k as f64 + 2.0 * (k as f64 * 0.5).sin();
                Bar { time: k as i64 * 3600, open: c, high: c + 0.3, low: c - 0.3, close: c, tick_vol: 1.0, spread: 0.0 }
            })
            .collect();
        let s = analyse(Tf::H1, &bars).unwrap();
        assert_eq!(s.trend, "up");
        assert!(s.bias > 0.2, "bias {}", s.bias);
        assert!(analyse(Tf::H1, &bars[..20]).is_none());
    }
}
