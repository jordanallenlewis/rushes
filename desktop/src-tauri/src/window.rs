//! The one window: where it may go, what is dropped on it, and how it closes.

use rushes_desktop_core::engine::Ready;
use rushes_desktop_core::state::Theme;
use rushes_desktop_core::{footage, http, links};
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use std::thread;
use tauri::webview::{DownloadEvent, NewWindowResponse, PageLoadEvent};
use tauri::{
    AppHandle, DragDropEvent, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
    Window, WindowEvent,
};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
use tauri_plugin_opener::OpenerExt;

use crate::boot;
use crate::shared::{lock, Shared};

const LABEL: &str = "main";
/// The app's own page (../shell), as Tauri serves it.
const START_PAGE: &str = if cfg!(windows) {
    "http://tauri.localhost/index.html"
} else {
    "tauri://localhost/index.html"
};

pub fn build(app: &AppHandle) -> tauri::Result<()> {
    let (goes, opens, loads, saves) = (app.clone(), app.clone(), app.clone(), app.clone());
    let theme = lock(&app.state::<Shared>().state).theme;
    WebviewWindowBuilder::new(app, LABEL, WebviewUrl::App("index.html".into()))
        .title("Rushes")
        .theme(native(theme))
        .inner_size(1440.0, 900.0)
        .min_inner_size(720.0, 560.0)
        .on_navigation(move |url| {
            if is_studio(&goes, url) && url.path() == "/desktop/install-graphics" {
                boot::retry_graphics(&goes);
                return false;
            }
            if is_studio(&goes, url) && url.path() == "/desktop/check-updates" {
                crate::update::by_hand(&goes);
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
                let app = loads.clone();
                thread::spawn(move || boot::studio_shown(&app));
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

pub fn show_studio(app: &AppHandle, url: &str) {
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

pub fn bring_forward(app: &AppHandle) {
    if let Some(window) = window(app) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

pub fn is_in_front(app: &AppHandle) -> bool {
    window(app).is_some_and(|w| w.is_focused().unwrap_or(false))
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
    bring_forward(app);
    let paths = paths_in(args.iter().skip(1).cloned());
    if !paths.is_empty() {
        open_paths(app, paths);
    }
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
            quit(app);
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

/// Whether the engine may be stopped: always without a run, else the user decides.
pub fn may_stop_runs(app: &AppHandle, yes: &str, what: &str) -> bool {
    let going = match app.state::<Shared>().live_runs() {
        0 => return true,
        1 => "A run is still going.".to_string(),
        n => format!("{n} runs are still going."),
    };
    let text = format!(
        "{going} {what} What is finished so far is kept, and the next run continues from there."
    );
    ask(app, "Stop the run?", &text, yes, "Keep it running")
}

/// Close the app, unless a run is going and the user wants to keep it.
pub fn quit(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        if shared.quitting.load(Ordering::SeqCst)
            || !may_stop_runs(&app, "Stop and quit", "Quitting stops it.")
        {
            return;
        }
        shared.quitting.store(true, Ordering::SeqCst);
        if let Some(window) = window(&app) {
            let _ = window.hide(); // stopping the engine takes a moment
        }
        shared.stop_engine();
        app.exit(0);
    });
}
