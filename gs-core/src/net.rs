//! TCP server the MQL5 bridge EA connects to. One thread per connection,
//! parsed messages are forwarded over a channel to the single engine thread.

use crate::proto::{parse_line, Msg};
use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::thread;

pub enum NetEvent {
    Connected(String),
    Msg(Msg),
    Bad { line: String, err: String },
    Disconnected(String),
}

/// Write side of the (single) bridge connection: how the core sends orders.
#[derive(Clone, Default)]
pub struct Outbox {
    inner: Arc<Mutex<Option<TcpStream>>>,
}

impl Outbox {
    fn set(&self, s: Option<TcpStream>) {
        if let Ok(mut g) = self.inner.lock() {
            *g = s;
        }
    }

    /// Returns false when no bridge is connected or the write failed.
    pub fn send(&self, line: &str) -> bool {
        if let Ok(mut g) = self.inner.lock() {
            if let Some(s) = g.as_mut() {
                return s.write_all(format!("{line}\n").as_bytes()).is_ok();
            }
        }
        false
    }

    pub fn connected(&self) -> bool {
        self.inner.lock().map(|g| g.is_some()).unwrap_or(false)
    }
}

/// Blocks forever accepting connections. Run it on its own thread.
pub fn serve(addr: &str, tx: Sender<NetEvent>, outbox: Outbox) -> std::io::Result<()> {
    let listener = TcpListener::bind(addr)?;
    for conn in listener.incoming() {
        match conn {
            Ok(stream) => {
                let tx2 = tx.clone();
                let ob = outbox.clone();
                thread::spawn(move || handle(stream, tx2, ob));
            }
            Err(e) => eprintln!("accept error: {e}"),
        }
    }
    Ok(())
}

fn handle(stream: TcpStream, tx: Sender<NetEvent>, outbox: Outbox) {
    let peer = stream
        .peer_addr()
        .map(|a| a.to_string())
        .unwrap_or_else(|_| "?".to_string());
    let _ = tx.send(NetEvent::Connected(peer.clone()));
    outbox.set(stream.try_clone().ok());
    let reader = BufReader::new(stream);
    for line in reader.lines() {
        let l = match line {
            Ok(l) => l,
            Err(_) => break,
        };
        if l.trim().is_empty() {
            continue;
        }
        match parse_line(&l) {
            Ok(m) => {
                if tx.send(NetEvent::Msg(m)).is_err() {
                    return;
                }
            }
            Err(e) => {
                let _ = tx.send(NetEvent::Bad {
                    line: l.chars().take(120).collect(),
                    err: e,
                });
            }
        }
    }
    outbox.set(None);
    let _ = tx.send(NetEvent::Disconnected(peer));
}
