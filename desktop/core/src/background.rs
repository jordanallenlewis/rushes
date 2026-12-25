//! Running in the background: what closing the window and Quit do, what the icon in the notification area says, and
//! what it looks like.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::time::Duration;

use crate::runs::Run;

/// Starts Rushes without its window: "Start Rushes with This Computer" passes it.
pub const HIDDEN_ARG: &str = "--hidden";

/// The window comes back by itself when nothing has shown the icon for this long. A desktop that is still logging in
/// needs some seconds for its icons.
pub const NO_ICON_GRACE: Duration = Duration::from_secs(20);

/// How long the engine gets to end when the system logs out or shuts down: Windows gives a program about 5 seconds.
pub const SYSTEM_GRACE: Duration = Duration::from_secs(3);

/// What closing the window does.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(from = "String", into = "String")]
pub enum OnClose {
    /// Not chosen yet.
    #[default]
    Ask,
    Keep,
    Quit,
}

impl From<String> for OnClose {
    /// A word from a newer app asks again, and never sets the whole file aside.
    fn from(saved: String) -> Self {
        match saved.as_str() {
            "keep" => OnClose::Keep,
            "quit" => OnClose::Quit,
            _ => OnClose::Ask,
        }
    }
}

impl From<OnClose> for String {
    fn from(choice: OnClose) -> Self {
        match choice {
            OnClose::Ask => "ask",
            OnClose::Keep => "keep",
            OnClose::Quit => "quit",
        }
        .into()
    }
}

/// What stopping the engine would end.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Work {
    /// Edits of this computer, running or paused.
    pub runs: usize,
    /// Jobs that other computers sent here.
    pub jobs: usize,
    pub storyboards: usize,
    /// Footage on its way into a project.
    pub uploads: usize,
    /// Feedback being applied, or an answer to it.
    pub feedback: usize,
    pub downloads: usize,
    /// Edits an update waits for, because it would make their finished steps again. Quitting ends nothing of them.
    pub person: usize,
    /// Anything else the engine is busy with, also what a newer one has a name for.
    pub other: usize,
}

impl Work {
    pub fn is_none(self) -> bool {
        self == Work::default()
    }

    /// The engine's own answer (`/api/going`), which covers everything it does. `None` when it is not one.
    pub fn parse(body: &str) -> Option<Work> {
        let answer: Value = serde_json::from_str(body).ok()?;
        let data = answer.get("data")?;
        let busy = data.get("busy")?.as_bool()?;
        let mut work = Work::default();
        for one in data.get("work")?.as_array()? {
            let count = usize::try_from(one.get("count")?.as_u64()?).ok()?;
            *match one.get("kind")?.as_str()? {
                "edit" => &mut work.runs,
                "device" => &mut work.jobs,
                "storyboard" => &mut work.storyboards,
                "upload" => &mut work.uploads,
                "feedback" => &mut work.feedback,
                "download" => &mut work.downloads,
                "person" => &mut work.person,
                _ => &mut work.other,
            } += count;
        }
        if busy && work.is_none() {
            work.other = 1;
        }
        Some(work)
    }

    /// What is going on, as the start of a question. `None` when nothing is.
    pub fn going(self) -> Option<String> {
        let runs = match self.runs {
            0 => None,
            1 => Some("An edit is still going.".to_string()),
            n => Some(format!("{n} edits are still going.")),
        };
        let jobs =
            (self.jobs > 0).then(|| "Another computer is using this one for its edit.".to_string());
        let is = |count: usize, says: &str| (count > 0).then(|| says.to_string());
        let mut all: Vec<String> = [
            runs,
            is(self.storyboards, "A storyboard is being made."),
            is(self.uploads, "Footage is being added to a project."),
            is(self.feedback, "Your feedback is being applied."),
            is(self.downloads, "A download is going."),
            jobs,
        ]
        .into_iter()
        .flatten()
        .collect();
        if all.is_empty() {
            all.extend(is(self.other, "Rushes is working on something."));
        }
        (!all.is_empty()).then(|| all.join(" "))
    }
}

/// What to ask before the engine is stopped. `work` is what it said, `None` when it did not answer: then it may be busy.
/// `None` when nothing goes on, so nothing has to be asked.
pub fn question(work: Option<Work>, what: &str) -> Option<String> {
    let Some(work) = work else {
        return Some(format!(
            "Rushes does not answer at the moment, so an edit may still be going. {what}"
        ));
    };
    let mut text = format!("{} {what}", work.going()?);
    if work.runs > 0 {
        text.push_str(" What is finished so far is kept, and the next run continues from there.");
    }
    Some(text)
}

/// What happened to the app.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Event {
    /// The window's close button, or the same from the system.
    Close,
    /// Quit in a menu, Cmd+Q, or a button of the start page.
    Quit,
    /// The system logs out or shuts down.
    SystemEnds,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Now {
    pub setting: OnClose,
    pub work: Work,
    /// The icon can be seen, so there is a way back to a hidden window.
    pub icon: bool,
    /// On a Mac the red button hides a window, and the Dock is a way back.
    pub mac: bool,
    /// The studio is open or on its way. Without it there is nothing to keep running.
    pub engine: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Do {
    /// Hide the window and go on.
    Hide,
    /// Ask "Keep Rushes running?" and remember the answer.
    AskKeep,
    /// Ask whether the work may be stopped, then quit.
    AskStop,
    Quit,
    /// End now, whatever is running. A question would hold up the system.
    End,
}

pub fn decide(event: Event, now: Now) -> Do {
    let quit = if now.work.going().is_none() {
        Do::Quit
    } else {
        Do::AskStop
    };
    match event {
        Event::SystemEnds => Do::End,
        Event::Quit => quit,
        Event::Close if now.setting == OnClose::Quit => quit,
        Event::Close if now.mac => Do::Hide,
        Event::Close if !now.icon || !now.engine => quit,
        Event::Close if now.setting == OnClose::Keep => Do::Hide,
        Event::Close => Do::AskKeep,
    }
}

/// Closing would keep Rushes running, but this desktop shows no icon to come back with. Said once.
pub fn misses_icon(now: Now) -> bool {
    !now.icon && !now.mac && now.engine && now.setting != OnClose::Quit
}

// ------------------------------------------------------------------------------------------------ what the icon says

/// What the app knows about itself.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    Starting,
    /// The start page waits for an answer or shows a problem.
    NeedsYou,
    Ready,
}

/// The status line of the icon's menu.
pub fn status(phase: Phase, runs: &[Run], jobs: usize) -> String {
    match phase {
        Phase::Starting => return "Starting".into(),
        Phase::NeedsYou => return "Open Rushes to continue".into(),
        Phase::Ready => {}
    }
    let live: Vec<&Run> = runs.iter().filter(|r| r.is_live()).collect();
    match live.as_slice() {
        [] if jobs > 0 => "Helping another computer".into(),
        [] => "Nothing is running".into(),
        [run] if run.state == "paused" => "Editing is paused".into(),
        [run] => match run.left_s {
            Some(s) if s < 120.0 => "Editing, less than 2 min left".into(),
            Some(s) if s < 5400.0 => format!("Editing, about {:.0} min left", s / 60.0),
            Some(s) => format!("Editing, about {:.0} hours left", (s / 3600.0).max(2.0)),
            None => "Editing".into(),
        },
        many => format!("Editing {} videos", many.len()),
    }
}

// ------------------------------------------------------------------------------------------------ what it looks like

/// The colour behind the mark: "Ground" of docs/assets/brand/README.md.
const GROUND: [u8; 3] = [0x0b, 0x0b, 0x0c];

/// The black mark on a clear square of `size` pixels (RGBA) as a white mark on a dark square with round corners. The
/// app cannot ask every desktop whether its bar is light or dark, and this can be read on both.
pub fn tile(mark: &[u8], size: u32) -> Vec<u8> {
    let radius = f64::from(size) * 0.19;
    let inside = |at: f64| (radius - at).max(at - (f64::from(size) - radius)).max(0.0);
    mark.as_chunks::<4>()
        .0
        .iter()
        .zip(0u32..)
        .flat_map(|(pixel, i)| {
            let (x, y) = (f64::from(i % size) + 0.5, f64::from(i / size) + 0.5);
            let edge = (radius - inside(x).hypot(inside(y)) + 0.5).clamp(0.0, 1.0);
            let ink = f64::from(pixel[3]) / 255.0;
            let mix = |ground: u8| (f64::from(ground) * (1.0 - ink) + 255.0 * ink).round() as u8;
            let [r, g, b] = GROUND.map(mix);
            [r, g, b, (255.0 * edge.max(ink)).round() as u8]
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const NONE: Work = Work {
        runs: 0,
        jobs: 0,
        storyboards: 0,
        uploads: 0,
        feedback: 0,
        downloads: 0,
        person: 0,
        other: 0,
    };
    const EDIT: Work = Work { runs: 1, ..NONE };
    const HELP: Work = Work { jobs: 1, ..NONE };

    #[test]
    fn an_engine_that_does_not_answer_is_asked_about() {
        assert_eq!(question(Some(NONE), "Quitting stops it."), None);
        let silent = question(None, "Quitting stops it.").unwrap();
        assert!(silent.contains("may still be going") && silent.ends_with("Quitting stops it."));
        let edit = question(Some(EDIT), "Quitting stops it.").unwrap();
        assert!(edit.starts_with("An edit is still going. Quitting stops it. What is finished"));
        let other = Work { other: 1, ..NONE };
        assert!(question(Some(other), "x").is_some());
    }

    fn now(setting: OnClose, work: Work) -> Now {
        Now {
            setting,
            work,
            icon: true,
            mac: false,
            engine: true,
        }
    }

    /// Every combination there is.
    fn all() -> impl Iterator<Item = Now> {
        let flags = [false, true];
        [OnClose::Ask, OnClose::Keep, OnClose::Quit]
            .into_iter()
            .flat_map(|setting| [NONE, EDIT, HELP].map(|work| now(setting, work)))
            .flat_map(move |n| flags.map(|icon| Now { icon, ..n }))
            .flat_map(move |n| flags.map(|mac| Now { mac, ..n }))
            .flat_map(move |n| flags.map(|engine| Now { engine, ..n }))
    }

    #[test]
    fn closing_does_what_was_chosen() {
        for (setting, work, want) in [
            (OnClose::Ask, NONE, Do::AskKeep),
            (OnClose::Ask, EDIT, Do::AskKeep),
            (OnClose::Ask, HELP, Do::AskKeep),
            (OnClose::Keep, NONE, Do::Hide),
            (OnClose::Keep, EDIT, Do::Hide),
            (OnClose::Keep, HELP, Do::Hide),
            (OnClose::Quit, NONE, Do::Quit),
            (OnClose::Quit, EDIT, Do::AskStop),
            (OnClose::Quit, HELP, Do::AskStop),
        ] {
            let now = now(setting, work);
            assert_eq!(decide(Event::Close, now), want, "{now:?}");
        }
    }

    #[test]
    fn a_window_is_only_hidden_when_there_is_a_way_back() {
        for now in all().filter(|n| !n.icon && !n.mac) {
            let done = decide(Event::Close, now);
            assert!(matches!(done, Do::Quit | Do::AskStop), "{now:?}");
        }
    }

    #[test]
    fn there_is_nothing_to_keep_before_the_engine_runs() {
        for now in all().filter(|n| !n.engine && !n.mac) {
            assert_ne!(decide(Event::Close, now), Do::Hide, "{now:?}");
            assert_ne!(decide(Event::Close, now), Do::AskKeep, "{now:?}");
        }
    }

    #[test]
    fn on_a_mac_the_red_button_hides_without_a_question() {
        for now in all().filter(|n| n.mac && n.setting != OnClose::Quit) {
            assert_eq!(decide(Event::Close, now), Do::Hide, "{now:?}");
        }
        for now in all().filter(|n| n.mac && n.setting == OnClose::Quit) {
            assert_ne!(decide(Event::Close, now), Do::Hide, "{now:?}");
        }
    }

    #[test]
    fn quit_asks_exactly_when_work_would_be_lost() {
        for now in all() {
            let want = if now.work == NONE {
                Do::Quit
            } else {
                Do::AskStop
            };
            assert_eq!(decide(Event::Quit, now), want, "{now:?}");
        }
    }

    #[test]
    fn a_logout_is_never_held_up() {
        assert!(all().all(|now| decide(Event::SystemEnds, now) == Do::End));
        assert!(SYSTEM_GRACE < Duration::from_secs(5));
    }

    #[test]
    fn a_missing_icon_is_only_mentioned_when_it_changes_something() {
        let without = |setting| Now {
            icon: false,
            ..now(setting, NONE)
        };
        assert!(misses_icon(without(OnClose::Ask)));
        assert!(misses_icon(without(OnClose::Keep)));
        assert!(!misses_icon(without(OnClose::Quit)));
        assert!(!misses_icon(now(OnClose::Keep, NONE)));
        assert!(!all().any(|n| misses_icon(n) && (n.mac || !n.engine)));
    }

    #[test]
    fn a_question_names_what_would_stop() {
        assert_eq!(NONE.going(), None);
        assert_eq!(EDIT.going().unwrap(), "An edit is still going.");
        assert_eq!(
            Work {
                runs: 2,
                jobs: 3,
                ..NONE
            }
            .going()
            .unwrap(),
            "2 edits are still going. Another computer is using this one for its edit."
        );
    }

    #[test]
    fn every_kind_of_work_the_engine_names_is_busy() {
        let of = |data: &str| Work::parse(&format!(r#"{{"ok": true, "data": {data}}}"#));
        let one = |kind: &str| {
            of(&format!(
                r#"{{"busy": true, "closed": false, "work": [{{"kind": "{kind}", "count": 1}}]}}"#
            ))
            .unwrap()
        };
        let kinds = [
            ("edit", "An edit"),
            ("storyboard", "storyboard"),
            ("upload", "Footage"),
            ("feedback", "feedback"),
            ("download", "download"),
            ("device", "Another computer"),
            ("other", "working"),
            ("something newer", "working"),
        ];
        for (kind, says) in kinds {
            assert!(!one(kind).is_none(), "{kind}");
            assert!(one(kind).going().unwrap().contains(says), "{kind}");
        }
        // an update waits for an edit that waits for its person; quitting ends nothing of it, so nothing is asked
        let person = one("person");
        assert!(!person.is_none() && person.going().is_none());
        assert_eq!(question(Some(person), "Quitting stops it."), None);
        assert_eq!(of(r#"{"busy": false, "work": []}"#), Some(NONE));
        assert!(!of(r#"{"busy": true, "work": []}"#).unwrap().is_none());
        for bad in [
            "{}",
            r#"{"busy": false}"#,
            r#"{"busy": 0, "work": []}"#,
            "[]",
        ] {
            assert_eq!(of(bad), None, "{bad}"); // not an answer, so not idle
        }
        assert_eq!(Work::parse("Not Found"), None);
    }

    #[test]
    fn a_choice_survives_a_restart_and_an_unknown_one_asks() {
        for choice in [OnClose::Ask, OnClose::Keep, OnClose::Quit] {
            assert_eq!(OnClose::from(String::from(choice)), choice);
        }
        assert_eq!(OnClose::from("minimise".to_string()), OnClose::Ask);
    }

    fn run(state: &str, left_s: Option<f64>) -> Run {
        Run {
            run_id: "a".into(),
            state: state.into(),
            take: "t".into(),
            profile: "p".into(),
            left_s,
            envelope: None,
        }
    }

    #[test]
    fn the_status_is_one_plain_line() {
        let ready = |runs: &[Run], jobs| status(Phase::Ready, runs, jobs);
        assert_eq!(ready(&[run("done", None)], 0), "Nothing is running");
        assert_eq!(ready(&[], 1), "Helping another computer");
        assert_eq!(ready(&[run("running", None)], 1), "Editing");
        assert_eq!(
            ready(&[run("running", Some(718.0))], 0),
            "Editing, about 12 min left"
        );
        assert_eq!(
            ready(&[run("running", Some(20.0))], 0),
            "Editing, less than 2 min left"
        );
        assert_eq!(
            ready(&[run("running", Some(11_000.0))], 0),
            "Editing, about 3 hours left"
        );
        assert_eq!(ready(&[run("paused", None)], 0), "Editing is paused");
        assert_eq!(
            ready(&[run("running", None), run("paused", None)], 0),
            "Editing 2 videos"
        );
        assert_eq!(status(Phase::Starting, &[], 0), "Starting");
        assert_eq!(status(Phase::NeedsYou, &[], 0), "Open Rushes to continue");
    }

    #[test]
    fn the_icon_is_a_white_mark_on_a_dark_tile() {
        let size = 16;
        let mut mark = vec![0; size * size * 4];
        let middle = (8 * size + 8) * 4;
        mark[middle + 3] = 255;
        let icon = tile(&mark, size as u32);
        assert_eq!(icon.len(), mark.len());
        assert_eq!(icon[middle..middle + 4], [255, 255, 255, 255]);
        assert_eq!(icon[middle + 4..middle + 8], [0x0b, 0x0b, 0x0c, 255]);
        assert!(icon[3] < 40, "the corner is clear");
        assert_eq!(icon[8 * 4 + 3], 255, "the middle of an edge is not");
    }
}
