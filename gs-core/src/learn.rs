//! The learning loop. Every setup a desk generates (taken, blocked or skipped for
//! risk) becomes a COUNTERFACTUAL trade that is resolved on the following M1 bars
//! under several target "arms" at once (design target, 1.5R, 2R, 3R). So the
//! system learns from every setup, not only the few it trades.
//!
//! What it adapts, with guardrails:
//!  * target arm per desk   - switches only when another arm's lower confidence bound
//!                            beats the current one by 0.05R (>= 25 effective samples)
//!  * risk multiplier       - 1 + 2*LCB, clamped to [0.25, 1.25]; needs >= 30 samples
//!  * bucket veto           - (desk x session x regime) blocked only when significantly
//!                            negative (mean < -0.15R AND mean+SE < 0, n >= 25). Blocked
//!                            buckets are STILL measured, so they can earn their way back.
//! Outcomes are journaled (kind "cf") and reloaded at start-up. Old data fades:
//! exponentially weighted (0.98 per observation) over the last 300 outcomes.

use crate::desks::{DeskId, Plan, DESKS};
use std::collections::{HashMap, VecDeque};
use std::path::Path;

pub const ARMS: [&str; 4] = ["design", "r1.5", "r2", "r3"];
pub const DEFAULT_ARM: &str = "r2";
const LAMBDA: f64 = 0.98;
const MIN_N_ARM: f64 = 25.0;
const MIN_N_RISK: f64 = 30.0;

#[derive(Clone, Debug, Default)]
pub struct Stat {
    xs: VecDeque<f64>,
}

impl Stat {
    pub fn push(&mut self, x: f64) {
        self.xs.push_back(x);
        while self.xs.len() > 300 {
            self.xs.pop_front();
        }
    }

    /// (effective n, weighted mean, standard error)
    pub fn summary(&self) -> (f64, f64, f64) {
        let n = self.xs.len();
        if n == 0 {
            return (0.0, 0.0, 1e9);
        }
        let (mut sw, mut sw2, mut swx) = (0.0, 0.0, 0.0);
        for (i, x) in self.xs.iter().enumerate() {
            let w = LAMBDA.powi((n - 1 - i) as i32);
            sw += w;
            sw2 += w * w;
            swx += w * x;
        }
        let mean = swx / sw;
        let mut var = 0.0;
        for (i, x) in self.xs.iter().enumerate() {
            let w = LAMBDA.powi((n - 1 - i) as i32);
            var += w * (x - mean) * (x - mean);
        }
        var /= sw;
        let n_eff = sw * sw / sw2;
        let se = if n_eff >= 2.0 { (var / n_eff).sqrt() } else { 1e9 };
        (n_eff, mean, se)
    }
}

pub fn session_of(utc_hour: u32) -> &'static str {
    match utc_hour {
        0..=6 => "asia",
        7..=11 => "london",
        12..=16 => "ny",
        _ => "late",
    }
}

pub fn bucket(desk: DeskId, utc_hour: u32, regime: &str) -> String {
    format!("{}|{}|{}", desk.name(), session_of(utc_hour), regime)
}

pub fn arm_tp(arm: &str, plan: &Plan) -> f64 {
    let d = plan.dir as f64;
    let risk = plan.risk();
    match arm {
        "r1.5" => plan.entry + d * 1.5 * risk,
        "r3" => plan.entry + d * 3.0 * risk,
        "design" => plan.tp,
        _ => plan.entry + d * 2.0 * risk,
    }
}

#[derive(Clone, Debug)]
struct ArmRun {
    arm: &'static str,
    tp: f64,
    sl: f64,
    be: bool,
    done: Option<f64>,
}

#[derive(Clone, Debug)]
struct Hypo {
    desk: DeskId,
    bucket: String,
    dir: i8,
    entry: f64,
    risk: f64,
    cost_r: f64,
    opened: i64,
    max_secs: i64,
    arms: Vec<ArmRun>,
    /// seconds from entry until the default arm first reached +1R
    t1r: Option<i64>,
}

#[derive(Default)]
pub struct Learner {
    pace: HashMap<DeskId, VecDeque<f64>>,
    stats_arm: HashMap<(DeskId, &'static str), Stat>,
    stats_bucket: HashMap<(DeskId, String), Stat>,
    chosen: HashMap<DeskId, &'static str>,
    hypos: Vec<Hypo>,
}

fn jget<'a>(line: &'a str, key: &str) -> Option<&'a str> {
    let pat = format!("\"{}\":", key);
    let start = line.find(&pat)? + pat.len();
    let rest = &line[start..];
    if let Some(r) = rest.strip_prefix('"') {
        let end = r.find('"')?;
        Some(&r[..end])
    } else {
        let end = rest.find(|c: char| c == ',' || c == '}').unwrap_or(rest.len());
        Some(&rest[..end])
    }
}

impl Learner {
    pub fn new() -> Learner {
        Learner::default()
    }

    fn arm_static(name: &str) -> Option<&'static str> {
        ARMS.iter().copied().find(|a| *a == name)
    }

    fn desk_from_name(name: &str) -> Option<DeskId> {
        DESKS.iter().copied().find(|d| d.name() == name)
    }

    /// Start a counterfactual for a freshly generated plan. `cost_price` = spread paid.
    pub fn add_hypo(&mut self, plan: &Plan, bucket: String, now: i64, cost_price: f64) {
        let risk = plan.risk();
        if risk <= 0.0 {
            return;
        }
        let arms = ARMS
            .iter()
            .map(|&a| ArmRun { arm: a, tp: arm_tp(a, plan), sl: plan.sl, be: false, done: None })
            .collect();
        self.hypos.push(Hypo {
            desk: plan.desk,
            bucket,
            dir: plan.dir,
            entry: plan.entry,
            risk,
            cost_r: cost_price / risk,
            opened: now,
            max_secs: plan.desk.max_hold_secs(),
            arms,
            t1r: None,
        });
        if self.hypos.len() > 400 {
            self.hypos.remove(0);
        }
    }

    /// Resolve open counterfactuals with one CLOSED M1 bar. Returns journal bodies
    /// for every outcome finished by this bar.
    pub fn on_m1(&mut self, high: f64, low: f64, close: f64, bar_end: i64) -> Vec<String> {
        let mut finished: Vec<(DeskId, String, &'static str, f64, Option<i64>)> = Vec::new();
        let mut keep: Vec<Hypo> = Vec::new();
        for mut h in std::mem::take(&mut self.hypos) {
            let timed_out = bar_end - h.opened >= h.max_secs;
            let d = h.dir as f64;
            for a in h.arms.iter_mut() {
                if a.done.is_some() {
                    continue;
                }
                if h.dir > 0 {
                    if low <= a.sl {
                        a.done = Some((a.sl - h.entry) / h.risk);
                    } else if high >= a.tp {
                        a.done = Some((a.tp - h.entry) / h.risk);
                    } else if !a.be && high >= h.entry + h.risk {
                        a.be = true;
                        a.sl = h.entry + 0.05 * h.risk;
                    }
                } else if high >= a.sl {
                    a.done = Some((h.entry - a.sl) / h.risk);
                } else if low <= a.tp {
                    a.done = Some((h.entry - a.tp) / h.risk);
                } else if !a.be && low <= h.entry - h.risk {
                    a.be = true;
                    a.sl = h.entry - 0.05 * h.risk;
                }
                if a.done.is_none() && timed_out {
                    a.done = Some(d * (close - h.entry) / h.risk);
                }
            }
            let hit_1r = h
                .arms
                .iter()
                .find(|a| a.arm == DEFAULT_ARM)
                .map_or(false, |a| a.be || a.done.map_or(false, |x| x >= 1.0));
            if hit_1r && h.t1r.is_none() {
                h.t1r = Some(bar_end - h.opened);
            }
            if h.arms.iter().all(|a| a.done.is_some()) {
                for a in &h.arms {
                    let r = a.done.unwrap_or(0.0) - h.cost_r;
                    finished.push((h.desk, h.bucket.clone(), a.arm, r, h.t1r));
                }
            } else {
                keep.push(h);
            }
        }
        self.hypos = keep;
        let mut bodies = Vec::new();
        for (desk, bucket, arm, r, t1r) in finished {
            self.record(desk, arm, &bucket, r);
            let mut extra = String::new();
            if arm == DEFAULT_ARM {
                if let Some(t) = t1r {
                    self.push_pace(desk, t as f64);
                    extra = format!(",\"t1r\":{}", t);
                }
            }
            bodies.push(format!(
                "\"desk\":\"{}\",\"arm\":\"{}\",\"r\":{:.4},\"bucket\":\"{}\"{}",
                desk.name(),
                arm,
                r,
                bucket,
                extra
            ));
        }
        bodies
    }

    fn push_pace(&mut self, desk: DeskId, secs: f64) {
        let q = self.pace.entry(desk).or_default();
        q.push_back(secs);
        while q.len() > 100 {
            q.pop_front();
        }
    }

    /// How long this desk's winners take to reach +1R (x2), so "no progress" is judged
    /// against the desk's own pace. Bounded to [0.5x, 4x] of the default (16 trigger bars).
    pub fn pace_secs(&self, desk: DeskId) -> i64 {
        let default = desk.trigger_tf().secs() * 16;
        let v = match self.pace.get(&desk) {
            Some(v) if v.len() >= 10 => v,
            _ => return default,
        };
        let mut s: Vec<f64> = v.iter().copied().collect();
        s.sort_by(|a, b| a.partial_cmp(b).unwrap());
        let med = s[s.len() / 2];
        ((2.0 * med) as i64).clamp(default / 2, default * 4)
    }

    /// Risk multiplier for one bucket: `probation` until it has >= 25 samples, then 1 + 2*LCB.
    pub fn bucket_mult(&self, desk: DeskId, bucket: &str, probation: f64) -> f64 {
        match self.stats_bucket.get(&(desk, bucket.to_string())) {
            Some(s) => {
                let (n, m, se) = s.summary();
                if n >= MIN_N_ARM {
                    (1.0 + 2.0 * (m - se)).clamp(0.25, 1.25)
                } else {
                    probation
                }
            }
            None => probation,
        }
    }

    pub fn record(&mut self, desk: DeskId, arm: &'static str, bucket: &str, r: f64) {
        self.stats_arm.entry((desk, arm)).or_default().push(r);
        if arm == DEFAULT_ARM {
            self.stats_bucket.entry((desk, bucket.to_string())).or_default().push(r);
        }
    }

    fn arm_summary(&self, desk: DeskId, arm: &'static str) -> (f64, f64, f64) {
        self.stats_arm.get(&(desk, arm)).map(|s| s.summary()).unwrap_or((0.0, 0.0, 1e9))
    }

    /// The target arm this desk should use now (hysteresis: switch only on a clear LCB win).
    pub fn choose_arm(&mut self, desk: DeskId) -> &'static str {
        let cur = *self.chosen.get(&desk).unwrap_or(&DEFAULT_ARM);
        let lcb = |l: &Learner, arm: &'static str| -> Option<f64> {
            let (n, m, se) = l.arm_summary(desk, arm);
            if n >= MIN_N_ARM { Some(m - se) } else { None }
        };
        let cur_l = lcb(self, cur);
        let mut best: Option<(&'static str, f64)> = None;
        for &a in ARMS.iter() {
            if let Some(v) = lcb(self, a) {
                if best.map_or(true, |(_, bv)| v > bv) {
                    best = Some((a, v));
                }
            }
        }
        if let Some((a, v)) = best {
            let switch = match cur_l {
                None => true,
                Some(c) => a != cur && v > c + 0.05,
            };
            if switch {
                self.chosen.insert(desk, a);
                return a;
            }
        }
        cur
    }

    /// Multiplier on the base risk %, from this desk's measured edge.
    pub fn risk_mult(&self, desk: DeskId) -> f64 {
        let arm = *self.chosen.get(&desk).unwrap_or(&DEFAULT_ARM);
        let (n, m, se) = self.arm_summary(desk, arm);
        if n < MIN_N_RISK {
            return 1.0;
        }
        (1.0 + 2.0 * (m - se)).clamp(0.25, 1.25)
    }

    pub fn bucket_ok(&self, desk: DeskId, bucket: &str) -> Result<(), String> {
        if let Some(s) = self.stats_bucket.get(&(desk, bucket.to_string())) {
            let (n, m, se) = s.summary();
            if n >= MIN_N_ARM && m < -0.15 && m + se < 0.0 {
                return Err(format!("learning veto: {} mean {:+.2}R over {:.0} setups", bucket, m, n));
            }
        }
        Ok(())
    }

    /// Rebuild statistics from the daily journals (oldest first).
    pub fn load_journal(&mut self, dir: &Path) {
        let mut files: Vec<_> = match std::fs::read_dir(dir) {
            Ok(rd) => rd
                .filter_map(|e| e.ok())
                .map(|e| e.path())
                .filter(|p| {
                    p.file_name()
                        .and_then(|n| n.to_str())
                        .map_or(false, |n| n.starts_with("gs_journal_") && n.ends_with(".jsonl"))
                })
                .collect(),
            Err(_) => return,
        };
        files.sort();
        for f in files {
            if let Ok(text) = std::fs::read_to_string(&f) {
                for line in text.lines() {
                    if !line.contains("\"kind\":\"cf\"") {
                        continue;
                    }
                    let desk = jget(line, "desk").and_then(Learner::desk_from_name);
                    let arm = jget(line, "arm").and_then(Learner::arm_static);
                    let r = jget(line, "r").and_then(|v| v.trim().parse::<f64>().ok());
                    let bucket = jget(line, "bucket");
                    if let (Some(d), Some(a), Some(r), Some(b)) = (desk, arm, r, bucket) {
                        self.record(d, a, b, r);
                        if a == DEFAULT_ARM {
                            if let Some(t) = jget(line, "t1r").and_then(|v| v.trim().parse::<f64>().ok()) {
                                self.push_pace(d, t);
                            }
                        }
                    }
                }
            }
        }
    }

    pub fn json(&self) -> String {
        let mut desks: Vec<String> = Vec::new();
        for &d in DESKS.iter() {
            let cur = *self.chosen.get(&d).unwrap_or(&DEFAULT_ARM);
            let arms: Vec<String> = ARMS
                .iter()
                .map(|&a| {
                    let (n, m, se) = self.arm_summary(d, a);
                    format!("{{\"arm\":\"{}\",\"n\":{:.0},\"mean\":{:.3},\"lcb\":{:.3}}}", a, n, m, if se < 1e8 { m - se } else { 0.0 })
                })
                .collect();
            let mut bs: Vec<(String, f64, f64)> = self
                .stats_bucket
                .iter()
                .filter(|((dd, _), s)| *dd == d && s.summary().0 >= 10.0)
                .map(|((_, b), s)| {
                    let (n, m, _) = s.summary();
                    (b.clone(), n, m)
                })
                .collect();
            bs.sort_by(|a, b| a.2.partial_cmp(&b.2).unwrap());
            let worst: Vec<String> = bs
                .iter()
                .take(3)
                .map(|(b, n, m)| format!("{{\"bucket\":\"{}\",\"n\":{:.0},\"mean\":{:.2}}}", b, n, m))
                .collect();
            desks.push(format!(
                "{{\"desk\":\"{}\",\"arm\":\"{}\",\"risk_mult\":{:.2},\"arms\":[{}],\"worst\":[{}]}}",
                d.name(),
                cur,
                self.risk_mult(d),
                arms.join(","),
                worst.join(",")
            ));
        }
        format!("{{\"open_hypos\":{},\"desks\":[{}]}}", self.hypos.len(), desks.join(","))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plan(dir: i8) -> Plan {
        let (entry, sl) = if dir > 0 { (100.0, 99.0) } else { (100.0, 101.0) };
        Plan {
            desk: DeskId::Intraday,
            dir,
            entry,
            sl,
            tp: entry + dir as f64 * 2.5,
            rr: 2.5,
            trigger_time: 0,
            why: String::new(),
            pool_tp: None,
            regime: "normal",
        }
    }

    #[test]
    fn weighted_stat_prefers_recent() {
        let mut s = Stat::default();
        for _ in 0..100 {
            s.push(-1.0);
        }
        for _ in 0..50 {
            s.push(1.0);
        }
        let (n, m, se) = s.summary();
        assert!(n > 20.0 && n < 150.0);
        assert!(m > -0.2, "recent wins should dominate: {m}");
        assert!(se.is_finite() && se > 0.0);
        assert_eq!(Stat::default().summary().0, 0.0);
    }

    #[test]
    fn counterfactual_long_hits_target_and_stop() {
        let mut l = Learner::new();
        l.add_hypo(&plan(1), "intraday|london|normal".to_string(), 0, 0.0);
        // bar 1: quiet. bar 2: high 102.2 -> r1.5 (101.5) and r2 (102) hit; r3 (103) and design (102.5) not yet
        assert!(l.on_m1(100.4, 99.8, 100.2, 60).is_empty());
        assert!(l.on_m1(102.2, 100.1, 102.0, 120).is_empty());
        let (n15, m15, _) = l.arm_summary(DeskId::Intraday, "r1.5");
        assert_eq!(n15, 0.0, "not finished until every arm is done");
        // bar 3: crashes through the break-even stop (set at +1R) for the unfinished arms
        let out = l.on_m1(101.0, 99.0, 99.2, 180);
        assert_eq!(out.len(), 4, "{out:?}");
        let (_, m2, _) = l.arm_summary(DeskId::Intraday, "r2");
        assert!((m2 - 2.0).abs() < 1e-9, "r2 hit its 2R target: {m2}");
        let (_, m3, _) = l.arm_summary(DeskId::Intraday, "r3");
        assert!((m3 - 0.05).abs() < 1e-9, "r3 stopped at +0.05R break-even: {m3}");
        let _ = m15;
        assert_eq!(l.hypos.len(), 0);
    }

    #[test]
    fn counterfactual_short_stop_first_and_cost() {
        let mut l = Learner::new();
        l.add_hypo(&plan(-1), "b".to_string(), 0, 0.1); // cost 0.1 price = 0.1R
        let out = l.on_m1(101.2, 99.9, 100.5, 60); // stop (101) hit
        assert_eq!(out.len(), 4);
        let (_, m, _) = l.arm_summary(DeskId::Intraday, "r2");
        assert!((m - (-1.0 - 0.1)).abs() < 1e-9, "{m}");
    }

    #[test]
    fn time_stop_marks_to_market() {
        let mut l = Learner::new();
        l.add_hypo(&plan(1), "b".to_string(), 0, 0.0);
        let out = l.on_m1(100.5, 99.9, 100.4, DeskId::Intraday.max_hold_secs() + 60);
        assert_eq!(out.len(), 4);
        let (_, m, _) = l.arm_summary(DeskId::Intraday, "r2");
        assert!((m - 0.4).abs() < 1e-9, "{m}");
    }

    #[test]
    fn arm_choice_risk_multiplier_and_bucket_veto() {
        let mut l = Learner::new();
        assert_eq!(l.choose_arm(DeskId::Intraday), "r2");
        assert_eq!(l.risk_mult(DeskId::Intraday), 1.0);
        // r3 clearly better than r2 for 40 setups
        for i in 0..40 {
            let wiggle = if i % 2 == 0 { 0.1 } else { -0.1 };
            l.record(DeskId::Intraday, "r2", "intraday|ny|normal", 0.0 + wiggle);
            l.record(DeskId::Intraday, "r3", "intraday|ny|normal", 0.6 + wiggle);
        }
        assert_eq!(l.choose_arm(DeskId::Intraday), "r3");
        let m = l.risk_mult(DeskId::Intraday);
        assert!(m > 1.0 && m <= 1.25, "{m}");
        // a bucket that loses badly gets vetoed (via the default arm)
        for i in 0..30 {
            let wiggle = if i % 2 == 0 { 0.05 } else { -0.05 };
            l.record(DeskId::Scalp, "r2", "scalp|asia|squeeze", -0.5 + wiggle);
        }
        assert!(l.bucket_ok(DeskId::Scalp, "scalp|asia|squeeze").is_err());
        assert!(l.bucket_ok(DeskId::Scalp, "scalp|ny|normal").is_ok());
        // a losing desk gets its risk cut, but never below 0.25x
        for _ in 0..40 {
            l.record(DeskId::Swing, "r2", "swing|ny|normal", -0.8);
        }
        assert_eq!(l.risk_mult(DeskId::Swing), 0.25);
    }

    #[test]
    fn pace_is_learned_from_winners_and_bounded() {
        let mut l = Learner::new();
        let d = DeskId::Intraday;
        let default = d.trigger_tf().secs() * 16;
        assert_eq!(l.pace_secs(d), default);
        for _ in 0..12 {
            l.push_pace(d, 1200.0); // winners reach +1R in 20 minutes
        }
        assert_eq!(l.pace_secs(d), default / 2, "never faster than half the default");
        for _ in 0..100 {
            l.push_pace(d, 20_000.0);
        }
        assert_eq!(l.pace_secs(d), 40_000);
        for _ in 0..100 {
            l.push_pace(d, 1.0e9);
        }
        assert_eq!(l.pace_secs(d), default * 4, "never slower than 4x the default");
    }

    #[test]
    fn counterfactuals_feed_the_pace() {
        let mut l = Learner::new();
        for _ in 0..12 {
            l.add_hypo(&plan(1), "b".to_string(), 0, 0.0);
            l.on_m1(102.2, 100.1, 102.0, 600); // r2 reaches 2R (so +1R) 10 minutes in
            l.on_m1(101.0, 99.0, 99.2, 660);
        }
        assert_eq!(l.pace.get(&DeskId::Intraday).map(|q| q.len()), Some(12));
        assert_eq!(l.pace.get(&DeskId::Intraday).unwrap()[0], 600.0);
    }

    #[test]
    fn bucket_multiplier_starts_at_probation_and_follows_evidence() {
        let mut l = Learner::new();
        assert_eq!(l.bucket_mult(DeskId::Intraday, "k", 0.25), 0.25);
        for i in 0..40 {
            let w = if i % 2 == 0 { 0.1 } else { -0.1 };
            l.record(DeskId::Intraday, "r2", "k", 0.7 + w);
        }
        assert!(l.bucket_mult(DeskId::Intraday, "k", 0.25) > 1.0);
        let mut l = Learner::new();
        for _ in 0..40 {
            l.record(DeskId::Intraday, "r2", "bad", -0.6);
        }
        assert_eq!(l.bucket_mult(DeskId::Intraday, "bad", 0.25), 0.25);
    }

    #[test]
    fn journal_line_round_trip() {
        let line = "{\"t\":5,\"kind\":\"cf\",\"desk\":\"intraday\",\"arm\":\"r3\",\"r\":0.8321,\"bucket\":\"intraday|london|normal\"}";
        assert_eq!(jget(line, "desk"), Some("intraday"));
        assert_eq!(jget(line, "r"), Some("0.8321"));
        assert_eq!(jget(line, "bucket"), Some("intraday|london|normal"));
        let dir = std::env::temp_dir().join(format!("gs_learn_test_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("gs_journal_20261210.jsonl"), format!("{}\n{}\n", line, "{\"t\":6,\"kind\":\"plan\"}")).unwrap();
        let mut l = Learner::new();
        l.load_journal(&dir);
        let (n, m, _) = l.arm_summary(DeskId::Intraday, "r3");
        assert_eq!(n, 1.0);
        assert!((m - 0.8321).abs() < 1e-9);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
