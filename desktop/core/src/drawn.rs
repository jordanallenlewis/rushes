//! Whether the studio really drew. A web page can finish loading and stay empty, for example when its script is refused,
//! so "the page has loaded" does not count. The studio tells the engine once it is on screen (`POST /api/studio/shown`)
//! and the app asks the engine: the page itself gets no way to the app.

use crate::http::Answer;
use serde::Deserialize;
use std::time::Duration;

/// Between two questions.
pub const EVERY: Duration = Duration::from_millis(500);
/// "Not yet" this often (about 25 s) means that it will not come. Only an engine that answers counts: one that is busy
/// with its first start serves the studio's files slowly too.
pub const PATIENCE: u32 = 50;
/// "Not yet" this often (about 5 s) and the window has been empty long enough that closing it says something is wrong.
pub const LATE: u32 = 10;
/// Questions without any answer before the engine counts as stuck. Each one waits for `ANSWER`.
pub const SILENCE: u32 = 24;
pub const ANSWER: Duration = Duration::from_secs(5);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Said {
    Shown,
    NotYet,
    /// An engine from before the question existed.
    Unknown,
    Nothing,
}

#[derive(Deserialize)]
struct Body {
    data: Data,
}

#[derive(Deserialize)]
struct Data {
    shown: bool,
}

/// The engine's answer to `GET /api/studio/shown`.
pub fn said(answer: Option<&Answer>) -> Said {
    let Some(answer) = answer else {
        return Said::Nothing;
    };
    match (answer.status, serde_json::from_str::<Body>(&answer.body)) {
        (200, Ok(body)) if body.data.shown => Said::Shown,
        (200, Ok(_)) => Said::NotYet,
        (404, _) => Said::Unknown,
        _ => Said::Nothing,
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Step {
    Wait,
    /// The studio is on screen.
    Shown,
    /// It will not come.
    Empty,
}

/// Follows one start.
#[derive(Debug, Default)]
pub struct Drawing {
    not_yet: u32,
    nothing: u32,
}

impl Drawing {
    /// `loaded`: the window says that the page has loaded, which is all there is to go by with an older engine.
    pub fn look(&mut self, said: Said, loaded: bool) -> Step {
        match said {
            Said::Shown => return Step::Shown,
            Said::Unknown if loaded => return Step::Shown,
            Said::Unknown | Said::NotYet => self.not_yet += 1,
            Said::Nothing => self.nothing += 1,
        }
        if self.not_yet >= PATIENCE || self.nothing >= SILENCE {
            Step::Empty
        } else {
            Step::Wait
        }
    }

    /// The user looks at an empty window: leaving now is not a good start.
    pub fn is_late(&self) -> bool {
        self.not_yet >= LATE || self.nothing >= SILENCE / 4
    }
}

/// The first script a studio page (`/`) loads as a module: without it the page stays empty.
pub fn script(page: &str) -> Option<&str> {
    page.split("<script")
        .skip(1)
        .filter_map(|rest| rest.split_once('>').map(|(tag, _)| tag))
        .filter(|tag| tag.contains("module"))
        .find_map(|tag| tag.split_once("src=\"")?.1.split_once('"'))
        .map(|(src, _)| src.trim_start_matches('.'))
        .filter(|src| src.starts_with('/'))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn answer(status: u16, body: &str) -> Answer {
        Answer {
            status,
            kind: String::new(),
            body: body.into(),
        }
    }

    #[test]
    fn the_engine_says_whether_the_studio_drew() {
        let yes = answer(200, r#"{"ok": true, "data": {"shown": true}}"#);
        let no = answer(200, r#"{"ok": true, "data": {"shown": false}}"#);
        assert_eq!(said(Some(&yes)), Said::Shown);
        assert_eq!(said(Some(&no)), Said::NotYet);
        assert_eq!(said(Some(&answer(404, "Not Found"))), Said::Unknown);
        assert_eq!(said(Some(&answer(500, "{}"))), Said::Nothing);
        assert_eq!(said(Some(&answer(200, "<html>"))), Said::Nothing);
        assert_eq!(said(None), Said::Nothing);
    }

    #[test]
    fn a_page_that_loaded_but_never_drew_is_not_a_good_start() {
        let mut drawing = Drawing::default();
        for n in 1..PATIENCE {
            assert_eq!(drawing.look(Said::NotYet, true), Step::Wait);
            assert_eq!(drawing.is_late(), n >= LATE);
        }
        assert_eq!(drawing.look(Said::NotYet, true), Step::Empty);
    }

    #[test]
    fn a_slow_first_start_is_waited_for() {
        let mut drawing = Drawing::default();
        for _ in 0..SILENCE - 1 {
            assert_eq!(drawing.look(Said::Nothing, false), Step::Wait); // up to two minutes without an answer
        }
        for _ in 0..PATIENCE - 1 {
            assert_eq!(drawing.look(Said::NotYet, true), Step::Wait);
        }
        assert_eq!(drawing.look(Said::Shown, true), Step::Shown);
    }

    #[test]
    fn an_engine_that_went_silent_is_not_waited_for_forever() {
        let mut drawing = Drawing::default();
        let steps: Vec<Step> = (0..SILENCE)
            .map(|_| drawing.look(Said::Nothing, true))
            .collect();
        assert_eq!(steps.last(), Some(&Step::Empty));
    }

    #[test]
    fn an_older_engine_counts_once_the_page_has_loaded() {
        let mut drawing = Drawing::default();
        assert_eq!(drawing.look(Said::Unknown, false), Step::Wait);
        assert_eq!(drawing.look(Said::Unknown, true), Step::Shown);
    }

    #[test]
    fn the_studios_script_is_found() {
        let page = r#"<head><script src="/theme.js"></script>
            <script type="module" crossorigin src="/assets/index-ab.js"></script></head>"#;
        assert_eq!(script(page), Some("/assets/index-ab.js"));
        assert_eq!(
            script(r#"<script type="module" src="./assets/a.js">"#),
            Some("/assets/a.js")
        );
        assert_eq!(script("<p>Rushes</p>"), None);
        assert_eq!(
            script(r#"<script type="module" src="https://example.com/a.js">"#),
            None
        );
    }
}
