//! Holds the nine analyst states, the live forecasts and the scorecard, and
//! renders the whole board as JSON for the dashboard.

use crate::analyst::{analyse, ChartState, Level, WINDOW};
use crate::bar::Bar;
use crate::engine::{Engine, Event};
use crate::forecast::*;
use crate::tf::Tf;
use std::thread;

pub struct Brain {
    pub states: Vec<Option<ChartState>>,
    pub forecasts: Vec<Forecast>,
    pub score: Scorecard,
    /// width multipliers per horizon, adapted from the live coverage of the 90% band
    pub fc_scale: [f64; 3],
    last_fc_time: i64,
}

impl Default for Brain {
    fn default() -> Self {
        Self::new()
    }
}

fn jn(x: f64) -> String {
    if x.is_finite() {
        format!("{:.4}", x)
    } else {
        "null".to_string()
    }
}

fn js(s: &str) -> String {
    format!("\"{}\"", s.replace('\\', "\\\\").replace('"', "\\\""))
}

fn arr(v: &[f64]) -> String {
    let parts: Vec<String> = v.iter().map(|x| jn(*x)).collect();
    format!("[{}]", parts.join(","))
}

fn pairs(v: &[(f64, f64)]) -> String {
    let parts: Vec<String> = v.iter().map(|(a, b)| format!("[{},{}]", jn(*a), jn(*b))).collect();
    format!("[{}]", parts.join(","))
}

fn levels_json(v: &[Level]) -> String {
    let parts: Vec<String> = v
        .iter()
        .map(|l| format!("[{},{},{}]", jn(l.price), l.count, js(l.kind)))
        .collect();
    format!("[{}]", parts.join(","))
}

impl Brain {
    pub fn new() -> Brain {
        Brain {
            states: vec![None; 9],
            forecasts: Vec::new(),
            score: Scorecard::default(),
            fc_scale: [1.0; 3],
            last_fc_time: i64::MIN,
        }
    }

    /// Recompute the named timeframes' analysts IN PARALLEL.
    pub fn refresh_tfs(&mut self, engine: &Engine, tfs: &[Tf]) {
        let inputs: Vec<(Tf, Vec<Bar>)> = tfs
            .iter()
            .map(|&tf| {
                let c = engine.closed(tf);
                let skip = c.len().saturating_sub(WINDOW);
                (tf, c.iter().skip(skip).copied().collect())
            })
            .collect();
        let results: Vec<(Tf, Option<ChartState>)> = thread::scope(|s| {
            let handles: Vec<_> = inputs
                .iter()
                .map(|(tf, bars)| s.spawn(move || (*tf, analyse(*tf, bars))))
                .collect();
            handles.into_iter().map(|h| h.join().unwrap()).collect()
        });
        for (tf, st) in results {
            self.states[tf.index()] = st;
        }
    }

    pub fn refresh_all(&mut self, engine: &Engine) {
        self.refresh_tfs(engine, &Tf::ALL);
        self.refresh_forecasts(engine);
    }

    /// Event-driven: only the timeframes that just closed a bar are re-analysed.
    pub fn on_events(&mut self, engine: &Engine, evs: &[Event]) {
        let mut dirty = [false; 9];
        for ev in evs {
            match ev {
                Event::BarClosed { tf, .. }
                | Event::GapFilled { tf, .. }
                | Event::ParityMismatch { tf, .. } => dirty[tf.index()] = true,
                Event::ParityOk { .. } => {}
            }
        }
        let tfs: Vec<Tf> = Tf::ALL.iter().copied().filter(|t| dirty[t.index()]).collect();
        if tfs.is_empty() {
            return;
        }
        self.refresh_tfs(engine, &tfs);
        if dirty[Tf::H1.index()] {
            self.refresh_forecasts(engine);
        }
    }

    /// Price targets come from the analysts' liquidity pools on H1, H4 and D1.
    fn target_levels(&self, price: f64, atr: f64) -> (Vec<f64>, Vec<f64>) {
        let mut up: Vec<f64> = Vec::new();
        let mut dn: Vec<f64> = Vec::new();
        for tf in [Tf::H1, Tf::H4, Tf::D1] {
            if let Some(s) = &self.states[tf.index()] {
                up.extend(s.above.iter().map(|l| l.price));
                dn.extend(s.below.iter().map(|l| l.price));
            }
        }
        up.retain(|&p| p > price + 0.25 * atr);
        dn.retain(|&p| p < price - 0.25 * atr);
        up.sort_by(|a, b| a.partial_cmp(b).unwrap());
        dn.sort_by(|a, b| b.partial_cmp(a).unwrap());
        let dedupe = |v: Vec<f64>| -> Vec<f64> {
            let mut out: Vec<f64> = Vec::new();
            for p in v {
                if out.last().map_or(true, |&q| (p - q).abs() > 0.2 * atr) {
                    out.push(p);
                }
            }
            out.truncate(6);
            out
        };
        (dedupe(up), dedupe(dn))
    }

    fn refresh_forecasts(&mut self, engine: &Engine) {
        let bars: Vec<Bar> = engine.closed(Tf::H1).iter().copied().collect();
        if bars.len() < WARM + 60 {
            self.forecasts.clear();
            return;
        }
        let t = bars.len() - 1;
        self.score.settle(&bars);
        // self-calibration: if the live 90% band covers less/more than 90%, widen/narrow it (bounded)
        for slot in 0..3 {
            let s = &mut self.score.scores[slot];
            if s.recent_n >= 40 {
                let cov = (s.recent_up90 + s.recent_dn90) as f64 / (2.0 * s.recent_n as f64);
                let step = (1.0 + (0.9 - cov)).clamp(0.9, 1.15);
                self.fc_scale[slot] = (self.fc_scale[slot] * step).clamp(0.8, 1.5);
                s.recent_n = 0;
                s.recent_up90 = 0;
                s.recent_dn90 = 0;
            }
        }
        let table = build_features(&bars, engine.server_offset_sec);
        let price = bars[t].close;
        let atr = table.atr[t];
        if !(atr.is_finite() && atr > 0.0) {
            return;
        }
        let (up, dn) = self.target_levels(price, atr);
        let fresh = bars[t].time != self.last_fc_time;
        let mut out: Vec<Forecast> = Vec::new();
        for (slot, &hz) in HORIZONS.iter().enumerate() {
            let y = outcomes(&bars, &table.atr, hz);
            if let Some(mut f) = forecast(&bars, &table, &y, t, hz, DEFAULT_K, BIG_ATR, &up, &dn) {
                let sc = self.fc_scale[slot];
                if (sc - 1.0).abs() > 1e-9 {
                    let med = f.net_q[2];
                    for i in 0..5 {
                        f.up_q[i] *= sc;
                        f.dn_q[i] *= sc;
                        f.net_q[i] = med + (f.net_q[i] - med) * sc;
                    }
                }
                if fresh {
                    self.score.register(&f);
                }
                out.push(f);
            }
        }
        self.last_fc_time = bars[t].time;
        self.forecasts = out;
    }

    fn state_json(&self, s: &ChartState) -> String {
        let ph = s.pivot_high.map(|p| jn(p.1)).unwrap_or_else(|| "null".to_string());
        let pl = s.pivot_low.map(|p| jn(p.1)).unwrap_or_else(|| "null".to_string());
        let fvgs: Vec<String> = s
            .fvgs
            .iter()
            .map(|f| format!("[{},{},{}]", if f.bullish { 1 } else { 0 }, jn(f.lo), jn(f.hi)))
            .collect();
        format!(
            "{{\"trend\":{},\"regime\":{},\"event\":{},\"bias\":{},\"atr\":{},\"atr_pct\":{},\"bbw_pct\":{},\"ema_sep\":{},\"momentum\":{},\"range_pos\":{},\"pivot_high\":{},\"pivot_low\":{},\"above\":{},\"below\":{},\"fvgs\":[{}]}}",
            js(s.trend),
            js(s.regime),
            js(s.event),
            jn(s.bias),
            jn(s.atr),
            jn(s.atr_pct),
            jn(s.bbw_pct),
            jn(s.ema_sep),
            jn(s.momentum),
            jn(s.range_pos),
            ph,
            pl,
            levels_json(&s.above),
            levels_json(&s.below),
            fvgs.join(",")
        )
    }

    pub fn json(&self, engine: &Engine) -> String {
        let mut tfs: Vec<String> = Vec::new();
        for tf in Tf::ALL {
            let closed = engine.closed(tf);
            let skip = closed.len().saturating_sub(120);
            let mut rows: Vec<String> = closed
                .iter()
                .skip(skip)
                .map(|b| format!("[{},{},{},{},{}]", b.time, jn(b.open), jn(b.high), jn(b.low), jn(b.close)))
                .collect();
            if let Some(f) = engine.forming(tf) {
                rows.push(format!("[{},{},{},{},{}]", f.time, jn(f.open), jn(f.high), jn(f.low), jn(f.close)));
            }
            let st = match &self.states[tf.index()] {
                Some(s) => self.state_json(s),
                None => "null".to_string(),
            };
            tfs.push(format!("{{\"tf\":{},\"bars\":[{}],\"state\":{}}}", js(tf.name()), rows.join(","), st));
        }
        let fcs: Vec<String> = self
            .forecasts
            .iter()
            .map(|f| {
                format!(
                    "{{\"hz\":{},\"time\":{},\"price\":{},\"atr\":{},\"n_train\":{},\"n_analogs\":{},\"up_q\":{},\"dn_q\":{},\"net_q\":{},\"p_net_pos\":{},\"p_big\":{},\"p_big_base\":{},\"big_atr\":{},\"touch_up\":{},\"touch_dn\":{}}}",
                    f.horizon_h,
                    f.time,
                    jn(f.price),
                    jn(f.atr),
                    f.n_train,
                    f.n_analogs,
                    arr(&f.up_q),
                    arr(&f.dn_q),
                    arr(&f.net_q),
                    jn(f.p_net_pos),
                    jn(f.p_big),
                    jn(f.p_big_base),
                    jn(f.big_atr),
                    pairs(&f.touch_up),
                    pairs(&f.touch_dn)
                )
            })
            .collect();
        let cards: Vec<String> = HORIZONS
            .iter()
            .zip(self.score.scores.iter())
            .zip(self.fc_scale.iter())
            .map(|((hz, s), sc)| {
                let n = s.n.max(1) as f64;
                let frac = |c: &[u64; 5]| -> Vec<f64> { c.iter().map(|&x| x as f64 / n).collect() };
                format!(
                    "{{\"hz\":{},\"n\":{},\"cov_up\":{},\"cov_dn\":{},\"cov_net\":{},\"big_rate\":{},\"avg_p_big\":{},\"scale\":{}}}",
                    hz,
                    s.n,
                    arr(&frac(&s.cov_up)),
                    arr(&frac(&s.cov_dn)),
                    arr(&frac(&s.cov_net)),
                    jn(s.big_hits as f64 / n),
                    jn(s.sum_p_big / n),
                    jn(*sc)
                )
            })
            .collect();
        format!(
            "{{\"symbol\":{},\"server_offset\":{},\"clk\":{},\"tfs\":[{}],\"forecast\":[{}],\"scorecard\":[{}]}}",
            js(&engine.symbol),
            engine.server_offset_sec,
            engine.last_clk,
            tfs.join(","),
            fcs.join(","),
            cards.join(",")
        )
    }

    /// Plain-text summary for the console.
    pub fn summary(&self) -> String {
        let mut s = String::new();
        for tf in Tf::ALL.iter().rev() {
            match &self.states[tf.index()] {
                Some(c) => s.push_str(&format!(
                    "{:>4}: trend {:<5} | {:<9} | bias {:+.2} | ATR {:.2} | event {}\n",
                    tf.name(),
                    c.trend,
                    c.regime,
                    c.bias,
                    c.atr,
                    c.event
                )),
                None => s.push_str(&format!("{:>4}: not enough bars yet\n", tf.name())),
            }
        }
        for f in &self.forecasts {
            s.push_str(&format!(
                "\nFORECAST {}h from {:.2} (ATR {:.2}, {} analogs of {}):\n  window high: typical {:.2} | 1-in-10 case {:.2}\n  window low:  typical {:.2} | 1-in-10 case {:.2}\n  P(ends higher) {:.0}%   P(a >= {:.0} ATR move either way) {:.0}% (normal {:.0}%)\n",
                f.horizon_h,
                f.price,
                f.atr,
                f.n_analogs,
                f.n_train,
                f.price + f.up_q[2],
                f.price + f.up_q[4],
                f.price - f.dn_q[2],
                f.price - f.dn_q[4],
                100.0 * f.p_net_pos,
                f.big_atr,
                100.0 * f.p_big,
                100.0 * f.p_big_base
            ));
            for (lv, p) in f.touch_up.iter().take(4) {
                s.push_str(&format!("  touch {:.2}: {:.0}%\n", lv, 100.0 * p));
            }
            for (lv, p) in f.touch_dn.iter().take(4) {
                s.push_str(&format!("  touch {:.2}: {:.0}%\n", lv, 100.0 * p));
            }
        }
        s
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::proto::Msg;
    use crate::testutil::synth_h1;

    #[test]
    fn board_builds_forecasts_and_valid_looking_json() {
        let mut e = Engine::new(30_000);
        for b in synth_h1(1200, 31) {
            e.apply(Msg::Hist { tf: Tf::H1, bar: b });
        }
        let mut brain = Brain::new();
        brain.refresh_all(&e);
        assert!(brain.states[Tf::H1.index()].is_some());
        assert_eq!(brain.forecasts.len(), 3);
        let j = brain.json(&e);
        assert!(j.starts_with('{') && j.ends_with('}'));
        assert_eq!(j.matches('{').count(), j.matches('}').count());
        assert_eq!(j.matches('[').count(), j.matches(']').count());
        assert!(j.contains("\"forecast\":[{\"hz\":4"));
        assert!(!brain.summary().is_empty());
    }
}
