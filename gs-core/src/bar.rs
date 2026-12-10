//! One OHLC bar. `time` is the bar's OPEN time in server-time epoch seconds.

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Bar {
    pub time: i64,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
    pub tick_vol: f64,
    pub spread: f64,
}

impl Bar {
    /// Fold a LATER bar (e.g. the next M1) into this one.
    pub fn merge(&mut self, o: &Bar) {
        if o.high > self.high {
            self.high = o.high;
        }
        if o.low < self.low {
            self.low = o.low;
        }
        self.close = o.close;
        self.tick_vol += o.tick_vol;
        if o.spread > self.spread {
            self.spread = o.spread;
        }
    }

    /// Price-only comparison (tick volume legitimately differs between sources).
    pub fn ohlc_eq(&self, o: &Bar, eps: f64) -> bool {
        (self.open - o.open).abs() <= eps
            && (self.high - o.high).abs() <= eps
            && (self.low - o.low).abs() <= eps
            && (self.close - o.close).abs() <= eps
    }

    pub fn validate(&self) -> Result<(), String> {
        let v = [self.open, self.high, self.low, self.close];
        if v.iter().any(|x| !x.is_finite() || *x <= 0.0) {
            return Err(format!("non-finite or non-positive price at {}", self.time));
        }
        if self.high < self.low
            || self.high < self.open
            || self.high < self.close
            || self.low > self.open
            || self.low > self.close
        {
            return Err(format!("inconsistent OHLC at {}", self.time));
        }
        Ok(())
    }
}
