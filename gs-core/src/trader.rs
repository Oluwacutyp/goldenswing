//! Executes the desks live on the demo account: decides on bar closes,
//! sends ORDER/MODIFY/CLOSE to the MT5 bridge, tracks fills and closes,
//! keeps per-desk R statistics and a daily-rotated journal.
//! Output commands are queued (`take_out`); main.rs sends them over the Outbox.

use crate::brain::Brain;
use crate::desks::*;
use crate::engine::{Engine, Event};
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
    closing: HashSet<String>,
    seen_in_snapshot: HashSet<String>,
    last_trigger: HashMap<DeskId, i64>,
    cooldown_until: HashMap<DeskId, i64>,
    pub stats: HashMap<DeskId, DeskStats>,
    pub last_note: HashMap<DeskId, String>,
    journal: Journal,
    seq: u64,
}

impl Trader {
    pub fn new(cfg: RiskCfg, journal_dir: Option<PathBuf>) -> Trader {
        Trader {
            risk: Risk::new(cfg),
            enabled: true,
            out: Vec::new(),
            positions: HashMap::new(),
            pending: HashMap::new(),
            closing: HashSet::new(),
            seen_in_snapshot: HashSet::new(),
            last_trigger: HashMap::new(),
            cooldown_until: HashMap::new(),
            stats: HashMap::new(),
            last_note: HashMap::new(),
            journal: Journal::new(journal_dir),
            seq: 0,
        }
    }

    /// An order could not be written to the bridge: forget it so the desk is free again.
    pub fn cancel_pending(&mut self, id: &str) {
        if let Some((desk, _)) = self.pending.remove(id) {
            self.last_note.insert(desk, "order not sent (bridge down)".to_string());
        }
    }

    /// The bridge dropped: unfilled orders are unknown; open positions are re-synced by POS.
    pub fn on_disconnect(&mut self) {
        self.pending.clear();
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
                    self.journal.log(
                        now,
                        "fill",
                        &format!("\"id\":\"{}\",\"desk\":\"{}\",\"ticket\":{},\"price\":{},\"lots\":{},\"sl\":{},\"tp\":{}", id, desk.name(), ticket, price, lots, sl, tp),
                    );
                }
            }
            Msg::Reject { id, text } => {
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
            self.manage(engine, &rel, price, now);
        }
        if !self.enabled {
            return;
        }
        let utc_hour = ((now - engine.server_offset_sec).rem_euclid(86_400) / 3600) as u32;
        for desk in DESKS {
            if !closed.contains(&desk.trigger_tf()) {
                continue;
            }
            self.try_desk(desk, brain, &rel, price, utc_hour, now);
        }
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
        if self.last_trigger.get(&desk) == Some(&plan.trigger_time) {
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
        self.out.push(Out::Order {
            id: id.clone(),
            buy: plan.dir > 0,
            risk_pct: self.risk.cfg.risk_pct,
            sl: plan.sl,
            tp: plan.tp,
        });
        self.last_note.insert(desk, format!("order {} {}", id, plan.why));
        self.journal.log(
            now,
            "plan",
            &format!("\"id\":\"{}\",\"desk\":\"{}\",\"dir\":{},\"entry\":{},\"sl\":{},\"tp\":{},\"rr\":{:.2},\"why\":\"{}\"", id, desk.name(), plan.dir, plan.entry, plan.sl, plan.tp, plan.rr, plan.why.replace('"', "'")),
        );
        self.pending.insert(id, (desk, plan));
    }

    /// Break-even at +1R, time stop, anchor flip.
    fn manage(&mut self, _engine: &Engine, rel: &Relations, price: f64, now: i64) {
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
            let held = now - p.opened;
            if held >= desk.max_hold_secs() {
                cmds.push(Out::Close { id: p.id.clone(), reason: "time_stop".to_string() });
                self.closing.insert(p.id.clone());
            } else if *desk != DeskId::Scalp && rel.anchor == -p.dir {
                cmds.push(Out::Close { id: p.id.clone(), reason: "anchor_flip".to_string() });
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
                format!(
                    "{{\"desk\":\"{}\",\"n\":{},\"wins\":{},\"sum_r\":{:.2},\"position\":{},\"note\":\"{}\"}}",
                    d.name(), st.n, st.wins, st.sum_r, pos, note
                )
            })
            .collect();
        format!(
            "{{\"enabled\":{},\"have_account\":{},\"equity\":{:.2},\"day_pnl_pct\":{:.2},\"halted\":{},\"risk_pct\":{},\"desks\":[{}]}}",
            self.enabled,
            self.risk.have_account,
            self.risk.equity,
            self.risk.day_pnl_pct(),
            self.risk.halted,
            self.risk.cfg.risk_pct,
            desks.join(",")
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::states_all;

    fn engine_with_m1(price: f64) -> Engine {
        let mut e = Engine::new(1000);
        e.apply(Msg::Hello { symbol: "XAUUSDm".to_string(), digits: 2, server_offset_sec: 0 });
        let b = crate::bar::Bar { time: 86_400 * 20_000 + 10 * 3600, open: price, high: price, low: price, close: price, tick_vol: 1.0, spread: 1.0 };
        e.apply(Msg::M1(b));
        e
    }

    fn brain_up(price: f64) -> Brain {
        let mut b = Brain::new();
        let mut s = states_all(0.5, price);
        s[Tf::M15.index()].as_mut().unwrap().event = "BOS_UP";
        b.states = s;
        b
    }

    fn closed_m15() -> Vec<Event> {
        let bar = crate::bar::Bar { time: 0, open: 1.0, high: 1.0, low: 1.0, close: 1.0, tick_vol: 1.0, spread: 0.0 };
        vec![Event::BarClosed { tf: Tf::M15, bar }, Event::BarClosed { tf: Tf::M1, bar }]
    }

    fn acct(t: &mut Trader, e: &Engine) {
        t.on_msg(&Msg::Acct { equity: 1000.0, balance: 1000.0, free_margin: 900.0, spread_pts: 10.0, point: 0.01 }, e);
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
        // new M15 bar (different trigger_time not needed: last_trigger set only after a plan)
        t.on_events(&e, &brain, &closed_m15());
        let out = t.take_out();
        assert_eq!(out.len(), 1, "{out:?}");
        let (id, sl, tp) = match &out[0] {
            Out::Order { id, buy, sl, tp, .. } => {
                assert!(*buy);
                (id.clone(), *sl, *tp)
            }
            o => panic!("{o:?}"),
        };
        assert!(sl < 4000.0 && tp > 4000.0);
        // same trigger bar again -> no duplicate order
        t.on_events(&e, &brain, &closed_m15());
        assert!(t.take_out().is_empty());
        // fill
        t.on_msg(&Msg::Fill { id: id.clone(), ticket: 77, price: 4000.0, lots: 0.01, sl, tp }, &e);
        assert!(t.positions.contains_key(&DeskId::Intraday));
        // price runs +1R -> break-even modify
        let risk = 4000.0 - sl;
        let e2 = engine_with_m1(4000.0 + risk + 0.5);
        t.on_events(&e2, &brain, &closed_m15());
        let out = t.take_out();
        assert!(out.iter().any(|o| matches!(o, Out::Modify { .. })), "{out:?}");
        // closed in profit at the target
        t.on_msg(&Msg::Closed { ticket: 77, id: id.clone(), profit: 5.0, price: tp, reason: "tp".to_string() }, &e2);
        let st = t.stats.get(&DeskId::Intraday).unwrap();
        assert_eq!((st.n, st.wins), (1, 1));
        assert!(st.sum_r > 1.0);
        assert!(t.positions.is_empty());
        let j = t.json();
        assert_eq!(j.matches('{').count(), j.matches('}').count());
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
    fn reject_clears_pending_and_anchor_flip_closes() {
        let e = engine_with_m1(4000.0);
        let brain = brain_up(4000.0);
        let mut t = Trader::new(RiskCfg::default(), None);
        acct(&mut t, &e);
        t.on_events(&e, &brain, &closed_m15());
        let id = match &t.take_out()[0] {
            Out::Order { id, .. } => id.clone(),
            o => panic!("{o:?}"),
        };
        t.on_msg(&Msg::Reject { id, text: "min lot".to_string() }, &e);
        assert!(t.pending.is_empty());
        // now open one and flip the anchor
        t.last_trigger.clear();
        t.on_events(&e, &brain, &closed_m15());
        let out = t.take_out();
        let (id, sl, tp) = match &out[0] {
            Out::Order { id, sl, tp, .. } => (id.clone(), *sl, *tp),
            o => panic!("{o:?}"),
        };
        t.on_msg(&Msg::Fill { id: id.clone(), ticket: 5, price: 4000.0, lots: 0.01, sl, tp }, &e);
        let mut flipped = Brain::new();
        flipped.states = states_all(-0.5, 4000.0);
        t.on_events(&e, &flipped, &closed_m15());
        let out = t.take_out();
        assert!(out.iter().any(|o| matches!(o, Out::Close { reason, .. } if reason == "anchor_flip")), "{out:?}");
    }
}
