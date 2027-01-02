//! The one window: where it may go, what is dropped on it, and how it closes.

use rushes_desktop_core::background::{self, Do, Event, Now, OnClose, Phase, HIDDEN_ARG};
use rushes_desktop_core::engine::Ready;
use rushes_desktop_core::state::Theme;
use rushes_desktop_core::{footage, http, links, signin, updates};
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use std::thread;
use tauri::webview::{DownloadEvent, NewWindowResponse, PageLoadEvent};
use tauri::{
    AppHandle, DragDropEvent, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
    Window, WindowEvent,
};
use tauri_plugin_dialog::{
    DialogExt, MessageDialogButtons, MessageDialogKind, MessageDialogResult,
};
use tauri_plugin_opener::OpenerExt;

use crate::shared::{lock, Shared};
use crate::{boot, menu, tray};

const LABEL: &str = "main";
/// The app's own page (../shell), as Tauri serves it.
const START_PAGE: &str = if cfg!(windows) {
    "http://tauri.localhost/index.html"
} else {
    "tauri://localhost/index.html"
};

/// `hidden`: the computer started Rushes, and only the icon shows.
pub fn build(app: &AppHandle, hidden: bool) -> tauri::Result<()> {
    let (goes, opens, loads, saves) = (app.clone(), app.clone(), app.clone(), app.clone());
    let theme = lock(&app.state::<Shared>().state).theme;
    WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("index.html".into()))
        .title("Rushes")
        .theme(native(theme))
        .inner_size(1440.0, 900.0)
        .min_inner_size(720.0, 560.0)
        .visible(!hidden)
        .initialization_script(crate::update::introduction(app))
        .on_navigation(move |url| {
            if is_studio(&goes, url) && url.path().starts_with(rushes_desktop_core::parts::ASKS) {
                crate::parts::asked(&goes, url);
                return false;
            }
            if is_studio(&goes, url) && url.path().starts_with(updates::ASKS) {
                crate::update::asked(&goes, url);
                return false;
            }
            if is_studio(&goes, url) && url.path() == "/desktop/setup/folder" {
                if crate::update::from_page(&goes, url) {
                    setup_folder(&goes);
                }
                return false;
            }
            if is_studio(&goes, url) && url.path() == signin::WATCH {
                if crate::update::from_page(&goes, url) {
                    watch_signin(&goes);
                }
                return false;
            }
            // an answer given in the browser arrived, such as a sign-in: the window comes back by itself
            if is_studio(&goes, url) && url.path() == updates::COME_FORWARD {
                if crate::update::from_page(&goes, url) {
                    bring_forward(&goes);
                }
                return false;
            }
            if crate::update::is_own(&goes, url) {
                return false;
            }
            let stays = is_start_page(url) || is_studio(&goes, url);
            if !stays {
                open_outside(&goes, url);
            }
            stays
        })
        .on_new_window(move |url, _features| {
            open_outside(&opens, &url); // the studio's links to the docs
            NewWindowResponse::Deny
        })
        .on_page_load(move |_window, page| {
            if matches!(page.event(), PageLoadEvent::Finished) && is_studio(&loads, page.url()) {
                loads.state::<Shared>().loaded.store(true, Ordering::SeqCst);
            }
        })
        .on_download(move |_webview, event| {
            match event {
                DownloadEvent::Requested { url, destination } => {
                    if let Ok(folder) = saves.path().download_dir() {
                        *destination = free_name(&folder, &file_name(&url));
                    }
                }
                DownloadEvent::Finished { success: true, .. } => {
                    boot::notify(&saves, "Saved", "The file is in your Downloads folder.");
                }
                _ => {}
            }
            true
        })
        .build()?;
    if hidden {
        rest(app, true);
    }
    Ok(())
}

fn window(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window(LABEL)
}

fn is_start_page(url: &Url) -> bool {
    url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost")
}

/// The studio of the engine that is running now, and no other server on this computer.
fn is_studio(app: &AppHandle, url: &Url) -> bool {
    let port = app.state::<Shared>().port.load(Ordering::SeqCst);
    port != 0
        && url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port() == Some(port)
}

/// The window's own theme (its title bar): None follows the system.
fn native(theme: Theme) -> Option<tauri::Theme> {
    match theme {
        Theme::System => None,
        Theme::Dark => Some(tauri::Theme::Dark),
        Theme::Light => Some(tauri::Theme::Light),
    }
}

/// The studio keeps its theme in a cookie (ui/src/lib/prefs.ts) and cannot tell the app: its page gets no access to
/// it (capabilities/boot.json). So the app reads the cookie, when the studio has loaded and while it is on screen. The
/// title bar follows at once, the start page whenever it shows, and state.json keeps it for the next launch.
/// Not for the main thread: reading cookies there can hang on Windows.
pub fn follow_studio_theme(app: &AppHandle, ready: &Ready) {
    let (Some(window), Ok(origin)) = (window(app), ready.origin().parse::<Url>()) else {
        return;
    };
    let cookies = match window.cookies_for_url(origin) {
        Ok(cookies) => cookies,
        Err(e) => {
            return app
                .state::<Shared>()
                .log(&format!("the studio's theme was not read: {e}"))
        }
    };
    let theme = cookies
        .iter()
        .find(|c| c.name() == Theme::COOKIE)
        .map(|c| Theme::from_studio(c.value()))
        .unwrap_or_default();
    let shared = app.state::<Shared>();
    if lock(&shared.state).theme == theme {
        return;
    }
    shared.change(|s| s.theme = theme);
    if let Err(e) = window.set_theme(native(theme)) {
        shared.log(&format!("the title bar did not change theme: {e}"));
    }
}

fn open_outside(app: &AppHandle, url: &Url) {
    // the page's questions to the app carry a key, and the engine may have just stopped or changed its port
    if crate::update::is_own(app, url) {
        return app
            .state::<Shared>()
            .log("an address meant for the app itself was not opened in the browser");
    }
    if matches!(url.scheme(), "https" | "http" | "mailto") {
        let _ = app.opener().open_url(url.as_str(), None::<&str>);
    }
}

fn navigate(app: &AppHandle, to: &str) {
    let (Some(window), Ok(url)) = (window(app), to.parse::<Url>()) else {
        return;
    };
    if let Err(e) = window.navigate(url) {
        app.state::<Shared>()
            .log(&format!("the window did not change page: {e}"));
    }
}

pub fn show_studio(app: &AppHandle, url: &str, previous: Option<&str>) {
    // A previous studio can predate the notice bridge. Its window still has a title.
    if let Some(window) = window(app) {
        let title = previous.map(|v| format!("Rushes · Using engine {v} until the next start"));
        let _ = window.set_title(title.as_deref().unwrap_or("Rushes"));
    }
    navigate(app, url);
}

pub fn show_start_page(app: &AppHandle) {
    let there = window(app)
        .and_then(|w| w.url().ok())
        .is_some_and(|u| is_start_page(&u) || u.scheme() == "about");
    if !there {
        navigate(app, START_PAGE);
    }
}

/// Run `script` in the studio's page, and in no other.
pub fn run_in_studio(app: &AppHandle, script: &str) {
    if let Some(window) = window(app).filter(|w| w.url().is_ok_and(|u| is_studio(app, &u))) {
        if let Err(e) = window.eval(script) {
            app.state::<Shared>()
                .log(&format!("the studio was not told: {e}"));
        }
    }
}

/// Show a studio page, now or once the engine is there. The engine took the token on the first load; this stays on the
/// same document, so the studio only changes its view.
pub fn go(app: &AppHandle, route: &str) {
    let shared = app.state::<Shared>();
    match shared.ready() {
        Some(ready) => navigate(app, &format!("{}/#{route}", ready.origin())),
        None => *lock(&shared.route) = Some(route.to_string()),
    }
    bring_forward(app);
}

/// The studio page on screen: what is after the `#`, still percent-encoded.
pub fn current_route(app: &AppHandle) -> Option<String> {
    let url = window(app)?.url().ok()?;
    is_studio(app, &url)
        .then(|| url.fragment().map(str::to_string))
        .flatten()
}

/// A hidden WebView can suspend JavaScript timers. Follow only an explicit sign-in,
/// on the same engine, without asking the site or reading the person's account.
fn watch_signin(app: &AppHandle) {
    use std::sync::atomic::AtomicU64;
    use std::time::{Duration, Instant};

    static WATCH: AtomicU64 = AtomicU64::new(0);
    let Some(ready) = app.state::<Shared>().ready() else {
        return;
    };
    let mine = WATCH.fetch_add(1, Ordering::SeqCst) + 1;
    let app = app.clone();
    thread::spawn(move || {
        let mut attempt = String::new();
        let until = Instant::now() + Duration::from_secs(305);
        let current = || {
            WATCH.load(Ordering::SeqCst) == mine
                && app
                    .state::<Shared>()
                    .ready()
                    .is_some_and(|now| now.port == ready.port && now.token == ready.token)
        };
        while current() && Instant::now() < until {
            if let Ok(answer) = http::get(&ready, signin::STATUS, Duration::from_secs(2)) {
                match signin::next(&answer.body, &mut attempt) {
                    signin::Next::Wait => {}
                    signin::Next::Show if current() => return bring_forward(&app),
                    _ => return,
                }
            }
            thread::sleep(Duration::from_secs(1));
        }
    });
}

pub fn bring_forward(app: &AppHandle) {
    if let Some(window) = window(app) {
        let hidden = !window.is_visible().unwrap_or(true);
        let _ = window.unminimize();
        let _ = window.show();
        rest(app, false);
        let _ = window.set_focus();
        crate::update::reopened(app, hidden);
    }
}

/// Hide the window; the engine goes on. Not for the main thread.
fn hide(app: &AppHandle) {
    let Some(window) = window(app) else { return };
    // a full screen that is hidden leaves its black space behind on a Mac, and leaving it takes a moment
    if cfg!(target_os = "macos") && window.is_fullscreen().unwrap_or(false) {
        let _ = window.set_fullscreen(false);
        thread::sleep(std::time::Duration::from_millis(1200));
    }
    let _ = window.hide();
    rest(app, true);
}

/// Let the page rest while its window is hidden: a hidden page draws nothing, its timers slow down, and the studio
/// stops asking the engine (ui/src/lib/whileVisible.ts). WebKit sees by itself that the window is gone. WebView2 has to
/// be told.
#[cfg_attr(not(windows), allow(unused_variables))]
fn rest(app: &AppHandle, resting: bool) {
    #[cfg(windows)]
    if let Some(window) = window(app) {
        let page: &tauri::Webview = window.as_ref();
        let _ = if resting { page.hide() } else { page.show() };
    }
}

/// The window was put away, and only the icon (or the Dock) brings it back.
pub fn is_away(app: &AppHandle) -> bool {
    window(app).is_some_and(|w| !w.is_visible().unwrap_or(true))
}

/// The user cannot see the studio: put away, or minimized.
pub fn is_hidden(app: &AppHandle) -> bool {
    is_away(app) || window(app).is_some_and(|w| w.is_minimized().unwrap_or(false))
}

// ------------------------------------------------------------------------------------------------ links, files, drops

pub fn open_links(app: &AppHandle, urls: &[Url]) {
    for url in urls {
        match links::route(url.as_str()) {
            Some(route) if route.is_empty() => bring_forward(app),
            Some(route) => go(app, &route),
            None => app
                .state::<Shared>()
                .log("a rushes:// link to nothing was ignored"),
        }
    }
}

/// The files and folders among the arguments of a start. Links come through the deep-link plugin.
pub fn paths_in(args: impl Iterator<Item = String>) -> Vec<PathBuf> {
    args.filter(|a| !a.starts_with('-') && !a.contains("://"))
        .map(PathBuf::from)
        .filter(|p| p.exists())
        .collect()
}

/// Rushes was started while it is open.
pub fn opened_again(app: &AppHandle, args: &[String]) {
    if args.iter().any(|a| a == HIDDEN_ARG) {
        return; // by the computer, after the user was faster
    }
    bring_forward(app);
    let paths = paths_in(args.iter().skip(1).cloned());
    if !paths.is_empty() {
        open_paths(app, paths);
    }
}

/// The web page cannot supply a path. The native dialog selects an existing folder on this computer.
fn setup_folder(app: &AppHandle) {
    let chosen = app.clone();
    let launch = app.state::<Shared>().launch.load(Ordering::SeqCst);
    app.dialog()
        .file()
        .set_title("Choose the projects folder")
        .pick_folder(move |folder| {
            let Some(path) = folder.and_then(|f| f.into_path().ok()) else {
                return;
            };
            thread::spawn(move || switch_projects(&chosen, launch, &path));
        });
}

fn switch_projects(app: &AppHandle, launch: u64, path: &Path) {
    let shared = app.state::<Shared>();
    let Ok(root) = footage::projects_folder(path) else {
        return say(app, "Cannot save here", "Choose a folder you can write to.");
    };
    let Ok(_one_question) = shared.closing.try_lock() else {
        return;
    };
    let busy = || {
        say(
            app,
            "Rushes is working",
            "Try again when the work finishes.",
        )
    };
    let Ok(_engine) = shared.starting.try_lock() else {
        return busy();
    };
    let Some(ready) = shared.ready() else {
        return busy();
    };
    // Ignore a dialog left open by a previous engine. Never close the current one during a download or update.
    if shared.launch.load(Ordering::SeqCst) != launch || shared.quitting.load(Ordering::SeqCst) {
        return;
    }
    if lock(&shared.state).root.as_ref() == Some(&root) {
        return;
    }
    if shared.parts.busy()
        || app
            .state::<crate::update::Updates>()
            .installing
            .load(Ordering::SeqCst)
        || !shared
            .close_to_work()
            .is_some_and(background::Work::is_none)
    {
        return busy();
    }
    if let Err(error) = shared.save_projects_folder(&ready, root) {
        return say(app, "Could not save the folder choice", &error.to_string());
    }
    *lock(&shared.route) = Some("/setup/projects".into());
    boot::restart(app, &shared);
}

pub fn choose_folder(app: &AppHandle) {
    let chosen = app.clone();
    app.dialog()
        .file()
        .set_title("Open a folder of footage")
        .pick_folder(move |folder| {
            if let Some(path) = folder.and_then(|f| f.into_path().ok()) {
                open_paths(&chosen, vec![path]);
            }
        });
}

/// Open footage where it is. Files dropped on the studio's "Add footage" step go into that project instead, as they
/// do in a browser.
pub fn open_paths(app: &AppHandle, paths: Vec<PathBuf>) {
    bring_forward(app);
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        let project = current_route(&app).and_then(|r| r.strip_prefix("/new/").map(str::to_string));
        if let (Some(ready), Some(project)) = (shared.ready(), project) {
            if !project.contains('/') && paths.iter().all(|p| p.is_file()) {
                return add_footage(&app, &ready, &project, &paths);
            }
        }
        let opened = match footage::resolve(&paths, shared.home.as_deref()) {
            Ok(opened) => opened,
            Err(why) => {
                say(&app, "This cannot be opened", &why);
                if shared.ready().is_none() {
                    boot::launch(&app);
                }
                return;
            }
        };
        let root = lock(&shared.state).root.clone();
        let same = root.and_then(|r| r.canonicalize().ok()) == opened.root.canonicalize().ok();
        if same && shared.ready().is_some() {
            return go(&app, opened.route.as_deref().unwrap_or("/"));
        }
        if !may_stop_runs(&app, "Open the folder", "Opening another folder stops it.") {
            return;
        }
        shared.change(|s| s.root = Some(opened.root));
        *lock(&shared.route) = opened.route;
        boot::launch(&app);
    });
}

fn add_footage(app: &AppHandle, ready: &Ready, project: &str, files: &[PathBuf]) {
    for file in files {
        let name = file
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .into_owned();
        if !footage::is_media(file) {
            say(
                app,
                "Not added",
                &format!("{name} is not a video or audio file."),
            );
            continue;
        }
        // the studio looks at the folder every 2 seconds and lists what arrives
        let path = format!("/api/takes/{project}/upload/{}", http::segment(&name));
        let why = match http::put_file(ready, &path, file) {
            Ok(answer) if answer.status < 300 => continue,
            Ok(answer) => serde_json::from_str::<serde_json::Value>(&answer.body)
                .ok()
                .and_then(|v| v["error"]["message"].as_str().map(str::to_string))
                .unwrap_or_else(|| format!("The engine answered {}.", answer.status)),
            Err(e) => e.to_string(),
        };
        say(app, &format!("{name} was not added"), &why);
    }
}

pub fn on_event(window: &Window, event: &WindowEvent) {
    let app = window.app_handle();
    match event {
        WindowEvent::DragDrop(DragDropEvent::Drop { paths, .. }) if !paths.is_empty() => {
            open_paths(app, paths.clone())
        }
        WindowEvent::CloseRequested { api, .. } => {
            api.prevent_close();
            close(app);
        }
        _ => {}
    }
}

/// The name in a download's address.
fn file_name(url: &Url) -> String {
    let last = url
        .path_segments()
        .and_then(|mut s| s.next_back())
        .unwrap_or_default();
    let name = links::decode(last).unwrap_or_default();
    let name = name
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or_default()
        .trim_start_matches('.');
    if name.is_empty() {
        "Rushes download".into()
    } else {
        name.to_string()
    }
}

/// `name` in `folder`, numbered when it is taken: a download never replaces a file.
fn free_name(folder: &Path, name: &str) -> PathBuf {
    let (stem, extension) = match name.rsplit_once('.') {
        Some((stem, extension)) if !stem.is_empty() => (stem, format!(".{extension}")),
        _ => (name, String::new()),
    };
    (1..)
        .map(|n| {
            folder.join(if n == 1 {
                name.to_string()
            } else {
                format!("{stem} ({n}){extension}")
            })
        })
        .find(|p| !p.exists())
        .unwrap_or_else(|| folder.join(name))
}

// ------------------------------------------------------------------------------------------------ questions

/// A message with one button. Not for the main thread.
pub fn say(app: &AppHandle, title: &str, text: &str) {
    app.dialog()
        .message(text)
        .title(title)
        .kind(MessageDialogKind::Info)
        .blocking_show();
}

/// A question with a button that does it and one that does not. Not for the main thread.
pub fn ask(app: &AppHandle, title: &str, text: &str, yes: &str, no: &str) -> bool {
    app.dialog()
        .message(text)
        .title(title)
        .kind(MessageDialogKind::Warning)
        .buttons(MessageDialogButtons::OkCancelCustom(yes.into(), no.into()))
        .blocking_show()
}

/// Whether the engine may be stopped: always when it does nothing, else the user decides. After a yes it takes no new
/// work, so the caller stops it right away.
pub fn may_stop_runs(app: &AppHandle, yes: &str, what: &str) -> bool {
    let shared = app.state::<Shared>();
    let Some(text) = background::question(shared.close_to_work(), what) else {
        return true;
    };
    let stop = ask(app, "Rushes is working", &text, yes, "Keep it running");
    if stop {
        shared.close_for_good();
    }
    stop
}

/// Closing the window: hide it, ask once what it should do, or quit (background::decide).
pub fn close(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        let Ok(_one_question) = shared.closing.try_lock() else {
            return;
        };
        let now = Now {
            setting: lock(&shared.state).on_close,
            // as the engine said a moment ago: a busy one must not hold up a click. `quit_now` asks it again
            work: lock(&shared.going).work,
            icon: tray::is_shown(&app),
            mac: cfg!(target_os = "macos"),
            engine: boot::phase(&shared) != Phase::NeedsYou,
        };
        let keep = match background::decide(Event::Close, now) {
            Do::Hide => true,
            Do::AskKeep => match ask_keep(&app) {
                Some(keep) => {
                    set_on_close(&app, keep);
                    keep
                }
                None => return,
            },
            Do::AskStop | Do::Quit | Do::End => {
                if background::misses_icon(now) && !lock(&shared.state).told_no_icon {
                    shared.change(|s| s.told_no_icon = true);
                    say(
                        &app,
                        "Rushes closes completely",
                        "This desktop has no place for the icons of programs that keep running, so there would be no way back to Rushes. On GNOME, the AppIndicator extension adds one.",
                    );
                }
                false
            }
        };
        if keep {
            hide(&app);
        } else {
            quit_now(&app, &shared);
        }
    });
}

/// `None`: the window stays open.
fn ask_keep(app: &AppHandle) -> Option<bool> {
    const KEEP: &str = "Keep running";
    const QUIT: &str = "Quit";
    let place = if cfg!(windows) {
        "The Rushes icon at the right end of the taskbar brings the window back. Windows may put it behind the small arrow there."
    } else {
        "The Rushes icon in your desktop's bar brings the window back."
    };
    let answer = app
        .dialog()
        .message(format!(
            "Edits then go on while the window is closed. {place}\n\nRushes remembers your answer. You can change it in the File menu."
        ))
        .title("Keep Rushes running?")
        .kind(MessageDialogKind::Info)
        .buttons(MessageDialogButtons::YesNoCancelCustom(
            KEEP.into(),
            QUIT.into(),
            "Cancel".into(),
        ))
        .blocking_show_with_result();
    match answer {
        MessageDialogResult::Yes => Some(true),
        MessageDialogResult::No => Some(false),
        MessageDialogResult::Custom(label) if label == KEEP => Some(true),
        MessageDialogResult::Custom(label) if label == QUIT => Some(false),
        _ => None,
    }
}

pub fn set_on_close(app: &AppHandle, keep: bool) {
    let choice = if keep { OnClose::Keep } else { OnClose::Quit };
    app.state::<Shared>().change(|s| s.on_close = choice);
    menu::show_on_close(app, tray::is_shown(app));
}

/// End everything, unless something is going and the user wants to keep it.
pub fn quit(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        if let Ok(_one_question) = shared.closing.try_lock() {
            quit_now(&app, &shared);
        };
    });
}

fn quit_now(app: &AppHandle, shared: &Shared) {
    if shared.quitting.load(Ordering::SeqCst)
        || !may_stop_runs(app, "Stop and quit", "Quitting stops it.")
    {
        return;
    }
    shared.quitting.store(true, Ordering::SeqCst);
    if let Some(window) = window(app) {
        let _ = window.hide(); // stopping the engine takes a moment
    }
    shared.stop_engine();
    app.exit(0);
}
