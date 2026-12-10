//! gs_core CLI
//!   gs_core serve  [addr] [--http addr]          listen for the MT5 bridge + dashboard
//!   gs_core replay <ticks.csv> ... [--h1 oanda.csv] [--http addr]
//!                                                build all timeframes from tick CSVs,
//!                                                print the nine analysts + forecast,
//!                                                optionally serve the dashboard

use gs_core::brain::Brain;
use gs_core::engine::{Engine, Event, DEFAULT_CAP};
use gs_core::http::serve_http;
use gs_core::net::{serve, NetEvent, Outbox};
use gs_core::risk::RiskCfg;
use gs_core::trader::Trader;
use gs_core::proto::Msg;
use gs_core::tf::Tf;
use gs_core::tickbars::TickBars;
use gs_core::timeutil::{fmt_ts, parse_iso};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

fn usage() -> ! {
    eprintln!(
        "usage:\n  gs_core serve [addr] [--http addr] [--risk pct] [--daily-loss pct] [--no-trade]\n  gs_core replay <ticks.csv> [more.csv ...] [--h1 history.csv] [--http addr] [--bars-out bars.csv]"
    );
    std::process::exit(2);
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 2 {
        usage();
    }
    let mut http: Option<String> = None;
    let mut h1: Option<String> = None;
    let mut bars_out: Option<String> = None;
    let mut rest: Vec<String> = Vec::new();
    let mut cfg = RiskCfg::default();
    let mut trade = true;
    let mut i = 2;
    while i < args.len() {
        if args[i] == "--risk" && i + 1 < args.len() {
            cfg.risk_pct = args[i + 1].parse().unwrap_or(cfg.risk_pct);
            i += 2;
        } else if args[i] == "--daily-loss" && i + 1 < args.len() {
            cfg.daily_loss_pct = args[i + 1].parse().unwrap_or(cfg.daily_loss_pct);
            i += 2;
        } else if args[i] == "--no-trade" {
            trade = false;
            i += 1;
        } else if args[i] == "--http" && i + 1 < args.len() {
            http = Some(args[i + 1].clone());
            i += 2;
        } else if args[i] == "--h1" && i + 1 < args.len() {
            h1 = Some(args[i + 1].clone());
            i += 2;
        } else if args[i] == "--bars-out" && i + 1 < args.len() {
            bars_out = Some(args[i + 1].clone());
            i += 2;
        } else {
            rest.push(args[i].clone());
            i += 1;
        }
    }
    match args[1].as_str() {
        "serve" => {
            let addr = rest.first().cloned().unwrap_or_else(|| "127.0.0.1:9009".to_string());
            let http = http.unwrap_or_else(|| "127.0.0.1:8080".to_string());
            run_serve(&addr, &http, cfg, trade);
        }
        "replay" if !rest.is_empty() => run_replay(&rest, h1, http, bars_out),
        _ => usage(),
    }
}

fn print_event(ev: &Event) {
    match ev {
        Event::BarClosed { tf, bar } => {
            if *tf != Tf::M1 && *tf != Tf::M3 {
                println!(
                    "[{}] closed {}  O{:.2} H{:.2} L{:.2} C{:.2}",
                    tf.name(),
                    fmt_ts(bar.time),
                    bar.open,
                    bar.high,
                    bar.low,
                    bar.close
                );
            }
        }
        Event::ParityMismatch { tf, ours, official } => println!(
            "PARITY MISMATCH {} {}  ours C{:.2} H{:.2} L{:.2} | MT5 C{:.2} H{:.2} L{:.2}",
            tf.name(),
            fmt_ts(official.time),
            ours.close,
            ours.high,
            ours.low,
            official.close,
            official.high,
            official.low
        ),
        Event::GapFilled { tf, bar } => println!("gap filled {} {}", tf.name(), fmt_ts(bar.time)),
        Event::ParityOk { .. } => {}
    }
}

fn print_status(e: &Engine) {
    println!("---- {} (server offset {}s) ----", e.symbol, e.server_offset_sec);
    for tf in Tf::ALL {
        let last = e
            .last_closed(tf)
            .map(|b| format!("{} close {:.2}", fmt_ts(b.time), b.close))
            .unwrap_or_else(|| "-".to_string());
        println!("{:>4}: {:6} closed | last {}", tf.name(), e.closed(tf).len(), last);
    }
    println!(
        "m1 ingested {} dupes {} | parity ok {} bad {} gapfill {} | ticks {}",
        e.stats.m1_ingested,
        e.stats.m1_dupes,
        e.stats.parity_ok,
        e.stats.parity_bad,
        e.stats.gap_filled,
        e.stats.ticks
    );
}

fn publish(board: &Arc<Mutex<String>>, json: String) {
    if let Ok(mut g) = board.lock() {
        *g = json;
    }
}

fn start_http(addr: &str, board: &Arc<Mutex<String>>) {
    let b = Arc::clone(board);
    let a = addr.to_string();
    thread::spawn(move || {
        if let Err(e) = serve_http(&a, b) {
            eprintln!("dashboard server error: {e}");
        }
    });
    println!("dashboard: http://{addr}/");
}

fn run_serve(addr: &str, http: &str, cfg: RiskCfg, trade: bool) {
    let board = Arc::new(Mutex::new("{}".to_string()));
    start_http(http, &board);
    let (tx, rx) = mpsc::channel::<NetEvent>();
    let outbox = Outbox::default();
    let ob = outbox.clone();
    let a = addr.to_string();
    thread::spawn(move || {
        if let Err(e) = serve(&a, tx, ob) {
            eprintln!("server error: {e}");
            std::process::exit(1);
        }
    });
    println!("gs_core listening on {addr} - waiting for the MT5 bridge EA...");
    let mut engine = Engine::new(DEFAULT_CAP);
    let mut brain = Brain::new();
    let mut trader = Trader::new(cfg.clone(), Some(std::path::PathBuf::from("gs_journal")));
    trader.enabled = trade;
    println!(
        "trading {} | risk {:.2}%/trade | daily loss stop {:.1}% | journal: .\\gs_journal\\ (one file per day)",
        if trade { "ON (demo)" } else { "OFF" },
        cfg.risk_pct,
        cfg.daily_loss_pct
    );
    let mut last_status = Instant::now();
    let mut last_json = Instant::now();
    loop {
        match rx.recv_timeout(Duration::from_millis(500)) {
            Ok(NetEvent::Connected(p)) => println!("bridge connected: {p}"),
            Ok(NetEvent::Disconnected(p)) => {
                println!("bridge disconnected: {p}");
                trader.on_disconnect();
            }
            Ok(NetEvent::Bad { line, err }) => eprintln!("bad line ({err}): {line}"),
            Ok(NetEvent::Msg(m)) => {
                let hist_end = matches!(m, Msg::HistEnd);
                let m2 = m.clone();
                let evs = engine.apply(m);
                for ev in &evs {
                    print_event(ev);
                }
                brain.on_events(&engine, &evs);
                trader.on_msg(&m2, &engine);
                trader.on_events(&engine, &brain, &evs);
                for o in trader.take_out() {
                    let line = o.to_line();
                    if outbox.send(&line) {
                        println!("-> {line}");
                    } else {
                        eprintln!("could not send (bridge down): {line}");
                        if let gs_core::proto::Out::Order { id, .. } = &o {
                            trader.cancel_pending(id);
                        }
                    }
                }
                if hist_end {
                    brain.refresh_all(&engine);
                    print_status(&engine);
                    print!("{}", brain.summary());
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
        if last_json.elapsed() >= Duration::from_millis(500) {
            let mut j = brain.json(&engine);
            j.pop();
            j.push_str(&format!(",\"trader\":{}}}", trader.json()));
            publish(&board, j);
            last_json = Instant::now();
        }
        if last_status.elapsed() >= Duration::from_secs(300) {
            print_status(&engine);
            last_status = Instant::now();
        }
    }
}

/// OANDA-style hourly CSV: ts,open,high,low,close,volume  (UTC)
fn load_h1(path: &str, engine: &mut Engine) -> usize {
    let text = match std::fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("cannot read {path}: {e}");
            return 0;
        }
    };
    let mut n = 0;
    for line in text.lines().skip(1) {
        let f: Vec<&str> = line.trim().split(',').collect();
        if f.len() < 5 {
            continue;
        }
        let t = match parse_iso(f[0]) {
            Some(t) => t,
            None => continue,
        };
        let v: Vec<f64> = f[1..5].iter().filter_map(|s| s.parse::<f64>().ok()).collect();
        if v.len() < 4 {
            continue;
        }
        let bar = gs_core::bar::Bar {
            time: t,
            open: v[0],
            high: v[1],
            low: v[2],
            close: v[3],
            tick_vol: 0.0,
            spread: 0.0,
        };
        if bar.validate().is_ok() {
            engine.apply(Msg::Hist { tf: Tf::H1, bar });
            n += 1;
        }
    }
    n
}

/// Parse one tick CSV line in either format:
/// symbol-first `symbol,time,bid,...` (the MT5 tick export) or
/// time-first `time,bid,...` (the box's export).
/// Auto-detects per line: if column 0 parses as ISO time the line is
/// time-first; if column 1 parses as ISO time it is symbol-first.
/// Returns (epoch seconds, bid) or None when the line is not a usable
/// tick (bad time, bad / non-positive / non-finite bid).
/// Header lines (`symbol,...` / `time,...`) are NOT parsed here — the
/// caller skips them before calling this, so they never count as bad.
fn parse_tick_line(line: &str) -> Option<(i64, f64)> {
    let f: Vec<&str> = line.trim().split(',').collect();
    if f.len() < 2 {
        return None;
    }
    // time-first: column 0 is the ISO time, column 1 the bid.
    if let Some(t) = parse_iso(f[0]) {
        if let Ok(b) = f[1].parse::<f64>() {
            if b.is_finite() && b > 0.0 {
                return Some((t, b));
            }
        }
        return None;
    }
    // symbol-first: column 1 is the ISO time, column 2 the bid.
    if f.len() < 3 {
        return None;
    }
    match (parse_iso(f[1]), f[2].parse::<f64>()) {
        (Some(t), Ok(b)) if b.is_finite() && b > 0.0 => Some((t, b)),
        _ => None,
    }
}

/// Write every closed bar, all nine timeframes, as CSV:
/// `tf,epoch,open,high,low,close,tick_vol,spread`.
/// Machine-readable replay output for parity checks against the
/// Python engine (see tests/test_gs_core_parity.py).
fn write_bars_csv(engine: &Engine, path: &str) -> Result<usize, std::io::Error> {
    use std::fmt::Write as _;
    let mut out = String::from("tf,epoch,open,high,low,close,tick_vol,spread\n");
    let mut count = 0usize;
    for tf in Tf::ALL {
        for bar in engine.closed(tf) {
            let _ = writeln!(
                out,
                "{},{},{:.6},{:.6},{:.6},{:.6},{},{}",
                tf.name(),
                bar.time,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.tick_vol,
                bar.spread
            );
            count += 1;
        }
    }
    std::fs::write(path, out)?;
    Ok(count)
}

fn run_replay(paths: &[String], h1: Option<String>, http: Option<String>, bars_out: Option<String>) {
    let mut engine = Engine::new(DEFAULT_CAP);
    if let Some(p) = &h1 {
        let n = load_h1(p, &mut engine);
        println!("seeded {n} H1 bars from {p}");
    }
    let mut tb = TickBars::new();
    let (mut n, mut bad) = (0u64, 0u64);
    for path in paths {
        let text = match std::fs::read_to_string(path) {
            Ok(t) => t,
            Err(e) => {
                eprintln!("cannot read {path}: {e}");
                continue;
            }
        };
        let (mut file_n, mut file_bad) = (0u64, 0u64);
        for raw in text.lines() {
            let line = raw.trim();
            if line.is_empty() {
                continue;
            }
            let first = line.split(',').next().unwrap_or("");
            if first == "symbol" || first == "time" {
                continue; // header line, either format — never bad
            }
            match parse_tick_line(line) {
                Some((ts, bid)) => {
                    file_n += 1;
                    if let Some(bar) = tb.on_tick(ts, bid) {
                        let _ = engine.apply(Msg::M1(bar));
                    }
                }
                None => {
                    file_bad += 1;
                }
            }
        }
        n += file_n;
        bad += file_bad;
        println!("read {path}: {file_n} ticks used, {file_bad} unreadable lines");
        if file_n == 0 {
            eprintln!(
                "WARNING: {path} yielded 0 usable ticks — check the CSV format \
                 (expected `symbol,time,bid,...` or `time,bid,...`); \
                 {file_bad} unreadable lines"
            );
        }
    }
    println!("{n} ticks used, {bad} unreadable lines");
    if n == 0 {
        eprintln!(
            "WARNING: replay ingested 0 ticks in total — no bars were built; \
             the engine state below is empty"
        );
    }
    if let Some(out) = &bars_out {
        match write_bars_csv(&engine, out) {
            Ok(count) => println!("wrote {count} closed bars to {out}"),
            Err(e) => eprintln!("cannot write bars to {out}: {e}"),
        }
    }
    print_status(&engine);
    let mut brain = Brain::new();
    brain.refresh_all(&engine);
    println!();
    print!("{}", brain.summary());
    if let Some(addr) = http {
        let board = Arc::new(Mutex::new(brain.json(&engine)));
        start_http(&addr, &board);
        println!("serving the dashboard; press Ctrl+C to stop");
        loop {
            thread::sleep(Duration::from_secs(3600));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    // 2026-10-14T02:24:53Z as epoch seconds.
    const T0: i64 = 1791944693;

    #[test]
    fn tick_line_symbol_first() {
        assert_eq!(
            parse_tick_line("XAUUSD,2026-10-14T02:24:53.000000+00:00,4162.005,4162.245,0.0,0.0,0.24"),
            Some((T0, 4162.005))
        );
    }

    #[test]
    fn tick_line_time_first() {
        assert_eq!(
            parse_tick_line("2026-10-14T02:24:53.000000+00:00,4162.005,4162.245,0.0,0.0,0.24"),
            Some((T0, 4162.005))
        );
    }

    #[test]
    fn tick_line_time_first_minimal() {
        // Only time + bid: the box's export can be trimmed to two columns.
        assert_eq!(
            parse_tick_line("2026-10-14T02:24:53.000000+00:00,4162.005"),
            Some((T0, 4162.005))
        );
    }

    #[test]
    fn tick_line_headers_are_not_ticks() {
        assert_eq!(parse_tick_line("symbol,time,bid,ask"), None);
        assert_eq!(parse_tick_line("time,bid,ask,tick_volume,real_volume,spread"), None);
    }

    #[test]
    fn tick_line_garbage_is_not_a_tick() {
        assert_eq!(parse_tick_line("not a date at all"), None);
        assert_eq!(parse_tick_line("XAUUSD,not-a-time,4162.005"), None);
        assert_eq!(parse_tick_line("2026-10-14T02:24:53.000000+00:00,not-a-price"), None);
        assert_eq!(parse_tick_line("XAUUSD"), None);
        assert_eq!(parse_tick_line(""), None);
    }

    #[test]
    fn tick_line_rejects_non_positive_bid() {
        assert_eq!(
            parse_tick_line("XAUUSD,2026-10-14T02:24:53.000000+00:00,0.0"),
            None
        );
        assert_eq!(
            parse_tick_line("2026-10-14T02:24:53.000000+00:00,-4162.005"),
            None
        );
    }
}
