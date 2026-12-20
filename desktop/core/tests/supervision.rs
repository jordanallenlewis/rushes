//! The engine is started, watched and stopped as a real process (the stand-in in ../fake-engine).

use rushes_desktop_core::compat::Old;
use rushes_desktop_core::engine::{Engine, Invocation, StartError};
use std::fs::{self, File};
use std::path::PathBuf;
use std::thread;
use std::time::{Duration, Instant};

const SOON: Duration = Duration::from_secs(20);

struct Setup {
    folder: PathBuf,
    invocation: Invocation,
}

fn setup(behaviour: &str) -> Setup {
    let folder = std::env::temp_dir().join(format!(
        "rushes-supervision-{}-{behaviour}",
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&folder);
    fs::create_dir_all(&folder).unwrap();
    let invocation = Invocation::new(env!("CARGO_BIN_EXE_fake-engine"))
        .env("FAKE_ENGINE", behaviour)
        .env("FAKE_ENGINE_LOG", folder.join("ended"));
    Setup { folder, invocation }
}

impl Setup {
    fn start(&self, timeout: Duration) -> Result<Engine, StartError> {
        Engine::start(
            &self.invocation,
            File::create(self.folder.join("log")).unwrap(),
            timeout,
        )
    }
    fn ended_by_stdin(&self) -> bool {
        self.folder.join("ended").exists()
    }
}

#[test]
fn it_starts_on_a_port_of_its_own_and_stops_when_asked() {
    let s = setup("works");
    let mut engine = s.start(SOON).unwrap();
    assert!(engine.ready.port > 0);
    assert_eq!(engine.ready.version.as_deref(), Some("9.9.9"));
    assert!(engine.ended().is_none());
    assert!(engine.stop(SOON), "it was killed");
    assert!(s.ended_by_stdin());
    assert!(fs::read_to_string(s.folder.join("log"))
        .unwrap()
        .contains("fake engine on"));
}

#[test]
fn two_engines_do_not_meet() {
    let s = setup("pair");
    let (a, b) = (s.start(SOON).unwrap(), s.start(SOON).unwrap());
    assert_ne!(a.ready.port, b.ready.port);
}

#[test]
fn dropping_it_stops_it() {
    let s = setup("dropped");
    drop(s.start(SOON).unwrap());
    assert!(s.ended_by_stdin());
}

#[test]
fn one_that_does_not_listen_is_killed() {
    let s = setup("deaf");
    let mut engine = s.start(SOON).unwrap();
    let began = Instant::now();
    assert!(!engine.stop(Duration::from_millis(300)));
    assert!(began.elapsed() < Duration::from_secs(10));
    assert!(engine.ended().is_some());
}

#[test]
fn a_crash_is_noticed() {
    let s = setup("crashes");
    let mut engine = s.start(SOON).unwrap();
    let end = Instant::now() + SOON;
    while engine.ended().is_none() && Instant::now() < end {
        thread::sleep(Duration::from_millis(20));
    }
    assert_eq!(engine.ended().and_then(|status| status.code()), Some(9));
}

#[test]
fn every_failed_start_says_why() {
    assert_eq!(
        setup("dies").start(SOON).unwrap_err(),
        StartError::Exited(Some(3))
    );
    assert_eq!(
        setup("silent")
            .start(Duration::from_millis(500))
            .unwrap_err(),
        StartError::Timeout
    );
    assert_eq!(
        setup("newer").start(SOON).unwrap_err(),
        StartError::Incompatible {
            old: Old::App,
            version: "9.9.9".into()
        }
    );
    let refused = setup("refuses").start(SOON).unwrap_err();
    assert_eq!(refused.to_string(), "needs the serve extra\ninstall it");
    let missing = Engine::start(
        &Invocation::new("/nowhere/rushes"),
        File::create(setup("missing").folder.join("log")).unwrap(),
        SOON,
    );
    assert!(matches!(missing.unwrap_err(), StartError::Spawn(_)));
}
