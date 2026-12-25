//! Updating the app, and going back.
//!
//! Tauri's updater downloads a release's file and checks its minisign signature against the public key in
//! tauri.conf.json before anything is installed. The engine needs no updater of its own: each app brings the engine
//! built from the same commit, and the next start installs it (boot::start). Which computers take an update, and when,
//! is decided in rushes_desktop_core::updates.
//!
//! Who asks: while the studio is on screen its page shows updates itself (ui/src/lib/updates.svelte.ts). It gets no
//! access to the app for that: it goes to `/desktop/updates/<what>`, which the window catches (window::build), and the
//! app answers by calling one function of the page with data. Without such a page (the start page, an older engine) the
//! app asks in a dialog of its own.

use rushes_desktop_core::background::Work;
use rushes_desktop_core::updates::{self, Ask, Asked, Later, Phase, Still, Told};
use serde_json::Value;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager, Url};
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::shared::{lock, Shared};
use crate::window::{self, ask, may_stop_runs, say};

const FIRST_LOOK: Duration = Duration::from_secs(30);
const EVERY: Duration = Duration::from_secs(6 * 60 * 60);
/// After the edits that were going have ended: time to say "not now".
const SOON: u64 = 10;

/// An update that was found, and its file once that is here and its signature is right.
struct Found {
    update: Update,
    file: Option<Vec<u8>>,
}

pub struct Updates {
    /// For the questions of the page, new at each start of the app.
    key: String,
    told: Mutex<Told>,
    found: Mutex<Option<Found>>,
    /// Held while the app looks, downloads or installs: one at a time.
    working: Mutex<()>,
    /// The start of the engine (Shared::launch) whose page shows updates, 0 for none.
    page: AtomicU64,
    installing: AtomicBool,
    stop: AtomicBool,
    /// "Update now": the update does not wait for edits that lose finished steps.
    anyway: AtomicBool,
}

impl Updates {
    pub fn new(app: &AppHandle) -> Updates {
        let state = lock(&app.state::<Shared>().state).clone();
        let cannot = cannot(app);
        Updates {
            key: updates::new_key(),
            told: Mutex::new(Told {
                phase: if cannot.is_some() {
                    Phase::Cannot
                } else {
                    Phase::Idle
                },
                version: app.package_info().version.to_string(),
                why: cannot.map(str::to_string),
                checked: state.checked,
                auto: state.auto_update,
                ..Told::default()
            }),
            found: Mutex::new(None),
            working: Mutex::new(()),
            page: AtomicU64::new(0),
            installing: AtomicBool::new(false),
            stop: AtomicBool::new(false),
            anyway: AtomicBool::new(false),
        }
    }
}

/// The script the window runs before the studio's own.
pub fn introduction(app: &AppHandle) -> String {
    updates::introduce(&app.state::<Updates>().key)
}

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
}

/// Note how it stands, and tell the page. Not for the main thread: the page is told while the note is held, so that it
/// hears everything in order, and the window answers on the main thread.
fn tell(app: &AppHandle, change: impl FnOnce(&mut Told)) {
    let updates = app.state::<Updates>();
    let mut told = lock(&updates.told);
    change(&mut told);
    {
        let shared = app.state::<Shared>();
        let state = lock(&shared.state);
        told.auto = state.auto_update;
        told.checked = state.checked;
        told.later = match (&told.next, &state.later) {
            (Some(next), Some(later)) => later.rests(next, now()),
            _ => false,
        };
    }
    if page_shows_updates(app) {
        window::run_in_studio(app, &updates::tell(&told));
    }
}

/// The studio of the running engine is open and shows updates itself.
fn page_shows_updates(app: &AppHandle) -> bool {
    let shared = app.state::<Shared>();
    let page = app.state::<Updates>().page.load(Ordering::SeqCst);
    page != 0
        && page == shared.launch.load(Ordering::SeqCst)
        && shared.port.load(Ordering::SeqCst) != 0
}

/// An address only the window answers, or one that holds the page's key (updates::is_own).
pub fn is_own(app: &AppHandle, url: &Url) -> bool {
    let key = &app.state::<Updates>().key;
    updates::is_own(url.host_str(), url.path(), url.as_str(), key)
}

/// The page itself went there, not a link in one of its texts: the address has the page's key.
pub fn from_page(app: &AppHandle, url: &Url) -> bool {
    updates::has_key(url.query(), &app.state::<Updates>().key)
}

/// The page went to an address below updates::ASKS. Called on the main thread.
pub fn asked(app: &AppHandle, url: &Url) {
    let Some(ask) = updates::ask(url.path(), url.query(), &app.state::<Updates>().key) else {
        return app
            .state::<Shared>()
            .log("a question about updates without the page's key was ignored");
    };
    let app = app.clone();
    thread::spawn(move || {
        let updates = app.state::<Updates>();
        match ask {
            Ask::Hello => {
                let launch = app.state::<Shared>().launch.load(Ordering::SeqCst);
                updates.page.store(launch, Ordering::SeqCst);
                tell(&app, |_| {});
            }
            Ask::Check => {
                if let Ok(_one) = updates.working.try_lock() {
                    look(&app, Asked::User);
                }
            }
            Ask::Install | Ask::InstallNow => {
                // an update that waits already hears it too
                updates
                    .anyway
                    .store(ask == Ask::InstallNow, Ordering::SeqCst);
                if ask == Ask::InstallNow && updates.installing.load(Ordering::SeqCst) {
                    wait_no_longer(&app);
                }
                install_when_idle(&app);
            }
            Ask::Stop | Ask::Later => {
                let next = lock(&updates.told).next.clone();
                if let Some(next) = next {
                    app.state::<Shared>()
                        .change(|s| s.later = Some(Later::from(&next, now())));
                }
                updates.stop.store(true, Ordering::SeqCst);
                tell(&app, |t| t.asked = false);
                wait_no_longer(&app);
            }
            Ask::Automatic(on) => {
                set_automatic(&app, on);
                crate::menu::show_auto_update(&app);
            }
        }
    });
}

/// "Look for Updates Automatically", from the menu or the page. Not for the main thread.
pub fn set_automatic(app: &AppHandle, on: bool) {
    app.state::<Shared>().change(|s| s.auto_update = on);
    tell(app, |_| {});
}

fn failed(app: &AppHandle, during: &'static str, why: &str) {
    app.state::<Shared>()
        .log(&format!("updates, {during}: {why}"));
    let words = updates::plain(why);
    tell(app, |t| {
        t.phase = Phase::Failed;
        t.during = Some(during);
        t.why = Some(words);
    });
}

/// Look for an update, with `Updates::working` held. Whether there is one.
fn look(app: &AppHandle, asked: Asked) -> bool {
    if let Some(why) = cannot(app) {
        tell(app, |t| {
            t.phase = Phase::Cannot;
            t.why = Some(why.into());
        });
        return false;
    }
    let updates = app.state::<Updates>();
    let before = lock(&updates.told).clone();
    // one that is ready stays so on the page while the app looks by itself for a newer one
    if asked == Asked::User || before.phase != Phase::Ready {
        tell(app, |t| {
            t.phase = Phase::Checking;
            t.asked = asked == Asked::User;
        });
    }
    let found = match find(app, asked, None) {
        Ok(found) => found,
        // what was downloaded before is still good
        Err(why) if asked == Asked::App && before.phase == Phase::Ready => {
            app.state::<Shared>()
                .log(&format!("no update check: {why}"));
            return true;
        }
        Err(why) => {
            failed(app, "check", &why);
            return false;
        }
    };
    app.state::<Shared>().change(|s| s.checked = Some(now()));
    let Some(update) = found else {
        *lock(&updates.found) = None;
        tell(app, |t| {
            t.phase = Phase::Newest;
            t.next = None;
            t.summary = None;
            t.why = None;
        });
        return false;
    };
    let (version, summary) = (update.version.clone(), updates::summary(&update.raw_json));
    let steps = updates::steps(&update.raw_json);
    let here = {
        let mut found = lock(&updates.found);
        let file = found
            .take()
            .filter(|f| {
                f.update.version == update.version && f.update.signature == update.signature
            })
            .and_then(|f| f.file);
        let here = file.is_some();
        *found = Some(Found { update, file });
        here
    };
    tell(app, |t| {
        t.phase = if here { Phase::Ready } else { Phase::Available };
        t.next = Some(version);
        t.summary = summary;
        t.steps = steps;
    });
    true
}

/// Download what was found, with `Updates::working` held. The updater checks the signature before it hands out the file.
fn fetch(app: &AppHandle) -> bool {
    let updates = app.state::<Updates>();
    let update = match lock(&updates.found).as_ref() {
        None => return false,
        Some(found) if found.file.is_some() => return true,
        Some(found) => found.update.clone(),
    };
    tell(app, |t| {
        t.phase = Phase::Downloading;
        t.done = 0;
        t.total = 0;
    });
    let (mut done, mut said) = (0u64, Instant::now());
    let result = tauri::async_runtime::block_on(update.download(
        |bytes, total| {
            done += bytes as u64;
            if said.elapsed() > Duration::from_millis(250) {
                said = Instant::now();
                tell(app, |t| {
                    t.done = done;
                    t.total = total.unwrap_or(0);
                });
            }
        },
        || {},
    ));
    match result {
        Ok(file) => {
            if let Some(found) = lock(&updates.found).as_mut() {
                found.file = Some(file);
            }
            tell(app, |t| t.phase = Phase::Ready);
            true
        }
        Err(why) => {
            failed(app, "download", &why.to_string());
            false
        }
    }
}

/// The steps of the version that was found.
fn steps_found(app: &AppHandle) -> Option<Value> {
    lock(&app.state::<Updates>().found)
        .as_ref()
        .and_then(|f| updates::steps(&f.update.raw_json))
}

/// The user stopped it: the engine keeps nothing waiting.
fn wait_no_longer(app: &AppHandle) {
    let _ = app.state::<Shared>().edits(None, Some(false));
}

/// Let the update wait for the edits that would lose finished steps, or, when the user said so (`anyway`), for none. The
/// page asks the same, but it may be from before an edit that began since. Without an answer nothing is installed.
fn edits_first(app: &AppHandle) -> bool {
    let anyway = || app.state::<Updates>().anyway.load(Ordering::SeqCst);
    let ask = |anyway: bool| app.state::<Shared>().edits(steps_found(app), Some(!anyway));
    let mut asked = anyway();
    let mut said = ask(asked);
    while asked != anyway() {
        asked = !asked; // the user chose otherwise while the engine answered
        said = ask(asked);
    }
    let settled = said.is_some_and(|e| asked || e.waits);
    if !settled {
        failed(app, "install", updates::NOT_ASKED);
    }
    settled
}

/// "Update and restart" on the page. An edit that is going is never stopped for it: the update waits until none is, and
/// until none would lose finished steps, unless the user takes that (`anyway`).
fn install_when_idle(app: &AppHandle) {
    let updates = app.state::<Updates>();
    if updates.installing.swap(true, Ordering::SeqCst) {
        return;
    }
    updates.stop.store(false, Ordering::SeqCst);
    app.state::<Shared>().change(|s| s.later = None); // wanted after all
    tell(app, |t| t.asked = true); // a quiet download that is going now shows how far it is
    {
        let _one = lock(&updates.working);
        let known = lock(&updates.found).is_some(); // not in the next line: `look` takes the same lock
        let mut there = known || look(app, Asked::User);
        tell(app, |t| t.asked = true);
        while there && fetch(app) && edits_first(app) && wait_until_idle(app) {
            match still_offered(app) {
                Still::Gone => break,
                Still::Other => {
                    updates.anyway.store(false, Ordering::SeqCst); // it was said of the version before
                    there = look(app, Asked::User);
                    continue;
                }
                Still::There => {}
            }
            if updates.stop.load(Ordering::SeqCst) {
                continue; // `wait_until_idle` says so and ends this
            }
            // from here on the engine takes nothing new. Something that began a moment ago is waited for
            if app
                .state::<Shared>()
                .close_to_work()
                .is_some_and(Work::is_none)
            {
                install_found(app);
                break;
            }
            thread::sleep(Duration::from_secs(2));
        }
    }
    if updates.stop.load(Ordering::SeqCst) {
        wait_no_longer(app); // stopped while the engine was asked to wait
    }
    updates.installing.store(false, Ordering::SeqCst);
}

/// Whether to go on: false when the user stopped it.
fn wait_until_idle(app: &AppHandle) -> bool {
    let (shared, updates) = (app.state::<Shared>(), app.state::<Updates>());
    let stopped = || {
        let stopped = updates.stop.load(Ordering::SeqCst);
        if stopped {
            tell(app, |t| {
                t.phase = Phase::Ready;
                t.asked = false;
            });
        }
        stopped
    };
    let mut waited = false;
    loop {
        if stopped() {
            return false;
        }
        if shared.is_idle() {
            if !waited {
                return true;
            }
            // the person may have gone on to something else in the meantime
            let mut free = true;
            for seconds in (1..=SOON).rev() {
                tell(app, |t| {
                    t.phase = Phase::Soon;
                    t.seconds = seconds;
                });
                thread::sleep(Duration::from_secs(1));
                if stopped() {
                    return false;
                }
                free = shared.is_idle();
                if !free {
                    break;
                }
            }
            if free {
                return true;
            }
        }
        if !waited || lock(&updates.told).phase != Phase::Waiting {
            waited = true;
            tell(app, |t| t.phase = Phase::Waiting);
        }
        thread::sleep(Duration::from_secs(2));
    }
}

/// Look at the release list once more, right before what was found is installed: it may have waited for hours, and a
/// release can be called back. Without an answer nothing is installed.
fn still_offered(app: &AppHandle) -> Still {
    let updates = app.state::<Updates>();
    let Some((version, signature)) = lock(&updates.found)
        .as_ref()
        .map(|f| (f.update.version.clone(), f.update.signature.clone()))
    else {
        return Still::Gone;
    };
    match recheck(app, &version, &signature) {
        Err(why) => {
            failed(app, "install", &why);
            Still::Gone
        }
        Ok(Still::Gone) => {
            app.state::<Shared>()
                .log(&format!("version {version} was called back"));
            *lock(&updates.found) = None;
            tell(app, |t| {
                t.phase = Phase::Newest;
                t.next = None;
                t.summary = None;
                t.why = Some(called_back(&version));
            });
            Still::Gone
        }
        Ok(still) => still,
    }
}

fn called_back(version: &str) -> String {
    format!("Rushes {version} was called back, so it was not installed.")
}

fn recheck(app: &AppHandle, version: &str, signature: &str) -> Result<Still, String> {
    let now = look_up(app, Asked::User, None, Some(Duration::from_secs(30)))?;
    let now = now
        .as_ref()
        .map(|u| (u.version.as_str(), u.signature.as_str()));
    Ok(updates::still((version, signature), now))
}

/// For the app's own dialogs: no open edit loses finished steps, nothing goes on and nothing can begin, or the user agreed
/// to stop it. The studio's page asks the first by itself, and offers to update now all the same.
fn may_restart(app: &AppHandle, manifest: &Value) -> bool {
    let Some(edits) = app.state::<Shared>().edits(updates::steps(manifest), None) else {
        say(
            app,
            "The update was not installed",
            &format!(
                "{} Try again in a moment.",
                updates::plain(updates::NOT_ASKED)
            ),
        );
        return false;
    };
    if let Some(what) = edits.say {
        say(
            app,
            "Update after this edit",
            &format!("{what}\n\nFinish the edit first, then update. To update now all the same, open Settings, Updates."),
        );
        return false;
    }
    may_stop_runs(app, "Stop it and update", "Updating stops it.")
}

fn install_found(app: &AppHandle) {
    let updates = app.state::<Updates>();
    let (update, file) = match lock(&updates.found).as_mut() {
        Some(Found {
            update,
            file: file @ Some(_),
        }) => (update.clone(), file.take().unwrap_or_default()),
        _ => return,
    };
    tell(app, |t| t.phase = Phase::Installing);
    thread::sleep(Duration::from_millis(700)); // the page says so before its engine goes
    if let Err(why) = install(app, &update, file) {
        failed(app, "install", &why);
        crate::boot::launch(app); // the page comes back, says hello and hears what happened
    }
}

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
    look_up(app, asked, to, None)
}

/// `within`: how long GitHub gets. It would also count for a download of what this finds.
fn look_up(
    app: &AppHandle,
    asked: Asked,
    to: Option<&str>,
    within: Option<Duration>,
) -> Result<Option<Update>, String> {
    let mut builder = app.updater_builder();
    if let Some(within) = within {
        builder = builder.timeout(within);
    }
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
        if page_shows_updates(&app) {
            window::go(&app, "/settings/updates");
            if let Ok(_one) = app.state::<Updates>().working.try_lock() {
                look(&app, Asked::User);
            }
            return;
        }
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
                    if ask(&app, "Update Rushes", &text, "Update and restart", "Later") {
                        let result = download(&update).and_then(|file| {
                            match recheck(&app, &update.version, &update.signature)? {
                                Still::There if may_restart(&app, &update.raw_json) => {
                                    install(&app, &update, file)
                                }
                                Still::There => Ok(()), // the work goes on
                                Still::Gone => Err(called_back(&update.version)),
                                Still::Other => {
                                    Err("There is a newer version by now. Check for updates again."
                                        .into())
                                }
                            }
                        });
                        if let Err(why) = result {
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

/// Look now and then and download quietly. The page then says that it is ready; without one the app asks, once per
/// version, when nothing is going and the window is open.
pub fn in_background(app: &AppHandle) {
    if cannot(app).is_some() {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let mut told = String::new();
        thread::sleep(FIRST_LOOK);
        loop {
            look_quietly(&app, &mut told);
            thread::sleep(EVERY);
        }
    });
}

fn look_quietly(app: &AppHandle, told: &mut String) {
    let (shared, updates) = (app.state::<Shared>(), app.state::<Updates>());
    if !lock(&shared.state).auto_update || updates.installing.load(Ordering::SeqCst) {
        return;
    }
    {
        let Ok(_one) = updates.working.try_lock() else {
            return;
        };
        // one the user put off is not downloaded again at every start: it stays "available" in the settings
        if !look(app, Asked::App) {
            return;
        }
        let rests = lock(&updates.told).later;
        if rests || !fetch(app) {
            return;
        }
    }
    let version = lock(&updates.told).next.clone().unwrap_or_default();
    if *told == version {
        return;
    }
    while !shared.is_idle() || window::is_away(app) {
        if page_shows_updates(app) {
            return;
        }
        thread::sleep(Duration::from_secs(30));
    }
    if page_shows_updates(app) || updates.installing.load(Ordering::SeqCst) {
        return;
    }
    *told = version.clone();
    let text = format!("Rushes {version} is downloaded. Restarting takes a moment.");
    if ask(app, "Update Rushes", &text, "Restart now", "Later") {
        let _one = lock(&updates.working);
        let offered = still_offered(app);
        let manifest = lock(&updates.found)
            .as_ref()
            .map_or(Value::Null, |f| f.update.raw_json.clone());
        match offered {
            Still::There if may_restart(app, &manifest) => install_found(app),
            Still::There | Still::Other => return, // the work goes on, or the next look finds the newer one
            Still::Gone => {}
        }
        // still here, so it failed
        let why = lock(&updates.told).why.clone();
        if let Some(why) = why {
            say(app, "The update was not installed", &why);
        }
    } else {
        shared.change(|s| s.later = Some(Later::from(&version, now())));
    }
}
