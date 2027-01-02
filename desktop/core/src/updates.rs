//! Which update this computer takes, and when.
//!
//! Every release carries `latest.json`: the files per platform, each with its minisign signature, and
//! `"rollout": {"percent": N}`. Each computer works out for itself whether it is among the first N percent, from a
//! random number that never leaves it, so a staged rollout needs no server and tells nobody anything.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::hash_map::RandomState;
use std::hash::{BuildHasher, Hasher};
use std::net::IpAddr;

use crate::compat::{is_nightly, python_version};
use crate::links::decode;

/// Where releases are. `releases/latest` never names a pre-release.
pub const RELEASES: &str = "https://github.com/jordanallenlewis/rushes/releases";

/// The manifest of the newest nightly, asked for only while the switch is on (.github/workflows/desktop-release.yml).
pub const NIGHTLY: &str =
    "https://github.com/jordanallenlewis/rushes/releases/download/nightly/latest.json";

/// The key of nightlies and of nothing else. Releases have the one in tauri.conf.json, so a file signed for nightly never
/// passes as a release.
pub const NIGHTLY_KEY: &str = include_str!("../../nightly.pub");

/// A version's tag, which is the version as people read it: 0.4.8-0.1 is v0.4.7.1. All nightlies share one.
pub fn tag_of(version: &str) -> String {
    if is_nightly(version) {
        "nightly".into()
    } else if version.contains("-0.") {
        format!("v{}", python_version(version))
    } else {
        format!("v{version}")
    }
}

/// The update manifest of one version, to go back to it. A night replaces the one before, so a nightly has none.
pub fn manifest_of(version: &str) -> Option<String> {
    (!is_nightly(version)).then(|| format!("{RELEASES}/download/{}/latest.json", tag_of(version)))
}

/// The switch is off and a nightly still runs: the newest release is the way back, older or not.
pub fn leaves(nightly: bool, version: &str) -> bool {
    !nightly && is_nightly(version)
}

/// Why Windows cannot go back to a version by itself, from the file it would get. Before the MSI, Rushes came as a setup
/// program (`.exe`). That would install a second copy beside this one, which its uninstaller knows nothing of.
pub fn cannot_go_back(version: &str, file: &str) -> Option<String> {
    file.ends_with(".exe").then(|| {
        format!(
            "Version {version} came as an older kind of installer. Remove Rushes in Windows' Settings, Apps, before you \
             install it. Your projects and settings stay."
        )
    })
}

/// Bringing an already visible window to the front is only a focus change.
#[derive(Debug, PartialEq, Eq)]
pub enum Reopen {
    Focus,
    App,
    Studio,
}

pub fn on_show(was_hidden: bool, self_updates: bool) -> Reopen {
    match (was_hidden, self_updates) {
        (false, _) => Reopen::Focus,
        (true, true) => Reopen::App,
        (true, false) => Reopen::Studio,
    }
}

/// Who asked for the update check.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Asked {
    /// The app itself, in the background.
    App,
    /// The user, from the menu: the newest version, whatever the rollout says.
    User,
}

/// This computer's place in the rollout of `version`, 0 to 99. A different place for each version, so it is not always
/// the same people who go first.
pub fn place(install_id: u64, version: &str) -> u32 {
    // FNV-1a, then a mixing step: the last digits of plain FNV are not even enough for a percentage
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in install_id.to_le_bytes().iter().chain(version.as_bytes()) {
        hash = (hash ^ u64::from(*byte)).wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash ^= hash >> 33;
    hash = hash.wrapping_mul(0xff51_afd7_ed55_8ccd);
    hash ^= hash >> 33;
    (hash % 100) as u32
}

/// The share of computers a manifest is for. A manifest without one is for everybody; one that makes no sense is for
/// nobody, so a typing mistake cannot push an update out.
pub fn percent(manifest: &Value) -> u32 {
    match manifest.get("rollout") {
        None => 100,
        Some(rollout) => match rollout.get("percent").and_then(Value::as_u64) {
            Some(p) if p <= 100 => p as u32,
            _ => 0,
        },
    }
}

/// Whether to offer `version`.
pub fn offer(
    asked: Asked,
    manifest: &Value,
    version: &str,
    install_id: u64,
    skip: &[String],
) -> bool {
    match asked {
        Asked::User => percent(manifest) > 0, // 0 percent is a release that was called back
        Asked::App => {
            let skipped = skip.iter().any(|v| v == version);
            !skipped && place(install_id, version) < percent(manifest)
        }
    }
}

/// A background poll must not start an out-of-cohort download. If there was
/// already an offer, keep the manual choice in Settings for the newest release.
/// A recall (zero percent) or an automatic skip still removes the offer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Availability {
    Hidden,
    Manual,
    Automatic,
}

pub fn availability(
    asked: Asked,
    had_offer: bool,
    manifest: &Value,
    version: &str,
    install_id: u64,
    skip: &[String],
) -> Availability {
    if asked == Asked::App && offer(asked, manifest, version, install_id, skip) {
        Availability::Automatic
    } else if (asked == Asked::User || (had_offer && !skip.iter().any(|v| v == version)))
        && offer(Asked::User, manifest, version, install_id, skip)
    {
        Availability::Manual
    } else {
        Availability::Hidden
    }
}

/// Whether `version` is out while other computers get it first. The page must not call the older one the newest.
pub fn comes_later(manifest: &Value, version: &str, install_id: u64, skip: &[String]) -> bool {
    !skip.iter().any(|v| v == version)
        && offer(Asked::User, manifest, version, install_id, skip)
        && !offer(Asked::App, manifest, version, install_id, skip)
}

/// "Later": this version is not offered again before `until`, in seconds since 1970.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Later {
    pub version: String,
    pub until: u64,
}

/// How long "Later" is.
pub const LATER: u64 = 3 * 24 * 60 * 60;

impl Later {
    pub fn from(version: &str, now: u64) -> Later {
        Later {
            version: version.into(),
            until: now.saturating_add(LATER),
        }
    }

    /// Whether `version` rests now. A clock that was set back does not make it rest for longer.
    pub fn rests(&self, version: &str, now: u64) -> bool {
        self.version == version && now < self.until && self.until - now <= LATER
    }
}

// ------------------------------------------------------------------------------------------------ the studio's page

/// What the studio's page may ask of the app about updates, as the last part of the address it goes to:
/// `/desktop/updates/<what>?key=<key>`. The window catches that before anything is loaded (window::build), so only the
/// page in the window can ask: a web page, a browser and a paired device have no such window.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ask {
    /// The page is there and shows updates itself. Tell it how things are.
    Hello,
    Check,
    /// Update and restart, once no edit is going.
    Install,
    /// Do not install after all, while the app still waits.
    Stop,
    Later,
    Automatic(bool),
    Nightly(bool),
}

/// A new key for the page. The standard library's hash keys come from the system's random numbers.
pub fn new_key() -> String {
    let part = || RandomState::new().build_hasher().finish();
    format!("{:016x}{:016x}", part(), part())
}

pub const ASKS: &str = "/desktop/updates/";

/// Where the page goes to bring the window back, such as after a sign-in in the browser. It needs the key too.
pub const COME_FORWARD: &str = "/desktop/come-forward";

/// Whether an address came from the page itself: it has the key the app gave the page at this start, and nothing else.
pub fn has_key(query: Option<&str>, key: &str) -> bool {
    !key.is_empty() && query.and_then(|q| q.strip_prefix("key=")) == Some(key)
}

/// The question in an address, or `None` when it is none or has another key than the one the app gave the page at this
/// start: a link in a text of the studio cannot start an update.
pub fn ask(path: &str, query: Option<&str>, key: &str) -> Option<Ask> {
    if !has_key(query, key) {
        return None;
    }
    Some(match path.strip_prefix(ASKS)? {
        "hello" => Ask::Hello,
        "check" => Ask::Check,
        "install" => Ask::Install,
        "stop" => Ask::Stop,
        "later" => Ask::Later,
        "auto-on" => Ask::Automatic(true),
        "auto-off" => Ask::Automatic(false),
        "nightly-on" => Ask::Nightly(true),
        "nightly-off" => Ask::Nightly(false),
        _ => return None,
    })
}

/// Whether an address is one of the app's own (`/desktop/...` on this computer, whatever the port) or holds the page's key.
/// The window answers these; they are never loaded and never opened in a browser.
pub fn is_own(host: Option<&str>, path: &str, whole: &str, key: &str) -> bool {
    if !key.is_empty() && whole.contains(key) {
        return true;
    }
    let host = host.unwrap_or("").trim_matches(['[', ']']);
    let here = host.eq_ignore_ascii_case("localhost")
        || host.ends_with(".localhost")
        || host
            .parse::<IpAddr>()
            .is_ok_and(|ip| ip.is_loopback() || ip.is_unspecified());
    let path = decode(path).unwrap_or_default();
    let first = path.split(['/', '\\']).find(|part| !part.is_empty());
    here && first.is_some_and(|part| part.eq_ignore_ascii_case("desktop"))
}

/// A failed lookup is different from an answer that withdraws the release. Only a transport
/// failure can leave an already verified download eligible for installation.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LookupError {
    Offline,
    Invalid,
}

impl LookupError {
    /// Inspect the transport causes, never release text, HTTP statuses or a signature error.
    pub fn from_connection(mut error: &(dyn std::error::Error + 'static)) -> Self {
        use std::io::{Error, ErrorKind::*};
        loop {
            if let Some(io) = error.downcast_ref::<Error>() {
                if matches!(
                    io.kind(),
                    NetworkUnreachable
                        | HostUnreachable
                        | NotConnected
                        | ConnectionRefused
                        | TimedOut
                ) {
                    return Self::Offline;
                }
            }
            let Some(cause) = error.source() else {
                return Self::Invalid;
            };
            error = cause;
        }
    }
}

/// What the app may do after looking for the latest release.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Still {
    /// Already verified in this process, with the same version and signature, or offline.
    There,
    /// Download the new offer and verify it. Discard any older bytes first.
    Other,
    /// No longer offered, including a recall.
    Gone,
    /// Cannot establish that the download is safe to use.
    Failed,
}

/// Both tuples identify a release by version and signature. Only bytes returned by
/// Tauri's signature-checking download can count as `verified`.
pub fn still(
    verified: Option<(&str, &str)>,
    now: Result<Option<(&str, &str)>, LookupError>,
) -> Still {
    match now {
        Ok(None) => Still::Gone,
        Ok(Some(now)) if Some(now) == verified => Still::There,
        Ok(Some(_)) => Still::Other,
        Err(LookupError::Offline) if verified.is_some() => Still::There,
        Err(_) => Still::Failed,
    }
}

/// A fresh lookup before downloading avoids fetching a stale offer. Check again
/// immediately after each wait, even for a download completed in the background.
/// The caller still closes the engine to new work before restarting.
pub fn prepare_install(
    mut verified: bool,
    mut check: impl FnMut() -> Still,
    mut fetch: impl FnMut() -> bool,
    mut wait: impl FnMut() -> bool,
) -> bool {
    loop {
        if verified && !wait() {
            return false;
        }
        match check() {
            Still::There => return verified,
            Still::Other => {
                if !fetch() {
                    return false;
                }
                verified = true;
            }
            Still::Gone | Still::Failed => return false,
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Phase {
    #[default]
    Idle,
    Checking,
    /// This is the newest version.
    Newest,
    Available,
    Downloading,
    /// Downloaded, and its signature is right.
    Ready,
    /// It installs when the edits that are going have ended.
    Waiting,
    /// They have: it installs in `seconds`.
    Soon,
    Installing,
    Failed,
    /// This copy cannot update itself.
    Cannot,
}

/// How updating stands: all the page gets to know.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Told {
    pub phase: Phase,
    /// A retry on the start page must keep the exact release the person chose.
    #[serde(skip)]
    pub rollback: bool,
    /// The app's version.
    pub version: String,
    /// The version there is.
    pub next: Option<String>,
    /// One line of what is new, when the release says it.
    pub summary: Option<String>,
    pub done: u64,
    pub total: u64,
    /// The user asked for what is going on, so it may say how it ended.
    pub asked: bool,
    /// Eligible for a quiet download once the studio reports an unmetered connection.
    pub automatic: bool,
    /// What failed: `check`, `download` or `install`.
    pub during: Option<&'static str>,
    pub why: Option<String>,
    pub seconds: u64,
    pub checked: Option<u64>,
    pub auto: bool,
    pub nightly: bool,
    /// The user said "Later" to `next`, and it still rests.
    pub later: bool,
}

/// The call that tells the page. It runs in the page, which gets data and no way back.
pub fn tell(told: &Told) -> String {
    let data = serde_json::to_string(told).unwrap_or_else(|_| "null".into());
    // `<` cannot end a script, and the two separators are line ends in older JavaScript
    let data = data
        .replace('<', "\\u003c")
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029");
    format!("window.__RUSHES_UPDATE__&&window.__RUSHES_UPDATE__({data})")
}

/// What the page finds before its own scripts run: the key for its questions.
pub fn introduce(key: &str) -> String {
    let key: String = key.chars().filter(char::is_ascii_alphanumeric).collect();
    format!("window.__RUSHES_UPDATES__='{key}'")
}

/// The line about what is new, from the manifest (scripts/desktop_manifest.py takes it from the release notes). Only a
/// short plain sentence: anything else is left out, and the page links to the notes.
pub fn summary(manifest: &Value) -> Option<String> {
    let text = manifest.get("summary")?.as_str()?.trim();
    let plain = !text
        .chars()
        .any(|c| c.is_control() || "<>`[]*#".contains(c));
    (plain && (1..=240).contains(&text.chars().count())).then(|| text.to_string())
}

/// Why something did not work, in words for the person. The log keeps the original.
pub fn plain(why: &str) -> String {
    let has = |words: &[&str]| {
        let why = why.to_lowercase();
        words.iter().any(|w| why.contains(w))
    };
    if has(&["signature", "minisign", "public key"]) {
        "The download is not the file this project signed, so Rushes did not use it.".into()
    } else if has(&["no space", "os error 28", "os error 112"]) {
        "There is not enough free space on this device.".into()
    } else if has(&["permission", "access is denied", "read-only", "os error 13"]) {
        "The system did not let Rushes replace its own files.".into()
    } else if has(&["404", "valid release json"]) {
        "The newest release is not ready for this system yet.".into()
    } else if has(&[
        "request",
        "connect",
        "dns",
        "network",
        "timed out",
        "timeout",
        "resolve",
    ]) {
        "GitHub could not be reached.".into()
    } else {
        format!("The system said: {}.", why.trim().trim_end_matches('.'))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn showing_a_hidden_window_checks_in_the_app_or_the_packaged_studio() {
        assert_eq!(on_show(true, true), Reopen::App);
        assert_eq!(on_show(true, false), Reopen::Studio);
        assert_eq!(on_show(false, true), Reopen::Focus);
        assert_eq!(on_show(false, false), Reopen::Focus);
    }

    #[test]
    fn a_rollout_reaches_about_its_share_and_only_grows() {
        let at = |p: u64| json!({"rollout": {"percent": p}});
        let takes = |p: u64| {
            (0..10_000)
                .filter(|id| offer(Asked::App, &at(p), "0.5.0", *id, &[]))
                .count()
        };
        assert!((800..1200).contains(&takes(10)), "{}", takes(10));
        assert!((4600..5400).contains(&takes(50)), "{}", takes(50));
        assert_eq!((takes(0), takes(100)), (0, 10_000));
        for id in 0..1000 {
            if offer(Asked::App, &at(10), "0.5.0", id, &[]) {
                assert!(offer(Asked::App, &at(25), "0.5.0", id, &[]));
            }
        }
    }

    #[test]
    fn windows_goes_back_to_an_msi_only() {
        let at = "https://example.org/Rushes-windows-x64";
        assert_eq!(cannot_go_back("0.4.0", &format!("{at}.msi")), None);
        let why = cannot_go_back("0.4.0-beta.1", &format!("{at}-setup.exe")).unwrap();
        assert!(
            why.contains("0.4.0-beta.1") && why.contains("Remove Rushes") && !why.contains("  ")
        );
    }

    #[test]
    fn a_nightly_has_its_own_list_and_key_and_the_way_back_is_a_release() {
        let night = "0.5.0-0.dev.20270102";
        assert_eq!(manifest_of(night), None);
        assert_eq!(tag_of(night), "nightly");
        assert!(manifest_of("0.4.8-0.1")
            .unwrap()
            .ends_with("/v0.4.7.1/latest.json"));
        assert!(manifest_of("0.5.0")
            .unwrap()
            .ends_with("/v0.5.0/latest.json"));
        assert!(leaves(false, night) && !leaves(true, night) && !leaves(false, "0.5.0"));
        let conf = include_str!("../../src-tauri/tauri.conf.json");
        assert!(NIGHTLY_KEY.len() > 100 && !conf.contains(NIGHTLY_KEY.trim()));
        assert!(!conf.contains("download/nightly"));
    }

    #[test]
    fn other_computers_go_first_next_time() {
        let same = (0..10_000)
            .filter(|id| place(*id, "0.5.0") < 10 && place(*id, "0.6.0") < 10)
            .count();
        assert!(same < 250, "{same}");
    }

    #[test]
    fn asking_by_hand_skips_the_queue_but_not_a_recall() {
        let first = json!({"rollout": {"percent": 1}});
        let id = (0..).find(|id| place(*id, "0.5.0") > 50).unwrap();
        assert!(!offer(Asked::App, &first, "0.5.0", id, &[]));
        assert!(offer(Asked::User, &first, "0.5.0", id, &[]));
        assert!(!offer(
            Asked::User,
            &json!({"rollout": {"percent": 0}}),
            "0.5.0",
            id,
            &[]
        ));
    }

    #[test]
    fn a_quiet_poll_can_keep_a_manual_offer_but_cannot_override_a_recall() {
        use Availability::*;
        let version = "0.4.2";
        let id = (0..).find(|id| place(*id, version) > 50).unwrap();
        let at = |asked, had_offer, percent: u32, skip: &[String]| {
            availability(
                asked,
                had_offer,
                &json!({"rollout": {"percent": percent}}),
                version,
                id,
                skip,
            )
        };
        assert_eq!(at(Asked::App, false, 1, &[]), Hidden);
        assert_eq!(at(Asked::App, true, 1, &[]), Manual);
        assert_eq!(at(Asked::App, true, 100, &[]), Automatic);
        assert_eq!(at(Asked::App, true, 100, &[version.into()]), Hidden);
        assert_eq!(at(Asked::User, false, 1, &[]), Manual);
        for asked in [Asked::App, Asked::User] {
            assert_eq!(at(asked, true, 0, &[]), Hidden);
            assert_eq!(at(asked, true, 101, &[]), Hidden);
        }
    }

    #[test]
    fn a_version_other_computers_get_first_is_not_kept_quiet() {
        let first = |percent: u32| json!({"rollout": {"percent": percent}});
        let id = (0..).find(|id| place(*id, "0.5.0") > 50).unwrap();
        assert!(comes_later(&first(10), "0.5.0", id, &[]));
        assert!(!comes_later(&first(100), "0.5.0", id, &[])); // it is offered
        assert!(!comes_later(&first(0), "0.5.0", id, &[])); // it was called back
        assert!(!comes_later(&first(10), "0.5.0", id, &["0.5.0".into()]));
    }

    #[test]
    fn a_version_the_user_went_back_from_waits_to_be_asked_for() {
        let all = json!({});
        let skip = ["0.5.0".to_string()];
        assert!(!offer(Asked::App, &all, "0.5.0", 1, &skip));
        assert!(offer(Asked::App, &all, "0.5.1", 1, &skip));
        assert!(offer(Asked::User, &all, "0.5.0", 1, &skip));
    }

    #[test]
    fn a_rollout_that_makes_no_sense_is_for_nobody() {
        for bad in [
            json!({"rollout": 10}),
            json!({"rollout": {"percent": 1000}}),
            json!({"rollout": {"percent": "10"}}),
        ] {
            assert_eq!(percent(&bad), 0);
        }
        assert_eq!(percent(&json!({"version": "0.5.0"})), 100);
    }

    #[test]
    fn later_rests_one_version_for_some_days() {
        let later = Later::from("0.5.0", 1000);
        assert!(later.rests("0.5.0", 1000));
        assert!(later.rests("0.5.0", 1000 + LATER - 1));
        assert!(!later.rests("0.5.0", 1000 + LATER));
        assert!(!later.rests("0.5.1", 1000)); // a newer one is news
        assert!(!later.rests("0.5.0", 0)); // the clock was wrong when it was pressed
    }

    #[test]
    fn only_the_page_with_the_key_is_heard() {
        let at = |path: &str, query: Option<&str>| ask(path, query, "k3y");
        assert_eq!(
            at("/desktop/updates/hello", Some("key=k3y")),
            Some(Ask::Hello)
        );
        assert_eq!(
            at("/desktop/updates/install", Some("key=k3y")),
            Some(Ask::Install)
        );
        assert_eq!(
            at("/desktop/updates/auto-off", Some("key=k3y")),
            Some(Ask::Automatic(false))
        );
        assert_eq!(
            at("/desktop/updates/nightly-on", Some("key=k3y")),
            Some(Ask::Nightly(true))
        );
        for (path, query) in [
            ("/desktop/updates/install", None),
            ("/desktop/updates/install", Some("")),
            ("/desktop/updates/install", Some("key=")),
            ("/desktop/updates/install", Some("key=k3y2")),
            ("/desktop/updates/install", Some("x=1&key=k3y")),
            ("/desktop/updates/install/", Some("key=k3y")),
            ("/desktop/updates/", Some("key=k3y")),
            ("/desktop/check-updates", Some("key=k3y")),
            ("/api/updates", Some("key=k3y")),
        ] {
            assert_eq!(at(path, query), None, "{path} {query:?}");
        }
        assert_eq!(ask("/desktop/updates/install", Some("key="), ""), None);
        // the way back to the window asks for the same
        assert!(has_key(Some("key=k3y"), "k3y"));
        for query in [
            None,
            Some(""),
            Some("key="),
            Some("key=k3y2"),
            Some("x=1&key=k3y"),
        ] {
            assert!(!has_key(query, "k3y"), "{query:?}");
        }
        assert!(!has_key(Some("key="), ""));
        assert!(new_key().len() == 32 && new_key() != new_key());
    }

    #[test]
    fn an_address_of_the_app_never_goes_to_a_browser() {
        let own = |host: &str, path: &str| is_own(Some(host), path, "", "k3y");
        for host in [
            "127.0.0.1",
            "127.8.8.8",
            "localhost",
            "LocalHost",
            "[::1]",
            "0.0.0.0",
            "a.localhost",
        ] {
            assert!(own(host, "/desktop/updates/install"), "{host}");
        }
        for path in [
            "/desktop/",
            "//desktop/updates/hello",
            "/%64esktop/updates/hello",
            "/Desktop/x",
        ] {
            assert!(own("127.0.0.1", path), "{path}");
        }
        assert!(!own("example.org", "/desktop/updates/install"));
        assert!(!own("127.0.0.1", "/media/desktop/a"));
        assert!(!own("127.0.0.1", "/desktops"));
        assert!(!is_own(None, "/desktop/", "mailto:a", ""));
        // and the key goes nowhere, whatever the address is
        assert!(is_own(
            Some("example.org"),
            "/x",
            "https://example.org/x?key=k3y",
            "k3y"
        ));
    }

    #[test]
    fn only_verified_bytes_of_the_current_offer_can_be_installed() {
        let older = Some(("0.4.1", "signature 1"));
        let newest = Some(("0.4.2", "signature 2"));
        assert_eq!(still(older, Ok(older)), Still::There);
        assert_eq!(still(older, Ok(None)), Still::Gone);
        assert_eq!(still(older, Ok(Some(("0.4.1", "changed")))), Still::Other);
        assert_eq!(still(older, Ok(newest)), Still::Other);
        // Once 0.4.2 was seen a failed download cannot fall back to 0.4.1.
        assert_eq!(still(None, Ok(newest)), Still::Other);
        assert_eq!(still(None, Err(LookupError::Offline)), Still::Failed);
        assert_eq!(still(newest, Ok(newest)), Still::There);
    }

    #[test]
    fn offline_is_distinct_from_a_recall_or_invalid_release() {
        use std::io::{Error, ErrorKind::*};
        let verified = Some(("0.4.1", "signature"));
        for kind in [NotConnected, NetworkUnreachable, HostUnreachable, TimedOut] {
            let issue = LookupError::from_connection(&Error::from(kind));
            assert_eq!(still(verified, Err(issue)), Still::There);
            assert_eq!(still(None, Err(issue)), Still::Failed);
        }
        for kind in [InvalidData, PermissionDenied, NotFound, UnexpectedEof] {
            let issue = LookupError::from_connection(&Error::new(kind, "network timed out"));
            assert_eq!(still(verified, Err(issue)), Still::Failed);
        }
    }

    #[test]
    fn one_request_adopts_a_newer_release_after_an_edit_and_rechecks_it() {
        use std::cell::RefCell;
        let events = RefCell::new(Vec::new());
        let mut offers = [Still::Other, Still::There].into_iter();
        let ready = prepare_install(
            true,
            || {
                events.borrow_mut().push("check");
                offers.next().unwrap()
            },
            || {
                events.borrow_mut().push("download");
                true
            },
            || {
                events.borrow_mut().push("idle");
                true
            },
        );
        assert!(ready);
        assert_eq!(
            events.into_inner(),
            ["idle", "check", "download", "idle", "check"]
        );
    }

    #[test]
    fn no_restart_on_cancel_recall_or_a_failed_new_download() {
        assert!(!prepare_install(true, || panic!(), || panic!(), || false));
        assert!(!prepare_install(true, || Still::Gone, || panic!(), || true));
        assert!(!prepare_install(true, || Still::Other, || false, || true));
        assert!(!prepare_install(
            false,
            || Still::Other,
            || false,
            || panic!()
        ));
        assert!(!prepare_install(
            false,
            || Still::There,
            || panic!(),
            || panic!()
        ));
        assert!(prepare_install(true, || Still::There, || panic!(), || true));
    }

    #[test]
    fn the_page_gets_data_that_cannot_become_code() {
        let told = Told {
            phase: Phase::Ready,
            next: Some("0.5.0".into()),
            why: Some("</script>\u{2028}\"'".into()),
            ..Told::default()
        };
        let script = tell(&told);
        assert!(script.starts_with("window.__RUSHES_UPDATE__&&window.__RUSHES_UPDATE__({"));
        assert!(!script.contains('<') && !script.contains('\u{2028}'));
        assert!(script.contains(r#""phase":"ready""#) && script.contains(r#""next":"0.5.0""#));
        assert_eq!(introduce("ab'1;"), "window.__RUSHES_UPDATES__='ab1'");
    }

    #[test]
    fn only_a_plain_line_is_said_about_a_release() {
        let of = |text: &str| summary(&json!({ "summary": text }));
        assert_eq!(of(" Faster exports. ").as_deref(), Some("Faster exports."));
        assert_eq!(of(""), None);
        assert_eq!(of("<b>x</b>"), None);
        assert_eq!(of("one\ntwo"), None);
        assert_eq!(of(&"x".repeat(241)), None);
        assert_eq!(summary(&json!({"notes": "https://example.org"})), None);
        assert_eq!(summary(&json!({"summary": 1})), None);
    }

    #[test]
    fn failures_are_said_in_plain_words() {
        for (why, says) in [
            ("The signature verification failed", "not the file"),
            ("No space left on device (os error 28)", "free space"),
            ("error sending request for url (x)", "GitHub"),
            ("Permission denied (os error 13)", "did not let"),
            (
                "Could not fetch a valid release JSON from the remote",
                "not ready",
            ),
            ("odd.", "The system said: odd."),
        ] {
            assert!(plain(why).contains(says), "{why}: {}", plain(why));
        }
    }
}
