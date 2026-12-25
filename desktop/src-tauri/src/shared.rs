//! What every part of the app shares: where things are, the saved state, and the running engine.

use rushes_desktop_core::background::Phase;
use rushes_desktop_core::background::{Work, SYSTEM_GRACE};
use rushes_desktop_core::engine::{Engine, Invocation, Ready, STOP_GRACE};
use rushes_desktop_core::environment::{self, Os};
use rushes_desktop_core::managed::{Bundle, Engines};
use rushes_desktop_core::restarts::Restarts;
use rushes_desktop_core::state::State;
use rushes_desktop_core::updates::Edits;
use rushes_desktop_core::{http, runs, updates};
use std::ffi::OsString;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager};

use crate::boot::Screen;

/// A lock that a panic elsewhere does not poison: the app must still be able to stop the engine then.
pub fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// What the engine said the last time it was asked (boot::watch).
#[derive(Clone, Debug, Default)]
pub struct Going {
    pub runs: Vec<runs::Run>,
    /// Everything that stopping it would end.
    pub work: Work,
    pub sharing: runs::Shared,
    /// The engine knows sharing.
    pub can_share: bool,
}

pub struct Shared {
    /// This app's version, as SemVer.
    pub version: String,
    /// The engine this app brings: the wheel, its requirements and engine.json.
    pub resources: PathBuf,
    /// The engine this app brings, read from there. `None` in a build that was not staged.
    pub bundle: Option<Bundle>,
    /// The `uv` program beside the app's own.
    pub uv: PathBuf,
    pub engines: Engines,
    pub logs: PathBuf,
    pub home: Option<PathBuf>,
    /// Where projects go until the user picks a folder.
    pub default_root: PathBuf,
    state_path: PathBuf,
    pub state: Mutex<State>,
    pub engine: Mutex<Option<Engine>>,
    /// The running engine's version, for the saved state.
    pub engine_version: Mutex<String>,
    /// The running engine's port, 0 without one: the window may go there and nowhere else.
    pub port: AtomicU16,
    /// The page of the running engine has finished loading, which does not say that it drew (core::drawn).
    pub loaded: AtomicBool,
    /// Counts engine starts, so the thread that watches an older one ends.
    pub launch: AtomicU64,
    pub restarts: Mutex<Restarts>,
    /// The studio page to show once the engine is there.
    pub route: Mutex<Option<String>>,
    pub screen: Mutex<Screen>,
    /// Held while the app starts an engine: one start at a time.
    pub starting: Mutex<()>,
    /// The window shows a failure, or no studio for too long, so leaving now is not a good start (state::State::begin_start).
    pub failed: AtomicBool,
    pub quitting: AtomicBool,
    pub going: Mutex<Going>,
    /// Held while the window closes or the app quits: one question at a time.
    pub closing: Mutex<()>,
    /// A Mac runs the app from the disk image, not from Applications (core::environment::not_installed).
    pub not_installed: bool,
    /// The person was told so and goes on all the same, until the next start.
    pub stays: AtomicBool,
    /// The background update check was started.
    pub updating: AtomicBool,
}

impl Shared {
    pub fn new(app: &AppHandle) -> Result<Shared, Box<dyn std::error::Error>> {
        let paths = app.path();
        let data = paths.app_local_data_dir()?;
        let logs = paths.app_log_dir()?;
        fs::create_dir_all(&data)?;
        fs::create_dir_all(&logs)?;
        let resources = paths.resource_dir()?.join("engine");
        let uv = std::env::current_exe()?.with_file_name(if cfg!(windows) {
            "rushes-uv.exe"
        } else {
            "rushes-uv"
        });
        let home = paths.home_dir().ok();
        let videos = paths
            .video_dir()
            .ok()
            .or_else(|| home.clone())
            .unwrap_or_else(|| data.clone());
        let state_path = data.join("state.json");
        Ok(Shared {
            version: app.package_info().version.to_string(),
            bundle: Bundle::read(&resources).ok(),
            resources,
            uv,
            engines: Engines::new(data),
            logs,
            home,
            default_root: videos.join("Rushes"),
            state: Mutex::new(State::load(&state_path)),
            state_path,
            engine: Mutex::new(None),
            engine_version: Mutex::new(String::new()),
            port: AtomicU16::new(0),
            loaded: AtomicBool::new(false),
            launch: AtomicU64::new(0),
            restarts: Mutex::new(Restarts::default()),
            route: Mutex::new(None),
            screen: Mutex::new(Screen::default()),
            starting: Mutex::new(()),
            failed: AtomicBool::new(false),
            quitting: AtomicBool::new(false),
            going: Mutex::new(Going::default()),
            closing: Mutex::new(()),
            not_installed: environment::not_installed(
                Os::current(),
                &std::env::current_exe()?,
                |p| p.is_symlink(),
            ),
            stays: AtomicBool::new(false),
            updating: AtomicBool::new(false),
        })
    }

    /// Change the saved state. A disk that cannot be written to is noted, never fatal.
    pub fn change(&self, f: impl FnOnce(&mut State)) {
        let mut state = lock(&self.state);
        f(&mut state);
        if let Err(e) = state.save(&self.state_path) {
            self.log(&format!("the app's state was not saved: {e}"));
        }
    }

    /// A line in app.log.
    pub fn log(&self, line: &str) {
        let seconds = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        if let Ok(mut file) = OpenOptions::new()
            .create(true)
            .append(true)
            .open(self.logs.join("app.log"))
        {
            let _ = writeln!(file, "{seconds} {line}");
        }
    }

    /// The engine's log, with the one of the start before kept beside it.
    pub fn engine_log(&self) -> io::Result<File> {
        let path = self.logs.join("engine.log");
        let _ = fs::rename(&path, self.logs.join("engine.before.log"));
        File::create(path)
    }

    /// PATH as the engine gets it.
    pub fn path(&self) -> OsString {
        let local = std::env::var_os("LOCALAPPDATA").map(PathBuf::from);
        let home = self.home.clone().unwrap_or_default();
        let mut folders = environment::program_folders(Os::current(), &home, local.as_deref());
        folders.push(self.engines.ffmpeg_folder()); // last: an FFmpeg of the user's own comes first
        let mut path = std::env::var_os("PATH").unwrap_or_default();
        for (key, value) in self.appimage_changes() {
            if key == "PATH" {
                path = value.unwrap_or_default().into();
            }
        }
        environment::extended_path(&path, &folders)
    }

    fn appimage_changes(&self) -> Vec<(String, Option<String>)> {
        let appdir = std::env::var("APPDIR").unwrap_or_default();
        let vars = std::env::vars_os()
            .filter_map(|(k, v)| Some((k.into_string().ok()?, v.into_string().ok()?)));
        environment::without_appimage(vars, &appdir)
    }

    /// `invocation` with the environment a program outside the app needs.
    pub fn outside(&self, mut invocation: Invocation) -> Invocation {
        invocation
            .env_remove
            .extend(environment::NEVER_INHERITED.iter().map(OsString::from));
        for (key, value) in self.appimage_changes() {
            match value {
                _ if key == "PATH" => {}
                Some(value) => invocation.env.push((key.into(), value.into())),
                None => invocation.env_remove.push(key.into()),
            }
        }
        invocation.env.push(("PATH".into(), self.path()));
        invocation
    }

    pub fn ready(&self) -> Option<Ready> {
        lock(&self.engine).as_ref().map(|e| e.ready.clone())
    }

    /// Whether this computer is shared, and how many jobs of others run here. They are not in `/api/runs`.
    pub fn sharing(&self, ready: &Ready) -> Option<runs::Shared> {
        http::get(ready, "/api/sharing", Duration::from_secs(2))
            .ok()
            .and_then(|answer| runs::sharing(&answer.body))
    }

    /// What the engine says that stopping it would end: one answer for everything it does (`rushes.serve.going`). `None`
    /// when it does not say, so it may be busy.
    pub fn asked_work(&self, ready: &Ready, timeout: Duration) -> Option<Work> {
        let answer = http::get(ready, "/api/going", timeout).ok()?;
        if answer.status != 404 {
            return (answer.status == 200)
                .then(|| Work::parse(&answer.body))
                .flatten();
        }
        // an engine from before it, which the app may have gone back to
        let runs = http::get(ready, "/api/runs", timeout)
            .ok()
            .and_then(|a| runs::parse(&a.body))?;
        let sharing = http::get(ready, "/api/sharing", timeout).ok()?;
        let jobs = if sharing.status == 404 {
            0
        } else {
            runs::sharing(&sharing.body)?.jobs
        };
        Some(Work {
            runs: runs.iter().filter(|r| r.is_live()).count(),
            jobs,
            ..Work::default()
        })
    }

    /// Nothing would be lost by stopping the engine now, for sure: an engine that does not answer may be busy.
    pub fn is_idle(&self) -> bool {
        self.ready().is_none_or(|ready| {
            self.asked_work(&ready, Duration::from_secs(5))
                .is_some_and(Work::is_none)
        })
    }

    /// Let the engine take no new work, and say in the same answer what goes on: nothing means that nothing can begin
    /// either, so it may be stopped. Otherwise it takes work again. It also does by itself after a minute. `None`: it did
    /// not say, so it may be busy.
    pub fn close_to_work(&self) -> Option<Work> {
        let Some(ready) = self.ready() else {
            return Some(Work::default());
        };
        let work = match self.set_closed(&ready, true) {
            Ok(answer) if answer.status == 200 => Work::parse(&answer.body),
            // an engine from before it cannot be closed
            Ok(answer) if matches!(answer.status, 404 | 405) => {
                return self.asked_work(&ready, Duration::from_secs(5))
            }
            _ => None,
        };
        if !work.is_some_and(Work::is_none) {
            let _ = self.set_closed(&ready, false);
        }
        work
    }

    /// The user agreed to stop what goes on: nothing else may begin until the engine is stopped.
    pub fn close_for_good(&self) {
        if let Some(ready) = self.ready() {
            let _ = self.set_closed(&ready, true);
        }
    }

    /// What an update to a version with these steps would make again (`rushes.open_edit`). `wait`: whether it waits for
    /// those edits from now on; the engine keeps that on disk. `None`: the engine did not say.
    pub fn edits(&self, steps: Option<serde_json::Value>, wait: Option<bool>) -> Option<Edits> {
        let Some(ready) = self.ready() else {
            // it starts or stops now: ask again later. One that does not start has nobody to ask, and an update may be
            // what repairs it
            if crate::boot::phase(self) != Phase::NeedsYou {
                return None;
            }
            return Some(Edits {
                say: None,
                waits: true,
            });
        };
        let mut body = serde_json::json!({ "steps": steps });
        if let Some(wait) = wait {
            body["wait"] = wait.into();
        }
        let answer = http::post(
            &ready,
            "/api/updates/edits",
            &body.to_string(),
            Duration::from_secs(30),
        )
        .ok()?;
        updates::edits(answer.status, &answer.body)
    }

    fn set_closed(&self, ready: &Ready, closed: bool) -> io::Result<http::Answer> {
        let body = format!("{{\"closed\": {closed}}}");
        http::post(ready, "/api/going", &body, Duration::from_secs(3))
    }

    /// Stop the engine, which cancels its runs.
    pub fn stop_engine(&self) {
        self.stop_engine_within(STOP_GRACE);
    }

    fn stop_engine_within(&self, grace: Duration) {
        self.launch.fetch_add(1, Ordering::SeqCst);
        self.port.store(0, Ordering::SeqCst);
        *lock(&self.going) = Going::default();
        let engine = lock(&self.engine).take();
        if let Some(mut engine) = engine {
            if !engine.stop(grace) {
                self.log("the engine did not stop by itself and was ended");
            }
        }
    }

    /// The app ends. Quit has stopped the engine before (window::quit), so one that still runs means that the system
    /// logs out or shuts down (background::Event::SystemEnds): nothing is asked, and it gets little time.
    pub fn close(&self) {
        self.quitting.store(true, Ordering::SeqCst);
        self.stop_engine_within(SYSTEM_GRACE);
        if !self.failed.load(Ordering::SeqCst) {
            self.change(|state| state.starting = None); // it ran until it was closed: not a failed start
        }
    }
}
