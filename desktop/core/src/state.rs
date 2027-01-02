//! What the app remembers between launches: one small JSON file. Nothing here is ever sent anywhere.

use serde::{Deserialize, Serialize};
use std::collections::hash_map::RandomState;
use std::fs;
use std::hash::{BuildHasher, Hasher};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use crate::background::OnClose;
use crate::updates::Later;

/// A version gets this many starts to show the studio; the next start offers the version before it.
pub const MAX_TRIES: u32 = 2;

/// An app and the engine it showed the studio with.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Pair {
    pub app: String,
    pub engine: String,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Starting {
    pub app: String,
    pub tries: u32,
}

/// The studio's theme setting. The title bar and the start page follow it: the start page cannot read the studio's
/// cookie, and shows before the studio does.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(from = "String", into = "String")]
pub enum Theme {
    /// The system's light or dark setting.
    #[default]
    System,
    Dark,
    Light,
}

impl Theme {
    /// The cookie the studio keeps its theme in (ui/src/lib/prefs.ts names `rushes.theme` so).
    pub const COOKIE: &'static str = "rushes_theme";

    /// A theme as the studio saves it (ui/src/lib/theme.svelte.ts `parseTheme`): `studio` was the dark theme's name,
    /// and any other word is System.
    pub fn from_studio(saved: &str) -> Theme {
        match saved {
            "dark" | "studio" => Theme::Dark,
            "light" => Theme::Light,
            _ => Theme::System,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Theme::System => "system",
            Theme::Dark => "dark",
            Theme::Light => "light",
        }
    }
}

impl From<String> for Theme {
    fn from(saved: String) -> Self {
        Theme::from_studio(&saved)
    }
}

impl From<Theme> for String {
    fn from(theme: Theme) -> Self {
        theme.as_str().into()
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct State {
    /// A random number that places this computer in a staged rollout. It never leaves the computer.
    pub install_id: u64,
    /// The first screen was answered.
    pub welcomed: bool,
    /// Look for updates without being asked.
    pub auto_update: bool,
    /// Offer nightlies too (Settings, Updates).
    pub nightly: bool,
    /// The user cancelled FFmpeg or chose "Continue without it" in an earlier version.
    pub without_ffmpeg: bool,
    /// The folder whose subfolders are projects.
    pub root: Option<PathBuf>,
    /// The user's own `rushes` program, used instead of the app's engine. Set by hand (docs/desktop.md).
    pub engine: Option<PathBuf>,
    /// The last pair that showed the studio.
    pub good: Option<Pair>,
    /// A start of this version that has not shown the studio yet.
    pub starting: Option<Starting>,
    /// Versions the user went back from; they are not offered again.
    pub skip: Vec<String>,
    /// The update the user answered with "Later".
    pub later: Option<Later>,
    /// When the app last heard from GitHub which version is the newest, in seconds since 1970.
    pub checked: Option<u64>,
    /// Start of the last automatic version check, even if it failed.
    pub update_attempt: Option<u64>,
    /// The studio's theme the last time it was on screen.
    pub theme: Theme,
    /// What closing the window does.
    pub on_close: OnClose,
    /// It was said that this desktop shows no icon to keep running with.
    pub told_no_icon: bool,
    /// The next start shows the window even when the computer started Rushes: an update restarts it with the
    /// arguments it had.
    pub show_next: bool,
}

impl Default for State {
    fn default() -> Self {
        State {
            install_id: random(),
            welcomed: false,
            auto_update: true,
            nightly: false,
            without_ffmpeg: false,
            root: None,
            engine: None,
            good: None,
            starting: None,
            skip: Vec::new(),
            later: None,
            checked: None,
            update_attempt: None,
            theme: Theme::System,
            on_close: OnClose::Ask,
            told_no_icon: false,
            show_next: false,
        }
    }
}

/// The standard library's hash keys are random per process, which is enough to spread computers over a rollout.
fn random() -> u64 {
    RandomState::new().build_hasher().finish()
}

/// A time in the future comes from a clock that was wrong: it must not stop the checks until that day.
fn waited(last: Option<u64>, now: u64, seconds: u64) -> bool {
    last.is_none_or(|last| last > now || now - last >= seconds)
}

impl State {
    /// Startup, a return from the tray and the timer share one limit.
    pub fn check_due(&self, now: u64) -> bool {
        self.welcomed && self.auto_update && waited(self.update_attempt.or(self.checked), now, 600)
    }

    /// While the app stays open: six hours after the last answer. A start without a connection has no answer yet and
    /// tries again at the next look.
    pub fn timer_due(&self, now: u64) -> bool {
        self.check_due(now) && waited(self.checked, now, 6 * 60 * 60)
    }

    /// The saved state. A file that cannot be read is set aside and the app starts fresh: it must never keep the app
    /// from opening.
    pub fn load(path: &Path) -> State {
        let Ok(text) = fs::read_to_string(path) else {
            return State::default();
        };
        serde_json::from_str(&text).unwrap_or_else(|_| {
            let _ = fs::rename(path, path.with_extension("json.bad"));
            State::default()
        })
    }

    pub fn save(&self, path: &Path) -> io::Result<()> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let temporary = path.with_extension("json.tmp");
        let mut file = fs::File::create(&temporary)?;
        file.write_all(&serde_json::to_vec_pretty(self)?)?;
        file.sync_all()?;
        fs::rename(&temporary, path)
    }

    /// This app version starts. Saved before anything else happens, so a start that crashes is counted too.
    pub fn begin_start(&mut self, app: &str) {
        let tries = match &self.starting {
            Some(s) if s.app == app => s.tries + 1,
            _ => 1,
        };
        self.starting = Some(Starting {
            app: app.into(),
            tries,
        });
    }

    /// The studio is on screen: this pair works.
    pub fn studio_shown(&mut self, app: &str, engine: &str) {
        self.starting = None;
        self.good = Some(Pair {
            app: app.into(),
            engine: engine.into(),
        });
    }

    /// The app version to go back to, when this one was installed over it and keeps failing.
    pub fn rollback(&self, app: &str) -> Option<&str> {
        let good = self.good.as_ref().filter(|g| g.app != app)?;
        let tries = self.starting.as_ref().filter(|s| s.app == app)?.tries;
        (tries > MAX_TRIES).then_some(good.app.as_str())
    }

    /// The engine version that last worked, when it is not the one this app brings.
    pub fn engine_before(&self, engine: &str) -> Option<&str> {
        self.good
            .as_ref()
            .map(|g| g.engine.as_str())
            .filter(|e| *e != engine)
    }

    /// After going back from `app`: do not update to it again.
    pub fn skip_version(&mut self, app: &str) {
        if !self.skip.iter().any(|v| v == app) {
            self.skip.push(app.into());
        }
        self.starting = None;
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    /// A new empty folder for one test.
    pub(crate) fn folder(name: &str) -> PathBuf {
        let path =
            std::env::temp_dir().join(format!("rushes-desktop-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(&path).unwrap();
        path
    }

    #[test]
    fn state_survives_a_restart() {
        let path = folder("state").join("deeper").join("state.json");
        let mut state = State {
            root: Some("/takes".into()),
            without_ffmpeg: true,
            ..State::default()
        };
        state.studio_shown("0.4.0", "0.4.0");
        state.save(&path).unwrap();
        assert_eq!(State::load(&path), state);
    }

    #[test]
    fn the_studios_theme_survives_a_restart() {
        let path = folder("theme").join("state.json");
        let state = State {
            theme: Theme::from_studio("light"),
            ..State::default()
        };
        state.save(&path).unwrap();
        assert_eq!(State::load(&path).theme, Theme::Light);
        assert!(fs::read_to_string(&path)
            .unwrap()
            .contains(r#""theme": "light""#));
    }

    #[test]
    fn a_theme_is_read_as_the_studio_reads_it() {
        assert_eq!(Theme::from_studio("dark"), Theme::Dark);
        assert_eq!(Theme::from_studio("studio"), Theme::Dark);
        assert_eq!(Theme::from_studio("light"), Theme::Light);
        assert_eq!(Theme::from_studio("system"), Theme::System);
        // a word from a newer studio is System, and never sets the whole file aside
        let path = folder("newer-theme").join("state.json");
        fs::write(&path, r#"{"welcomed": true, "theme": "sepia"}"#).unwrap();
        let state = State::load(&path);
        assert!(state.welcomed);
        assert_eq!(state.theme, Theme::System);
    }

    #[test]
    fn opening_and_returning_from_the_tray_share_one_attempt_even_on_failure() {
        let mut state = State::default();
        assert!(state.auto_update);
        assert!(!state.check_due(1000));
        state.welcomed = true;
        assert!(state.check_due(1000));
        state.update_attempt = Some(1000);
        let path = folder("updates").join("state.json");
        state.save(&path).unwrap();
        let mut reopened = State::load(&path);
        assert_eq!(reopened.checked, None);
        assert!(!reopened.check_due(1599));
        assert!(reopened.check_due(1600));
        reopened.auto_update = false;
        reopened.save(&path).unwrap();
        assert!(!State::load(&path).check_due(90000));
    }

    #[test]
    fn a_start_without_a_connection_looks_again_and_an_answer_rests_six_hours() {
        let mut state = State {
            welcomed: true,
            update_attempt: Some(1000),
            ..State::default()
        };
        assert!(!state.timer_due(1599));
        assert!(state.timer_due(1600)); // the first look failed
        state.update_attempt = Some(1600);
        state.checked = Some(1600);
        assert!(!state.timer_due(1600 + 21599));
        assert!(state.timer_due(1600 + 21600));
        state.auto_update = false;
        assert!(!state.timer_due(90000));
    }

    #[test]
    fn a_clock_that_was_wrong_does_not_stop_the_checks() {
        let state = State {
            welcomed: true,
            update_attempt: Some(9_000_000),
            checked: Some(9_000_000),
            ..State::default()
        };
        assert!(state.check_due(1000));
        assert!(state.timer_due(1000));
    }

    #[test]
    fn what_closing_does_survives_a_restart() {
        let path = folder("on-close").join("state.json");
        let state = State {
            on_close: OnClose::Keep,
            ..State::default()
        };
        state.save(&path).unwrap();
        assert_eq!(State::load(&path).on_close, OnClose::Keep);
    }

    #[test]
    fn a_broken_file_is_set_aside() {
        let path = folder("broken").join("state.json");
        fs::write(&path, "{ not json").unwrap();
        let state = State::load(&path);
        assert!(!state.welcomed && state.auto_update);
        assert!(!path.exists() && path.with_extension("json.bad").exists());
    }

    #[test]
    fn a_file_from_another_version_still_loads() {
        let path = folder("older").join("state.json");
        fs::write(
            &path,
            r#"{"install_id": 7, "welcomed": true, "from_the_future": 1}"#,
        )
        .unwrap();
        let state = State::load(&path);
        assert!(state.welcomed && state.auto_update);
        assert!(!state.without_ffmpeg);
        assert_eq!(state.install_id, 7);
    }

    #[test]
    fn a_version_that_never_shows_the_studio_is_offered_the_one_before() {
        let mut state = State::default();
        state.begin_start("0.4.0");
        state.studio_shown("0.4.0", "0.4.0");
        for _ in 0..MAX_TRIES {
            state.begin_start("0.5.0");
            assert_eq!(state.rollback("0.5.0"), None);
        }
        state.begin_start("0.5.0");
        assert_eq!(state.rollback("0.5.0"), Some("0.4.0"));
        state.skip_version("0.5.0");
        state.skip_version("0.5.0");
        assert_eq!(state.skip, ["0.5.0"]);
        assert_eq!(state.rollback("0.4.0"), None);
    }

    #[test]
    fn a_first_install_has_nothing_to_go_back_to() {
        let mut state = State::default();
        for _ in 0..5 {
            state.begin_start("0.4.0");
        }
        assert_eq!(state.rollback("0.4.0"), None);
        assert_eq!(state.engine_before("0.4.0"), None);
    }

    #[test]
    fn the_engine_before_is_the_one_that_worked() {
        let mut state = State::default();
        state.studio_shown("0.4.0", "0.4.0");
        assert_eq!(state.engine_before("0.5.0"), Some("0.4.0"));
        assert_eq!(state.engine_before("0.4.0"), None);
    }
}
