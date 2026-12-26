//! What the app remembers between launches: one small JSON file. Nothing here is ever sent anywhere.

use serde::{Deserialize, Serialize};
use std::collections::hash_map::RandomState;
use std::fs;
use std::hash::{BuildHasher, Hasher};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};
use std::time::Duration;

use crate::background::OnClose;
use crate::files;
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
    /// Continue without FFmpeg was chosen.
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
    /// The studio's theme the last time it was on screen.
    pub theme: Theme,
    /// What closing the window does.
    pub on_close: OnClose,
    /// It was said that this desktop shows no icon to keep running with.
    pub told_no_icon: bool,
    /// The next start shows the window even when the computer started Rushes: an update restarts it with the
    /// arguments it had.
    pub show_next: bool,
    /// The file is there and could not be read, so this is not what it holds: here is what the app began with instead.
    /// `save` first reads the file, and adds to it what was chosen since.
    #[serde(skip)]
    unread: Option<Box<State>>,
}

impl Default for State {
    fn default() -> Self {
        State {
            install_id: random(),
            welcomed: false,
            auto_update: true,
            without_ffmpeg: false,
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
            unread: None,
        }
    }
}

/// The standard library's hash keys are random per process, which is enough to spread computers over a rollout.
fn random() -> u64 {
    RandomState::new().build_hasher().finish()
}

impl State {
    /// The saved state. It must never keep the app from opening: a file with something else in it is set aside and the
    /// app starts fresh, and one that another program keeps for itself is read later (`save`).
    pub fn load(path: &Path) -> State {
        State::parse(path, files::read(path)).unwrap_or_else(|_| {
            let fresh = State::default();
            State {
                unread: Some(Box::new(fresh.clone())),
                ..fresh
            }
        })
    }

    /// An error: the file is there, and what it holds is not known.
    fn parse(path: &Path, text: io::Result<String>) -> io::Result<State> {
        let text = match text {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(State::default()),
            Err(e) if e.kind() == io::ErrorKind::InvalidData => String::new(), // no text at all
            result => result?,
        };
        Ok(serde_json::from_str(&text).unwrap_or_else(|_| {
            let _ = files::rename(path, &path.with_extension("json.bad"));
            State::default()
        }))
    }

    /// Save it, without waiting for a program that has the file open (`save_again` does).
    pub fn save(&mut self, path: &Path) -> io::Result<()> {
        if let Some(began) = &self.unread {
            // saving now would replace every choice in the file with the defaults
            let saved = State::parse(path, files::read_now(path))?;
            *self = self.chosen_since(began, &saved)?;
        }
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        files::replace_now(path, &serde_json::to_vec_pretty(self)?)
    }

    /// `saved`, with what changed here since `began`.
    fn chosen_since(&self, began: &State, saved: &State) -> io::Result<State> {
        let (now, began) = (serde_json::to_value(self)?, serde_json::to_value(began)?);
        let mut all = serde_json::to_value(saved)?;
        for (key, value) in now.as_object().into_iter().flatten() {
            if began.get(key) != Some(value) {
                all[key] = value.clone();
            }
        }
        let mut all: State = serde_json::from_value(all)?;
        all.skip = saved.skip.clone();
        for version in &self.skip {
            if !all.skip.contains(version) {
                all.skip.push(version.clone());
            }
        }
        // every start begins with `begin_start`: none now means that this one ended well, else it counts on
        all.starting = self.starting.clone().map(|now| Starting {
            tries: now.tries
                + saved
                    .starting
                    .as_ref()
                    .filter(|before| before.app == now.app)
                    .map_or(0, |before| before.tries),
            ..now
        });
        Ok(all)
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

/// Save the newest state while another program has the file open, for as long as `files::waits` says. The state is free
/// between the tries: the window reads it all the time.
pub fn save_again(
    state: &Mutex<State>,
    path: &Path,
    mut sleep: impl FnMut(Duration),
) -> io::Result<()> {
    let mut result = Ok(());
    for wait in files::waits() {
        sleep(wait);
        result = state
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .save(path);
        if result.is_ok() {
            break;
        }
    }
    result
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
        let mut state = State {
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
        let mut state = State {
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
    fn a_file_that_is_no_text_is_set_aside() {
        let path = folder("no-text").join("state.json");
        fs::write(&path, [0xff, 0xfe, 0x00]).unwrap();
        assert!(State::load(&path).unread.is_none());
        assert!(!path.exists() && path.with_extension("json.bad").exists());
    }

    /// A file that cannot be read must not be replaced with the defaults: every choice in it was lost.
    #[test]
    fn a_file_that_could_not_be_read_keeps_its_choices_and_gets_the_new_ones() {
        let path = folder("unread").join("state.json");
        fs::create_dir(&path).unwrap(); // stands for a file that another program keeps: it is there, and unreadable
        let mut state = State::load(&path);
        assert!(state.unread.is_some() && !state.welcomed);
        state.root = Some("/new".into());
        assert!(state.save(&path).is_err());
        assert_eq!(state.root, Some("/new".into()));
        // the other program is done
        fs::remove_dir(&path).unwrap();
        fs::write(
            &path,
            r#"{"install_id": 7, "welcomed": true, "root": "/old"}"#,
        )
        .unwrap();
        state.theme = Theme::Dark;
        state.save(&path).unwrap();
        let saved = State::load(&path);
        assert_eq!((saved.install_id, saved.welcomed), (7, true));
        assert_eq!(
            (&saved.root, saved.theme),
            (&Some("/new".into()), Theme::Dark)
        );
        assert_eq!(state, saved);
    }

    /// A version that keeps failing must be known by its tries, also when one start could not read them.
    #[test]
    fn starts_and_skipped_versions_are_counted_on() {
        let path = folder("unread-starts").join("state.json");
        let kept = r#"{"skip": ["0.5.1"], "starting": {"app": "0.5.0", "tries": 2}}"#;
        for ended_well in [false, true] {
            let _ = fs::remove_file(&path);
            fs::create_dir(&path).unwrap();
            let mut state = State::load(&path);
            state.begin_start("0.5.0");
            assert!(state.save(&path).is_err());
            state.skip.push("0.6.0".into());
            if ended_well {
                state.starting = None;
            }
            fs::remove_dir(&path).unwrap();
            fs::write(&path, kept).unwrap();
            state.save(&path).unwrap();
            let saved = State::load(&path);
            assert_eq!(saved.skip, ["0.5.1", "0.6.0"]);
            let tries = saved.starting.map(|s| s.tries);
            assert_eq!(tries, if ended_well { None } else { Some(3) });
        }
    }

    #[test]
    fn a_state_that_was_not_saved_is_tried_again_for_a_bounded_time() {
        let path = folder("again").join("state.json");
        fs::create_dir_all(path.join("in-the-way")).unwrap();
        let state = Mutex::new(State {
            welcomed: true,
            ..State::default()
        });
        assert!(state.lock().unwrap().save(&path).is_err());
        let mut waited = Duration::ZERO;
        assert!(save_again(&state, &path, |d| waited += d).is_err());
        assert!(waited > Duration::from_secs(2) && waited < Duration::from_secs(3));
        let mut tries = 0;
        let saved = save_again(&state, &path, |_| {
            tries += 1;
            assert!(state.try_lock().is_ok(), "the window waits for the state");
            if tries == 3 {
                fs::remove_dir_all(&path).unwrap();
            }
        });
        assert!(saved.is_ok() && tries == 3 && State::load(&path).welcomed);
    }

    #[cfg(windows)]
    #[test]
    fn a_choice_is_saved_and_read_while_another_program_looks_at_the_file() {
        use crate::files::tests::held::{hold, hold_for};
        let path = folder("state-held").join("state.json");
        let moment = Duration::from_millis(300);
        let state = Mutex::new(State::load(&path));
        let choose = |theme| {
            state.lock().unwrap().theme = theme;
            state.lock().unwrap().save(&path)
        };
        choose(Theme::Light).unwrap();
        let other = hold_for(&path, moment);
        assert!(choose(Theme::Dark).is_err());
        save_again(&state, &path, std::thread::sleep).unwrap();
        other.join().unwrap();
        let other = hold_for(&path, moment);
        assert_eq!(State::load(&path), *state.lock().unwrap());
        other.join().unwrap();
        let other = hold(&path);
        let mut late = State::load(&path);
        late.welcomed = true;
        let said = late.save(&path).unwrap_err().to_string();
        assert!(said.contains("Another program"), "{said}");
        drop(other);
        late.save(&path).unwrap();
        let saved = State::load(&path);
        assert_eq!((saved.theme, saved.welcomed), (Theme::Dark, true));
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
