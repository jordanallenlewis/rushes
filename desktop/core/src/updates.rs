//! Which update this computer takes, and when.
//!
//! Every release carries `latest.json`: the files per platform, each with its minisign signature, and
//! `"rollout": {"percent": N}`. Each computer works out for itself whether it is among the first N percent, from a
//! random number that never leaves it, so a staged rollout needs no server and tells nobody anything.

use serde_json::Value;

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

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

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
}
