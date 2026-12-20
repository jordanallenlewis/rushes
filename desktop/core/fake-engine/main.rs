//! A stand-in for `rushes serve --supervised`, for tests/supervision.rs. FAKE_ENGINE says how it behaves; FAKE_ENGINE_LOG
//! names a file that gets a line when it ends because its stdin closed.

use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, TcpListener};
use std::time::Duration;
use std::{env, fs, process, thread};

const TOKEN: &str = "fake-token-fake-token-fake-token-fake-token";

fn ready(port: u16, api: u32) {
    println!(
        r#"{{"url": "http://127.0.0.1:{port}/?t={TOKEN}", "token": "{TOKEN}", "port": {port}, "host": "127.0.0.1", "api": {api}, "api_min": 1, "version": "9.9.9"}}"#
    );
    io::stdout().flush().unwrap();
}

fn until_stdin_closes() {
    let _ = io::stdin().read_to_end(&mut Vec::new());
    if let Ok(log) = env::var("FAKE_ENGINE_LOG") {
        fs::write(log, "stopped by stdin").unwrap();
    }
}

fn main() {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
    let port = listener.local_addr().unwrap().port();
    eprintln!("fake engine on {port}");
    match env::var("FAKE_ENGINE").unwrap_or_default().as_str() {
        "silent" => until_stdin_closes(),
        "dies" => process::exit(3),
        "newer" => {
            ready(port, 99);
            until_stdin_closes();
        }
        "refuses" => {
            println!(
                "{{\n \"rushes_json\": 1,\n \"ok\": false,\n \"data\": {{}},\n \"error\": {{\"kind\": \"missing_tool\", \"message\": \"needs the serve extra\", \"fix\": \"install it\"}}\n}}"
            );
            process::exit(127);
        }
        "deaf" => {
            // does not stop when asked to
            ready(port, 1);
            thread::sleep(Duration::from_secs(60));
        }
        "crashes" => {
            ready(port, 1);
            thread::sleep(Duration::from_millis(200));
            process::exit(9);
        }
        _ => {
            ready(port, 1);
            // far more than a pipe holds: the app has to keep reading
            for _ in 0..4000 {
                println!("{}", "x".repeat(100));
            }
            until_stdin_closes();
        }
    }
}
