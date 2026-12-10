//! TCP server the MQL5 bridge EA connects to. One thread per connection,
//! parsed messages are forwarded over a channel to the single engine thread.

use crate::proto::{parse_line, Msg};
use std::io::{BufRead, BufReader};
use std::net::{TcpListener, TcpStream};
use std::sync::mpsc::Sender;
use std::thread;

pub enum NetEvent {
    Connected(String),
    Msg(Msg),
    Bad { line: String, err: String },
    Disconnected(String),
}

/// Blocks forever accepting connections. Run it on its own thread.
pub fn serve(addr: &str, tx: Sender<NetEvent>) -> std::io::Result<()> {
    let listener = TcpListener::bind(addr)?;
    for conn in listener.incoming() {
        match conn {
            Ok(stream) => {
                let tx2 = tx.clone();
                thread::spawn(move || handle(stream, tx2));
            }
            Err(e) => eprintln!("accept error: {e}"),
        }
    }
    Ok(())
}

fn handle(stream: TcpStream, tx: Sender<NetEvent>) {
    let peer = stream
        .peer_addr()
        .map(|a| a.to_string())
        .unwrap_or_else(|_| "?".to_string());
    let _ = tx.send(NetEvent::Connected(peer.clone()));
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
    let _ = tx.send(NetEvent::Disconnected(peer));
}
