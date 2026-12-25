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

use crate::links::decode;

/// Where releases are. `releases/latest` never names a pre-release.
pub const RELEASES: &str = "https://github.com/jordanallenlewis/rushes/releases";

/// The update manifest of one version, to go back to it.
pub fn manifest_of(version: &str) -> String {
    format!("{RELEASES}/download/v{version}/latest.json")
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
    /// Update and restart, once no edit is going and none would lose finished steps.
    Install,
    /// The same, although an edit loses finished steps: the user read which.
    InstallNow,
    /// Do not install after all, while the app still waits.
    Stop,
    Later,
    Automatic(bool),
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
        "install-now" => Ask::InstallNow,
        "stop" => Ask::Stop,
        "later" => Ask::Later,
        "auto-on" => Ask::Automatic(true),
        "auto-off" => Ask::Automatic(false),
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

/// What the release list says right before an update that was found earlier is installed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Still {
    /// The same version with the same signature.
    There,
    /// There is another one by now.
    Other,
    /// It was called back.
    Gone,
}

/// `now` is what is offered now: the version and its signature.
pub fn still(found: (&str, &str), now: Option<(&str, &str)>) -> Still {
    match now {
        None => Still::Gone,
        Some(now) if now == found => Still::There,
        Some(_) => Still::Other,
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
    /// What failed: `check`, `download` or `install`.
    pub during: Option<&'static str>,
    pub why: Option<String>,
    pub seconds: u64,
    pub checked: Option<u64>,
    pub auto: bool,
    /// The user said "Later" to `next`, and it still rests.
    pub later: bool,
    /// What the steps of `next` are made from, for the page to ask the engine which finished work it would lose.
    pub steps: Option<Value>,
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

/// What the steps of a version are made from (rushes.open_edit), as its manifest has them. The engine checks it.
pub fn steps(manifest: &Value) -> Option<Value> {
    manifest.get("steps").filter(|s| s.is_object()).cloned()
}

/// What the engine says to `/api/updates/edits`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Edits {
    /// Which finished steps of which edit an update makes again, in a sentence. `None` when nothing is lost.
    pub say: Option<String>,
    /// It keeps the update waiting for those edits.
    pub waits: bool,
}

/// `None`: it did not say, so finished work may be lost. An engine from before this question has nothing to say (404).
pub fn edits(status: u16, body: &str) -> Option<Edits> {
    if status == 404 {
        return Some(Edits {
            say: None,
            waits: true,
        });
    }
    let answer: Value = serde_json::from_str(body).ok()?;
    let data = answer.get("data").filter(|_| status == 200)?;
    let say = match data.get("say")? {
        Value::Null => None,
        said => Some(said.as_str()?.to_string()),
    };
    Some(Edits {
        say,
        waits: data.get("waits")?.as_bool()?,
    })
}

/// The app did not hear which edits are open. In [`plain`] words, it is the reason why nothing was installed.
pub const NOT_ASKED: &str = "the engine did not say which edits are open";

/// Why something did not work, in words for the person. The log keeps the original.
pub fn plain(why: &str) -> String {
    let has = |words: &[&str]| {
        let why = why.to_lowercase();
        words.iter().any(|w| why.contains(w))
    };
    if why == NOT_ASKED {
        "Rushes could not find out whether an edit would lose finished steps.".into()
    } else if has(&["signature", "minisign", "public key"]) {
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
    fn what_an_update_makes_again_goes_from_the_manifest_to_the_page_and_back_from_the_engine() {
        let manifest = json!({"steps": {"matte": {"is": "a"}}});
        assert_eq!(steps(&manifest), Some(json!({"matte": {"is": "a"}})));
        assert_eq!(steps(&json!({})), None);
        assert_eq!(steps(&json!({"steps": "all"})), None);
        let told = Told {
            steps: steps(&manifest),
            ..Told::default()
        };
        assert!(tell(&told).contains(r#""steps":{"matte":{"is":"a"}}"#));
        let said = r#"{"ok": true, "data": {"edits": [{}], "say": "Updating now makes 2 finished steps again.", "waits": true}}"#;
        assert_eq!(
            edits(200, said),
            Some(Edits {
                say: Some("Updating now makes 2 finished steps again.".into()),
                waits: true
            })
        );
        let none = r#"{"ok": true, "data": {"edits": [], "say": null, "waits": false}}"#;
        assert_eq!(edits(200, none), Some(Edits::default()));
        // an engine from before this question has no such edits to tell of
        assert_eq!(
            edits(404, "not found").map(|e| (e.say, e.waits)),
            Some((None, true))
        );
    }

    #[test]
    fn no_answer_is_never_taken_for_nothing_is_lost() {
        for (status, body) in [
            (500, r#"{"ok": true, "data": {"say": null, "waits": true}}"#),
            (503, ""),
            (200, ""),
            (200, "[]"),
            (200, r#"{"ok": false, "data": {}}"#),
            (200, r#"{"data": {"say": null}}"#),
            (200, r#"{"data": {"say": 3, "waits": true}}"#),
        ] {
            assert_eq!(edits(status, body), None, "{status} {body}");
        }
        assert!(plain(NOT_ASKED).contains("lose finished steps"));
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
            at("/desktop/updates/install-now", Some("key=k3y")),
            Some(Ask::InstallNow)
        );
        assert_eq!(
            at("/desktop/updates/auto-off", Some("key=k3y")),
            Some(Ask::Automatic(false))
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
    fn a_release_that_was_called_back_is_not_installed() {
        let found = ("0.5.0", "sig");
        assert_eq!(still(found, Some(found)), Still::There);
        assert_eq!(still(found, None), Still::Gone);
        assert_eq!(still(found, Some(("0.5.0", "other"))), Still::Other);
        assert_eq!(still(found, Some(("0.5.1", "sig"))), Still::Other);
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
