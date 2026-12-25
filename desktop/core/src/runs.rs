//! Noticing that a run ended or needs an answer, from `GET /api/runs`, to show a notification.

use serde::Deserialize;
use std::collections::HashMap;

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Run {
    pub run_id: String,
    pub state: String,
    pub take: String,
    pub profile: String,
    /// Seconds until it ends, when the engine can tell.
    #[serde(default)]
    pub left_s: Option<f64>,
    /// Its result, once it ended.
    #[serde(default)]
    pub envelope: Option<Envelope>,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
pub struct Envelope {
    #[serde(default)]
    pub error: Option<Problem>,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
pub struct Problem {
    #[serde(default)]
    pub kind: String,
}

impl Run {
    pub fn is_live(&self) -> bool {
        matches!(self.state.as_str(), "running" | "paused")
    }

    /// It ended because a person has to look first: at the storyboard, or at what they sign off. Engines from before
    /// the `waiting` state said a sign-off with the kind of the error.
    fn needs_answer(&self) -> bool {
        if self.state == "waiting" {
            return true;
        }
        let problem = self.envelope.as_ref().and_then(|e| e.error.as_ref());
        self.state == "failed" && problem.is_some_and(|p| p.kind == "signoff")
    }
}

#[derive(Deserialize)]
struct Listing {
    data: Vec<Run>,
}

/// The runs in an answer of `/api/runs`, or `None` when it is not one.
pub fn parse(body: &str) -> Option<Vec<Run>> {
    serde_json::from_str::<Listing>(body).ok().map(|l| l.data)
}

#[derive(Deserialize)]
struct Sharing {
    data: Shared,
}

/// What `/api/sharing` says about sharing this computer.
#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
pub struct Shared {
    pub on: bool,
    /// Jobs of other computers that run here now.
    #[serde(default)]
    pub jobs: usize,
    /// Why it could not be switched on.
    #[serde(default)]
    pub error: Option<String>,
    /// It was on when Rushes closed and cannot start yet: the engine keeps trying.
    #[serde(default)]
    pub waiting: bool,
    #[serde(default)]
    pub firewall: Option<Firewall>,
}

/// What this device's firewall does with other devices: only the part the app acts on.
#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
pub struct Firewall {
    /// `ask` and `blocked` keep sharing off until the person did something; nothing yet is null.
    #[serde(default)]
    pub state: Option<String>,
}

impl Shared {
    /// Where the owner's switch stands.
    pub fn wanted(&self) -> bool {
        self.on || self.waiting
    }

    /// Sharing stays off until the person has read about the firewall, which the studio's Hardware page explains.
    pub fn firewall_asks(&self) -> bool {
        let state = self.firewall.as_ref().and_then(|f| f.state.as_deref());
        !self.on && matches!(state, Some("ask" | "blocked"))
    }
}

/// An answer of `/api/sharing`, or `None` when it is not one.
pub fn sharing(body: &str) -> Option<Shared> {
    serde_json::from_str::<Sharing>(body).ok().map(|s| s.data)
}

/// What a notification says.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Notice {
    pub title: String,
    pub body: String,
}

/// Compares each listing with the one before.
#[derive(Debug, Default)]
pub struct Watcher {
    live: Option<HashMap<String, bool>>,
}

impl Watcher {
    /// The notices for runs that ended since the last listing. A run the user stopped says nothing, and neither does
    /// one that had already ended when the watching began.
    pub fn update(&mut self, runs: &[Run]) -> Vec<Notice> {
        let now: HashMap<String, bool> = runs
            .iter()
            .map(|r| (r.run_id.clone(), r.is_live()))
            .collect();
        let Some(before) = self.live.replace(now) else {
            return Vec::new();
        };
        runs.iter()
            // live before, or so short that it was never seen live
            .filter(|r| !r.is_live() && before.get(&r.run_id).copied().unwrap_or(true))
            .filter_map(notice)
            .collect()
    }
}

fn notice(run: &Run) -> Option<Notice> {
    let title = match run.state.as_str() {
        "done" => "Run finished",
        _ if run.needs_answer() => "Run needs your answer",
        "failed" => "Run stopped with a problem",
        _ => return None,
    };
    Some(Notice {
        title: title.into(),
        body: format!("{} ({})", run.take, run.profile),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(id: &str, state: &str) -> Run {
        Run {
            run_id: id.into(),
            state: state.into(),
            take: "Team demo".into(),
            profile: "talking-head".into(),
            left_s: None,
            envelope: None,
        }
    }

    #[test]
    fn a_finished_run_is_told_once() {
        let mut watcher = Watcher::default();
        assert!(watcher.update(&[run("a", "running")]).is_empty());
        let told = watcher.update(&[run("a", "done")]);
        assert_eq!(told.len(), 1);
        assert_eq!(told[0].title, "Run finished");
        assert_eq!(told[0].body, "Team demo (talking-head)");
        assert!(watcher.update(&[run("a", "done")]).is_empty());
    }

    #[test]
    fn old_and_stopped_runs_say_nothing() {
        let mut watcher = Watcher::default();
        assert!(watcher.update(&[run("old", "done")]).is_empty());
        assert!(watcher
            .update(&[run("old", "done"), run("b", "paused")])
            .is_empty());
        assert!(watcher
            .update(&[run("old", "done"), run("b", "cancelled")])
            .is_empty());
    }

    #[test]
    fn a_run_that_failed_between_two_looks_is_told() {
        let mut watcher = Watcher::default();
        watcher.update(&[]);
        let told = watcher.update(&[run("quick", "failed")]);
        assert_eq!(told[0].title, "Run stopped with a problem");
    }

    #[test]
    fn a_run_that_waits_for_a_sign_off_asks_for_it() {
        let mut watcher = Watcher::default();
        watcher.update(&[run("a", "running")]);
        let mut held = run("a", "failed");
        held.envelope = serde_json::from_str(r#"{"ok": false, "error": {"kind": "signoff"}}"#).ok();
        assert_eq!(watcher.update(&[held])[0].title, "Run needs your answer");
    }

    #[test]
    fn a_run_that_waits_for_the_storyboard_asks_for_it() {
        let mut watcher = Watcher::default();
        watcher.update(&[run("a", "running")]);
        let told = watcher.update(&[run("a", "waiting")]);
        assert_eq!(told[0].title, "Run needs your answer");
        assert!(watcher.update(&[run("a", "waiting")]).is_empty());
    }

    #[test]
    fn the_sharing_state_is_read() {
        let got = sharing(r#"{"data": {"on": true, "jobs": 2, "error": null, "pairs": []}}"#);
        let want = Shared {
            on: true,
            jobs: 2,
            error: None,
            waiting: false,
            firewall: None,
        };
        assert_eq!(got, Some(want));
        let waits =
            sharing(r#"{"data": {"on": false, "waiting": true, "error": "no address"}}"#).unwrap();
        assert!(waits.wanted() && !waits.on);
        assert_eq!(sharing(r#"{"data": {"on": true}}"#).unwrap().jobs, 0); // an engine from before
        assert_eq!(sharing(r#"{"data": null}"#), None);
        for (state, on, asks) in [
            (r#""ask""#, false, true),
            (r#""blocked""#, false, true),
            (r#""check""#, true, false),
            (r#""ask""#, true, false),
            ("null", false, false),
        ] {
            let body = format!(
                r#"{{"data": {{"on": {on}, "firewall": {{"state": {state}, "text": "x", "steps": []}}}}}}"#
            );
            assert_eq!(sharing(&body).unwrap().firewall_asks(), asks, "{body}");
        }
    }

    #[test]
    fn the_engines_listing_is_read() {
        let body = r#"{"rushes_json": 1, "command": "runs", "ok": true, "data": [{"run_id": "a", "state": "running", "take": "t", "profile": "p", "pid": 4, "envelope": null}], "error": null, "warnings": []}"#;
        let runs = parse(body).unwrap();
        assert!(runs[0].is_live() && runs[0].left_s.is_none());
        let body = body.replace(r#""pid": 4"#, r#""left_s": 720.5"#);
        assert_eq!(parse(&body).unwrap()[0].left_s, Some(720.5));
        assert!(parse("<html>").is_none());
    }
}
