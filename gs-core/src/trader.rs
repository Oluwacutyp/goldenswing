//! Executes the desks live on the demo account: decides on bar closes,
//! sends ORDER/MODIFY/CLOSE to the MT5 bridge, tracks fills and closes,
//! keeps per-desk R statistics and a daily-rotated journal.
//! Output commands are queued (`take_out`); main.rs sends them over the Outbox.

use crate::brain::Brain;
use crate::conviction::{Dormant, State, Thesis, Verdict};
use crate::desks::*;
use crate::engine::{Engine, Event};
use crate::learn::{self, Learner};
use crate::proto::{Msg, Out};
use crate::relations::{relate, Relations};
use crate::risk::{Risk, RiskCfg};
use crate::tf::Tf;
use crate::timeutil::fmt_ts;
use std::collections::{HashMap, HashSet};
use std::io::Write;
use std::path::PathBuf;

#[derive(Clone, Debug)]
pub struct Position {
    pub id: String,
    pub desk: DeskId,
    pub dir: i8,
    pub ticket: i64,
    pub entry: f64,
    pub sl: f64,
    pub tp: f64,
    pub risk_pts: f64,
    pub opened: i64,
    pub be_done: bool,
    pub profit: f64,
}

#[derive(Clone, Debug, Default)]
pub struct DeskStats {
    pub n: u32,
    pub wins: u32,
    pub sum_r: f64,
}

/// Daily-rotated JSONL journal (one file per day: it can never grow into a 2 GB file).
pub struct Journal {
    dir: Option<PathBuf>,
}

impl Journal {
    pub fn new(dir: Option<PathBuf>) -> Journal {
        if let Some(d) = &dir {
            let _ = std::fs::create_dir_all(d);
        }
        Journal { dir }
    }

    pub fn log(&mut self, server_time: i64, kind: &str, body: &str) {
        let dir = match &self.dir {
            Some(d) => d,
            None => return,
        };
        let day = fmt_ts(server_time)[..10].replace('-', "");
        let path = dir.join(format!("gs_journal_{day}.jsonl"));
        let line = format!("{{\"t\":{},\"kind\":\"{}\",{}}}\n", server_time, kind, body);
        if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
            let _ = f.write_all(line.as_bytes());
        }
    }
}

pub struct Trader {
    pub risk: Risk,
    pub enabled: bool,
    out: Vec<Out>,
    pub positions: HashMap<DeskId, Position>,
    pending: HashMap<String, (DeskId, Plan)>,
    pending_atr: HashMap<String, f64>,
    pending_re: HashSet<String>,
    closing: HashSet<String>,
    seen_in_snapshot: HashSet<String>,
    last_trigger: HashMap<DeskId, i64>,
    last_hypo: HashMap<DeskId, i64>,
    last_re: HashMap<DeskId, i64>,
    cooldown_until: HashMap<DeskId, i64>,
    pub stats: HashMap<DeskId, DeskStats>,
    pub last_note: HashMap<DeskId, String>,
    journal: Journal,
    seq: u64,
    pub learner: Learner,
    /// the reason behind each desk's current trade (or dormant, after a stop-out)
    pub theses: HashMap<DeskId, Thesis>,
}

impl Trader {
    pub fn new(cfg: RiskCfg, journal_dir: Option<PathBuf>) -> Trader {
        let mut learner = Learner::new();
        if let Some(d) = &journal_dir {
            learner.load_journal(d);
        }
        Trader {
            risk: Risk::new(cfg),
            enabled: true,
            out: Vec::new(),
            positions: HashMap::new(),
            pending: HashMap::new(),
            pending_atr: HashMap::new(),
            pending_re: HashSet::new(),
            closing: HashSet::new(),
            seen_in_snapshot: HashSet::new(),
            last_trigger: HashMap::new(),
            last_hypo: HashMap::new(),
            last_re: HashMap::new(),
            cooldown_until: HashMap::new(),
            stats: HashMap::new(),
            last_note: HashMap::new(),
            journal: Journal::new(journal_dir),
            seq: 0,
            learner,
            theses: HashMap::new(),
        }
    }

    /// An order could not be written to the bridge: forget it so the desk is free again.
    pub fn cancel_pending(&mut self, id: &str) {
        self.pending_atr.remove(id);
        self.pending_re.remove(id);
        if let Some((desk, _)) = self.pending.remove(id) {
            self.last_note.insert(desk, "order not sent (bridge down)".to_string());
        }
    }

    /// The bridge dropped: unfilled orders are unknown; open positions are re-synced by POS.
    pub fn on_disconnect(&mut self) {
        self.pending.clear();
        self.pending_atr.clear();
        self.pending_re.clear();
    }

    pub fn take_out(&mut self) -> Vec<Out> {
        std::mem::take(&mut self.out)
    }

    fn open_count(&self) -> usize {
        self.positions.len() + self.pending.len()
    }

    fn desk_of(&self, id: &str) -> Option<DeskId> {
        if let Some((d, _)) = self.pending.get(id) {
            return Some(*d);
        }
        self.positions.iter().find(|(_, p)| p.id == id).map(|(d, _)| *d)
    }

    fn now(engine: &Engine) -> i64 {
        match engine.last_closed(Tf::M1) {
            Some(b) => b.time + 60,
            None => engine.last_clk,
        }
    }

    /// Messages coming back from the bridge.
    pub fn on_msg(&mut self, msg: &Msg, engine: &Engine) {
        let now = Self::now(engine);
        match msg {
            Msg::Acct { equity, balance, spread_pts, point, .. } => {
                let t = if engine.last_clk > 0 { engine.last_clk } else { now };
                self.risk.on_acct(t, *equity, *balance, *spread_pts, *point);
            }
            Msg::Fill { id, ticket, price, lots, sl, tp } => {
                if let Some((desk, plan)) = self.pending.remove(id) {
                    let atr = self.pending_atr.remove(id).unwrap_or(0.0);
                    let is_re = self.pending_re.remove(id);
                    let risk_pts = (price - sl).abs().max(1e-9);
                    self.positions.insert(
                        desk,
                        Position {
                            id: id.clone(),
                            desk,
                            dir: plan.dir,
                            ticket: *ticket,
                            entry: *price,
                            sl: *sl,
                            tp: *tp,
                            risk_pts,
                            opened: now,
                            be_done: false,
                            profit: 0.0,
                        },
                    );
                    let mut rearmed = false;
                    if is_re {
                        if let Some(th) = self.theses.get_mut(&desk) {
                            th.rearm(id.clone(), *price, *sl, now);
                            rearmed = true;
                        }
                    }
                    if !rearmed {
                        self.theses.insert(desk, Thesis::new(id.clone(), desk, plan.dir, *price, *sl, atr, now));
                    }
                    self.journal.log(
                        now,
                        "fill",
                        &format!("\"id\":\"{}\",\"desk\":\"{}\",\"ticket\":{},\"price\":{},\"lots\":{},\"sl\":{},\"tp\":{},\"reentry\":{}", id, desk.name(), ticket, price, lots, sl, tp, is_re),
                    );
                }
            }
            Msg::Reject { id, text } => {
                self.pending_atr.remove(id);
                self.pending_re.remove(id);
                if let Some((desk, _)) = self.pending.remove(id) {
                    self.last_note.insert(desk, format!("order rejected: {}", text));
                    self.journal.log(now, "reject", &format!("\"id\":\"{}\",\"desk\":\"{}\",\"text\":\"{}\"", id, desk.name(), text.replace('"', "'")));
                }
            }
            Msg::Pos { id, sl, tp, profit, .. } => {
                self.seen_in_snapshot.insert(id.clone());
                for p in self.positions.values_mut() {
                    if p.id == *id {
                        p.sl = *sl;
                        p.tp = *tp;
                        p.profit = *profit;
                    }
                }
            }
            Msg::PosEnd => {
                let seen = std::mem::take(&mut self.seen_in_snapshot);
                let gone: Vec<DeskId> = self
                    .positions
                    .iter()
                    .filter(|(_, p)| !seen.contains(&p.id) && now - p.opened > 30)
                    .map(|(d, _)| *d)
                    .collect();
                for d in gone {
                    if let Some(p) = self.positions.remove(&d) {
                        self.closing.remove(&p.id);
                        self.theses.remove(&d);
                        self.journal.log(now, "vanished", &format!("\"id\":\"{}\",\"desk\":\"{}\"", p.id, d.name()));
                    }
                }
            }
            Msg::Closed { ticket, id, profit, price, reason } => {
                let by_ticket = self.positions.iter().find(|(_, p)| p.ticket == *ticket).map(|(d, _)| *d);
                if let Some(desk) = self.desk_of(id).or(by_ticket) {
                    if let Some(p) = self.positions.remove(&desk) {
                        let r = p.dir as f64 * (price - p.entry) / p.risk_pts;
                        let s = self.stats.entry(desk).or_default();
                        s.n += 1;
                        if r > 0.0 {
                            s.wins += 1;
                        }
                        s.sum_r += r;
                        if r < 0.0 {
                            self.cooldown_until.insert(desk, now + 3 * desk.trigger_tf().secs());
                        }
                        self.closing.remove(&p.id);
                        self.last_note.insert(desk, format!("closed {} R {:+.2} ({})", reason, r, p.id));
                        self.journal.log(
                            now,
                            "close",
                            &format!("\"id\":\"{}\",\"desk\":\"{}\",\"r\":{:.3},\"profit\":{},\"price\":{},\"reason\":\"{}\"", p.id, desk.name(), r, profit, price, reason),
                        );
                        // a real stop-out keeps the thesis alive (dormant) for ONE possible re-entry
                        let stopped_out = reason == "sl" && r <= -0.5;
                        let mut keep = false;
                        if stopped_out {
                            if let Some(th) = self.theses.get_mut(&desk) {
                                if th.attempts < 2 {
                                    let (hi, lo) = match engine.last_closed(Tf::M1) {
                                        Some(b) => (b.high, b.low),
                                        None => (p.sl, p.sl),
                                    };
                                    th.go_dormant(now, p.sl, hi, lo);
                                    keep = true;
                                }
                            }
                        }
                        if !keep {
                            self.theses.remove(&desk);
                        }
                    }
                }
            }
            _ => {}
        }
    }

    /// Called after every engine.apply with its events + a fresh brain.
    pub fn on_events(&mut self, engine: &Engine, brain: &Brain, evs: &[Event]) {
        let closed: Vec<Tf> = evs
            .iter()
            .filter_map(|e| if let Event::BarClosed { tf, .. } = e { Some(*tf) } else { None })
            .collect();
        if closed.is_empty() {
            return;
        }
        let now = Self::now(engine);
        let price = match engine.last_closed(Tf::M1) {
            Some(b) => b.close,
            None => return,
        };
        let rel = relate(&brain.states);
        if closed.contains(&Tf::M1) {
            if let Some(b) = engine.last_closed(Tf::M1) {
                // resolve open counterfactuals BEFORE any new setup is created on this bar
                for body in self.learner.on_m1(b.high, b.low, b.close, b.time + 60) {
                    self.journal.log(now, "cf", &body);
                }
                for th in self.theses.values_mut() {
                    match th.state {
                        State::Live => th.track_open(b.high, b.low),
                        State::Dormant => th.track_extreme(b.high, b.low),
                    }
                }
            }
            self.manage(price, now);
        }
        let utc_hour = ((now - engine.server_offset_sec).rem_euclid(86_400) / 3600) as u32;
        for desk in DESKS {
            if !closed.contains(&desk.trigger_tf()) {
                continue;
            }
            self.review(desk, brain, &rel, price, now);
            if self.enabled {
                self.try_desk(desk, brain, &rel, price, utc_hour, now);
            }
        }
    }

    /// Conviction review on the desk's own clock: is the reason for the trade still valid?
    /// Open trade -> exit on evidence. Stopped-out thesis -> wait, re-enter once, or die.
    fn review(&mut self, desk: DeskId, brain: &Brain, rel: &Relations, price: f64, now: i64) {
        let h1b = brain.states[Tf::H1.index()].as_ref().map(|s| s.bias).unwrap_or(0.0);
        if let Some(p) = self.positions.get(&desk) {
            if self.closing.contains(&p.id) {
                return;
            }
            let id = p.id.clone();
            let held = now - p.opened;
            let pace = self.learner.pace_secs(desk);
            let verdict = match self.theses.get_mut(&desk) {
                Some(th) => th.assess_open(rel.anchor, h1b, held, pace),
                None => Verdict::Hold,
            };
            if let Verdict::Exit(why) = verdict {
                self.out.push(Out::Close { id: id.clone(), reason: why.to_string() });
                self.closing.insert(id.clone());
                self.last_note.insert(desk, format!("thesis ended: {}", why));
                self.journal.log(now, "thesis_exit", &format!("\"id\":\"{}\",\"desk\":\"{}\",\"why\":\"{}\"", id, desk.name(), why));
            }
            return;
        }
        if self.pending.values().any(|(d, _)| *d == desk) {
            return;
        }
        let th = match self.theses.get_mut(&desk) {
            Some(t) => t,
            None => return,
        };
        if th.state != State::Dormant {
            return;
        }
        let age_cap = 3 * desk.max_hold_secs();
        let verdict = th.assess_dormant(price, rel.anchor, h1b, now, age_cap);
        let (dir, atr, orig_entry, orig_risk) = (th.dir, th.atr, th.orig_entry, th.orig_risk);
        match verdict {
            Dormant::Wait => {}
            Dormant::Dead(why) => {
                self.theses.remove(&desk);
                self.last_note.insert(desk, format!("thesis dead after stop-out: {}", why));
                self.journal.log(now, "thesis_dead", &format!("\"desk\":\"{}\",\"why\":\"{}\"", desk.name(), why));
            }
            Dormant::Reclaim { new_stop, wick } => {
                self.try_reentry(desk, brain, price, now, dir, atr, orig_entry, orig_risk, new_stop, wick);
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn try_reentry(
        &mut self,
        desk: DeskId,
        brain: &Brain,
        price: f64,
        now: i64,
        dir: i8,
        atr: f64,
        orig_entry: f64,
        orig_risk: f64,
        new_stop: f64,
        wick: bool,
    ) {
        let df = dir as f64;
        let trig = match brain.states[desk.trigger_tf().index()].as_ref() {
            Some(s) => s,
            None => return,
        };
        if self.last_re.get(&desk) == Some(&trig.time) {
            return;
        }
        self.last_re.insert(desk, trig.time);
        let mut sl = new_stop;
        if (price - sl) * df <= 0.0 {
            return;
        }
        let mut risk = (price - sl).abs();
        if risk < 0.8 * atr {
            sl = price - df * 0.8 * atr;
            risk = 0.8 * atr;
        }
        if risk > 3.5 * atr {
            return;
        }
        let orig_tp = orig_entry + df * 2.0 * orig_risk;
        let design_tp = if (orig_tp - price) * df >= 1.5 * risk { orig_tp } else { price + df * 2.0 * risk };
        let plan = Plan {
            desk,
            dir,
            entry: price,
            sl,
            tp: design_tp,
            rr: (design_tp - price).abs() / risk,
            trigger_time: trig.time,
            why: format!("re-entry: stop level reclaimed ({}), anchor + H1 intact", if wick { "wick" } else { "after a pause" }),
            pool_tp: None,
            regime: "reentry",
        };
        let mom_with = trig.momentum * df > 0.0;
        let key = format!(
            "{}|reentry|{}|{}",
            desk.name(),
            if wick { "wick" } else { "late" },
            if mom_with { "mom+" } else { "mom-" }
        );
        // every eligible reclaim is measured, traded or not
        self.learner.add_hypo(&plan, key.clone(), now, self.risk.spread_price);
        if !self.enabled {
            return;
        }
        if let Err(why) = self.learner.bucket_ok(desk, &key) {
            self.last_note.insert(desk, format!("re-entry skipped: {}", why));
            self.journal.log(now, "vetoed", &format!("\"desk\":\"{}\",\"why\":\"{}\"", desk.name(), why));
            return;
        }
        if let Err(why) = self.risk.allow(self.open_count()) {
            self.last_note.insert(desk, format!("re-entry blocked: {}", why));
            return;
        }
        self.seq += 1;
        let id = format!("R{}{}", desk.code(), self.seq);
        let arm = self.learner.choose_arm(desk);
        let tp = learn::arm_tp(arm, &plan);
        let mult = self.learner.bucket_mult(desk, &key, 0.25);
        let risk_pct = self.risk.cfg.risk_pct * mult;
        self.out.push(Out::Order { id: id.clone(), buy: dir > 0, risk_pct, sl, tp });
        self.last_note.insert(desk, format!("RE-ENTRY {} [{} x{:.2} {}] {}", id, arm, mult, key, plan.why));
        self.journal.log(
            now,
            "reentry",
            &format!("\"id\":\"{}\",\"desk\":\"{}\",\"dir\":{},\"entry\":{},\"sl\":{},\"tp\":{},\"arm\":\"{}\",\"risk_mult\":{:.2},\"key\":\"{}\"", id, desk.name(), dir, price, sl, tp, arm, mult, key),
        );
        self.pending_atr.insert(id.clone(), atr);
        self.pending_re.insert(id.clone());
        self.pending.insert(id, (desk, plan));
    }

    fn try_desk(&mut self, desk: DeskId, brain: &Brain, rel: &Relations, price: f64, utc_hour: u32, now: i64) {
        if self.positions.contains_key(&desk) || self.pending.values().any(|(d, _)| *d == desk) {
            return;
        }
        if self.cooldown_until.get(&desk).map_or(false, |&t| now < t) {
            return;
        }
        let plan = match evaluate(desk, &brain.states, rel, &brain.forecasts, price, utc_hour, self.risk.spread_price) {
            Some(p) => p,
            None => return,
        };
        let bucket = learn::bucket(desk, utc_hour, plan.regime);
        if self.last_hypo.get(&desk) != Some(&plan.trigger_time) {
            // every generated setup is measured as a counterfactual, traded or not
            self.last_hypo.insert(desk, plan.trigger_time);
            self.learner.add_hypo(&plan, bucket.clone(), now, self.risk.spread_price);
        }
        if self.last_trigger.get(&desk) == Some(&plan.trigger_time) {
            return;
        }
        if let Err(why) = self.learner.bucket_ok(desk, &bucket) {
            self.last_note.insert(desk, format!("skipped: {}", why));
            self.journal.log(now, "vetoed", &format!("\"desk\":\"{}\",\"why\":\"{}\"", desk.name(), why));
            return;
        }
        if let Err(why) = self.risk.allow(self.open_count()) {
            self.last_note.insert(desk, format!("blocked: {}", why));
            self.journal.log(now, "blocked", &format!("\"desk\":\"{}\",\"why\":\"{}\"", desk.name(), why));
            return;
        }
        self.last_trigger.insert(desk, plan.trigger_time);
        self.seq += 1;
        let id = format!("{}{}", desk.code(), self.seq);
        let arm = self.learner.choose_arm(desk);
        let tp = learn::arm_tp(arm, &plan);
        let mult = self.learner.risk_mult(desk);
        let risk_pct = self.risk.cfg.risk_pct * mult;
        self.out.push(Out::Order { id: id.clone(), buy: plan.dir > 0, risk_pct, sl: plan.sl, tp });
        self.last_note.insert(desk, format!("order {} [{} x{:.2}] {}", id, arm, mult, plan.why));
        self.journal.log(
            now,
            "plan",
            &format!("\"id\":\"{}\",\"desk\":\"{}\",\"dir\":{},\"entry\":{},\"sl\":{},\"tp\":{},\"arm\":\"{}\",\"risk_mult\":{:.2},\"why\":\"{}\"", id, desk.name(), plan.dir, plan.entry, plan.sl, tp, arm, mult, plan.why.replace('"', "'")),
        );
        let atr = brain.states[desk.trigger_tf().index()].as_ref().map(|s| s.atr).unwrap_or(0.0);
        self.pending_atr.insert(id.clone(), atr);
        self.pending.insert(id, (desk, plan));
    }

    /// Per-M1 housekeeping: break-even at +1R. The old fixed time stop is gone: exits are the
    /// thesis' job (see `review`); only a 3x-max-hold safety cap remains, for stuck positions.
    fn manage(&mut self, price: f64, now: i64) {
        let mut cmds: Vec<Out> = Vec::new();
        for (desk, p) in self.positions.iter_mut() {
            if self.closing.contains(&p.id) {
                continue;
            }
            let moved = p.dir as f64 * (price - p.entry);
            if !p.be_done && moved >= p.risk_pts {
                p.be_done = true;
                let be = p.entry + p.dir as f64 * 0.05 * p.risk_pts;
                cmds.push(Out::Modify { id: p.id.clone(), sl: be, tp: p.tp });
                p.sl = be;
            }
            if now - p.opened >= 3 * desk.max_hold_secs() {
                cmds.push(Out::Close { id: p.id.clone(), reason: "safety_cap".to_string() });
                self.closing.insert(p.id.clone());
            }
        }
        self.out.extend(cmds);
    }

    pub fn json(&self) -> String {
        let desks: Vec<String> = DESKS
            .iter()
            .map(|d| {
                let st = self.stats.get(d).cloned().unwrap_or_default();
                let note = self.last_note.get(d).cloned().unwrap_or_default().replace('\\', "/").replace('"', "'");
                let pos = match self.positions.get(d) {
                    Some(p) => format!(
                        "{{\"dir\":{},\"entry\":{:.2},\"sl\":{:.2},\"tp\":{:.2},\"profit\":{:.2}}}",
                        p.dir, p.entry, p.sl, p.tp, p.profit
                    ),
                    None => "null".to_string(),
                };
                let thesis = match self.theses.get(d).map(|t| &t.state) {
                    Some(State::Live) => "live",
                    Some(State::Dormant) => "dormant",
                    None => "-",
                };
                format!(
                    "{{\"desk\":\"{}\",\"n\":{},\"wins\":{},\"sum_r\":{:.2},\"position\":{},\"thesis\":\"{}\",\"note\":\"{}\"}}",
                    d.name(), st.n, st.wins, st.sum_r, pos, thesis, note
                )
            })
            .collect();
        format!(
            "{{\"enabled\":{},\"have_account\":{},\"equity\":{:.2},\"day_pnl_pct\":{:.2},\"halted\":{},\"risk_pct\":{},\"desks\":[{}],\"learn\":{}}}",
            self.enabled,
            self.risk.have_account,
            self.risk.equity,
            self.risk.day_pnl_pct(),
            self.risk.halted,
            self.risk.cfg.risk_pct,
            desks.join(","),
            self.learner.json()
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::{states_all, START};

    const T0: i64 = START + 10 * 3600;

    fn engine_at(price: f64, t: i64, hi: f64, lo: f64) -> Engine {
        let mut e = Engine::new(1000);
        e.apply(Msg::Hello { symbol: "XAUUSDm".to_string(), digits: 2, server_offset_sec: 0 });
        let b = crate::bar::Bar { time: t, open: price, high: hi, low: lo, close: price, tick_vol: 1.0, spread: 1.0 };
        e.apply(Msg::M1(b));
        e
    }

    fn engine_with_m1(price: f64) -> Engine {
        engine_at(price, T0, price, price)
    }

    fn brain_up(price: f64) -> Brain {
        let mut b = Brain::new();
        let mut s = states_all(0.5, price);
        let m15 = s[Tf::M15.index()].as_mut().unwrap();
        m15.event = "BOS_UP";
        m15.fresh = true;
        b.states = s;
        b
    }

    fn bar() -> crate::bar::Bar {
        crate::bar::Bar { time: 0, open: 1.0, high: 1.0, low: 1.0, close: 1.0, tick_vol: 1.0, spread: 0.0 }
    }

    fn closed_m15() -> Vec<Event> {
        vec![Event::BarClosed { tf: Tf::M15, bar: bar() }, Event::BarClosed { tf: Tf::M1, bar: bar() }]
    }

    fn closed_m1() -> Vec<Event> {
        vec![Event::BarClosed { tf: Tf::M1, bar: bar() }]
    }

    fn acct(t: &mut Trader, e: &Engine) {
        t.on_msg(&Msg::Acct { equity: 1000.0, balance: 1000.0, free_margin: 900.0, spread_pts: 10.0, point: 0.01 }, e);
    }

    fn first_order(t: &mut Trader) -> (String, f64, f64, f64) {
        match &t.take_out()[0] {
            Out::Order { id, sl, tp, risk_pct, .. } => (id.clone(), *sl, *tp, *risk_pct),
            o => panic!("{o:?}"),
        }
    }

    /// order -> fill -> returns (id, sl, tp)
    fn open_position(t: &mut Trader, e: &Engine, brain: &Brain) -> (String, f64, f64) {
        t.on_events(e, brain, &closed_m15());
        let (id, sl, tp, _) = first_order(t);
        t.on_msg(&Msg::Fill { id: id.clone(), ticket: 77, price: 4000.0, lots: 0.01, sl, tp }, e);
        (id, sl, tp)
    }

    #[test]
    fn order_fill_manage_and_close_cycle() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        // no account data yet -> blocked, nothing sent
        t.on_events(&e, &brain, &closed_m15());
        assert!(t.take_out().is_empty());
        acct(&mut t, &e);
        t.on_events(&e, &brain, &closed_m15());
        let (id, sl, tp, risk_pct) = first_order(&mut t);
        assert!(sl < 4000.0 && tp > 4000.0);
        assert!((risk_pct - 0.5).abs() < 1e-12, "full base risk for a fresh trade: {risk_pct}");
        // same trigger bar again -> no duplicate order
        t.on_events(&e, &brain, &closed_m15());
        assert!(t.take_out().is_empty());
        t.on_msg(&Msg::Fill { id: id.clone(), ticket: 77, price: 4000.0, lots: 0.01, sl, tp }, &e);
        assert!(t.positions.contains_key(&DeskId::Intraday));
        assert!(t.theses.contains_key(&DeskId::Intraday));
        // price runs +1R -> break-even modify
        let risk = 4000.0 - sl;
        let e2 = engine_with_m1(4000.0 + risk + 0.5);
        t.on_events(&e2, &brain, &closed_m15());
        let out = t.take_out();
        assert!(out.iter().any(|o| matches!(o, Out::Modify { .. })), "{out:?}");
        assert!(!out.iter().any(|o| matches!(o, Out::Close { .. })), "a working trade is not closed: {out:?}");
        // closed in profit at the target: thesis is finished
        t.on_msg(&Msg::Closed { ticket: 77, id: id.clone(), profit: 5.0, price: tp, reason: "tp".to_string() }, &e2);
        let st = t.stats.get(&DeskId::Intraday).unwrap();
        assert_eq!((st.n, st.wins), (1, 1));
        assert!(st.sum_r > 1.0);
        assert!(t.positions.is_empty() && t.theses.is_empty());
        let j = t.json();
        assert_eq!(j.matches('{').count(), j.matches('}').count());
        assert!(j.contains("\"thesis\":\"-\""));
    }

    #[test]
    fn halted_account_blocks_new_orders() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        acct(&mut t, &e);
        t.on_msg(&Msg::Acct { equity: 900.0, balance: 1000.0, free_margin: 800.0, spread_pts: 10.0, point: 0.01 }, &e);
        assert!(t.risk.halted);
        t.on_events(&e, &brain, &closed_m15());
        assert!(t.take_out().is_empty());
    }

    #[test]
    fn reject_frees_the_desk_and_the_anchor_must_fail_twice_before_the_thesis_ends() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        acct(&mut t, &e);
        t.on_events(&e, &brain, &closed_m15());
        let (id, ..) = first_order(&mut t);
        t.on_msg(&Msg::Reject { id, text: "min lot".to_string() }, &e);
        assert!(t.pending.is_empty() && t.pending_atr.is_empty());
        t.last_trigger.clear();
        let (_id, _sl, _tp) = open_position(&mut t, &e, &brain);
        let mut flipped = Brain::new();
        flipped.states = states_all(-0.5, 4000.0);
        t.on_events(&e, &flipped, &closed_m15());
        assert!(!t.take_out().iter().any(|o| matches!(o, Out::Close { .. })), "one bad reading is not enough");
        t.on_events(&e, &flipped, &closed_m15());
        let out = t.take_out();
        assert!(out.iter().any(|o| matches!(o, Out::Close { reason, .. } if reason == "anchor_flip")), "{out:?}");
    }

    #[test]
    fn a_trade_that_does_not_work_at_its_desks_own_pace_is_closed_but_a_clock_alone_is_not_enough() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        acct(&mut t, &e);
        let (_id, _sl, _tp) = open_position(&mut t, &e, &brain);
        // 3 hours later, nothing happened: inside the default 4h pace window -> hold
        let e3 = engine_at(4001.0, T0 + 3 * 3600, 4001.5, 3999.5);
        t.on_events(&e3, &brain, &closed_m15());
        assert!(t.take_out().is_empty());
        // 5 hours later, still no progress -> the thesis is not working
        let e5 = engine_at(4001.0, T0 + 5 * 3600, 4001.5, 3999.5);
        t.on_events(&e5, &brain, &closed_m15());
        let out = t.take_out();
        assert!(out.iter().any(|o| matches!(o, Out::Close { reason, .. } if reason == "no_progress")), "{out:?}");
        // a trade that DID work (+0.6R seen) is allowed to keep going past the same window
        let mut t2 = Trader::new(RiskCfg::default(), None);
        acct(&mut t2, &e);
        let (_id2, sl2, _tp2) = open_position(&mut t2, &e, &brain);
        let risk = 4000.0 - sl2;
        let up = engine_at(4000.0 + 0.6 * risk, T0 + 1800, 4000.0 + 0.6 * risk, 4000.0);
        t2.on_events(&up, &brain, &closed_m1());
        t2.take_out();
        let late = engine_at(4001.0, T0 + 9 * 3600, 4001.5, 3999.5);
        t2.on_events(&late, &brain, &closed_m15());
        assert!(!t2.take_out().iter().any(|o| matches!(o, Out::Close { .. })));
    }

    #[test]
    fn stop_out_keeps_the_thesis_and_a_reclaim_re_enters_at_probation_size_once() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        acct(&mut t, &e);
        let (id, sl, tp) = open_position(&mut t, &e, &brain);
        // stopped out for -1R
        t.on_msg(&Msg::Closed { ticket: 77, id, profit: -5.0, price: sl, reason: "sl".to_string() }, &e);
        assert_eq!(t.theses.get(&DeskId::Intraday).unwrap().state, State::Dormant);
        assert!(t.json().contains("\"thesis\":\"dormant\""));
        // the sweep runs to 3987, closes back above the stop (3989.25) at 3992
        let e3 = engine_at(3992.0, T0 + 900, 3993.0, 3987.0);
        t.on_events(&e3, &brain, &closed_m1());
        assert!(t.take_out().is_empty());
        t.on_events(&e3, &brain, &closed_m15());
        let out = t.take_out();
        assert_eq!(out.len(), 1, "{out:?}");
        let (rid, rsl, rtp) = match &out[0] {
            Out::Order { id, buy, sl, tp, risk_pct } => {
                assert!(*buy);
                assert!((risk_pct - 0.5 * 0.25).abs() < 1e-12, "probation size: {risk_pct}");
                (id.clone(), *sl, *tp)
            }
            o => panic!("{o:?}"),
        };
        assert!(rid.starts_with('R'));
        assert!((rsl - 3986.5).abs() < 1e-9, "stop sits behind the sweep extreme: {rsl}");
        assert!(rtp > 3992.0);
        // it fills: attempt 2, live again
        t.on_msg(&Msg::Fill { id: rid.clone(), ticket: 78, price: 3992.0, lots: 0.01, sl: rsl, tp: rtp }, &e3);
        let th = t.theses.get(&DeskId::Intraday).unwrap();
        assert_eq!((th.attempts, th.state.clone()), (2, State::Live));
        // stopped again -> that is the end of the thesis: no third try
        t.on_msg(&Msg::Closed { ticket: 78, id: rid, profit: -3.0, price: rsl, reason: "sl".to_string() }, &e3);
        assert!(t.theses.is_empty());
        let _ = tp;
    }

    #[test]
    fn a_real_break_through_the_stop_ends_the_thesis_and_nothing_is_re_entered() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        acct(&mut t, &e);
        let (id, sl, _tp) = open_position(&mut t, &e, &brain);
        t.on_msg(&Msg::Closed { ticket: 77, id, profit: -5.0, price: sl, reason: "sl".to_string() }, &e);
        // closes 9 points under the stop (> 0.5 ATR): that is a break, not a wick
        let e3 = engine_at(3980.0, T0 + 900, 3990.0, 3979.0);
        t.on_events(&e3, &brain, &closed_m15());
        assert!(t.take_out().is_empty());
        assert!(t.theses.is_empty());
        assert!(t.last_note.get(&DeskId::Intraday).unwrap().contains("broke_through"));
    }

    #[test]
    fn breakeven_stop_does_not_count_as_a_stop_out() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        acct(&mut t, &e);
        let (id, sl, _tp) = open_position(&mut t, &e, &brain);
        let be = 4000.0 + 0.05 * (4000.0 - sl);
        t.on_msg(&Msg::Closed { ticket: 77, id, profit: 0.1, price: be, reason: "sl".to_string() }, &e);
        assert!(t.theses.is_empty(), "a break-even exit ends the thesis");
    }
}
