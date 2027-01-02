//! From opening the app to the studio: the first screen, the engine, and what to do when one of them fails.
//!
//! `start` runs in a thread of its own and walks the steps in order. A step that needs an answer shows a screen and
//! ends; the button changes the saved state and calls `launch` again, which walks the same steps past it. So there is
//! one path through, however often it is interrupted.

use rushes_desktop_core::background::Phase;
use rushes_desktop_core::compat::{is_nightly, python_version, Old};
use rushes_desktop_core::drawn::{self, Drawing, Step};
use rushes_desktop_core::engine::{
    version_of, Engine, Invocation, Launcher, Ready, StartError, START_TIMEOUT,
};
use rushes_desktop_core::environment::find_program;
use rushes_desktop_core::http;
use rushes_desktop_core::managed::Bundle;
use rushes_desktop_core::runs::{self, Watcher};
use rushes_desktop_core::state::Theme;
use rushes_desktop_core::updates;
use serde::Serialize;
use std::fs;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::atomic::Ordering;
use std::thread;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;

use crate::shared::{lock, Shared};
use crate::{parts, update, window};

/// How to install on a Mac, with pictures. The disk image names the same address.
const MAC_STEPS: &str = "https://rushes.cloud/install/mac";

/// What the start page shows (shell/boot.js draws it).
#[derive(Clone, Debug, Default, Serialize)]
pub struct Screen {
    title: String,
    detail: String,
    log: Vec<String>,
    busy: bool,
    done: u64,
    total: u64,
    buttons: Vec<Button>,
    tick: Option<Tick>,
    /// The studio's theme, which the page cannot read itself (set by `boot_state`).
    theme: Theme,
}

#[derive(Clone, Debug, Serialize)]
struct Button {
    id: &'static str,
    label: String,
    primary: bool,
}

#[derive(Clone, Debug, Serialize)]
struct Tick {
    label: String,
    on: bool,
}

impl Screen {
    fn new(title: impl Into<String>, detail: impl Into<String>) -> Self {
        Screen {
            title: title.into(),
            detail: detail.into(),
            ..Screen::default()
        }
    }

    fn busy(title: impl Into<String>, detail: impl Into<String>) -> Self {
        Screen {
            busy: true,
            ..Screen::new(title, detail)
        }
    }

    /// The first button of a screen is its main one.
    fn button(mut self, id: &'static str, label: impl Into<String>) -> Self {
        let primary = self.buttons.is_empty();
        self.buttons.push(Button {
            id,
            label: label.into(),
            primary,
        });
        self
    }

    fn button_if(self, when: bool, id: &'static str, label: impl Into<String>) -> Self {
        if when {
            self.button(id, label)
        } else {
            self
        }
    }
}

fn show(shared: &Shared, screen: Screen) {
    *lock(&shared.screen) = screen;
}

pub fn phase(shared: &Shared) -> Phase {
    if shared.ready().is_some() {
        return Phase::Ready;
    }
    let screen = lock(&shared.screen);
    if screen.busy || screen.buttons.is_empty() {
        Phase::Starting
    } else {
        Phase::NeedsYou
    }
}

/// Where an engine came from decides what to do when it does not start.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Source {
    /// The program the user named.
    Own,
    /// Installed by this app.
    Managed,
    /// A `rushes` on the PATH of exactly this version.
    Path,
}

struct Choice {
    source: Source,
    launcher: Launcher,
    /// Known before it starts only for an engine this app installed.
    version: Option<String>,
}

// ------------------------------------------------------------------------------------------------ the start page

#[tauri::command]
pub fn boot_state(shared: State<'_, Shared>) -> Screen {
    let theme = lock(&shared.state).theme;
    Screen {
        theme,
        ..lock(&shared.screen).clone()
    }
}

#[tauri::command]
pub fn boot_action(app: AppHandle, shared: State<'_, Shared>, id: String, ticked: Option<bool>) {
    // only a button that is on the screen, once
    let known = {
        let mut screen = lock(&shared.screen);
        let known = screen.buttons.iter().any(|b| b.id == id);
        if known && id != "logs" && id != "move-steps" {
            screen.buttons.clear();
        }
        known
    };
    if !known {
        return;
    }
    match id.as_str() {
        "welcome" => {
            shared.change(|s| {
                s.welcomed = true;
                s.auto_update = ticked.unwrap_or(s.auto_update);
            });
            crate::menu::show_auto_update(&app);
            launch(&app);
        }
        "move-steps" => {
            if let Err(e) = app.opener().open_url(MAC_STEPS, None::<&str>) {
                shared.log(&format!("the install steps did not open: {e}"));
            }
        }
        "stay" => {
            shared.stays.store(true, Ordering::SeqCst);
            launch(&app);
        }
        "builtin" => {
            shared.change(|s| s.engine = None);
            launch(&app);
        }
        "reinstall" => {
            if let Some(bundle) = &shared.bundle {
                shared.engines.forget(&bundle.version);
            }
            launch(&app);
        }
        "update" => update::by_hand(&app),
        "install-update" => update::from_start(&app),
        "downloads" => update::downloads(&app),
        "leave-update" => update::leave(&app),
        "stop-update" => update::stop(&app),
        "rollback" => update::go_back(&app),
        "retry-version" => {
            shared.change(|s| s.starting = None);
            launch(&app);
        }
        "logs" => show_logs(&app),
        "quit" => window::quit(&app),
        _ => launch(&app), // "retry"
    }
}

/// The update can also be requested before the studio is available.
pub(crate) fn show_update(shared: &Shared, t: &updates::Told) {
    use updates::Phase::*;
    let why = t.why.as_deref().unwrap_or_default();
    let next = t.next.as_deref().unwrap_or_default();
    let screen = match t.phase {
        Idle => return,
        Checking if t.rollback => Screen::busy(
            format!("Going back to Rushes {next}"),
            "Checking this version.",
        ),
        Checking => Screen::busy(
            "Checking for updates",
            "Looking for the newest version of Rushes.",
        ),
        Downloading => Screen {
            done: t.done,
            total: t.total,
            ..Screen::busy(
                if t.rollback {
                    format!("Going back to Rushes {next}")
                } else {
                    format!("Updating Rushes to {next}")
                },
                "Downloading the update.",
            )
        },
        Installing if t.rollback => Screen::busy(
            format!("Going back to Rushes {next}"),
            "Installing the checked version.",
        ),
        Installing => Screen::busy("Updating Rushes", "Installing the checked update."),
        Waiting | Soon => Screen::busy(
            "Updating Rushes",
            if t.phase == Waiting {
                "Rushes can restart when your work finishes.".into()
            } else {
                format!("Rushes will restart in {} seconds.", t.seconds)
            },
        )
        .button("stop-update", "Not now"),
        Available | Ready => Screen::new(
            format!("Rushes {next} is available"),
            t.summary.as_deref().unwrap_or_default(),
        )
        .button("install-update", "Update and restart"),
        Newest => Screen::new(format!("Rushes {} is up to date", t.version), why),
        Failed | Cannot => Screen::new("Rushes could not update", why)
            .button_if(
                t.phase == Failed,
                if t.rollback { "rollback" } else { "update" },
                "Try again",
            )
            .button("downloads", "Open the release page"),
    };
    let busy = screen.busy;
    show(shared, screen.button_if(!busy, "leave-update", "Back"));
}

pub fn show_logs(app: &AppHandle) {
    let shared = app.state::<Shared>();
    if let Err(e) = app
        .opener()
        .open_path(shared.logs.to_string_lossy(), None::<&str>)
    {
        shared.log(&format!("the log folder did not open: {e}"));
    }
}

// ------------------------------------------------------------------------------------------------ the way to the studio

/// Start, or start again, in the background.
pub fn launch(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        let Ok(_only_one) = shared.starting.try_lock() else {
            return;
        };
        restart(&app, &shared);
    });
}

/// The caller holds `shared.starting` across the last idle check and the switch.
pub(crate) fn restart(app: &AppHandle, shared: &Shared) {
    shared.failed.store(false, Ordering::SeqCst);
    show(shared, Screen::busy("Opening Rushes", ""));
    window::show_start_page(app);
    shared.stop_engine();
    start(app, shared);
}

pub(crate) fn start(app: &AppHandle, shared: &Shared) {
    if shared.not_installed && !shared.stays.load(Ordering::SeqCst) {
        return show(
            shared,
            Screen::new(
                "Move Rushes to Applications first",
                "Rushes is still running from the download. It cannot update itself from there.\n\n1. Quit Rushes.\n2. In the Rushes window, drag Rushes to Applications.\n3. Open Rushes from Applications. Your Mac may ask once more whether to open it.",
            )
            .button("quit", "Quit Rushes")
            .button("move-steps", "Show the steps")
            .button("stay", "Continue anyway"),
        );
    }
    let state = lock(&shared.state).clone();
    if let Some(before) = state.rollback(&shared.version) {
        shared.failed.store(true, Ordering::SeqCst);
        let (text, button) = if is_nightly(before) {
            (
                "This nightly does not work on this computer. You can go back to the newest release; your projects stay as they are.".into(),
                "Go back to the release".into(),
            )
        } else {
            (
                format!("Version {before} worked on this computer. You can go back to it; your projects stay as they are."),
                format!("Go back to {before}"),
            )
        };
        return show(
            shared,
            Screen::new(
                format!("Rushes {} did not open the studio", shared.version),
                text,
            )
            .button("rollback", button)
            .button("retry-version", "Try again")
            .button("logs", "Show the logs"),
        );
    }

    if state.welcomed && !shared.updating.load(Ordering::SeqCst) {
        update::opened(app);
    }
    let choice = choose(shared, &state.engine);
    if !state.welcomed {
        let installs = if choice.is_none() {
            "Rushes edits on this computer: your footage is not uploaded.\n\nThe engine needs about 2 GB on disk. Optional downloads are available later in Hardware."
        } else {
            "Rushes edits on this computer: your footage is not uploaded."
        };
        let mut screen = Screen::new("Welcome to Rushes", installs).button("welcome", "Continue");
        screen.tick = Some(Tick {
            label: "Look for updates automatically. Rushes asks GitHub for the newest version and sends nothing about you or your videos.".into(),
            on: state.auto_update,
        });
        return show(shared, screen);
    }

    let root = match library(shared) {
        Ok(root) => root,
        Err(e) => {
            return fail(
                shared,
                Screen::new("The projects folder could not be made", e)
                    .button("retry", "Try again"),
            );
        }
    };

    let mut error = None;
    if let Some(choice) = choice {
        match open_current(app, shared, &choice, &root) {
            Ok(()) => return,
            // the one on the PATH may lack the studio's packages: the app brings its own
            Err(_) if choice.source == Source::Path => {}
            Err(e) => error = Some((choice.source, e)),
        }
    }
    if error.is_none() {
        let Some(bundle) = &shared.bundle else {
            return fail(
                shared,
                Screen::new(
                    "This build has no engine",
                    "Build the app with scripts/desktop_stage.py, or set RUSHES_DESKTOP_ENGINE.",
                )
                .button("retry", "Try again"),
            );
        };
        match install(shared, bundle) {
            Ok(()) => {
                let choice = managed(shared, &bundle.version);
                match open_current(app, shared, &choice, &root) {
                    Ok(()) => return,
                    Err(e) => error = Some((Source::Managed, e)),
                }
            }
            Err(why) => {
                if with_engine_before(app, shared, &root) {
                    return;
                }
                return fail(
                    shared,
                    Screen {
                        log: why.lines().map(str::to_owned).collect(),
                        ..Screen::new(
                            "The engine could not be installed",
                            "Your projects are safe. You can try again.",
                        )
                    }
                    .button("retry", "Try again")
                    .button("logs", "Show the logs"),
                );
            }
        }
    }
    if let Some((source, error)) = error {
        if source == Source::Managed && with_engine_before(app, shared, &root) {
            return;
        }
        explain(shared, source, &error);
    }
}

fn fail(shared: &Shared, screen: Screen) {
    shared.failed.store(true, Ordering::SeqCst);
    shared.log(&format!("{}: {}", screen.title, screen.detail));
    show(shared, screen);
}

fn explain(shared: &Shared, source: Source, error: &StartError) {
    let own = source == Source::Own;
    let screen = match error {
        StartError::Incompatible { old: Old::App, version } => Screen::new(
            "Rushes needs an update",
            format!("The engine {version} on this computer is newer than this app ({}) can show.", shared.version),
        )
        .button("update", "Update Rushes")
        .button_if(own, "builtin", "Use the app's own engine"),
        StartError::Incompatible { old: Old::Engine, .. } if own => Screen::new(
            "Your engine needs an update",
            "The rushes program you chose is older than this app can show. Update it the way you installed it, or use the engine that came with the app.",
        )
        .button("builtin", "Use the app's own engine")
        .button("retry", "I updated it"),
        other => Screen::new("The engine did not start", other.to_string())
            .button("retry", "Try again")
            .button_if(own, "builtin", "Use the app's own engine")
            .button_if(source == Source::Managed, "reinstall", "Install the engine again")
            .button("logs", "Show the logs"),
    };
    fail(shared, screen);
}

/// The folder the engine serves, made on the first start.
fn library(shared: &Shared) -> Result<PathBuf, String> {
    if let Some(root) = lock(&shared.state).root.clone().filter(|r| r.is_dir()) {
        return Ok(root);
    }
    let root = shared.default_root.clone();
    fs::create_dir_all(&root).map_err(|e| format!("{}: {e}", root.display()))?;
    shared.change(|s| s.root = Some(root.clone()));
    Ok(root)
}

// ------------------------------------------------------------------------------------------------ engines

fn managed(shared: &Shared, version: &str) -> Choice {
    Choice {
        source: Source::Managed,
        launcher: shared.engines.launcher(version),
        version: Some(version.into()),
    }
}

/// The engine to use: the user's own, else the one this app installed, else one on the PATH that is the same version.
/// `None`: install it.
fn choose(shared: &Shared, own: &Option<PathBuf>) -> Option<Choice> {
    if let Some(program) = std::env::var_os("RUSHES_DESKTOP_ENGINE")
        .map(PathBuf::from)
        .or_else(|| own.clone())
    {
        return Some(Choice {
            source: Source::Own,
            launcher: Launcher::Program(program),
            version: None,
        });
    }
    if let Some(bundle) = shared
        .bundle
        .as_ref()
        .filter(|b| shared.engines.may_start(b))
    {
        return Some(managed(shared, &bundle.version));
    }
    let path = shared.path();
    let launcher = Launcher::Program(find_program("rushes", &path)?);
    let version = version_of(&launcher, &[("PATH".into(), path)])?;
    (version == python_version(&shared.version)).then_some(Choice {
        source: Source::Path,
        launcher,
        version: Some(version),
    })
}

/// Only the current managed installation may be changed. Old engines, PATH and custom engines stay as supplied.
fn open_current(
    app: &AppHandle,
    shared: &Shared,
    choice: &Choice,
    root: &std::path::Path,
) -> Result<(), StartError> {
    let base = shared.outside(choice.launcher.serve(root));
    let Some(bundle) = shared
        .bundle
        .as_ref()
        .filter(|_| choice.source == Source::Managed)
    else {
        return open_studio(app, shared, choice, base.env("RUSHES_DESKTOP", "external"));
    };
    if !shared.engines.is_installed(&bundle.version, Some(bundle)) {
        // Another wheel of this version is still in use. Do not change it.
        return open_studio(app, shared, choice, base.env("RUSHES_DESKTOP", "cpu"));
    }
    let updates = if crate::update::cannot(app).is_none() {
        "menu"
    } else if cfg!(target_os = "linux") && std::env::var_os("APPIMAGE").is_none() {
        "package"
    } else {
        "installer"
    };
    let base = base
        .env("RUSHES_UPDATE_METHOD", updates)
        .env("RUSHES_DESKTOP_STATE", shared.state_path.as_os_str())
        .env("RUSHES_MANAGED", "1");
    let engines = &shared.engines;
    let version = &bundle.version;
    // Only the managed server installs into this environment. Its scripts include ffmpeg-normalize.
    let mut base = base.env("RUSHES_UV", shared.uv.as_os_str());
    let python = engines.python(version);
    let inherited = parts::engine_path(shared);
    let path = python
        .parent()
        .into_iter()
        .map(std::path::Path::to_path_buf)
        .chain(
            [engines.scripts(version)]
                .into_iter()
                .filter(|p| p.is_dir()),
        )
        .chain(std::env::split_paths(&inherited));
    if let Ok(path) = std::env::join_paths(path) {
        base = base.env("PATH", path);
    }
    if cfg!(target_os = "macos") {
        // The engine checks Core ML availability itself, alongside the other backends.
        return open_studio(app, shared, choice, base.env("RUSHES_DESKTOP", "coreml"));
    }
    let mut cpu = base.clone().env("RUSHES_DESKTOP", "cpu");
    if let Some(mb) = parts::download_size(bundle) {
        if engines.graphics(version) == "cuda" {
            let gpu = engines.graphics_env(version, base);
            match open_studio(app, shared, choice, gpu) {
                Ok(()) => return Ok(()),
                Err(e) => {
                    shared.log(&format!("NVIDIA engine did not start: {e}"));
                    engines.discard_graphics(bundle);
                }
            }
        }
        cpu = cpu.env("RUSHES_GRAPHICS_MB", mb.to_string());
    }
    open_studio(app, shared, choice, cpu)
}

/// Start the engine and point the window at it.
fn open_studio(
    app: &AppHandle,
    shared: &Shared,
    choice: &Choice,
    invocation: Invocation,
) -> Result<(), StartError> {
    show(
        shared,
        Screen::busy(
            "Starting the engine",
            "The first start after an install takes longest.",
        ),
    );
    let log = shared
        .engine_log()
        .map_err(|e| StartError::Spawn(e.to_string()))?;
    let engine = Engine::start(&invocation, log, START_TIMEOUT)?;
    let ready = engine.ready.clone();
    // the page, not only the port: an engine without its studio must not count as a good start
    match http::get(&ready, "/", Duration::from_secs(20)) {
        Ok(answer) if answer.status == 200 => {}
        Ok(answer) => {
            return Err(StartError::Output(format!(
                "the studio answered {}",
                answer.status
            )))
        }
        Err(e) => {
            return Err(StartError::Output(format!(
                "the studio did not answer: {e}"
            )))
        }
    }
    let version = ready
        .version
        .clone()
        .or_else(|| choice.version.clone())
        .unwrap_or_default();
    shared.log(&format!(
        "engine {version} ({:?}) runs as process {}",
        choice.source,
        engine.pid()
    ));
    shared.parts.set_managed(
        invocation
            .env
            .iter()
            .any(|(key, _)| key == "RUSHES_MANAGED"),
    );
    *lock(&shared.engine_version) = version;
    *lock(&shared.engine) = Some(engine);
    shared.port.store(ready.port, Ordering::SeqCst);
    shared.loaded.store(false, Ordering::SeqCst);
    let launch = shared.launch.fetch_add(1, Ordering::SeqCst) + 1;
    let route = lock(&shared.route).take();
    let previous = choice.version.as_deref().filter(|v| {
        choice.source == Source::Managed && shared.bundle.as_ref().is_some_and(|b| b.version != *v)
    });
    window::show_studio(app, &ready.studio_url(route.as_deref()), previous);
    let watched = app.clone();
    thread::spawn(move || watch(&watched, launch));
    let awaited = app.clone();
    thread::spawn(move || await_studio(&awaited, launch, &ready));
    Ok(())
}

/// After an update whose engine cannot be installed or does not start: the engine from before, when this app can still
/// show it. The next start tries the new one again.
fn with_engine_before(app: &AppHandle, shared: &Shared, root: &std::path::Path) -> bool {
    let Some(bundle) = &shared.bundle else {
        return false;
    };
    let before = lock(&shared.state)
        .engine_before(&bundle.version)
        .map(str::to_string);
    let Some(before) = before.filter(|v| shared.engines.is_installed(v, None)) else {
        return false;
    };
    let choice = managed(shared, &before);
    let invocation = shared
        .outside(choice.launcher.serve(root))
        .env("RUSHES_DESKTOP", "cpu");
    if open_studio(app, shared, &choice, invocation).is_err() {
        return false;
    }
    shared.log(&format!(
        "Engine {} did not start. Using {before} until the next start.",
        bundle.version
    ));
    true
}

/// Install the engine this app brings. The error is what the last step said.
fn install(shared: &Shared, bundle: &Bundle) -> Result<(), String> {
    let title = if lock(&shared.state).good.is_some() {
        "Finishing the update"
    } else {
        "Setting up Rushes"
    };
    show(shared, Screen::busy(title, ""));
    let steps = shared
        .engines
        .install_steps(bundle, &shared.resources, &shared.uv)
        .map_err(|e| e.to_string())?;
    let total = steps.len() as u64;
    for (i, step) in steps.into_iter().enumerate() {
        show(
            shared,
            Screen {
                done: i as u64,
                total,
                ..Screen::busy(title, format!("{} · Step {} of {total}", step.says, i + 1))
            },
        );
        let mut invocation = shared.outside(step.invocation);
        invocation.env.push(("NO_COLOR".into(), "1".into()));
        run_shown(shared, &mut invocation.command())?;
    }
    let state = lock(&shared.state);
    shared
        .engines
        .mark_installed(bundle, state.engine_before(&bundle.version))
        .map_err(|e| e.to_string())
}

/// Run a program and show the last lines it prints.
fn run_shown(shared: &Shared, command: &mut std::process::Command) -> Result<(), String> {
    const SHOWN: usize = 5;
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("{}: {e}", command.get_program().to_string_lossy()))?;
    let mut last: Vec<String> = Vec::new();
    if let Some(stderr) = child.stderr.take() {
        for line in BufReader::new(stderr).split(b'\n').map_while(Result::ok) {
            let line = String::from_utf8_lossy(&line).trim().to_string();
            if line.is_empty() {
                continue;
            }
            shared.log(&line);
            last.push(line);
            if last.len() > SHOWN {
                last.remove(0);
            }
            lock(&shared.screen).log = last.clone();
        }
    }
    match child.wait() {
        Ok(status) if status.success() => Ok(()),
        Ok(_) | Err(_) if !last.is_empty() => Err(last.join("\n")),
        Ok(status) => Err(format!("It ended with {status}.")),
        Err(e) => Err(e.to_string()),
    }
}

// ------------------------------------------------------------------------------------------------ while it runs

/// Wait until the studio says that it is on screen. An empty window never counts as a good start: the start page comes
/// back and says so.
fn await_studio(app: &AppHandle, this_launch: u64, ready: &Ready) {
    let shared = app.state::<Shared>();
    let mut drawing = Drawing::default();
    loop {
        let answer = http::get(ready, "/api/studio/shown", drawn::ANSWER).ok();
        let current = shared.launch.load(Ordering::SeqCst) == this_launch;
        if !current || shared.quitting.load(Ordering::SeqCst) {
            return;
        }
        let loaded = shared.loaded.load(Ordering::SeqCst);
        match drawing.look(drawn::said(answer.as_ref()), loaded) {
            Step::Shown => {
                shared.failed.store(false, Ordering::SeqCst);
                return studio_shown(app);
            }
            Step::Wait if drawing.is_late() => shared.failed.store(true, Ordering::SeqCst),
            Step::Wait => {}
            Step::Empty => break,
        }
        thread::sleep(drawn::EVERY);
    }
    let _only_one = lock(&shared.starting);
    // another start may have begun in the meantime
    if shared.launch.load(Ordering::SeqCst) != this_launch {
        return;
    }
    shared.log(&why_empty(ready));
    *lock(&shared.route) = window::current_route(app);
    shared.stop_engine();
    window::show_start_page(app);
    fail(
        &shared,
        Screen::new(
            "The studio did not appear",
            "The engine runs, but the window stayed empty. A setting or another program on this computer may be blocking the studio's files. Your projects are safe.",
        )
        .button("retry", "Try again")
        .button("logs", "Open the log"),
    );
}

/// A line for the log: what the window was given.
fn why_empty(ready: &Ready) -> String {
    let get = |path: &str| http::get(ready, path, Duration::from_secs(5));
    let page = match get("/") {
        Ok(page) => page,
        Err(e) => return format!("the studio did not draw, and its page does not load: {e}"),
    };
    let Some(script) = drawn::script(&page.body) else {
        return "the studio did not draw: its page names no script".into();
    };
    match get(script) {
        Ok(answer) => format!(
            "the studio did not draw: its script {script} came with status {} as {:?}, {} bytes",
            answer.status,
            answer.kind,
            answer.body.len()
        ),
        Err(e) => format!("the studio did not draw: its script {script} does not load: {e}"),
    }
}

/// The studio is on screen (`await_studio`): this app and this engine work.
fn studio_shown(app: &AppHandle) {
    let shared = app.state::<Shared>();
    let engine = lock(&shared.engine_version).clone();
    let before = lock(&shared.state)
        .good
        .as_ref()
        .map(|g| g.engine.clone())
        .unwrap_or_default();
    shared.change(|s| s.studio_shown(&shared.version, &engine));
    if let Some(ready) = shared.ready() {
        window::follow_studio_theme(app, &ready);
    }
    if !shared.updating.swap(true, Ordering::SeqCst) {
        // An idle switch starts another engine. Its second draw must not prune the version before this update.
        if let Some(bundle) = &shared.bundle {
            shared.engines.prune(&[&bundle.version, &engine, &before]);
        }
        update::in_background(app);
    }
    parts::discover(app);
}

/// Look at the engine every moment: start it again when it crashed, note what it does, and tell the user when a run
/// ended or needs an answer while the window is hidden.
fn watch(app: &AppHandle, this_launch: u64) {
    let shared = app.state::<Shared>();
    let mut watcher = Watcher::default();
    let mut look = 0u32;
    loop {
        let hidden = window::is_hidden(app);
        thread::sleep(Duration::from_millis(if hidden { 3000 } else { 1500 }));
        if shared.launch.load(Ordering::SeqCst) != this_launch
            || shared.quitting.load(Ordering::SeqCst)
        {
            return;
        }
        let ready = {
            let mut engine = lock(&shared.engine);
            let Some(engine) = engine.as_mut() else {
                return;
            };
            match engine.ended() {
                None => engine.ready.clone(),
                Some(status) => {
                    shared.log(&format!("the engine ended by itself: {status}"));
                    break;
                }
            }
        };
        // a theme chosen in the studio reaches the title bar within this moment
        if !hidden {
            window::follow_studio_theme(app, &ready);
        }
        look = (look + 1) % 3;
        if look == 1 {
            let sharing = shared.sharing(&ready);
            let mut going = lock(&shared.going);
            going.can_share = sharing.is_some();
            going.sharing = sharing.unwrap_or_default();
        }
        let Some(all) = http::get(&ready, "/api/runs", Duration::from_secs(5))
            .ok()
            .and_then(|answer| runs::parse(&answer.body))
        else {
            continue;
        };
        let notices = watcher.update(&all);
        let work = shared.asked_work(&ready, Duration::from_secs(5));
        {
            let mut going = lock(&shared.going);
            going.runs = all;
            if let Some(work) = work {
                going.work = work;
            } // no answer: as before
        }
        if window::is_hidden(app) {
            for notice in notices {
                notify(app, &notice.title, &notice.body);
            }
        }
    }
    // it crashed: back to the same page with a new engine, unless that keeps happening
    if lock(&shared.restarts).allow(Instant::now()) {
        *lock(&shared.route) = window::current_route(app);
        launch(app);
    } else {
        window::show_start_page(app);
        explain(&shared, Source::Managed, &StartError::Exited(None));
    }
}

pub fn notify(app: &AppHandle, title: &str, body: &str) {
    if let Err(e) = app.notification().builder().title(title).body(body).show() {
        app.state::<Shared>()
            .log(&format!("a notification was not shown: {e}"));
    }
}
