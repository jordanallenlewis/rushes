//! Updating the app, and going back.
//!
//! Tauri's updater downloads a release's file and checks its minisign signature against the public key in
//! tauri.conf.json before anything is installed. The engine needs no updater of its own: each app brings the engine
//! built from the same commit, and the next start installs it (boot::start). Which computers take an update, and when,
//! is decided in rushes_desktop_core::updates.

use rushes_desktop_core::updates::{self, Asked};
use std::sync::atomic::Ordering;
use std::thread;
use std::time::Duration;
use tauri::{AppHandle, Manager, Url};
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::shared::{lock, Shared};
use crate::window::{self, ask, may_stop_runs, say};

const FIRST_LOOK: Duration = Duration::from_secs(30);
const EVERY: Duration = Duration::from_secs(6 * 60 * 60);

/// Why this copy cannot update itself, or `None` when it can.
pub(crate) fn cannot(app: &AppHandle) -> Option<&'static str> {
    let key = app
        .config()
        .plugins
        .0
        .get("updater")
        .and_then(|u| u["pubkey"].as_str())
        .unwrap_or("");
    if key.is_empty() {
        return Some("This build has no update key, so it cannot check what it downloads.");
    }
    if app.state::<Shared>().not_installed {
        return Some(
            "Rushes is running from the download. Move it to Applications, then it can update itself.",
        );
    }
    if cfg!(target_os = "linux") && std::env::var_os("APPIMAGE").is_none() {
        return Some(
            "This copy was installed as a package, which only your package manager can replace.",
        );
    }
    None
}

/// The update to offer. `to` is the version to go back to, else the newest.
fn find(app: &AppHandle, asked: Asked, to: Option<&str>) -> Result<Option<Update>, String> {
    let mut builder = app.updater_builder();
    if let Some(version) = to {
        let manifest = Url::parse(&updates::manifest_of(version)).map_err(|e| e.to_string())?;
        let wanted = version.to_string();
        builder = builder
            .endpoints(vec![manifest])
            .map_err(|e| e.to_string())?
            .installer_arg("RUSHES_GO_BACK=1") // Windows only: the MSI replaces a newer version just when told to
            .version_comparator(move |_, release| release.version.to_string() == wanted);
    }
    let updater = builder.build().map_err(|e| e.to_string())?;
    let found = tauri::async_runtime::block_on(updater.check()).map_err(|e| e.to_string())?;
    let shared = app.state::<Shared>();
    let state = lock(&shared.state).clone();
    Ok(found.filter(|u| {
        to.is_some()
            || updates::offer(
                asked,
                &u.raw_json,
                &u.version,
                state.install_id,
                &state.skip,
            )
    }))
}

/// Stop the engine, put the downloaded app in place and start it. Comes back only when that fails.
fn install(app: &AppHandle, update: &Update, file: Vec<u8>) -> Result<(), String> {
    let shared = app.state::<Shared>();
    shared.quitting.store(true, Ordering::SeqCst);
    shared.change(|s| s.show_next = true);
    shared.stop_engine(); // Windows cannot replace what is running, and its installer ends the app by itself
    match update.install(file) {
        Ok(()) => app.restart(),
        Err(e) => {
            shared.quitting.store(false, Ordering::SeqCst);
            shared.change(|s| s.show_next = false);
            Err(e.to_string())
        }
    }
}

fn download(update: &Update) -> Result<Vec<u8>, String> {
    tauri::async_runtime::block_on(update.download(|_, _| {}, || {})).map_err(|e| e.to_string())
}

fn download_page(app: &AppHandle) {
    let _ = app
        .opener()
        .open_url(format!("{}/latest", updates::RELEASES), None::<&str>);
}

/// "Check for Updates" in the menu, and "Update Rushes" on the start page.
pub fn by_hand(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        if let Some(why) = cannot(&app) {
            if ask(
                &app,
                "Updates",
                &format!("{why} The newest version is on the download page."),
                "Open the page",
                "Close",
            ) {
                download_page(&app);
            }
        } else {
            match find(&app, Asked::User, None) {
                Ok(None) => say(
                    &app,
                    "Updates",
                    &format!(
                        "Rushes {} is the newest version.",
                        app.package_info().version
                    ),
                ),
                Ok(Some(update)) => {
                    let text = format!(
                        "Rushes {} is available. You have {}.",
                        update.version, update.current_version
                    );
                    if ask(&app, "Update Rushes", &text, "Update and restart", "Later")
                        && may_stop_runs(&app, "Stop it and update", "Updating stops it.")
                    {
                        if let Err(why) =
                            download(&update).and_then(|file| install(&app, &update, file))
                        {
                            say(&app, "The update was not installed", &why);
                        }
                    }
                }
                Err(why) => say(&app, "Rushes could not look for updates", &why),
            }
        }
        // asked for on the start page, its buttons are gone by now: walk the steps again
        if app.state::<Shared>().ready().is_none() {
            crate::boot::launch(&app);
        }
    });
}

/// Back to the version that worked (state::State::rollback).
pub fn go_back(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        let before = lock(&shared.state)
            .rollback(&shared.version)
            .map(str::to_string);
        let Some(before) = before else {
            return crate::boot::launch(&app);
        };
        let result = match cannot(&app) {
            Some(why) => Err(why.to_string()),
            None => find(&app, Asked::User, Some(&before))
                .and_then(|found| {
                    found.ok_or_else(|| {
                        format!("Version {before} is no longer on the download page.")
                    })
                })
                .and_then(|update| {
                    match updates::cannot_go_back(&before, update.download_url.as_str()) {
                        Some(why) => Err(why),
                        None => Ok((download(&update)?, update)),
                    }
                }),
        };
        let why = match result {
            Ok((file, update)) => {
                let starting = lock(&shared.state).starting.clone();
                shared.change(|s| s.skip_version(&shared.version));
                let Err(why) = install(&app, &update, file) else {
                    return;
                };
                shared.change(|s| s.starting = starting); // still here, so still offered
                why
            }
            Err(why) => why,
        };
        let text =
            format!("{why}\n\nYou can install version {before} yourself from the download page.");
        if ask(
            &app,
            "Rushes could not go back",
            &text,
            "Open the page",
            "Close",
        ) {
            let _ = app
                .opener()
                .open_url(format!("{}/tag/v{before}", updates::RELEASES), None::<&str>);
        }
        crate::boot::launch(&app);
    });
}

/// Look now and then, download quietly, and ask once per version when nothing is going and the window is open.
pub fn in_background(app: &AppHandle) {
    if cannot(app).is_some() {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        let mut told = String::new();
        thread::sleep(FIRST_LOOK);
        loop {
            let on = lock(&shared.state).auto_update;
            if on {
                match find(&app, Asked::App, None) {
                    Ok(Some(update)) if update.version != told => match download(&update) {
                        Ok(file) => {
                            while !shared.work().is_none() || window::is_away(&app) {
                                thread::sleep(Duration::from_secs(30));
                            }
                            told = update.version.clone();
                            let text = format!(
                                "Rushes {} is downloaded. Restarting takes a moment.",
                                update.version
                            );
                            if ask(&app, "Update Rushes", &text, "Restart now", "Later")
                                && may_stop_runs(&app, "Stop it and update", "Updating stops it.")
                            {
                                if let Err(why) = install(&app, &update, file) {
                                    say(&app, "The update was not installed", &why);
                                    crate::boot::launch(&app);
                                }
                            }
                        }
                        Err(why) => shared.log(&format!("the update was not downloaded: {why}")),
                    },
                    Ok(_) => {}
                    // offline, or a release whose app is still being built
                    Err(why) => shared.log(&format!("no update check: {why}")),
                }
            }
            thread::sleep(EVERY);
        }
    });
}
