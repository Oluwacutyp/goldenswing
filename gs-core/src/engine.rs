//! The nine-timeframe candle engine.
//!
//! Official closed M1 bars (from MT5) are folded into M3..D1 buckets aligned
//! to SERVER midnight, exactly like MT5. A higher-timeframe bar closes the
//! moment its last M1 arrives; if minutes are missing (weekend, gap) it
//! closes, partial, when the first M1 of a LATER bucket arrives. Closed higher
//! timeframe bars from MT5 (`OFF`) are compared against ours: that is the
//! live parity check. The algorithm is verified against an independent
//! oracle on real data by reference/verify_on_real_ticks.py.

use crate::bar::Bar;
use crate::proto::Msg;
use crate::tf::Tf;
use crate::tickbars::TickBars;
use std::collections::VecDeque;

pub const DEFAULT_CAP: usize = 20_000;

#[derive(Clone, Debug, PartialEq)]
pub enum Event {
    BarClosed { tf: Tf, bar: Bar },
    ParityOk { tf: Tf, time: i64 },
    ParityMismatch { tf: Tf, ours: Bar, official: Bar },
    GapFilled { tf: Tf, bar: Bar },
}

#[derive(Clone, Debug, Default)]
pub struct Stats {
    pub ticks: u64,
    pub m1_ingested: u64,
    pub m1_dupes: u64,
    pub parity_ok: u64,
    pub parity_bad: u64,
    pub gap_filled: u64,
}

#[derive(Clone, Debug)]
struct Series {
    tf: Tf,
    closed: VecDeque<Bar>,
    forming: Option<Bar>,
}

fn push_closed(s: &mut Series, bar: Bar, cap: usize) {
    s.closed.push_back(bar);
    while s.closed.len() > cap {
        s.closed.pop_front();
    }
}

pub struct Engine {
    series: Vec<Series>,
    cap: usize,
    tick_m1: TickBars,
    pub symbol: String,
    pub digits: u32,
    /// server time minus UTC, seconds (from the bridge's HELLO)
    pub server_offset_sec: i64,
    /// (time_msc, bid, ask) of the latest tick
    pub last_tick: Option<(i64, f64, f64)>,
    pub last_clk: i64,
    pub stats: Stats,
}

impl Engine {
    pub fn new(cap: usize) -> Engine {
        let series = Tf::ALL
            .iter()
            .map(|&tf| Series {
                tf,
                closed: VecDeque::new(),
                forming: None,
            })
            .collect();
        Engine {
            series,
            cap,
            tick_m1: TickBars::new(),
            symbol: String::new(),
            digits: 0,
            server_offset_sec: 0,
            last_tick: None,
            last_clk: 0,
            stats: Stats::default(),
        }
    }

    /// Apply one message; returns the events it caused.
    pub fn apply(&mut self, msg: Msg) -> Vec<Event> {
        match msg {
            Msg::Hello {
                symbol,
                digits,
                server_offset_sec,
            } => {
                self.symbol = symbol;
                self.digits = digits;
                self.server_offset_sec = server_offset_sec;
                Vec::new()
            }
            Msg::Tick {
                time_msc, bid, ask, ..
            } => {
                self.stats.ticks += 1;
                self.last_tick = Some((time_msc, bid, ask));
                let _ = self.tick_m1.on_tick(time_msc.div_euclid(1000), bid);
                Vec::new()
            }
            Msg::M1(bar) => self.ingest_m1(bar),
            Msg::Hist { tf, bar } => {
                let cap = self.cap;
                let s = &mut self.series[tf.index()];
                let newer = s.closed.back().map_or(true, |l| bar.time > l.time);
                if newer {
                    push_closed(s, bar, cap);
                }
                Vec::new()
            }
            Msg::HistEnd => {
                self.rebuild_forming();
                Vec::new()
            }
            Msg::Clk { server_time } => {
                self.last_clk = server_time;
                Vec::new()
            }
            Msg::Official { tf, bar } => self.check_official(tf, bar),
            // Trader messages, not engine messages: account snapshots,
            // fills, rejects and position reports are consumed by the
            // trader (trader.rs), never by the candle engine. Ignored
            // here explicitly — no wildcard, so a new market-data
            // variant added later still fails to compile until handled.
            Msg::Acct { .. }
            | Msg::Fill { .. }
            | Msg::Reject { .. }
            | Msg::Pos { .. }
            | Msg::PosEnd
            | Msg::Closed { .. } => Vec::new(),
        }
    }

    fn ingest_m1(&mut self, m1: Bar) -> Vec<Event> {
        let mut ev = Vec::new();
        if let Some(last) = self.series[0].closed.back() {
            if m1.time <= last.time {
                self.stats.m1_dupes += 1;
                return ev;
            }
        }
        self.stats.m1_ingested += 1;
        let cap = self.cap;
        for i in 0..self.series.len() {
            let tf = self.series[i].tf;
            let s = &mut self.series[i];
            if tf == Tf::M1 {
                push_closed(s, m1, cap);
                ev.push(Event::BarClosed { tf, bar: m1 });
                continue;
            }
            let start = tf.bucket_start(m1.time);
            if let Some(last) = s.closed.back() {
                if start <= last.time {
                    continue; // bucket already closed (or seeded from history)
                }
            }
            match s.forming {
                None => {
                    s.forming = Some(Bar { time: start, ..m1 });
                }
                Some(mut f) => {
                    if f.time == start {
                        f.merge(&m1);
                        s.forming = Some(f);
                    } else if f.time < start {
                        // the previous bucket never completed (gap): close it partial
                        push_closed(s, f, cap);
                        ev.push(Event::BarClosed { tf, bar: f });
                        s.forming = Some(Bar { time: start, ..m1 });
                    } else {
                        continue; // older bucket than the forming one: ignore
                    }
                }
            }
            if let Some(f) = s.forming {
                if m1.time + 60 >= f.time + tf.secs() {
                    push_closed(s, f, cap);
                    ev.push(Event::BarClosed { tf, bar: f });
                    s.forming = None;
                }
            }
        }
        ev
    }

    /// After history: rebuild each higher timeframe's in-progress bar from
    /// the closed M1 series.
    fn rebuild_forming(&mut self) {
        let m1: Vec<Bar> = self.series[0].closed.iter().copied().collect();
        let last = match m1.last() {
            Some(b) => *b,
            None => return,
        };
        let cap = self.cap;
        for i in 1..self.series.len() {
            let tf = self.series[i].tf;
            let b0 = tf.bucket_start(last.time);
            let s = &mut self.series[i];
            s.forming = None;
            if let Some(lc) = s.closed.back() {
                if lc.time >= b0 {
                    continue; // that bucket is already in the closed history
                }
            }
            let mut agg: Option<Bar> = None;
            for m in m1.iter().filter(|m| m.time >= b0) {
                agg = Some(match agg {
                    None => Bar { time: b0, ..*m },
                    Some(mut a) => {
                        a.merge(m);
                        a
                    }
                });
            }
            if let Some(a) = agg {
                if last.time + 60 >= b0 + tf.secs() {
                    push_closed(s, a, cap);
                } else {
                    s.forming = Some(a);
                }
            }
        }
    }

    /// MT5's own closed bar vs ours. Official wins; we count and report.
    fn check_official(&mut self, tf: Tf, off: Bar) -> Vec<Event> {
        let cap = self.cap;
        let s = &mut self.series[tf.index()];
        let mut idx: Option<usize> = None;
        for (k, b) in s.closed.iter().enumerate().rev() {
            if b.time == off.time {
                idx = Some(k);
                break;
            }
            if b.time < off.time {
                break;
            }
        }
        match idx {
            Some(k) => {
                let ours = s.closed[k];
                if ours.ohlc_eq(&off, 1e-6) {
                    self.stats.parity_ok += 1;
                    vec![Event::ParityOk {
                        tf,
                        time: off.time,
                    }]
                } else {
                    s.closed[k] = off;
                    self.stats.parity_bad += 1;
                    vec![Event::ParityMismatch {
                        tf,
                        ours,
                        official: off,
                    }]
                }
            }
            None => {
                let newer = s.closed.back().map_or(true, |l| off.time > l.time);
                if newer {
                    push_closed(s, off, cap);
                    self.stats.gap_filled += 1;
                    vec![Event::GapFilled { tf, bar: off }]
                } else {
                    Vec::new()
                }
            }
        }
    }

    pub fn closed(&self, tf: Tf) -> &VecDeque<Bar> {
        &self.series[tf.index()].closed
    }

    pub fn last_closed(&self, tf: Tf) -> Option<Bar> {
        self.series[tf.index()].closed.back().copied()
    }

    /// The in-progress bar for `tf`, including the live partial minute built
    /// from ticks.
    pub fn forming(&self, tf: Tf) -> Option<Bar> {
        let base = self.series[tf.index()].forming;
        let tick = match (self.tick_m1.forming(), self.series[0].closed.back()) {
            (Some(t), Some(l)) if t.time <= l.time => None, // that minute is already closed
            (t, _) => t,
        };
        let t = match tick {
            Some(t) => t,
            None => return base,
        };
        if tf == Tf::M1 {
            return Some(t);
        }
        let start = tf.bucket_start(t.time);
        if let Some(mut b) = base {
            if b.time == start {
                b.merge(&t);
                return Some(b);
            }
        }
        Some(Bar { time: start, ..t })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Lcg(u64);
    impl Lcg {
        fn f(&mut self) -> f64 {
            self.0 = self
                .0
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            ((self.0 >> 33) as f64) / ((1u64 << 31) as f64)
        }
    }

    fn midnight() -> i64 {
        86_400 * 20_000
    }

    /// Random-walk M1 bars for minutes `range` after `start`, dropping
    /// `drop_pct` of them to create gaps.
    fn gen_m1(start: i64, range: std::ops::Range<i64>, drop_pct: f64, seed: u64) -> Vec<Bar> {
        let mut rng = Lcg(seed);
        let mut px = 3700.0_f64;
        let mut out = Vec::new();
        for k in range {
            let o = px;
            let c = o + (rng.f() - 0.5) * 2.0;
            let h = o.max(c) + rng.f() * 0.5;
            let l = o.min(c) - rng.f() * 0.5;
            px = c;
            if rng.f() < drop_pct {
                continue;
            }
            out.push(Bar {
                time: start + k * 60,
                open: o,
                high: h,
                low: l,
                close: c,
                tick_vol: 1.0 + (rng.f() * 50.0).floor(),
                spread: 20.0,
            });
        }
        out
    }

    /// Brute-force aggregation: the independent oracle.
    fn oracle(m1: &[Bar], tf: Tf) -> Vec<Bar> {
        let mut out: Vec<Bar> = Vec::new();
        for m in m1 {
            let start = tf.bucket_start(m.time);
            let same = out.last().map_or(false, |b| b.time == start);
            if same {
                out.last_mut().unwrap().merge(m);
            } else {
                out.push(Bar { time: start, ..*m });
            }
        }
        out
    }

    fn all_bars(e: &Engine, tf: Tf) -> Vec<Bar> {
        let mut v: Vec<Bar> = e.closed(tf).iter().copied().collect();
        if let Some(f) = e.series[tf.index()].forming {
            v.push(f);
        }
        v
    }

    #[test]
    fn aggregation_matches_oracle_with_gaps() {
        let m1 = gen_m1(midnight(), 0..(3 * 1440 + 600), 0.08, 42);
        let mut e = Engine::new(DEFAULT_CAP);
        for b in &m1 {
            e.apply(Msg::M1(*b));
        }
        for tf in Tf::ALL {
            assert_eq!(all_bars(&e, tf), oracle(&m1, tf), "timeframe {:?}", tf);
        }
        assert_eq!(e.stats.m1_ingested as usize, m1.len());
    }

    #[test]
    fn duplicate_and_stale_m1_are_ignored() {
        let m1 = gen_m1(midnight(), 0..120, 0.0, 7);
        let mut e = Engine::new(DEFAULT_CAP);
        for b in &m1 {
            e.apply(Msg::M1(*b));
        }
        let before = all_bars(&e, Tf::H1);
        e.apply(Msg::M1(m1[10])); // stale
        e.apply(Msg::M1(*m1.last().unwrap())); // duplicate
        assert_eq!(all_bars(&e, Tf::H1), before);
        assert_eq!(e.stats.m1_dupes, 2);
    }

    #[test]
    fn h1_closes_on_its_last_minute_not_later() {
        let m1 = gen_m1(midnight(), 0..120, 0.0, 9);
        let mut e = Engine::new(DEFAULT_CAP);
        let mut closes_at: Vec<i64> = Vec::new();
        for b in &m1 {
            for ev in e.apply(Msg::M1(*b)) {
                if let Event::BarClosed { tf: Tf::H1, bar } = ev {
                    closes_at.push(bar.time);
                    assert_eq!(b.time, bar.time + 59 * 60, "closed on the 59th minute");
                }
            }
        }
        assert_eq!(closes_at, vec![midnight(), midnight() + 3600]);
    }

    #[test]
    fn gap_closes_partial_bucket_when_next_bucket_starts() {
        let mut e = Engine::new(DEFAULT_CAP);
        let first = gen_m1(midnight(), 0..30, 0.0, 3); // 00:00..00:29
        for b in &first {
            e.apply(Msg::M1(*b));
        }
        assert!(e.last_closed(Tf::H1).is_none());
        let later = gen_m1(midnight(), 65..66, 0.0, 4); // 01:05
        let evs = e.apply(Msg::M1(later[0]));
        let h1 = e.last_closed(Tf::H1).expect("H1 00:00 should close partial");
        assert_eq!(h1.time, midnight());
        let expect_vol: f64 = first.iter().map(|b| b.tick_vol).sum();
        assert_eq!(h1.tick_vol, expect_vol);
        assert!(evs
            .iter()
            .any(|x| matches!(x, Event::BarClosed { tf: Tf::H1, .. })));
        assert_eq!(e.series[Tf::H1.index()].forming.unwrap().time, midnight() + 3600);
    }

    #[test]
    fn history_seed_then_live_matches_oracle() {
        let all = gen_m1(midnight(), 0..(13 * 60 + 6), 0.0, 11); // 00:00..13:05
        let split = 12 * 60 + 35; // history ends 12:34, live starts 12:35
        let hist: Vec<Bar> = all[..split].to_vec();
        let live: Vec<Bar> = all[split..].to_vec();
        let last_hist = hist.last().unwrap().time;

        let mut e = Engine::new(DEFAULT_CAP);
        e.apply(Msg::Hello {
            symbol: "XAUUSDm".to_string(),
            digits: 2,
            server_offset_sec: 7200,
        });
        for tf in Tf::ALL {
            if tf == Tf::M1 {
                for b in &hist {
                    e.apply(Msg::Hist { tf, bar: *b });
                }
            } else {
                // MT5 history for higher TFs = COMPLETE buckets only
                for b in oracle(&hist, tf) {
                    if b.time + tf.secs() <= last_hist + 60 {
                        e.apply(Msg::Hist { tf, bar: b });
                    }
                }
            }
        }
        e.apply(Msg::HistEnd);
        // forming bars after history == oracle's partial last bucket
        for tf in Tf::ALL {
            if tf == Tf::M1 {
                continue;
            }
            let o = oracle(&hist, tf);
            let partial = o.last().copied().filter(|b| b.time + tf.secs() > last_hist + 60);
            assert_eq!(e.series[tf.index()].forming, partial, "forming after history {:?}", tf);
        }
        for b in &live {
            e.apply(Msg::M1(*b));
        }
        for tf in Tf::ALL {
            assert_eq!(all_bars(&e, tf), oracle(&all, tf), "after live {:?}", tf);
        }
    }

    #[test]
    fn parity_ok_mismatch_and_gap_fill() {
        let m1 = gen_m1(midnight(), 0..120, 0.0, 5);
        let mut e = Engine::new(DEFAULT_CAP);
        for b in &m1 {
            e.apply(Msg::M1(*b));
        }
        let ours = e.last_closed(Tf::H1).unwrap();
        // identical official bar -> ok
        let evs = e.apply(Msg::Official { tf: Tf::H1, bar: ours });
        assert!(matches!(evs[0], Event::ParityOk { .. }));
        // official with a different high -> mismatch, official replaces ours
        let mut off = ours;
        off.high += 0.5;
        let evs = e.apply(Msg::Official { tf: Tf::H1, bar: off });
        assert!(matches!(evs[0], Event::ParityMismatch { .. }));
        assert_eq!(e.last_closed(Tf::H1).unwrap().high, off.high);
        // official bar we never saw (newer) -> gap filled
        let mut future = ours;
        future.time += 5 * 3600;
        let evs = e.apply(Msg::Official { tf: Tf::H1, bar: future });
        assert!(matches!(evs[0], Event::GapFilled { .. }));
        assert_eq!(e.stats.parity_ok, 1);
        assert_eq!(e.stats.parity_bad, 1);
        assert_eq!(e.stats.gap_filled, 1);
    }

    #[test]
    fn forming_view_merges_live_ticks_without_double_counting() {
        let mut e = Engine::new(DEFAULT_CAP);
        let m1 = gen_m1(midnight(), 0..10, 0.0, 8);
        for b in &m1 {
            e.apply(Msg::M1(*b));
        }
        let t_ms = (midnight() + 10 * 60 + 5) * 1000;
        e.apply(Msg::Tick { time_msc: t_ms, bid: 9999.0, ask: 9999.2, vol: 1.0 });
        let f = e.forming(Tf::M5).expect("forming M5");
        assert_eq!(f.time, midnight() + 600);
        assert_eq!(f.high, 9999.0);
        let m1f = e.forming(Tf::M1).unwrap();
        assert_eq!(m1f.time, midnight() + 600);
        // a tick for an already-closed minute must not appear in the view
        let mut e2 = Engine::new(DEFAULT_CAP);
        for b in &m1 {
            e2.apply(Msg::M1(*b));
        }
        e2.apply(Msg::Tick { time_msc: (midnight() + 9 * 60 + 30) * 1000, bid: 5000.0, ask: 5000.2, vol: 1.0 });
        assert!(e2.forming(Tf::M1).is_none());
    }
}
