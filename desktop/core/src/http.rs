//! Just enough HTTP to ask the app's own engine on 127.0.0.1 a question: one request per connection, no TLS, no
//! redirects. A client library would bring dozens of crates for this.

use crate::engine::Ready;
use std::fs::File;
use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, TcpStream};
use std::path::Path;
use std::time::Duration;

const MAX_ANSWER: u64 = 16 * 1024 * 1024;

#[derive(Debug, PartialEq, Eq)]
pub struct Answer {
    pub status: u16,
    /// Its `Content-Type`, empty when it says none.
    pub kind: String,
    pub body: String,
}

pub fn get(ready: &Ready, path: &str, timeout: Duration) -> io::Result<Answer> {
    let mut stream = connect(ready, timeout)?;
    write!(stream, "GET {path} HTTP/1.1\r\n{}\r\n", head(ready))?;
    read_answer(stream)
}

/// `POST` a small JSON body.
pub fn post(ready: &Ready, path: &str, json: &str, timeout: Duration) -> io::Result<Answer> {
    let mut stream = connect(ready, timeout)?;
    write!(
        stream,
        "POST {path} HTTP/1.1\r\n{}Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{json}",
        head(ready),
        json.len()
    )?;
    read_answer(stream)
}

/// `PUT` a file, the way the studio's upload does (`/api/takes/{take}/upload/{name}`).
pub fn put_file(ready: &Ready, path: &str, file: &Path) -> io::Result<Answer> {
    let mut source = File::open(file)?;
    let length = source.metadata()?.len();
    let mut stream = connect(ready, Duration::from_secs(120))?;
    write!(
        stream,
        "PUT {path} HTTP/1.1\r\n{}Content-Type: application/octet-stream\r\nContent-Length: {length}\r\n\r\n",
        head(ready)
    )?;
    // A refusal (the file exists, the disk is full) can close the connection before the whole file is sent; the answer
    // says more than the broken pipe does.
    let sent = io::copy(&mut (&mut source).take(length), &mut stream);
    match (read_answer(stream), sent) {
        (Ok(answer), _) => Ok(answer),
        (Err(_), Err(e)) | (Err(e), Ok(_)) => Err(e),
    }
}

fn connect(ready: &Ready, timeout: Duration) -> io::Result<TcpStream> {
    let stream = TcpStream::connect_timeout(&(Ipv4Addr::LOCALHOST, ready.port).into(), timeout)?;
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(timeout))?;
    Ok(stream)
}

fn head(ready: &Ready) -> String {
    format!(
        "Host: {}:{}\r\nAuthorization: Bearer {}\r\nAccept: application/json, text/html\r\nConnection: close\r\n",
        ready.host, ready.port, ready.token
    )
}

fn read_answer(stream: TcpStream) -> io::Result<Answer> {
    let mut bytes = Vec::new();
    stream.take(MAX_ANSWER).read_to_end(&mut bytes)?;
    parse(&bytes).ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "not an HTTP answer"))
}

fn parse(bytes: &[u8]) -> Option<Answer> {
    let split = bytes.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = std::str::from_utf8(&bytes[..split]).ok()?;
    let mut lines = head.split("\r\n");
    let status = lines.next()?.split(' ').nth(1)?.parse().ok()?;
    let (mut chunked, mut kind) = (false, String::new());
    for (name, value) in lines.filter_map(|l| l.split_once(':')) {
        match name.to_ascii_lowercase().as_str() {
            "transfer-encoding" => chunked = value.to_ascii_lowercase().contains("chunked"),
            "content-type" => kind = value.trim().into(),
            _ => {}
        }
    }
    let body = &bytes[split + 4..];
    let body = if chunked {
        unchunk(body)?
    } else {
        body.to_vec()
    };
    Some(Answer {
        status,
        kind,
        body: String::from_utf8_lossy(&body).into_owned(),
    })
}

fn unchunk(mut rest: &[u8]) -> Option<Vec<u8>> {
    let mut whole = Vec::new();
    loop {
        let end = rest.windows(2).position(|w| w == b"\r\n")?;
        let size = std::str::from_utf8(&rest[..end])
            .ok()?
            .split(';')
            .next()?
            .trim();
        let size = usize::from_str_radix(size, 16).ok()?;
        rest = &rest[end + 2..];
        if size == 0 {
            return Some(whole);
        }
        whole.extend_from_slice(rest.get(..size)?);
        rest = rest.get(size + 2..)?;
    }
}

/// `name` as one path segment of a URL.
pub fn segment(name: &str) -> String {
    let mut out = String::new();
    for byte in name.bytes() {
        match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(byte as char)
            }
            _ => out.push_str(&format!("%{byte:02X}")),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::tests::folder;
    use std::net::TcpListener;
    use std::thread;

    /// A server for one request: gives back what it was sent.
    fn answering(
        answer: &'static str,
        until: &'static [u8],
    ) -> (Ready, thread::JoinHandle<String>) {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut got = Vec::new();
            let mut buffer = [0; 1024];
            while !got.ends_with(until) {
                match stream.read(&mut buffer).unwrap() {
                    0 => break,
                    n => got.extend_from_slice(&buffer[..n]),
                }
            }
            stream.write_all(answer.as_bytes()).unwrap();
            String::from_utf8(got).unwrap()
        });
        let ready = Ready {
            host: "127.0.0.1".into(),
            port,
            token: "secret".into(),
            api: Some(1),
            version: None,
        };
        (ready, server)
    }

    #[test]
    fn a_question_carries_the_token_and_the_right_host() {
        let (ready, server) = answering(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\ncontent-length: 2\r\n\r\n{}",
            b"\r\n\r\n",
        );
        let answer = get(&ready, "/api/runs", Duration::from_secs(5)).unwrap();
        assert_eq!(
            answer,
            Answer {
                status: 200,
                kind: "application/json".into(),
                body: "{}".into()
            }
        );
        let sent = server.join().unwrap();
        assert!(sent.starts_with("GET /api/runs HTTP/1.1\r\n"));
        assert!(sent.contains(&format!("Host: 127.0.0.1:{}\r\n", ready.port)));
        assert!(sent.contains("Authorization: Bearer secret\r\n"));
    }

    #[test]
    fn a_change_is_sent_as_json() {
        let (ready, server) = answering("HTTP/1.1 200 OK\r\n\r\n{}", br#"{"on": true}"#);
        let answer = post(
            &ready,
            "/api/sharing",
            r#"{"on": true}"#,
            Duration::from_secs(5),
        );
        assert_eq!(answer.unwrap().status, 200);
        let sent = server.join().unwrap();
        assert!(sent.starts_with("POST /api/sharing HTTP/1.1\r\n"));
        assert!(sent.contains("Content-Type: application/json\r\nContent-Length: 12\r\n\r\n"));
    }

    #[test]
    fn a_file_is_sent_with_its_length() {
        let file = folder("put").join("a b.mp4");
        std::fs::write(&file, "footage").unwrap();
        let (ready, server) = answering("HTTP/1.1 201 Created\r\n\r\n", b"footage");
        let path = format!("/api/takes/t/upload/{}", segment("a b.mp4"));
        assert_eq!(put_file(&ready, &path, &file).unwrap().status, 201);
        let sent = server.join().unwrap();
        assert!(sent.starts_with("PUT /api/takes/t/upload/a%20b.mp4 HTTP/1.1\r\n"));
        assert!(sent.contains("Content-Length: 7\r\n"));
    }

    #[test]
    fn chunked_answers_are_joined() {
        let answer = parse(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n").unwrap();
        assert_eq!(answer.body, "abcde");
        assert!(parse(b"nonsense").is_none());
    }

    #[test]
    fn names_become_one_segment() {
        assert_eq!(segment("../x/ä.mp4"), "..%2Fx%2F%C3%A4.mp4");
    }
}
