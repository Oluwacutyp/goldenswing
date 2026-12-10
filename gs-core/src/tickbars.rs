//! Builds the CURRENT (forming) M1 bar from ticks. Closed M1 bars come from
//! MT5 itself (official); this exists so the live view of every timeframe
//! updates between minute closes, and for the offline `replay` command.

use crate::bar::Bar;
use crate::tf::Tf;

pub struct TickBars {
    cur: Option<Bar>,
}

impl Default for TickBars {
    fn default() -> Self {
        Self::new()
    }
}

impl TickBars {
    pub fn new() -> Self {
        TickBars { cur: None }
    }

    /// Feed one tick (server-time seconds, price). Returns the previous
    /// minute's bar when the minute rolls over.
    pub fn on_tick(&mut self, time_s: i64, price: f64) -> Option<Bar> {
        let start = Tf::M1.bucket_start(time_s);
        let fresh = Bar {
            time: start,
            open: price,
            high: price,
            low: price,
            close: price,
            tick_vol: 1.0,
            spread: 0.0,
        };
        match self.cur {
            None => {
                self.cur = Some(fresh);
                None
            }
            Some(b) => {
                if b.time == start {
                    let mut nb = b;
                    if price > nb.high {
                        nb.high = price;
                    }
                    if price < nb.low {
                        nb.low = price;
                    }
                    nb.close = price;
                    nb.tick_vol += 1.0;
                    self.cur = Some(nb);
                    None
                } else if b.time < start {
                    self.cur = Some(fresh);
                    Some(b)
                } else {
                    None // out-of-order tick from an earlier minute: ignore
                }
            }
        }
    }

    pub fn forming(&self) -> Option<Bar> {
        self.cur
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn minute_rolls_and_ignores_stale_ticks() {
        let mut tb = TickBars::new();
        assert!(tb.on_tick(600, 10.0).is_none());
        assert!(tb.on_tick(610, 12.0).is_none());
        assert!(tb.on_tick(659, 9.0).is_none());
        assert!(tb.on_tick(500, 99.0).is_none()); // stale
        let closed = tb.on_tick(660, 11.0).expect("minute should close");
        assert_eq!(closed.time, 600);
        assert_eq!(closed.open, 10.0);
        assert_eq!(closed.high, 12.0);
        assert_eq!(closed.low, 9.0);
        assert_eq!(closed.close, 9.0);
        assert_eq!(closed.tick_vol, 3.0);
        assert_eq!(tb.forming().unwrap().time, 660);
    }
}
