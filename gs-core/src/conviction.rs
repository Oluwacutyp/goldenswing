//! Conviction: does the REASON for a trade still hold?
//!
//! A thesis is the reason behind a trade (direction, the D1+H4 anchor, the swing
//! the stop sits beyond). It is judged on evidence, not on a clock:
//!  * open trade   - exit when the anchor is gone or H1 turns against it (2 checks in a
//!                   row), or when it makes no progress at the pace this desk's own winners
//!                   show (learned, see learn.rs `pace_secs`).
//!  * stopped out  - the thesis goes DORMANT. It dies on evidence (real break through the
//!                   stop zone, anchor gone, the move left without us); it can re-enter
//!                   once, when price reclaims the stop level with H1 still supporting it.
//!                   Housekeeping cap only: 3x the desk's max hold.
//! Evidence from 2y of gold (reference/conviction_research.py): only 17% of stopped-out
//! trades still reach the original 2R target and a hand-built conviction score did NOT rank
//! re-entries (corr -0.06). So how good a re-entry is must be MEASURED by the learner
//! (counterfactual buckets); this module only decides what is still VALID.

use crate::desks::DeskId;

#[derive(Clone, Debug, PartialEq)]
pub enum State {
    Live,
    Dormant,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Verdict {
    Hold,
    Exit(&'static str),
}

#[derive(Clone, Debug, PartialEq)]
pub enum Dormant {
    Wait,
    Dead(&'static str),
    /// price is back through the stop level while the thesis is intact
    Reclaim { new_stop: f64, wick: bool },
}

#[derive(Clone, Debug)]
pub struct Thesis {
    pub id: String,
    pub desk: DeskId,
    pub dir: i8,
    pub entry: f64,
    pub stop: f64,
    pub orig_entry: f64,
    pub orig_risk: f64,
    /// trigger-timeframe ATR when the trade was opened
    pub atr: f64,
    pub opened: i64,
    pub state: State,
    /// 1 = original entry, 2 = after one re-entry (the maximum)
    pub attempts: u8,
    /// best excursion so far in R
    pub mfe_r: f64,
    anchor_bad: u8,
    h1_bad: u8,
    pub stopped_at: i64,
    extreme: f64,
    dormant_checks: u32,
}

impl Thesis {
    pub fn new(id: String, desk: DeskId, dir: i8, entry: f64, stop: f64, atr: f64, opened: i64) -> Thesis {
        let risk = (entry - stop).abs().max(1e-9);
        Thesis {
            id,
            desk,
            dir,
            entry,
            stop,
            orig_entry: entry,
            orig_risk: risk,
            atr,
            opened,
            state: State::Live,
            attempts: 1,
            mfe_r: 0.0,
            anchor_bad: 0,
            h1_bad: 0,
            stopped_at: 0,
            extreme: entry,
            dormant_checks: 0,
        }
    }

    pub fn risk(&self) -> f64 {
        (self.entry - self.stop).abs().max(1e-9)
    }

    /// Re-entry filled: the thesis is live again with a fresh stop.
    pub fn rearm(&mut self, id: String, entry: f64, stop: f64, opened: i64) {
        self.id = id;
        self.entry = entry;
        self.stop = stop;
        self.opened = opened;
        self.state = State::Live;
        self.attempts += 1;
        self.mfe_r = 0.0;
        self.anchor_bad = 0;
        self.h1_bad = 0;
    }

    /// One closed M1 bar while the trade is open.
    pub fn track_open(&mut self, high: f64, low: f64) {
        let fav = if self.dir > 0 { high - self.entry } else { self.entry - low };
        let r = fav / self.risk();
        if r > self.mfe_r {
            self.mfe_r = r;
        }
    }

    /// Called on the desk's trigger-timeframe close while the trade is open.
    pub fn assess_open(&mut self, anchor: i8, h1_bias: f64, held_secs: i64, pace_secs: i64) -> Verdict {
        if anchor != self.dir {
            self.anchor_bad += 1;
        } else {
            self.anchor_bad = 0;
        }
        if h1_bias * (self.dir as f64) < -0.1 {
            self.h1_bad += 1;
        } else {
            self.h1_bad = 0;
        }
        if self.anchor_bad >= 2 {
            return Verdict::Exit("anchor_flip");
        }
        if self.h1_bad >= 2 {
            return Verdict::Exit("h1_flip");
        }
        if held_secs >= pace_secs && self.mfe_r < 0.3 {
            return Verdict::Exit("no_progress");
        }
        Verdict::Hold
    }

    /// The stop was hit: keep the thesis, remember where the sweep went.
    pub fn go_dormant(&mut self, now: i64, stop_price: f64, bar_high: f64, bar_low: f64) {
        self.state = State::Dormant;
        self.stopped_at = now;
        self.stop = stop_price;
        self.extreme = if self.dir > 0 { bar_low.min(stop_price) } else { bar_high.max(stop_price) };
        self.dormant_checks = 0;
    }

    /// One closed M1 bar while dormant: widen the sweep extreme.
    pub fn track_extreme(&mut self, high: f64, low: f64) {
        if self.state != State::Dormant {
            return;
        }
        if self.dir > 0 {
            self.extreme = self.extreme.min(low);
        } else {
            self.extreme = self.extreme.max(high);
        }
    }

    /// Called on the desk's trigger-timeframe close while dormant.
    pub fn assess_dormant(&mut self, close: f64, anchor: i8, h1_bias: f64, now: i64, max_age_secs: i64) -> Dormant {
        self.dormant_checks += 1;
        let d = self.dir as f64;
        if now - self.stopped_at > max_age_secs {
            return Dormant::Dead("stale");
        }
        if anchor != self.dir {
            return Dormant::Dead("anchor_gone");
        }
        // a real break through the stop zone, not a wick
        if (self.stop - close) * d > 0.5 * self.atr {
            return Dormant::Dead("broke_through");
        }
        // the move left without us: do not chase
        if (close - self.orig_entry) * d > 1.0 * self.orig_risk {
            return Dormant::Dead("missed_move");
        }
        let reclaimed = (close - self.stop) * d > 0.0;
        if reclaimed && h1_bias * d >= 0.0 {
            return Dormant::Reclaim {
                new_stop: self.extreme - d * 0.1 * self.atr,
                wick: self.dormant_checks <= 1,
            };
        }
        Dormant::Wait
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn long() -> Thesis {
        Thesis::new("I1".to_string(), DeskId::Intraday, 1, 4000.0, 3990.0, 5.0, 0)
    }

    #[test]
    fn open_trade_exits_on_evidence_not_on_the_clock() {
        let mut t = long();
        // healthy: anchor agrees, H1 supports, still inside the pace window
        assert_eq!(t.assess_open(1, 0.4, 600, 14_400), Verdict::Hold);
        // a single bad reading is not enough
        assert_eq!(t.assess_open(0, 0.4, 900, 14_400), Verdict::Hold);
        // second one in a row is
        assert_eq!(t.assess_open(-1, 0.4, 1800, 14_400), Verdict::Exit("anchor_flip"));
        // recovery resets the counter
        let mut t = long();
        t.assess_open(0, 0.4, 900, 14_400);
        t.assess_open(1, 0.4, 1800, 14_400);
        assert_eq!(t.assess_open(0, 0.4, 2700, 14_400), Verdict::Hold);
        // H1 turning against it, twice
        let mut t = long();
        assert_eq!(t.assess_open(1, -0.3, 900, 14_400), Verdict::Hold);
        assert_eq!(t.assess_open(1, -0.3, 1800, 14_400), Verdict::Exit("h1_flip"));
    }

    #[test]
    fn no_progress_only_after_the_pace_window_and_only_if_it_is_not_working() {
        let mut t = long();
        t.track_open(4002.0, 3999.0); // +0.2R
        assert_eq!(t.assess_open(1, 0.4, 14_399, 14_400), Verdict::Hold);
        assert_eq!(t.assess_open(1, 0.4, 14_400, 14_400), Verdict::Exit("no_progress"));
        let mut t = long();
        t.track_open(4006.0, 3999.0); // +0.6R: it is working, so it is allowed to take longer
        assert_eq!(t.assess_open(1, 0.4, 40_000, 14_400), Verdict::Hold);
    }

    #[test]
    fn dormant_thesis_reclaims_once_the_stop_level_is_retaken() {
        let mut t = long();
        t.go_dormant(1000, 3989.25, 3990.0, 3987.0);
        t.track_extreme(3991.0, 3986.0); // sweep ran a bit deeper
        // still below the stop: wait
        assert_eq!(t.assess_dormant(3988.0, 1, 0.3, 1900, 100_000), Dormant::Wait);
        // back above it, first check after a wick would have been wick=true; this is the 2nd
        match t.assess_dormant(3991.0, 1, 0.3, 2800, 100_000) {
            Dormant::Reclaim { new_stop, wick } => {
                assert!((new_stop - (3986.0 - 0.5)).abs() < 1e-9, "{new_stop}");
                assert!(!wick);
            }
            o => panic!("{o:?}"),
        }
        // an immediate reclaim on the first check is a wick
        let mut t2 = long();
        t2.go_dormant(1000, 3989.25, 3990.0, 3988.0);
        assert!(matches!(t2.assess_dormant(3992.0, 1, 0.3, 1900, 100_000), Dormant::Reclaim { wick: true, .. }));
    }

    #[test]
    fn dormant_thesis_dies_on_evidence() {
        let mut t = long();
        t.go_dormant(1000, 3989.25, 3990.0, 3987.0);
        // a real break: closed more than 0.5 ATR (2.5) beyond the stop
        assert_eq!(t.assess_dormant(3985.0, 1, 0.3, 1900, 100_000), Dormant::Dead("broke_through"));
        // anchor gone
        let mut t = long();
        t.go_dormant(1000, 3989.25, 3990.0, 3987.0);
        assert_eq!(t.assess_dormant(3992.0, 0, 0.3, 1900, 100_000), Dormant::Dead("anchor_gone"));
        // the move left without us (more than 1R above the original entry)
        let mut t = long();
        t.go_dormant(1000, 3989.25, 3990.0, 3987.0);
        assert_eq!(t.assess_dormant(4011.0, 1, 0.3, 1900, 100_000), Dormant::Dead("missed_move"));
        // H1 against it: a reclaim is not taken, the thesis just waits
        let mut t = long();
        t.go_dormant(1000, 3989.25, 3990.0, 3987.0);
        assert_eq!(t.assess_dormant(3992.0, 1, -0.2, 1900, 100_000), Dormant::Wait);
        // housekeeping cap
        let mut t = long();
        t.go_dormant(1000, 3989.25, 3990.0, 3987.0);
        assert_eq!(t.assess_dormant(3992.0, 1, 0.3, 200_000, 100_000), Dormant::Dead("stale"));
    }

    #[test]
    fn short_side_mirrors_and_rearm_counts_attempts() {
        let mut t = Thesis::new("I2".to_string(), DeskId::Intraday, -1, 4000.0, 4010.0, 5.0, 0);
        t.go_dormant(1000, 4010.75, 4013.0, 4009.0);
        t.track_extreme(4014.0, 4009.0);
        match t.assess_dormant(4008.0, -1, -0.3, 1900, 100_000) {
            Dormant::Reclaim { new_stop, .. } => assert!((new_stop - (4014.0 + 0.5)).abs() < 1e-9),
            o => panic!("{o:?}"),
        }
        assert_eq!(t.attempts, 1);
        t.rearm("RI3".to_string(), 4008.0, 4014.5, 2000);
        assert_eq!((t.attempts, t.state.clone()), (2, State::Live));
        assert_eq!(t.mfe_r, 0.0);
    }
}
