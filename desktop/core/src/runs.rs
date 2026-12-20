//! Noticing that a run ended, from `GET /api/runs`, to show a notification.

use serde::Deserialize;
use std::collections::HashMap;

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct Run {
    pub run_id: String,
    pub state: String,
    pub take: String,
    pub profile: String,
}

impl Run {
    pub fn is_live(&self) -> bool {
        matches!(self.state.as_str(), "running" | "paused")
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
    fn the_engines_listing_is_read() {
        let body = r#"{"rushes_json": 1, "command": "runs", "ok": true, "data": [{"run_id": "a", "state": "running", "take": "t", "profile": "p", "pid": 4, "envelope": null}], "error": null, "warnings": []}"#;
        assert!(parse(body).unwrap()[0].is_live());
        assert!(parse("<html>").is_none());
    }
}
