//! From opening the app to the studio: the first screen, FFmpeg, the engine, and what to do when one of them fails.
//!
//! `start` runs in a thread of its own and walks the steps in order. A step that needs an answer shows a screen and
//! ends; the button changes the saved state and calls `launch` again, which walks the same steps past it. So there is
//! one path through, however often it is interrupted.

use rushes_desktop_core::compat::{python_version, Old};
use rushes_desktop_core::engine::{
    version_of, Engine, Invocation, Launcher, StartError, START_TIMEOUT,
};
use rushes_desktop_core::environment::{ffmpeg_help, find_program, Os};
use rushes_desktop_core::http;
use rushes_desktop_core::managed::Bundle;
use rushes_desktop_core::runs::{self, Watcher};
use rushes_desktop_core::state::Theme;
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
use crate::{update, window};

/// What the start page shows (shell/boot.js draws it).
#[derive(Clone, Debug, Default, Serialize)]
pub struct Screen {
    title: String,
    detail: String,
    /// A command for a terminal.
    command: Option<String>,
    log: Vec<String>,
    busy: bool,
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
        if known && id != "logs" {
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
        "ffmpeg-install" => {
            thread::spawn(move || {
                install_ffmpeg(&app);
                launch(&app);
            });
        }
        "ffmpeg-skip" => {
            shared.change(|s| s.without_ffmpeg = true);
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
        shared.failed.store(false, Ordering::SeqCst);
        show(&shared, Screen::busy("Opening Rushes", ""));
        window::show_start_page(&app);
        shared.stop_engine();
        start(&app, &shared);
    });
}

fn start(app: &AppHandle, shared: &Shared) {
    let state = lock(&shared.state).clone();
    if let Some(before) = state.rollback(&shared.version) {
        shared.failed.store(true, Ordering::SeqCst);
        return show(
            shared,
            Screen::new(
                format!("Rushes {} did not open the studio", shared.version),
                format!("Version {before} worked on this computer. You can go back to it; your projects stay as they are."),
            )
            .button("rollback", format!("Go back to {before}"))
            .button("retry-version", "Try again")
            .button("logs", "Show the logs"),
        );
    }

    let choice = choose(shared, &state.engine);
    if !state.welcomed {
        let installs = if choice.is_none() {
            "Rushes edits on this computer: your footage is not uploaded.\n\nNow it downloads its engine and the AI tools it uses (about 2 GB on disk), once. That takes a few minutes."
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

    let path = shared.path();
    if !state.without_ffmpeg && find_program("ffmpeg", &path).is_none() {
        let help = ffmpeg_help(Os::current(), &path);
        let mut screen = Screen::new(
            "Rushes needs FFmpeg",
            "FFmpeg is the free program that reads and writes the video files. It is not on this computer yet.",
        )
        .button_if(help.run.is_some(), "ffmpeg-install", "Install FFmpeg")
        .button("retry", "I installed it")
        .button("ffmpeg-skip", "Continue without it");
        screen.command = Some(help.command);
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
        match open_studio(app, shared, &choice, &root) {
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
                match open_studio(app, shared, &choice, &root) {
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
                    Screen::new("The engine could not be installed", why)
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
            "The rushes program you chose is older than this app can show. Update it the way you installed it, for example with pipx upgrade rushes, or use the engine that came with the app.",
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
        .filter(|b| shared.engines.is_installed(&b.version, Some(b)))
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

/// Start the engine and point the window at it.
fn open_studio(
    app: &AppHandle,
    shared: &Shared,
    choice: &Choice,
    root: &std::path::Path,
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
    let invocation = shared.outside(choice.launcher.serve(root));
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
    *lock(&shared.engine_version) = version;
    *lock(&shared.engine) = Some(engine);
    shared.port.store(ready.port, Ordering::SeqCst);
    let launch = shared.launch.fetch_add(1, Ordering::SeqCst) + 1;
    let route = lock(&shared.route).take();
    window::show_studio(app, &ready.studio_url(route.as_deref()));
    let watched = app.clone();
    thread::spawn(move || watch(&watched, launch));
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
    if open_studio(app, shared, &managed(shared, &before), root).is_err() {
        return false;
    }
    notify(
        app,
        "Rushes uses the engine from before",
        &format!("Engine {} did not start, so version {before} is running. Rushes tries again at the next start.", bundle.version),
    );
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
    for step in steps {
        show(shared, Screen::busy(title, step.says));
        let mut invocation = shared.outside(step.invocation);
        invocation.env.push(("NO_COLOR".into(), "1".into()));
        match run_shown(shared, &mut invocation.command()) {
            Err(why) if step.optional => shared.log(&format!("{}, skipped: {why}", step.says)),
            result => result?,
        }
    }
    shared
        .engines
        .mark_installed(bundle)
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

/// The button "Install FFmpeg": winget or Homebrew, never anything that asks for a password.
fn install_ffmpeg(app: &AppHandle) {
    let shared = app.state::<Shared>();
    let path = shared.path();
    let Some((program, args)) = ffmpeg_help(Os::current(), &path).run else {
        return;
    };
    show(
        &shared,
        Screen::busy("Installing FFmpeg", "This can take a few minutes."),
    );
    let invocation = shared.outside(Invocation::new(program).args(args));
    if let Err(e) = run_shown(&shared, &mut invocation.command()) {
        shared.log(&format!("FFmpeg was not installed: {e}")); // the next screen still says it is missing
    }
}

// ------------------------------------------------------------------------------------------------ while it runs

/// The studio is on screen (window::build): this app and this engine work.
pub fn studio_shown(app: &AppHandle) {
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
    if let Some(bundle) = &shared.bundle {
        shared.engines.prune(&[&bundle.version, &engine, &before]);
    }
    if !shared.updating.swap(true, Ordering::SeqCst) {
        update::in_background(app);
    }
}

/// Look at the engine every moment: start it again when it crashed, and tell the user when a run ended.
fn watch(app: &AppHandle, this_launch: u64) {
    let shared = app.state::<Shared>();
    let mut watcher = Watcher::default();
    loop {
        thread::sleep(Duration::from_millis(1500));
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
        window::follow_studio_theme(app, &ready);
        let Ok(answer) = http::get(&ready, "/api/runs", Duration::from_secs(5)) else {
            continue;
        };
        for notice in runs::parse(&answer.body)
            .map(|all| watcher.update(&all))
            .unwrap_or_default()
        {
            if !window::is_in_front(app) {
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
