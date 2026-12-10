//! Minimal local web server for the dashboard (std only).
//!   GET /           the nine-chart dashboard
//!   GET /api/board  the latest board as JSON
//! Bound to localhost by default: open it from the EC2 desktop's browser.

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};
use std::thread;

pub const DASHBOARD_HTML: &str = include_str!("dashboard.html");

pub fn serve_http(addr: &str, board: Arc<Mutex<String>>) -> std::io::Result<()> {
    let listener = TcpListener::bind(addr)?;
    for conn in listener.incoming() {
        if let Ok(stream) = conn {
            let b = Arc::clone(&board);
            thread::spawn(move || handle(stream, b));
        }
    }
    Ok(())
}

fn handle(mut stream: TcpStream, board: Arc<Mutex<String>>) {
    let mut buf = [0u8; 4096];
    let n = match stream.read(&mut buf) {
        Ok(n) if n > 0 => n,
        _ => return,
    };
    let req = String::from_utf8_lossy(&buf[..n]).to_string();
    let path = req.split_whitespace().nth(1).unwrap_or("/");
    let path = path.split('?').next().unwrap_or("/");
    let (status, ctype, body) = match path {
        "/" | "/index.html" => ("200 OK", "text/html; charset=utf-8", DASHBOARD_HTML.to_string()),
        "/api/board" => {
            let json = board.lock().map(|g| g.clone()).unwrap_or_else(|_| "{}".to_string());
            ("200 OK", "application/json", json)
        }
        _ => ("404 Not Found", "text/plain", "not found".to_string()),
    };
    let head = format!(
        "HTTP/1.1 {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n",
        status,
        ctype,
        body.len()
    );
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(body.as_bytes());
}
