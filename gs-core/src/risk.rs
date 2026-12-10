//! Account-level risk: sizing cap, daily loss stop, max open positions.
//! (Hard limits protect the account; they are not a "graduation" gate.)

#[derive(Clone, Debug)]
pub struct RiskCfg {
    /// equity % risked per trade (the EA converts it to lots)
    pub risk_pct: f64,
    /// stop opening trades for the rest of the server day after this % equity loss
    pub daily_loss_pct: f64,
    pub max_open: usize,
}

impl Default for RiskCfg {
    fn default() -> Self {
        RiskCfg { risk_pct: 0.5, daily_loss_pct: 3.0, max_open: 3 }
    }
}

#[derive(Clone, Debug)]
pub struct Risk {
    pub cfg: RiskCfg,
    pub equity: f64,
    pub balance: f64,
    pub spread_price: f64,
    pub day: i64,
    pub day_start_equity: f64,
    pub halted: bool,
    pub have_account: bool,
}

impl Risk {
    pub fn new(cfg: RiskCfg) -> Risk {
        Risk {
            cfg,
            equity: 0.0,
            balance: 0.0,
            spread_price: 0.0,
            day: i64::MIN,
            day_start_equity: 0.0,
            halted: false,
            have_account: false,
        }
    }

    /// Feed one ACCT snapshot; `server_time` decides the trading day.
    pub fn on_acct(&mut self, server_time: i64, equity: f64, balance: f64, spread_pts: f64, point: f64) {
        let day = server_time.div_euclid(86_400);
        if day != self.day || !self.have_account {
            self.day = day;
            self.day_start_equity = equity;
            self.halted = false;
        }
        self.have_account = true;
        self.equity = equity;
        self.balance = balance;
        self.spread_price = spread_pts * point;
        if self.day_start_equity > 0.0 {
            let pnl = (equity - self.day_start_equity) / self.day_start_equity * 100.0;
            if pnl <= -self.cfg.daily_loss_pct {
                self.halted = true;
            }
        }
    }

    pub fn day_pnl_pct(&self) -> f64 {
        if self.day_start_equity > 0.0 {
            (self.equity - self.day_start_equity) / self.day_start_equity * 100.0
        } else {
            0.0
        }
    }

    pub fn allow(&self, open_count: usize) -> Result<(), String> {
        if !self.have_account {
            return Err("no account data from the bridge yet".to_string());
        }
        if self.halted {
            return Err(format!("daily loss limit {:.1}% hit", self.cfg.daily_loss_pct));
        }
        if open_count >= self.cfg.max_open {
            return Err("max open positions".to_string());
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn halts_on_daily_loss_and_resets_next_day() {
        let mut r = Risk::new(RiskCfg::default());
        assert!(r.allow(0).is_err()); // nothing from the bridge yet
        r.on_acct(86_400 * 100, 1000.0, 1000.0, 20.0, 0.01);
        assert!(r.allow(0).is_ok());
        assert!((r.spread_price - 0.2).abs() < 1e-12);
        r.on_acct(86_400 * 100 + 3600, 960.0, 1000.0, 20.0, 0.01); // -4%
        assert!(r.halted);
        assert!(r.allow(0).is_err());
        r.on_acct(86_400 * 101 + 10, 960.0, 960.0, 20.0, 0.01); // next day
        assert!(!r.halted);
        assert!(r.allow(0).is_ok());
        assert!(r.allow(3).is_err());
    }
}
