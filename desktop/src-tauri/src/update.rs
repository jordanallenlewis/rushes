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
//! same window shows the question and progress on the start page.

use rushes_desktop_core::background::Work;
use rushes_desktop_core::compat::is_nightly;
use rushes_desktop_core::state::State;
use rushes_desktop_core::updates::{
    self, Ask, Asked, Availability, Later, LookupError, Phase, Reopen, Still, Told,
};
use std::cmp;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager, Url};
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::shared::{lock, Shared};
use crate::window;

/// How often the app asks itself whether a look is due (`State::timer_due`).
const TICK: Duration = Duration::from_secs(10 * 60);
/// After the edits that were going have ended: time to say "not now".
const SOON: u64 = 10;

/// An update that was found, and its file once that is here and its signature is right.
struct Found {
    update: Update,
    file: Option<Vec<u8>>,
}

pub struct Updates {
    /// For the questions of the page, new at each start of the app.
    pub(crate) key: String,
    told: Mutex<Told>,
    found: Mutex<Option<Found>>,
    /// Held while the app looks, downloads or installs: one at a time.
    working: Mutex<()>,
    /// The start of the engine (Shared::launch) whose page shows updates, 0 for none.
    page: AtomicU64,
    on_start: AtomicBool,
    pub(crate) installing: AtomicBool,
    stop: AtomicBool,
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
                nightly: state.nightly,
                ..Told::default()
            }),
            found: Mutex::new(None),
            working: Mutex::new(()),
            page: AtomicU64::new(0),
            on_start: AtomicBool::new(false),
            installing: AtomicBool::new(false),
            stop: AtomicBool::new(false),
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
        told.nightly = state.nightly;
        told.checked = state.checked;
        told.later = match (&told.next, &state.later) {
            (Some(next), Some(later)) => later.rests(next, now()),
            _ => false,
        };
    }
    if updates.on_start.load(Ordering::SeqCst) {
        crate::boot::show_update(&app.state::<Shared>(), &told);
    } else if page_shows_updates(app) {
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
                updates.on_start.store(false, Ordering::SeqCst);
                updates.page.store(launch, Ordering::SeqCst);
                tell(&app, |_| {});
            }
            Ask::Check => {
                let _one = lock(&updates.working);
                look(&app, Asked::User, false);
            }
            Ask::Install => install_when_idle(&app),
            Ask::Stop | Ask::Later => {
                updates.stop.store(true, Ordering::SeqCst);
                let next = lock(&updates.told).next.clone();
                if let Some(next) = next {
                    app.state::<Shared>()
                        .change(|s| s.later = Some(Later::from(&next, now())));
                }
                tell(&app, |t| t.asked = false);
            }
            Ask::Automatic(on) => {
                set_automatic(&app, on);
                crate::menu::show_auto_update(&app);
            }
            Ask::Nightly(on) => {
                app.state::<Shared>().change(|s| {
                    s.nightly = on;
                    s.later = None;
                });
                tell(&app, |_| {});
                let _one = lock(&updates.working);
                *lock(&updates.found) = None; // it may be from the other list
                look(&app, Asked::User, false);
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

/// Look for an update with `working` held. Use the answer itself for the download,
/// including when a newer release appeared while an edit was running.
fn look(app: &AppHandle, asked: Asked, installing: bool) -> Still {
    if let Some(why) = cannot(app) {
        tell(app, |t| {
            t.rollback = false;
            t.phase = Phase::Cannot;
            t.why = Some(why.into());
        });
        return Still::Failed;
    }
    let updates = app.state::<Updates>();
    let before = lock(&updates.told).clone();
    // A quiet check leaves the ready card in place until the answer comes.
    if asked == Asked::User || before.phase != Phase::Ready {
        tell(app, |t| {
            t.phase = Phase::Checking;
            t.rollback = false;
            t.asked = asked == Asked::User;
            t.why = None;
            t.during = None;
            t.done = 0;
            t.total = 0;
        });
    }
    let mut availability = Availability::Hidden;
    let mut later_here = None; // out, but not yet this computer's turn
    let latest = find(app, Want::Newest).map(|found| {
        found.filter(|u| {
            let had_offer = lock(&updates.found).is_some();
            let shared = app.state::<Shared>();
            let state = lock(&shared.state);
            // nobody is moved to an older version without asking
            let leaves = updates::leaves(state.nightly, &shared.version);
            availability = updates::availability(
                if leaves { Asked::User } else { asked },
                had_offer,
                &u.raw_json,
                &u.version,
                state.install_id,
                &state.skip,
            );
            if availability == Availability::Hidden
                && updates::comes_later(&u.raw_json, &u.version, state.install_id, &state.skip)
            {
                later_here = Some(u.version.clone());
            }
            availability != Availability::Hidden
        })
    });
    let decision = {
        let found = lock(&updates.found);
        fn id(u: &Update) -> (&str, &str) {
            (u.version.as_str(), u.signature.as_str())
        }
        let verified = found
            .as_ref()
            .filter(|f| f.file.is_some())
            .map(|f| id(&f.update));
        updates::still(
            verified,
            latest.as_ref().map(|u| u.as_ref().map(id)).map_err(|e| e.0),
        )
    };
    // Forget an invalid or superseded offer before attempting another download.
    // Neither a network error nor a bad signature later can bring these bytes back.
    if decision != Still::There {
        *lock(&updates.found) = None;
    }
    match latest {
        Err((_, why)) if decision == Still::There => {
            app.state::<Shared>()
                .log(&format!("offline with a verified update: {why}"));
        }
        Err((_, why)) => {
            failed(app, "check", &why);
            return Still::Failed;
        }
        Ok(offered) => {
            app.state::<Shared>().change(|s| s.checked = Some(now()));
            let Some(update) = offered else {
                tell(app, |t| {
                    t.phase = Phase::Newest;
                    t.next = later_here;
                    t.summary = None;
                    t.why = if installing {
                        before.next.map(|v| {
                            format!("Rushes {v} is no longer offered, so it was not installed.")
                        })
                    } else {
                        None
                    };
                });
                return Still::Gone;
            };
            if decision == Still::Other {
                *lock(&updates.found) = Some(Found { update, file: None });
            }
        }
    }
    let (version, summary) = {
        let found = lock(&updates.found);
        let Some(found) = found.as_ref() else {
            return Still::Failed;
        };
        (
            found.update.version.clone(),
            updates::summary(&found.update.raw_json),
        )
    };
    tell(app, |t| {
        if !installing {
            t.asked = asked == Asked::User;
            t.automatic = availability == Availability::Automatic;
            t.phase = if decision == Still::There {
                Phase::Ready
            } else {
                Phase::Available
            };
        }
        t.next = Some(version);
        t.summary = summary;
    });
    if !installing {
        fetch_automatic(app);
    }
    decision
}

/// Called with working held, both after lookup and when the connection becomes usable.
fn fetch_automatic(app: &AppHandle) {
    let updates = app.state::<Updates>();
    let shared = app.state::<Shared>();
    let t = lock(&updates.told).clone();
    let auto = lock(&shared.state).auto_update;
    if t.phase == Phase::Available
        && t.automatic
        && !t.later
        && auto
        && shared.parts.allows_background_checks()
    {
        fetch(app, false);
    }
}

pub fn connected(app: &AppHandle) {
    let updates = app.state::<Updates>();
    if lock(&updates.told).phase == Phase::Available {
        let app = app.clone();
        thread::spawn(move || {
            let updates = app.state::<Updates>();
            let _one = lock(&updates.working);
            fetch_automatic(&app);
        });
    }
}

/// Download what was found, with `Updates::working` held. The updater checks the signature before it hands out the file.
fn fetch(app: &AppHandle, installing: bool) -> bool {
    let updates = app.state::<Updates>();
    let update = match lock(&updates.found).as_ref() {
        None => return false,
        Some(found) if found.file.is_some() => return true,
        Some(found) => found.update.clone(),
    };
    let result = download(app, &update);
    match result {
        Ok(file) => {
            if let Some(found) = lock(&updates.found).as_mut() {
                found.file = Some(file);
            }
            if !installing {
                tell(app, |t| t.phase = Phase::Ready);
            }
            true
        }
        Err(why) => {
            failed(app, "download", &why);
            false
        }
    }
}

/// Forward real bytes to either page. Only Tauri's verified result can reach install().
fn download(app: &AppHandle, update: &Update) -> Result<Vec<u8>, String> {
    tell(app, |t| {
        t.phase = Phase::Downloading;
        t.done = 0;
        t.total = 0;
    });
    let (mut done, mut said) = (0u64, Instant::now());
    tauri::async_runtime::block_on(update.download(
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
    ))
    .map_err(|e| e.to_string())
}

/// "Update and restart" on the page. An edit that is going is never stopped for it: the update waits until none is.
fn install_when_idle(app: &AppHandle) {
    let updates = app.state::<Updates>();
    if updates.installing.swap(true, Ordering::SeqCst) {
        return;
    }
    updates.stop.store(false, Ordering::SeqCst);
    app.state::<Shared>().change(|s| s.later = None); // wanted after all
    tell(app, |t| {
        t.asked = true;
        if t.phase != Phase::Downloading {
            t.phase = Phase::Checking;
        }
    });
    {
        let _one = lock(&updates.working);
        let shared = app.state::<Shared>();
        // A verified download can wait as it is. Otherwise check *before* downloading
        // so an available card from yesterday does not fetch yesterday's release.
        let mut ready = lock(&updates.found)
            .as_ref()
            .is_some_and(|f| f.file.is_some());
        while updates::prepare_install(
            ready,
            || look(app, Asked::User, true),
            || fetch(app, true),
            || wait_until_idle(app),
        ) {
            ready = true;
            if updates.stop.load(Ordering::SeqCst) {
                continue; // wait_until_idle reports the cancellation
            }
            // Serialize the last idle check against managed engine switches.
            let engine = lock(&shared.starting);
            if !shared.parts.busy() && shared.close_to_work().is_some_and(Work::is_none) {
                install_found(app);
                drop(engine);
                if !updates.on_start.load(Ordering::SeqCst) {
                    crate::boot::launch(app); // an install that returns failed, bring the studio back
                }
                break;
            }
            drop(engine);
            thread::sleep(Duration::from_secs(2));
        }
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
    let idle = || !shared.parts.busy() && shared.is_idle();
    let mut waited = false;
    loop {
        if stopped() {
            return false;
        }
        if idle() {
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
                free = idle();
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

fn install_found(app: &AppHandle) {
    let updates = app.state::<Updates>();
    let Some(Found {
        update,
        file: Some(file),
    }) = lock(&updates.found).take()
    else {
        return;
    };
    tell(app, |t| t.phase = Phase::Installing);
    thread::sleep(Duration::from_millis(700)); // the page says so before its engine goes
    if let Err(why) = install(app, &update, file) {
        failed(app, "install", &why);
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

enum Want<'a> {
    /// What the switch says: nightlies and releases, or releases only.
    Newest,
    /// The newest release, also when it is older than what runs.
    Release,
    /// This version, to go back to it.
    Exactly(&'a str),
}

/// The update to offer.
fn find(app: &AppHandle, want: Want) -> Result<Option<Update>, (LookupError, String)> {
    let shared = app.state::<Shared>();
    let nightly = lock(&shared.state).nightly;
    if nightly && matches!(want, Want::Newest) {
        let found = ask(app, Some(updates::NIGHTLY), |order, _| order.is_gt())?;
        if found.is_some() {
            return Ok(found);
        }
        // none tonight: the release that the last one led to can be out
    }
    match want {
        Want::Newest if !updates::leaves(nightly, &shared.version) => {
            ask(app, None, |order, _| order.is_gt())
        }
        Want::Newest | Want::Release => ask(app, None, |order, _| order.is_ne()),
        Want::Exactly(version) => {
            let Some(manifest) = updates::manifest_of(version) else {
                return Ok(None);
            };
            let wanted = version.to_string();
            ask(app, Some(&manifest), move |_, there| there == wanted)
        }
    }
}

/// Ask one list, `None` for the releases', whether it has a version to take: how that compares to what runs, and its number. Each file must have the signature of that list.
fn ask(
    app: &AppHandle,
    list: Option<&str>,
    take: impl Fn(cmp::Ordering, &str) -> bool + Send + Sync + 'static,
) -> Result<Option<Update>, (LookupError, String)> {
    let invalid = |why| (LookupError::Invalid, why);
    let mut builder = app
        .updater_builder()
        .timeout(Duration::from_secs(15))
        .header("Cache-Control", "no-cache")
        .map_err(|e| invalid(e.to_string()))?
        // Windows only: the MSI replaces a newer version just when told to, and `take` has decided that already
        .installer_arg("RUSHES_GO_BACK=1")
        .version_comparator(move |now, there| {
            take(there.version.cmp(&now), &there.version.to_string())
        });
    let nightly = list == Some(updates::NIGHTLY);
    if let Some(list) = list {
        let list = Url::parse(list).map_err(|e| invalid(e.to_string()))?;
        builder = builder
            .endpoints(vec![list])
            .map_err(|e| invalid(e.to_string()))?;
    }
    if nightly {
        builder = builder.pubkey(updates::NIGHTLY_KEY.trim());
    }
    let updater = builder.build().map_err(|e| invalid(e.to_string()))?;
    use tauri_plugin_updater::Error::{ReleaseNotFound, Reqwest, TargetNotFound, TargetsNotFound};
    let found = match tauri::async_runtime::block_on(updater.check()) {
        // The short timeout is only for the manifest. An installer can be much larger.
        Ok(found) => found.map(|mut update| {
            update.timeout = None;
            update
        }),
        // The newest version has no file for this system yet (the Mac app can come later).
        Err(TargetNotFound(_) | TargetsNotFound(_)) if list.is_none() || nightly => None,
        Err(ReleaseNotFound) if nightly => None,
        // Restrict offline use to a failure establishing the request. A rejected
        // certificate, HTTP error or invalid response must still block installation.
        Err(Reqwest(e)) if e.is_request() && (e.is_dns() || e.is_timeout()) => {
            return Err((LookupError::Offline, e.to_string()))
        }
        Err(Reqwest(e)) if e.is_connect() => {
            return Err((LookupError::from_connection(&e), e.to_string()))
        }
        Err(e) => return Err(invalid(e.to_string())),
    };
    Ok(found)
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

/// "Check for Updates" in the menu, and "Update Rushes" on the start page.
pub fn by_hand(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        if !lock(&app.state::<Shared>().state).welcomed {
            return;
        }
        let updates = app.state::<Updates>();
        if page_shows_updates(&app) {
            window::go(&app, "/settings/updates");
            if cannot(&app).is_some() {
                window::run_in_studio(&app, "window.dispatchEvent(new Event('rushes-check'))");
            } else {
                let _one = lock(&updates.working);
                look(&app, Asked::User, false);
            }
            return;
        }
        // An incompatible or older engine may have no update page yet. Stay in the same window.
        let _one = lock(&updates.working);
        updates.on_start.store(true, Ordering::SeqCst);
        window::show_start_page(&app);
        window::bring_forward(&app);
        look(&app, Asked::User, false);
    });
}

pub fn leave(app: &AppHandle) {
    app.state::<Updates>()
        .on_start
        .store(false, Ordering::SeqCst);
    if app.state::<Shared>().ready().is_some() {
        window::go(app, "/");
    } else {
        crate::boot::launch(app);
    }
}

pub fn downloads(app: &AppHandle) {
    let updates = app.state::<Updates>();
    let told = lock(&updates.told).clone();
    let at = match told.next {
        Some(version) if told.rollback || is_nightly(&version) => {
            format!("{}/tag/{}", updates::RELEASES, updates::tag_of(&version))
        }
        _ => format!("{}/latest", updates::RELEASES),
    };
    let _ = app.opener().open_url(at, None::<&str>);
    leave(app);
}

pub fn from_start(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || install_when_idle(&app));
}

pub fn stop(app: &AppHandle) {
    app.state::<Updates>().stop.store(true, Ordering::SeqCst);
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
        let updates = app.state::<Updates>();
        let _one = lock(&updates.working);
        updates.on_start.store(true, Ordering::SeqCst);
        tell(&app, |t| {
            t.phase = Phase::Checking;
            t.rollback = true;
            t.next = Some(before.clone());
        });
        let result = match cannot(&app) {
            Some(why) => Err(why.to_string()),
            // last night's files are gone: from there the way back is the newest release
            None if is_nightly(&before) => find(&app, Want::Release).map_err(|(_, why)| why),
            None => find(&app, Want::Exactly(&before)).map_err(|(_, why)| why),
        }
        .and_then(|found| {
            found.ok_or_else(|| format!("Version {before} is no longer on the download page."))
        })
        .and_then(|update| {
            if let Some(why) = updates::cannot_go_back(&before, update.download_url.as_str()) {
                return Err(why);
            }
            let version = update.version.clone();
            tell(&app, |t| t.next = Some(version));
            download(&app, &update).map(|file| (file, update))
        });
        let why = match result {
            Ok((file, update)) => {
                tell(&app, |t| t.phase = Phase::Installing);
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
        failed(&app, "install", &why);
    });
}

/// Start the lookup alongside engine startup. Hello delivers even an early answer.
pub fn opened(app: &AppHandle) {
    if cannot(app).is_none() {
        let app = app.clone();
        thread::spawn(move || look_quietly(&app, State::check_due));
    }
}

/// A packaged desktop relies on the studio, which stays loaded while hidden.
pub fn reopened(app: &AppHandle, hidden: bool) {
    match updates::on_show(hidden, cannot(app).is_none()) {
        Reopen::Focus => {}
        Reopen::App => opened(app),
        Reopen::Studio => {
            window::run_in_studio(app, "window.dispatchEvent(new Event('rushes-reopened'))")
        }
    }
}

pub fn in_background(app: &AppHandle) {
    if cannot(app).is_some() {
        return;
    }
    let app = app.clone();
    thread::spawn(move || loop {
        thread::sleep(TICK);
        look_quietly(&app, State::timer_due);
    });
}

fn look_quietly(app: &AppHandle, due: fn(&State, u64) -> bool) {
    let (shared, updates) = (app.state::<Shared>(), app.state::<Updates>());
    let Ok(_one) = updates.working.try_lock() else {
        return;
    };
    let when = now();
    if cfg!(test)
        || std::env::var_os("CI").is_some()
        || !due(&lock(&shared.state), when)
        || updates.on_start.load(Ordering::SeqCst)
        || updates.installing.load(Ordering::SeqCst)
    {
        return;
    }
    shared.change(|s| s.update_attempt = Some(when));
    look(app, Asked::App, false);
}
