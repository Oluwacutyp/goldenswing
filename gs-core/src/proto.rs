//! Wire protocol between the MQL5 bridge EA and the core: one message per
//! line, fields separated by '|'. Times are SERVER-time epoch seconds.
//!
//!   HELLO|symbol|digits|server_offset_sec        (server - UTC, seconds)
//!   TICK|time_msc|bid|ask|volume
//!   M1|time|open|high|low|close|tickvol|spread    (a CLOSED official M1 bar)
//!   HIST|tf|time|open|high|low|close|tickvol|spread   (closed history bar)
//!   HISTEND
//!   CLK|server_time                               (1 Hz heartbeat)
//!   OFF|tf|time|open|high|low|close|tickvol|spread    (official closed bar, parity check)

use crate::bar::Bar;
use crate::tf::Tf;
use std::str::FromStr;

#[derive(Clone, Debug, PartialEq)]
pub enum Msg {
    Hello {
        symbol: String,
        digits: u32,
        server_offset_sec: i64,
    },
    Tick {
        time_msc: i64,
        bid: f64,
        ask: f64,
        vol: f64,
    },
    M1(Bar),
    Hist {
        tf: Tf,
        bar: Bar,
    },
    HistEnd,
    Clk {
        server_time: i64,
    },
    Official {
        tf: Tf,
        bar: Bar,
    },
    /// account snapshot (1 Hz)
    Acct {
        equity: f64,
        balance: f64,
        free_margin: f64,
        spread_pts: f64,
        point: f64,
    },
    Fill {
        id: String,
        ticket: i64,
        price: f64,
        lots: f64,
        sl: f64,
        tp: f64,
    },
    Reject {
        id: String,
        text: String,
    },
    Pos {
        ticket: i64,
        id: String,
        dir: i8,
        lots: f64,
        open: f64,
        sl: f64,
        tp: f64,
        profit: f64,
    },
    PosEnd,
    Closed {
        ticket: i64,
        id: String,
        profit: f64,
        price: f64,
        reason: String,
    },
}

/// Commands the core sends to the MT5 bridge.
#[derive(Clone, Debug, PartialEq)]
pub enum Out {
    Order { id: String, buy: bool, risk_pct: f64, sl: f64, tp: f64 },
    Close { id: String, reason: String },
    Modify { id: String, sl: f64, tp: f64 },
}

impl Out {
    pub fn to_line(&self) -> String {
        match self {
            Out::Order { id, buy, risk_pct, sl, tp } => format!(
                "ORDER|{}|{}|{:.3}|{:.5}|{:.5}",
                id,
                if *buy { "BUY" } else { "SELL" },
                risk_pct,
                sl,
                tp
            ),
            Out::Close { id, reason } => format!("CLOSE|{}|{}", id, reason),
            Out::Modify { id, sl, tp } => format!("MODIFY|{}|{:.5}|{:.5}", id, sl, tp),
        }
    }
}

fn field<T: FromStr>(p: &[&str], i: usize, name: &str) -> Result<T, String> {
    let s = p.get(i).ok_or_else(|| format!("missing {name}"))?;
    s.trim()
        .parse::<T>()
        .map_err(|_| format!("bad {name}: {s:?}"))
}

fn bar_at(p: &[&str], i: usize) -> Result<Bar, String> {
    let bar = Bar {
        time: field(p, i, "time")?,
        open: field(p, i + 1, "open")?,
        high: field(p, i + 2, "high")?,
        low: field(p, i + 3, "low")?,
        close: field(p, i + 4, "close")?,
        tick_vol: field(p, i + 5, "tick_vol")?,
        spread: field(p, i + 6, "spread")?,
    };
    bar.validate()?;
    Ok(bar)
}

fn tf_at(p: &[&str], i: usize) -> Result<Tf, String> {
    let s: String = field(p, i, "tf")?;
    Tf::from_name(&s).ok_or_else(|| format!("bad tf: {s:?}"))
}

pub fn parse_line(line: &str) -> Result<Msg, String> {
    let line = line.trim();
    if line.is_empty() {
        return Err("empty line".to_string());
    }
    let p: Vec<&str> = line.split('|').collect();
    match p[0] {
        "HELLO" => Ok(Msg::Hello {
            symbol: field(&p, 1, "symbol")?,
            digits: field(&p, 2, "digits")?,
            server_offset_sec: field(&p, 3, "offset")?,
        }),
        "TICK" => {
            let bid: f64 = field(&p, 2, "bid")?;
            let ask: f64 = field(&p, 3, "ask")?;
            if !(bid.is_finite() && bid > 0.0 && ask.is_finite() && ask > 0.0) {
                return Err("bad tick price".to_string());
            }
            let vol: f64 = field(&p, 4, "vol").unwrap_or(0.0);
            Ok(Msg::Tick {
                time_msc: field(&p, 1, "time_msc")?,
                bid,
                ask,
                vol,
            })
        }
        "M1" => Ok(Msg::M1(bar_at(&p, 1)?)),
        "HIST" => {
            let tf = tf_at(&p, 1)?;
            Ok(Msg::Hist {
                tf,
                bar: bar_at(&p, 2)?,
            })
        }
        "HISTEND" => Ok(Msg::HistEnd),
        "CLK" => Ok(Msg::Clk {
            server_time: field(&p, 1, "server_time")?,
        }),
        "OFF" => {
            let tf = tf_at(&p, 1)?;
            Ok(Msg::Official {
                tf,
                bar: bar_at(&p, 2)?,
            })
        }
        "ACCT" => Ok(Msg::Acct {
            equity: field(&p, 1, "equity")?,
            balance: field(&p, 2, "balance")?,
            free_margin: field(&p, 3, "free")?,
            spread_pts: field(&p, 4, "spread")?,
            point: field(&p, 5, "point")?,
        }),
        "FILL" => Ok(Msg::Fill {
            id: field(&p, 1, "id")?,
            ticket: field(&p, 2, "ticket")?,
            price: field(&p, 3, "price")?,
            lots: field(&p, 4, "lots")?,
            sl: field(&p, 5, "sl")?,
            tp: field(&p, 6, "tp")?,
        }),
        "REJECT" => Ok(Msg::Reject {
            id: field(&p, 1, "id")?,
            text: p.get(2).map(|t| t.to_string()).unwrap_or_default(),
        }),
        "POS" => Ok(Msg::Pos {
            ticket: field(&p, 1, "ticket")?,
            id: field(&p, 2, "id")?,
            dir: field(&p, 3, "dir")?,
            lots: field(&p, 4, "lots")?,
            open: field(&p, 5, "open")?,
            sl: field(&p, 6, "sl")?,
            tp: field(&p, 7, "tp")?,
            profit: field(&p, 8, "profit")?,
        }),
        "POSEND" => Ok(Msg::PosEnd),
        "CLOSED" => Ok(Msg::Closed {
            ticket: field(&p, 1, "ticket")?,
            id: field(&p, 2, "id")?,
            profit: field(&p, 3, "profit")?,
            price: field(&p, 4, "price")?,
            reason: p.get(5).map(|t| t.to_string()).unwrap_or_default(),
        }),
        other => Err(format!("unknown message {other:?}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_every_message_kind() {
        assert_eq!(
            parse_line("HELLO|XAUUSDm|2|7200").unwrap(),
            Msg::Hello {
                symbol: "XAUUSDm".to_string(),
                digits: 2,
                server_offset_sec: 7200
            }
        );
        match parse_line("TICK|1796774400123|3757.72|3757.92|1").unwrap() {
            Msg::Tick { time_msc, bid, ask, .. } => {
                assert_eq!(time_msc, 1_796_774_400_123);
                assert_eq!(bid, 3757.72);
                assert_eq!(ask, 3757.92);
            }
            other => panic!("wrong variant {other:?}"),
        }
        match parse_line("M1|1796774400|10|12|9|11|55|20").unwrap() {
            Msg::M1(b) => {
                assert_eq!(b.time, 1_796_774_400);
                assert_eq!(b.high, 12.0);
                assert_eq!(b.tick_vol, 55.0);
            }
            other => panic!("wrong variant {other:?}"),
        }
        match parse_line("HIST|h4|1796774400|10|12|9|11|55|20").unwrap() {
            Msg::Hist { tf, .. } => assert_eq!(tf, Tf::H4),
            other => panic!("wrong variant {other:?}"),
        }
        match parse_line("OFF|D1|1796774400|10|12|9|11|55|20\r\n").unwrap() {
            Msg::Official { tf, .. } => assert_eq!(tf, Tf::D1),
            other => panic!("wrong variant {other:?}"),
        }
        assert_eq!(parse_line("HISTEND").unwrap(), Msg::HistEnd);
        assert_eq!(
            parse_line("CLK|1796774401").unwrap(),
            Msg::Clk {
                server_time: 1_796_774_401
            }
        );
    }

    #[test]
    fn parses_trading_messages_and_formats_commands() {
        match parse_line("ACCT|50.25|50.0|49.0|25|0.01").unwrap() {
            Msg::Acct { equity, spread_pts, point, .. } => {
                assert_eq!(equity, 50.25);
                assert_eq!(spread_pts, 25.0);
                assert_eq!(point, 0.01);
            }
            o => panic!("{o:?}"),
        }
        match parse_line("FILL|I12|9001|4190.5|0.02|4180.0|4210.0").unwrap() {
            Msg::Fill { id, ticket, lots, .. } => {
                assert_eq!((id.as_str(), ticket, lots), ("I12", 9001, 0.02));
            }
            o => panic!("{o:?}"),
        }
        match parse_line("POS|9001|I12|-1|0.02|4190.5|4200|4170|-1.5").unwrap() {
            Msg::Pos { dir, profit, .. } => assert_eq!((dir, profit), (-1, -1.5)),
            o => panic!("{o:?}"),
        }
        assert_eq!(parse_line("POSEND").unwrap(), Msg::PosEnd);
        match parse_line("CLOSED|9001|I12|3.2|4210|tp").unwrap() {
            Msg::Closed { reason, profit, .. } => assert_eq!((reason.as_str(), profit), ("tp", 3.2)),
            o => panic!("{o:?}"),
        }
        assert!(matches!(parse_line("REJECT|I12|min lot too big").unwrap(), Msg::Reject { .. }));
        let o = Out::Order { id: "S1".to_string(), buy: true, risk_pct: 0.5, sl: 4180.0, tp: 4210.0 };
        assert_eq!(o.to_line(), "ORDER|S1|BUY|0.500|4180.00000|4210.00000");
        assert_eq!(Out::Close { id: "S1".to_string(), reason: "time".to_string() }.to_line(), "CLOSE|S1|time");
        assert_eq!(
            Out::Modify { id: "S1".to_string(), sl: 1.0, tp: 2.0 }.to_line(),
            "MODIFY|S1|1.00000|2.00000"
        );
    }

    #[test]
    fn rejects_bad_lines() {
        assert!(parse_line("").is_err());
        assert!(parse_line("FOO|1").is_err());
        assert!(parse_line("TICK|1|abc|1").is_err());
        assert!(parse_line("TICK|1|-5|1").is_err());
        assert!(parse_line("M1|1796774400|10").is_err()); // truncated
        assert!(parse_line("M1|1796774400|10|9|12|11|55|20").is_err()); // high < low
        assert!(parse_line("HIST|W1|1796774400|10|12|9|11|55|20").is_err()); // unknown tf
    }
}
