//! The icon that stays while the window is closed: in the Windows notification area, the macOS menu bar, or the tray of
//! a Linux desktop that has one. What it says and looks like is in rushes_desktop_core::background.
//!
//! On Linux the icon goes over D-Bus to whatever the desktop shows such icons with (StatusNotifierItem). There may be
//! none, for example on GNOME without its AppIndicator extension, and it can come and go. So the app asks whether one
//! is there before it hides its window, and shows the window again when it disappears.

use rushes_desktop_core::background::{self, Phase, NO_ICON_GRACE};
use rushes_desktop_core::{http, runs};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};
use tauri::image::Image;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, Wry};

use crate::shared::{lock, Shared};
use crate::{boot, menu, window};

const ID: &str = "rushes";
/// The mark for small sizes, black on clear. Read when the app is built.
const MARK: Image<'static> = tauri::include_image!("../../docs/assets/brand/favicon-32.png");

/// The parts of its menu that change.
struct Items {
    status: MenuItem<Wry>,
    share: CheckMenuItem<Wry>,
    /// Sharing is being switched.
    switching: AtomicBool,
}

pub fn build(app: &AppHandle) -> tauri::Result<()> {
    let status = MenuItem::with_id(app, "tray-status", "Starting", false, None::<&str>)?;
    let share = CheckMenuItem::with_id(
        app,
        "tray-share",
        "Others May Use This Device",
        false,
        false,
        None::<&str>,
    )?;
    let menu = Menu::with_items(
        app,
        &[
            &MenuItem::with_id(app, "tray-open", "Open Rushes", true, None::<&str>)?,
            &status,
            &PredefinedMenuItem::separator(app)?,
            &share,
            &PredefinedMenuItem::separator(app)?,
            &MenuItem::with_id(app, "quit", "Quit Rushes", true, None::<&str>)?,
        ],
    )?;
    let icon = TrayIconBuilder::with_id(ID);
    let icon = if cfg!(target_os = "macos") {
        icon.icon_templated(MARK) // the plain mark, which a Mac colours to fit its menu bar
    } else {
        let size = MARK.width();
        icon.icon(Image::new_owned(
            background::tile(MARK.rgba(), size),
            size,
            size,
        ))
    };
    icon.tooltip("Rushes")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                window::bring_forward(tray.app_handle());
            }
        })
        .build(app)?;
    app.manage(Items {
        status,
        share,
        switching: AtomicBool::new(false),
    });
    Ok(())
}

/// The icon is where the user can see it. On Linux this asks the desktop, so not for the main thread.
pub fn is_shown(app: &AppHandle) -> bool {
    app.tray_by_id(ID).is_some() && desktop_shows_icons()
}

#[cfg(not(target_os = "linux"))]
fn desktop_shows_icons() -> bool {
    true
}

#[cfg(target_os = "linux")]
fn desktop_shows_icons() -> bool {
    use std::sync::OnceLock;
    use zbus::{blocking::Connection, zvariant::OwnedValue};
    const WATCHER: &str = "org.kde.StatusNotifierWatcher"; // the name every desktop uses, not only KDE
    static BUS: OnceLock<Option<Connection>> = OnceLock::new();
    let Some(bus) = BUS.get_or_init(|| Connection::session().ok()) else {
        return false;
    };
    bus.call_method(
        Some(WATCHER),
        "/StatusNotifierWatcher",
        Some("org.freedesktop.DBus.Properties"),
        "Get",
        &(WATCHER, "IsStatusNotifierHostRegistered"),
    )
    .ok()
    .and_then(|answer| answer.body().deserialize::<OwnedValue>().ok())
    .and_then(|value| bool::try_from(value).ok())
    .unwrap_or(false)
}

/// Keep the menu true, and never leave a hidden window without a way back.
pub fn follow(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        let mut said = String::new();
        let mut shown = None;
        let mut without_icon: Option<Instant> = None;
        let mut told = false;
        let mut tick = 0u32;
        loop {
            if shared.quitting.load(Ordering::SeqCst) {
                // an update that could not be installed goes on
                thread::sleep(Duration::from_secs(2));
                continue;
            }
            let phase = boot::phase(&shared);
            let going = lock(&shared.going).clone();
            if let Some(items) = app.try_state::<Items>() {
                let status = background::status(phase, &going.runs, going.sharing.jobs);
                if status != said {
                    let _ = items.status.set_text(&status);
                    said = status;
                }
                if !items.switching.load(Ordering::SeqCst) {
                    let now = (going.can_share, going.sharing.wanted());
                    if shown != Some(now) {
                        let _ = items.share.set_enabled(now.0);
                        let _ = items.share.set_checked(now.1);
                        shown = Some(now);
                    }
                } else {
                    shown = None;
                }
            }

            let away = window::is_away(&app);
            tick = (tick + 1) % 5;
            if away || tick == 1 {
                let icon = is_shown(&app);
                menu::show_on_close(&app, icon);
                if away && !icon && !cfg!(target_os = "macos") {
                    if without_icon.get_or_insert_with(Instant::now).elapsed() > NO_ICON_GRACE {
                        shared.log("this desktop shows no icons, so the window is back");
                        window::bring_forward(&app);
                    }
                } else {
                    without_icon = None;
                }
            }
            let stuck = phase == Phase::NeedsYou;
            if stuck && !told && away {
                boot::notify(&app, "Rushes needs you", "Open Rushes to continue.");
            }
            told = stuck;
            thread::sleep(Duration::from_secs(2));
        }
    });
}

/// "Others May Use This Device": the switch of the studio's Hardware page.
pub fn switch_sharing(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let (shared, items) = (app.state::<Shared>(), app.state::<Items>());
        if items.switching.swap(true, Ordering::SeqCst) {
            return;
        }
        let _ = items.share.set_enabled(false);
        if let Err(why) = switch(&app, &shared) {
            window::say(&app, "Sharing did not change", &why);
        }
        items.switching.store(false, Ordering::SeqCst); // `follow` shows how it is now
    });
}

fn switch(app: &AppHandle, shared: &Shared) -> Result<(), String> {
    let ready = shared.ready().ok_or("The studio is not open yet.")?;
    let now = shared.sharing(&ready).ok_or("The engine did not answer.")?;
    if now.on
        && now.jobs > 0
        && !window::ask(
            app,
            "Stop sharing?",
            "Another device is using this one for its edit. Its work here stops.",
            "Stop sharing",
            "Keep sharing",
        )
    {
        return Ok(());
    }
    // the first time it loads the graphics card's libraries
    let body = format!(r#"{{"on": {}}}"#, !now.wanted());
    let answer = http::post(&ready, "/api/sharing", &body, Duration::from_secs(90))
        .map_err(|e| e.to_string())?;
    let after = runs::sharing(&answer.body)
        .ok_or_else(|| format!("The engine answered {}.", answer.status))?;
    if !now.wanted() && after.firewall_asks() {
        lock(&shared.going).sharing = after;
        window::go(app, "/hardware"); // the page says what the system will ask, and goes on from there
        return Ok(());
    }
    let failed = (after.wanted() == now.wanted()).then(|| {
        after
            .error
            .clone()
            .unwrap_or_else(|| "The engine did not say why.".into())
    });
    lock(&shared.going).sharing = after;
    failed.map_or(Ok(()), Err)
}
