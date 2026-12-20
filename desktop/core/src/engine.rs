//! Starting, watching and stopping `rushes serve`.
//!
//! The engine picks a free port and makes the token itself, and says both in one JSON line on its stdout, so neither
//! ever appears in a command line or a log. The app holds the engine's stdin: closing it is the stop signal on every
//! platform, and the system closes it when the app crashes, so no engine is left behind.

use crate::compat::{self, Old};
use serde::Deserialize;
use std::ffi::OsString;
use std::fmt;
use std::fs::File;
use std::io::{self, BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, ExitStatus, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::thread;
use std::time::{Duration, Instant};

/// How long a first start may take: Python compiles its files then, and a virus scanner may read each one.
pub const START_TIMEOUT: Duration = Duration::from_secs(120);
/// How long the engine gets to cancel its runs and close before it is killed.
pub const STOP_GRACE: Duration = Duration::from_secs(8);
/// More than any ready line or error envelope; what comes after is not kept.
const MAX_OUTPUT: usize = 256 * 1024;

/// A program with its arguments and environment changes, so tests can look at it and the app can log it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Invocation {
    pub program: PathBuf,
    pub args: Vec<OsString>,
    pub env: Vec<(OsString, OsString)>,
    pub env_remove: Vec<OsString>,
}

impl Invocation {
    pub fn new(program: impl Into<PathBuf>) -> Self {
        Invocation {
            program: program.into(),
            args: Vec::new(),
            env: Vec::new(),
            env_remove: Vec::new(),
        }
    }

    pub fn arg(mut self, arg: impl Into<OsString>) -> Self {
        self.args.push(arg.into());
        self
    }

    pub fn args<I, A>(mut self, args: I) -> Self
    where
        I: IntoIterator<Item = A>,
        A: Into<OsString>,
    {
        self.args.extend(args.into_iter().map(Into::into));
        self
    }

    pub fn env(mut self, key: impl Into<OsString>, value: impl Into<OsString>) -> Self {
        self.env.push((key.into(), value.into()));
        self
    }

    pub fn command(&self) -> Command {
        let mut c = Command::new(&self.program);
        c.args(&self.args);
        for key in &self.env_remove {
            c.env_remove(key);
        }
        for (key, value) in &self.env {
            c.env(key, value);
        }
        hide_console(&mut c);
        c
    }
}

#[cfg(windows)]
fn hide_console(c: &mut Command) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    c.creation_flags(CREATE_NO_WINDOW);
}

#[cfg(not(windows))]
fn hide_console(_: &mut Command) {}

/// How an engine is called: the `rushes` program, or a Python that has the package.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Launcher {
    Program(PathBuf),
    Python(PathBuf),
}

impl Launcher {
    pub fn invocation(&self) -> Invocation {
        match self {
            Launcher::Program(p) => Invocation::new(p),
            // -P: the folder the app runs in is not searched for modules
            Launcher::Python(p) => Invocation::new(p).args(["-P", "-m", "rushes"]),
        }
    }

    /// `rushes serve` for `root`. No `--ui`: the engine serves the studio it was built with, never a copy of the app's.
    pub fn serve(&self, root: &Path) -> Invocation {
        self.invocation()
            .arg("serve")
            .arg("--root")
            .arg(root)
            .arg("--supervised")
            .arg(compat::API.to_string())
            .arg("--json")
    }
}

/// The engine's ready line.
#[derive(Clone, Deserialize, PartialEq, Eq)]
pub struct Ready {
    pub host: String,
    pub port: u16,
    pub token: String,
    #[serde(default)]
    pub api: Option<u32>,
    #[serde(default)]
    pub version: Option<String>,
}

impl fmt::Debug for Ready {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        // no token: this may end up in a log
        write!(
            f,
            "Ready {{ {}:{}, api: {:?}, version: {:?} }}",
            self.host, self.port, self.api, self.version
        )
    }
}

impl Ready {
    fn checked(self) -> Result<Ready, StartError> {
        let safe = |c: char| c.is_ascii_alphanumeric() || c == '-' || c == '_';
        if self.host != "127.0.0.1" || self.port == 0 {
            return Err(StartError::Output(format!(
                "the engine listens on {}:{}, not on this computer only",
                self.host, self.port
            )));
        }
        if self.token.len() < 32 || !self.token.chars().all(safe) {
            return Err(StartError::Output("the engine gave no usable token".into()));
        }
        if let Err(old) = compat::check(self.api) {
            let version = self.version.clone().unwrap_or_default();
            return Err(StartError::Incompatible { old, version });
        }
        Ok(self)
    }

    pub fn origin(&self) -> String {
        format!("http://{}:{}", self.host, self.port)
    }

    /// The studio's address. The engine swaps the token for a cookie and redirects to the same page without it.
    /// `route` is the part after `#`.
    pub fn studio_url(&self, route: Option<&str>) -> String {
        let hash = route.map(|r| format!("#{r}")).unwrap_or_default();
        format!("{}/?t={}{}", self.origin(), self.token, hash)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum StartError {
    /// The program could not be run at all.
    Spawn(String),
    /// App and engine do not speak the same API; `old` has to be updated.
    Incompatible {
        old: Old,
        version: String,
    },
    /// The engine said why it did not start (an error envelope).
    Refused {
        kind: String,
        message: String,
        fix: String,
    },
    /// It ended without a word.
    Exited(Option<i32>),
    /// It said something else than it should.
    Output(String),
    Timeout,
}

impl fmt::Display for StartError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            StartError::Spawn(e) => write!(f, "The engine could not be run: {e}"),
            StartError::Incompatible { old, version } => {
                write!(f, "The {old} is too old for the other half")?;
                if version.is_empty() {
                    Ok(())
                } else {
                    write!(f, " (engine {version})")
                }
            }
            StartError::Refused { message, fix, .. } if fix.is_empty() => write!(f, "{message}"),
            StartError::Refused { message, fix, .. } => write!(f, "{message}\n{fix}"),
            StartError::Exited(Some(code)) => {
                write!(f, "The engine stopped at once (exit code {code})")
            }
            StartError::Exited(None) => write!(f, "The engine stopped at once"),
            StartError::Output(e) => write!(f, "Unexpected answer: {e}"),
            StartError::Timeout => write!(
                f,
                "The engine did not answer within {} seconds",
                START_TIMEOUT.as_secs()
            ),
        }
    }
}

#[derive(Deserialize)]
struct Envelope {
    #[serde(default)]
    data: EnvelopeData,
    error: EnvelopeError,
}

#[derive(Default, Deserialize)]
struct EnvelopeData {
    #[serde(default)]
    update: Option<String>,
    #[serde(default)]
    version: Option<String>,
}

#[derive(Deserialize)]
struct EnvelopeError {
    kind: String,
    message: String,
    #[serde(default)]
    fix: String,
}

/// What the engine has printed so far: `None` while it is not a whole JSON object yet. The ready line and a version
/// refusal are one line; any other error envelope spans several.
pub fn read_answer(text: &str) -> Option<Result<Ready, StartError>> {
    let value: serde_json::Value = serde_json::from_str(text.trim()).ok()?;
    if value.get("rushes_json").is_none() {
        return Some(match serde_json::from_value::<Ready>(value) {
            Ok(ready) => ready.checked(),
            Err(e) => Err(StartError::Output(e.to_string())),
        });
    }
    let envelope: Envelope = match serde_json::from_value(value) {
        Ok(e) => e,
        Err(e) => return Some(Err(StartError::Output(e.to_string()))),
    };
    let version = envelope.data.version.unwrap_or_default();
    let old = match envelope.data.update.as_deref() {
        Some("app") => Some(Old::App),
        Some("engine") => Some(Old::Engine),
        // an engine from before --supervised existed calls it an unknown argument
        _ if envelope.error.kind == "usage" && envelope.error.message.contains("--supervised") => {
            Some(Old::Engine)
        }
        _ => None,
    };
    Some(Err(match old {
        Some(old) => StartError::Incompatible { old, version },
        None => StartError::Refused {
            kind: envelope.error.kind,
            message: envelope.error.message,
            fix: envelope.error.fix,
        },
    }))
}

/// A running engine. Dropping it stops it.
#[derive(Debug)]
pub struct Engine {
    child: Child,
    stdin: Option<ChildStdin>,
    pub ready: Ready,
}

impl Engine {
    /// Start the engine and wait for its ready line. Its stderr goes to `log`.
    pub fn start(
        invocation: &Invocation,
        log: File,
        timeout: Duration,
    ) -> Result<Engine, StartError> {
        let mut child = invocation
            .command()
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::from(log))
            .spawn()
            .map_err(|e| StartError::Spawn(format!("{}: {e}", invocation.program.display())))?;
        let stdin = child.stdin.take();
        let stdout = child.stdout.take().expect("stdout is piped");
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            let mut text = String::new();
            let mut line = Vec::new();
            while text.len() < MAX_OUTPUT {
                line.clear();
                match reader.read_until(b'\n', &mut line) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => text.push_str(&String::from_utf8_lossy(&line)),
                }
                if let Some(answer) = read_answer(&text) {
                    let _ = tx.send(answer);
                    break;
                }
            }
            drop(tx);
            // keep reading: an engine that prints more must not block on a full pipe
            let _ = io::copy(&mut reader, &mut io::sink());
        });
        let answer = match rx.recv_timeout(timeout) {
            Ok(answer) => answer,
            Err(RecvTimeoutError::Timeout) => Err(StartError::Timeout),
            Err(RecvTimeoutError::Disconnected) => {
                let status = wait(&mut child, Duration::from_secs(5));
                Err(StartError::Exited(status.and_then(|s| s.code())))
            }
        };
        match answer {
            Ok(ready) => Ok(Engine {
                child,
                stdin,
                ready,
            }),
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                Err(e)
            }
        }
    }

    pub fn pid(&self) -> u32 {
        self.child.id()
    }

    /// Its exit status once it has ended by itself.
    pub fn ended(&mut self) -> Option<ExitStatus> {
        self.child.try_wait().ok().flatten()
    }

    /// Close its stdin, wait for it to cancel its runs and end, and kill it if it does not. True when it ended itself.
    pub fn stop(&mut self, grace: Duration) -> bool {
        self.stdin.take();
        if wait(&mut self.child, grace).is_some() {
            return true;
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        false
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.stop(STOP_GRACE);
    }
}

fn wait(child: &mut Child, at_most: Duration) -> Option<ExitStatus> {
    let end = Instant::now() + at_most;
    loop {
        if let Ok(Some(status)) = child.try_wait() {
            return Some(status);
        }
        if Instant::now() >= end {
            return None;
        }
        thread::sleep(Duration::from_millis(20));
    }
}

/// Run a program to its end and give its stdout, for short questions like `rushes --version`.
pub fn output(invocation: &Invocation, timeout: Duration) -> Option<String> {
    let mut child = invocation
        .command()
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let mut stdout = child.stdout.take()?;
    let reader = thread::spawn(move || {
        let mut text = Vec::new();
        let _ = stdout.read_to_end(&mut text);
        text
    });
    match wait(&mut child, timeout) {
        Some(status) if status.success() => {
            Some(String::from_utf8_lossy(&reader.join().ok()?).into_owned())
        }
        Some(_) => None,
        None => {
            let _ = child.kill();
            let _ = child.wait();
            None
        }
    }
}

/// The version `rushes --version` prints (`rushes 0.3.1`).
pub fn version_of(launcher: &Launcher, env: &[(OsString, OsString)]) -> Option<String> {
    let mut invocation = launcher.invocation().arg("--version");
    invocation.env.extend_from_slice(env);
    let text = output(&invocation, Duration::from_secs(30))?;
    text.trim().strip_prefix("rushes ").map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    const TOKEN: &str = "abcdefghijklmnopqrstuvwxyz0123456789-_ABCDE";

    fn ready_line(api: u32) -> String {
        format!(
            r#"{{"url": "http://127.0.0.1:4181/?t={TOKEN}", "token": "{TOKEN}", "port": 4181, "host": "127.0.0.1", "root": "/r", "pid": 1, "lan": false, "api": {api}, "api_min": 1, "version": "0.3.1"}}"#
        )
    }

    #[test]
    fn the_ready_line_gives_the_studio_address() {
        let ready = read_answer(&ready_line(1)).unwrap().unwrap();
        assert_eq!(ready.origin(), "http://127.0.0.1:4181");
        assert_eq!(
            ready.studio_url(None),
            format!("http://127.0.0.1:4181/?t={TOKEN}")
        );
        assert_eq!(
            ready.studio_url(Some("/new")),
            format!("http://127.0.0.1:4181/?t={TOKEN}#/new")
        );
        assert!(!format!("{ready:?}").contains(TOKEN));
    }

    #[test]
    fn a_newer_engine_asks_for_a_newer_app() {
        let answer = read_answer(&ready_line(99)).unwrap();
        assert_eq!(
            answer,
            Err(StartError::Incompatible {
                old: Old::App,
                version: "0.3.1".into()
            })
        );
    }

    #[test]
    fn an_engine_without_an_api_version_is_too_old() {
        let line = format!(r#"{{"token": "{TOKEN}", "port": 4181, "host": "127.0.0.1"}}"#);
        assert!(matches!(
            read_answer(&line).unwrap(),
            Err(StartError::Incompatible {
                old: Old::Engine,
                ..
            })
        ));
    }

    #[test]
    fn an_engine_open_to_the_network_is_refused() {
        let line = ready_line(1).replace("\"host\": \"127.0.0.1\"", "\"host\": \"192.168.1.4\"");
        assert!(matches!(
            read_answer(&line).unwrap(),
            Err(StartError::Output(_))
        ));
    }

    #[test]
    fn a_weak_token_is_refused() {
        let line = ready_line(1).replace(TOKEN, "short");
        assert!(matches!(
            read_answer(&line).unwrap(),
            Err(StartError::Output(_))
        ));
    }

    #[test]
    fn refusals_name_the_old_side() {
        let envelope = |data: &str, message: &str| {
            format!(
                r#"{{"rushes_json": 1, "command": "serve", "ok": false, "data": {data}, "error": {{"kind": "usage", "message": "{message}", "stage": null, "file": null, "fix": "do this"}}, "warnings": []}}"#
            )
        };
        let by_engine = read_answer(&envelope(
            r#"{"update": "app", "api": 3, "version": "0.9.0"}"#,
            "m",
        ))
        .unwrap();
        assert_eq!(
            by_engine,
            Err(StartError::Incompatible {
                old: Old::App,
                version: "0.9.0".into()
            })
        );
        let before_supervised =
            read_answer(&envelope("{}", "unrecognized arguments: --supervised 1")).unwrap();
        assert!(matches!(
            before_supervised,
            Err(StartError::Incompatible {
                old: Old::Engine,
                ..
            })
        ));
        let other = read_answer(&envelope("{}", "--root x is not a folder"))
            .unwrap()
            .unwrap_err();
        assert_eq!(other.to_string(), "--root x is not a folder\ndo this");
    }

    #[test]
    fn half_an_envelope_is_not_an_answer_yet() {
        assert!(read_answer("{\n \"rushes_json\": 1,\n").is_none());
        assert!(read_answer("").is_none());
    }

    #[test]
    fn the_engine_is_asked_for_nothing_but_its_own_studio() {
        let inv = Launcher::Python("py".into()).serve(Path::new("/takes"));
        let args: Vec<_> = inv
            .args
            .iter()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        assert_eq!(
            args,
            [
                "-P",
                "-m",
                "rushes",
                "serve",
                "--root",
                "/takes",
                "--supervised",
                "1",
                "--json"
            ]
        );
    }
}
