//! What the app remembers between launches: one small JSON file. Nothing here is ever sent anywhere.

use serde::{Deserialize, Serialize};
use std::collections::hash_map::RandomState;
use std::fs;
use std::hash::{BuildHasher, Hasher};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use crate::background::OnClose;
use crate::managed::Engines;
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

/// What was answered about the NVIDIA card. Every update brings a new engine, so an engine's folder cannot keep it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(from = "serde_json::Value", into = "String")]
pub enum Nvidia {
    Yes,
    No,
    /// It was wanted, but its install did not end well: the next version asks again before it downloads that much.
    Ask,
}

impl Nvidia {
    pub fn as_str(self) -> &'static str {
        match self {
            Nvidia::Yes => "yes",
            Nvidia::No => "no",
            Nvidia::Ask => "ask",
        }
    }

    /// What an engine's mark says of the answer (managed::Engines::graphics).
    fn of_engine(mark: &str) -> Option<Nvidia> {
        match mark {
            "cuda" => Some(Nvidia::Yes),
            "skipped" => Some(Nvidia::No),
            "failed" => Some(Nvidia::Ask),
            _ => None,
        }
    }

    /// The answer has a file of its own beside the saved state: an older app writes that one again without the fields it
    /// does not know.
    fn file(state: &Path) -> PathBuf {
        state.with_file_name("nvidia.json")
    }

    fn load(state: &Path) -> Option<Nvidia> {
        let text = fs::read(Nvidia::file(state)).ok()?;
        Some(serde_json::from_slice(&text).unwrap_or(Nvidia::Ask))
    }
}

/// Anything else, as from a newer app, asks. It never sets the whole file aside.
impl From<serde_json::Value> for Nvidia {
    fn from(saved: serde_json::Value) -> Self {
        match saved.as_str() {
            Some("yes") => Nvidia::Yes,
            Some("no") => Nvidia::No,
            _ => Nvidia::Ask,
        }
    }
}

impl From<Nvidia> for String {
    fn from(answer: Nvidia) -> Self {
        answer.as_str().into()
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
    /// Continue without FFmpeg was chosen.
    pub without_ffmpeg: bool,
    /// Use the NVIDIA card, or not. `None`: not asked yet, or an older app wrote this file since.
    pub nvidia: Option<Nvidia>,
    /// The same from the file of its own, as it was at the start.
    #[serde(skip)]
    nvidia_kept: Option<Nvidia>,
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
            without_ffmpeg: false,
            nvidia: None,
            nvidia_kept: None,
            root: None,
            engine: None,
            good: None,
            starting: None,
            skip: Vec::new(),
            later: None,
            checked: None,
            theme: Theme::System,
            on_close: OnClose::Ask,
            told_no_icon: false,
            show_next: false,
        }
    }
}

/// The whole file or nothing of it.
fn write(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let temporary = path.with_extension("json.tmp");
    let mut file = fs::File::create(&temporary)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    fs::rename(&temporary, path)
}

/// The standard library's hash keys are random per process, which is enough to spread computers over a rollout.
fn random() -> u64 {
    RandomState::new().build_hasher().finish()
}

impl State {
    /// The saved state. A file that cannot be read is set aside and the app starts fresh: it must never keep the app
    /// from opening.
    pub fn load(path: &Path) -> State {
        let state = match fs::read_to_string(path) {
            Ok(text) => serde_json::from_str(&text).unwrap_or_else(|_| {
                let _ = fs::rename(path, path.with_extension("json.bad"));
                State::default()
            }),
            Err(_) => State::default(),
        };
        State {
            nvidia_kept: Nvidia::load(path),
            ..state
        }
    }

    pub fn save(&self, path: &Path) -> io::Result<()> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        write(path, &serde_json::to_vec_pretty(self)?)?;
        match self.nvidia {
            Some(answer) if Nvidia::load(path) != Some(answer) => {
                write(&Nvidia::file(path), &serde_json::to_vec(&answer)?)
            }
            _ => Ok(()),
        }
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

    /// What was answered about the NVIDIA card. Where an older app wrote the saved state, there is the file of its own, and
    /// what that app left with its engine, this one or the one before. Of several, the one that downloads least counts: a "no"
    /// from either side holds, and so does an install that failed.
    pub fn nvidia_answer(&self, engines: &Engines, engine: &str) -> Option<Nvidia> {
        let told = || {
            [Some(engine), self.engine_before(engine)]
                .into_iter()
                .flatten()
                .filter_map(|e| Nvidia::of_engine(&engines.graphics(e)))
                .chain(self.nvidia_kept)
        };
        self.nvidia.or_else(|| {
            [Nvidia::No, Nvidia::Ask, Nvidia::Yes]
                .into_iter()
                .find(|answer| told().any(|t| t == *answer))
        })
    }

    /// The install of NVIDIA support begins. Said before it: one that is cut off has not worked either.
    pub fn nvidia_begins(&mut self) {
        self.nvidia = Some(Nvidia::Ask);
    }

    /// It ended, and works or not. "Continue on the processor", pressed meanwhile, stays a "no".
    pub fn nvidia_ended(&mut self, works: bool) {
        if works && self.nvidia == Some(Nvidia::Ask) {
            self.nvidia = Some(Nvidia::Yes);
        }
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
    fn what_closing_does_survives_a_restart() {
        let path = folder("on-close").join("state.json");
        let state = State {
            on_close: OnClose::Keep,
            ..State::default()
        };
        state.save(&path).unwrap();
        assert_eq!(State::load(&path).on_close, OnClose::Keep);
    }

    fn engine(engines: &Engines, version: &str, graphics: &str) {
        fs::create_dir_all(engines.folder(version)).unwrap();
        let bundle = serde_json::from_str(&format!(
            r#"{{"version": "{version}", "python": "3.13", "wheel": "w", "wheel_sha256": "aa", "requirements": "r"}}"#
        ))
        .unwrap();
        engines.mark_graphics(&bundle, graphics).unwrap();
    }

    #[test]
    fn the_answer_about_nvidia_outlives_an_update() {
        for answer in [Nvidia::Yes, Nvidia::No, Nvidia::Ask] {
            let data = folder("nvidia-answer");
            let (path, engines) = (data.join("state.json"), Engines::new(&data));
            let mut state = State {
                nvidia: Some(answer),
                ..State::default()
            };
            state.studio_shown("0.4.0", "0.4.0");
            state.save(&path).unwrap();
            engine(&engines, "0.5.0", "cpu"); // an update brings an engine that knows nothing of it
            assert_eq!(
                State::load(&path).nvidia_answer(&engines, "0.5.0"),
                Some(answer)
            );
        }
    }

    #[test]
    fn an_answer_from_before_it_was_saved_is_read_from_the_engine_that_has_it() {
        let engines = Engines::new(folder("nvidia-older"));
        let mut state = State::default();
        engine(&engines, "0.5.0", "cpu");
        assert_eq!(state.nvidia_answer(&engines, "0.5.0"), None, "never asked");
        state.studio_shown("0.4.0", "0.4.0");
        for (kept, answer) in [
            ("cuda", Some(Nvidia::Yes)),
            ("skipped", Some(Nvidia::No)),
            ("failed", Some(Nvidia::Ask)), // stopped by hand, or did not work: that alone starts no large download
            ("cpu", None),
        ] {
            engine(&engines, "0.4.0", kept);
            assert_eq!(state.nvidia_answer(&engines, "0.5.0"), answer, "{kept}");
        }
        engine(&engines, "0.5.0", "skipped"); // the state file was lost
        assert_eq!(state.nvidia_answer(&engines, "0.5.0"), Some(Nvidia::No));
        state.nvidia = Some(Nvidia::Yes); // what was saved comes first
        assert_eq!(state.nvidia_answer(&engines, "0.5.0"), Some(Nvidia::Yes));
    }

    #[test]
    fn after_an_nvidia_install_that_failed_the_next_version_asks() {
        for (works, next) in [(true, Nvidia::Yes), (false, Nvidia::Ask)] {
            let data = folder("nvidia-failed");
            let (path, engines) = (data.join("state.json"), Engines::new(&data));
            engine(&engines, "0.4.0", "cuda"); // it worked with the version before
            engine(&engines, "0.5.0", "failed"); // as while it installs
            let mut state = State {
                nvidia: Some(Nvidia::Yes),
                ..State::default()
            };
            state.studio_shown("0.4.0", "0.4.0");
            state.nvidia_begins();
            state.save(&path).unwrap(); // the computer may go off here
            let mut state = State::load(&path);
            assert_eq!(
                state.nvidia_answer(&engines, "0.5.0"),
                Some(Nvidia::Ask),
                "cut off"
            );
            state.nvidia_ended(works);
            state.studio_shown("0.5.0", "0.5.0");
            state.save(&path).unwrap();
            engine(&engines, "0.6.0", "cpu");
            assert_eq!(
                State::load(&path).nvidia_answer(&engines, "0.6.0"),
                Some(next)
            );
        }
        let mut state = State::default();
        state.nvidia_begins();
        state.nvidia = Some(Nvidia::No); // "Continue on the processor"
        state.nvidia_ended(true);
        assert_eq!(state.nvidia, Some(Nvidia::No));
    }

    #[test]
    fn the_answer_about_nvidia_outlives_going_back_a_version() {
        // (answered in 0.5, what 0.4 left with its engine, what 0.6 does)
        for (answer, left, next) in [
            (Nvidia::No, "cuda", Nvidia::No),
            (Nvidia::No, "cpu", Nvidia::No),
            (Nvidia::Ask, "cuda", Nvidia::Ask),
            (Nvidia::Yes, "cuda", Nvidia::Yes),
            (Nvidia::Yes, "cpu", Nvidia::Yes),
            (Nvidia::Yes, "skipped", Nvidia::No), // said "no" in 0.4, after the "yes"
            (Nvidia::Yes, "failed", Nvidia::Ask),
        ] {
            let data = folder("nvidia-back");
            let (path, engines) = (data.join("state.json"), Engines::new(&data));
            State {
                nvidia: Some(answer),
                ..State::default()
            }
            .save(&path)
            .unwrap();
            // 0.4 reads and writes the file without knowing the field
            let mut old: serde_json::Value =
                serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
            assert!(old.as_object_mut().unwrap().remove("nvidia").is_some());
            old["good"] = serde_json::json!({"app": "0.4.0", "engine": "0.4.0"});
            fs::write(&path, old.to_string()).unwrap();
            engine(&engines, "0.4.0", left);
            engine(&engines, "0.6.0", "cpu");
            let state = State::load(&path);
            assert_eq!(state.nvidia, None);
            fs::remove_file(&path).unwrap(); // lost as a whole: the file of its own still counts
            assert_eq!(
                State::load(&path).nvidia_answer(&engines, "0.6.0"),
                Some(answer)
            );
            assert_eq!(
                state.nvidia_answer(&engines, "0.6.0"),
                Some(next),
                "{answer:?}, {left}"
            );
        }
    }

    #[test]
    fn a_word_that_is_not_known_asks_and_loses_nothing_else() {
        let path = folder("nvidia-word").join("state.json");
        for word in [r#""maybe""#, "true", "3"] {
            fs::write(&path, format!(r#"{{"welcomed": true, "nvidia": {word}}}"#)).unwrap();
            fs::write(path.with_file_name("nvidia.json"), word).unwrap();
            let state = State::load(&path);
            assert!(state.welcomed);
            assert_eq!(state.nvidia, Some(Nvidia::Ask));
            assert_eq!(state.nvidia_kept, Some(Nvidia::Ask));
        }
        fs::write(path.with_file_name("nvidia.json"), "").unwrap(); // damaged
        assert_eq!(State::load(&path).nvidia_kept, Some(Nvidia::Ask));
        fs::write(&path, r#"{"nvidia": null}"#).unwrap();
        assert_eq!(State::load(&path).nvidia, None);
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
