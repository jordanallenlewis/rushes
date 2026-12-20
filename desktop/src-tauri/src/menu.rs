//! The native menus. Each item goes to a page of the studio or does something a page cannot do; nothing that edits a
//! video is here only.

use std::sync::atomic::{AtomicU32, Ordering};
use tauri::menu::{AboutMetadata, CheckMenuItem, Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::{AppHandle, Manager, Wry};
use tauri_plugin_opener::OpenerExt;

use crate::shared::{lock, Shared};
use crate::{boot, update, window};

const DOCS: &str = "https://github.com/jordanallenlewis/rushes/tree/main/docs";
const AUTO_UPDATE: &str = "auto-update";

/// Zoom in percent.
static ZOOM: AtomicU32 = AtomicU32::new(100);

/// The check box, kept to show the choice made on the first screen.
struct AutoUpdate(CheckMenuItem<Wry>);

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
        file.append_items(&[&line()?, &settings, &line()?, &quit])?;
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
            &item("docs", "Documentation", None)?,
            &item("logs", "Show the Logs", None)?,
        ],
    )?;
    if !mac {
        help.append_items(&[&line()?, &check, &auto, &line()?, &about])?;
    }
    menu.append(&help)?;
    app.manage(AutoUpdate(auto));
    Ok(menu)
}

/// The first screen changed the choice.
pub fn show_auto_update(app: &AppHandle) {
    let on = lock(&app.state::<Shared>().state).auto_update;
    let _ = app.state::<AutoUpdate>().0.set_checked(on);
}

pub fn chosen(app: &AppHandle, id: &str) {
    match id {
        "new" => window::go(app, "/new"),
        "projects" => window::go(app, "/"),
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
            let on = app.state::<AutoUpdate>().0.is_checked().unwrap_or(true);
            app.state::<Shared>().change(|s| s.auto_update = on);
        }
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
