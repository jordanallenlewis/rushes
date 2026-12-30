//! The native menus. Each item goes to a page of the studio or does something a page cannot do; nothing that edits a
//! video is here only.

use std::sync::atomic::{AtomicU32, Ordering};
use tauri::menu::{AboutMetadata, CheckMenuItem, Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::{AppHandle, Manager, Wry};
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_opener::OpenerExt;

use rushes_desktop_core::background::OnClose;

use crate::shared::{lock, Shared};
use crate::{boot, tray, update, window};

const DOCS: &str = "https://github.com/jordanallenlewis/rushes/tree/main/docs";
const AUTO_UPDATE: &str = "auto-update";
const KEEP_RUNNING: &str = "keep-running";
const AT_LOGIN: &str = "at-login";

/// Zoom in percent.
static ZOOM: AtomicU32 = AtomicU32::new(100);

/// The check boxes, kept to show a choice that was made elsewhere.
struct Boxes {
    auto_update: CheckMenuItem<Wry>,
    keep_running: CheckMenuItem<Wry>,
    at_login: CheckMenuItem<Wry>,
}

pub fn build(app: &AppHandle, auto_update: bool) -> tauri::Result<Menu<Wry>> {
    let mac = cfg!(target_os = "macos");
    let item =
        |id: &str, text: &str, keys: Option<&str>| MenuItem::with_id(app, id, text, true, keys);
    let line = || PredefinedMenuItem::separator(app);

    let about = PredefinedMenuItem::about(
        app,
        None,
        Some(AboutMetadata {
            name: Some("Rushes".into()),
            version: Some(app.package_info().version.to_string()),
            license: Some("Apache-2.0".into()),
            website: Some("https://github.com/jordanallenlewis/rushes".into()),
            ..Default::default()
        }),
    )?;
    let settings = item("settings", "Settings…", Some("CmdOrCtrl+,"))?;
    let check = item("update", "Check for Updates…", None)?;
    let auto = CheckMenuItem::with_id(
        app,
        AUTO_UPDATE,
        "Look for Updates Automatically",
        true,
        auto_update,
        None::<&str>,
    )?;
    let keep = CheckMenuItem::with_id(
        app,
        KEEP_RUNNING,
        "Keep Running When the Window Is Closed",
        true,
        false,
        None::<&str>,
    )?;
    let login = CheckMenuItem::with_id(
        app,
        AT_LOGIN,
        "Start Rushes with This Computer",
        true,
        app.autolaunch().is_enabled().unwrap_or(false),
        None::<&str>,
    )?;
    let quit = item("quit", "Quit Rushes", Some("CmdOrCtrl+Q"))?;

    let menu = Menu::new(app)?;
    if mac {
        let rushes = Submenu::with_items(
            app,
            "Rushes",
            true,
            &[
                &about,
                &line()?,
                &check,
                &auto,
                &line()?,
                &settings,
                &keep,
                &login,
                &line()?,
                &PredefinedMenuItem::hide(app, None)?,
                &PredefinedMenuItem::hide_others(app, None)?,
                &PredefinedMenuItem::show_all(app, None)?,
                &line()?,
                &quit,
            ],
        )?;
        menu.append(&rushes)?;
    }
    let file = Submenu::with_items(
        app,
        "File",
        true,
        &[
            &item("new", "New Project", Some("CmdOrCtrl+N"))?,
            &item("open", "Open Footage…", Some("CmdOrCtrl+O"))?,
            &item("folder", "Show the Projects Folder", None)?,
        ],
    )?;
    if !mac {
        file.append_items(&[&line()?, &settings, &keep, &login, &line()?, &quit])?;
    }
    menu.append(&file)?;
    if mac {
        // on a Mac, Cmd+C and the others only work in a web page when the menu has them
        let edit = Submenu::with_items(
            app,
            "Edit",
            true,
            &[
                &PredefinedMenuItem::undo(app, None)?,
                &PredefinedMenuItem::redo(app, None)?,
                &line()?,
                &PredefinedMenuItem::cut(app, None)?,
                &PredefinedMenuItem::copy(app, None)?,
                &PredefinedMenuItem::paste(app, None)?,
                &PredefinedMenuItem::select_all(app, None)?,
            ],
        )?;
        menu.append(&edit)?;
    }
    let view = Submenu::with_items(
        app,
        "View",
        true,
        &[
            &item("projects", "All Projects", None)?,
            &item("browser", "Open the Studio in a Browser", None)?,
            &line()?,
            &item("zoom-in", "Zoom In", Some("CmdOrCtrl+="))?,
            &item("zoom-out", "Zoom Out", Some("CmdOrCtrl+-"))?,
            &item("zoom-reset", "Actual Size", Some("CmdOrCtrl+0"))?,
        ],
    )?;
    menu.append(&view)?;
    if mac {
        let window = Submenu::with_items(
            app,
            "Window",
            true,
            &[
                &PredefinedMenuItem::minimize(app, None)?,
                &PredefinedMenuItem::maximize(app, None)?,
                &PredefinedMenuItem::fullscreen(app, None)?,
            ],
        )?;
        menu.append(&window)?;
    }
    let help = Submenu::with_items(
        app,
        "Help",
        true,
        &[
            &item("setup", "Run setup again", None)?,
            &item("docs", "Documentation", None)?,
            &item("logs", "Show the Logs", None)?,
        ],
    )?;
    if !mac {
        help.append_items(&[&line()?, &check, &auto, &line()?, &about])?;
    }
    menu.append(&help)?;
    app.manage(Boxes {
        auto_update: auto,
        keep_running: keep,
        at_login: login,
    });
    Ok(menu)
}

/// The first screen changed the choice.
pub fn show_auto_update(app: &AppHandle) {
    let on = lock(&app.state::<Shared>().state).auto_update;
    let _ = app.state::<Boxes>().auto_update.set_checked(on);
}

/// What closing does now. It cannot be chosen where no icon would bring the window back.
pub fn show_on_close(app: &AppHandle, icon: bool) {
    let mac = cfg!(target_os = "macos");
    let on = match lock(&app.state::<Shared>().state).on_close {
        OnClose::Keep => true,
        OnClose::Ask => mac,
        OnClose::Quit => false,
    };
    let keep = &app.state::<Boxes>().keep_running;
    let can = icon || mac;
    if keep.is_checked().ok() != Some(on && can) {
        let _ = keep.set_checked(on && can);
    }
    if keep.is_enabled().ok() != Some(can) {
        let _ = keep.set_enabled(can);
    }
}

/// Registered for this user only, so it needs no administrator.
fn start_at_login(app: &AppHandle) {
    let at_login = app.state::<Boxes>().at_login.clone();
    let on = at_login.is_checked().unwrap_or(false);
    let start = app.autolaunch();
    if let Err(e) = if on { start.enable() } else { start.disable() } {
        let _ = at_login.set_checked(!on);
        let app = app.clone();
        std::thread::spawn(move || {
            let text = format!("The system did not accept it: {e}");
            window::say(&app, "Start Rushes with This Computer", &text);
        });
    }
}

pub fn chosen(app: &AppHandle, id: &str) {
    match id {
        "new" => window::go(app, "/new"),
        "projects" => window::go(app, "/"),
        "setup" => window::go(app, "/setup"),
        "settings" => window::go(app, "/settings"),
        "open" => window::choose_folder(app),
        "folder" => {
            let root = lock(&app.state::<Shared>().state).root.clone();
            if let Some(root) = root {
                let _ = app.opener().open_path(root.to_string_lossy(), None::<&str>);
            }
        }
        // the same engine and the same studio; the address carries the token of this start
        "browser" => {
            if let Some(ready) = app.state::<Shared>().ready() {
                let _ = app.opener().open_url(
                    ready.studio_url(window::current_route(app).as_deref()),
                    None::<&str>,
                );
            }
        }
        "zoom-in" => zoom(app, |z| z + 10),
        "zoom-out" => zoom(app, |z| z - 10),
        "zoom-reset" => zoom(app, |_| 100),
        "docs" => {
            let _ = app.opener().open_url(DOCS, None::<&str>);
        }
        "logs" => boot::show_logs(app),
        "update" => update::by_hand(app),
        AUTO_UPDATE => {
            let on = app
                .state::<Boxes>()
                .auto_update
                .is_checked()
                .unwrap_or(true);
            let app = app.clone();
            std::thread::spawn(move || update::set_automatic(&app, on));
        }
        KEEP_RUNNING => {
            let keep = app.state::<Boxes>().keep_running.is_checked();
            let app = app.clone();
            std::thread::spawn(move || window::set_on_close(&app, keep.unwrap_or(false)));
        }
        AT_LOGIN => start_at_login(app),
        "tray-open" => window::bring_forward(app),
        "tray-share" => tray::switch_sharing(app),
        "quit" => window::quit(app),
        _ => {}
    }
}

fn zoom(app: &AppHandle, to: impl Fn(u32) -> u32) {
    let percent = to(ZOOM.load(Ordering::SeqCst)).clamp(50, 200);
    ZOOM.store(percent, Ordering::SeqCst);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.set_zoom(f64::from(percent) / 100.0);
    }
}
