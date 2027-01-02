//! Which engines this app works with.
//!
//! Two checks, one on each side. The app states the API version it speaks (`rushes serve --supervised API`) and the
//! engine refuses one it does not take; the engine states its own in the ready line and the app refuses one outside
//! [`SUPPORTED_API`]. The engine's numbers are `API` and `API_MIN` in `src/rushes/serve/spec.py`, and
//! `tests/test_desktop_sync.py` fails when a commit's app and engine would refuse each other.

use std::fmt;
use std::ops::RangeInclusive;

/// The serve API version this app speaks.
pub const API: u32 = 1;
/// The engine API versions this app can show.
pub const SUPPORTED_API: RangeInclusive<u32> = 1..=1;

/// The side that has to be updated.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Old {
    App,
    Engine,
}

impl fmt::Display for Old {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Old::App => "app",
            Old::Engine => "engine",
        })
    }
}

/// `None` is an engine from before the ready line carried its API version: older than anything this app supports.
pub fn check(engine_api: Option<u32>) -> Result<(), Old> {
    match engine_api {
        Some(v) if SUPPORTED_API.contains(&v) => Ok(()),
        Some(v) if v > *SUPPORTED_API.end() => Err(Old::App),
        _ => Err(Old::Engine),
    }
}

/// A nightly: `0.5.0-0.dev.20270102`, or `0.5.0-rc.1.dev.20270102` after the first candidate (scripts/app_version.py).
pub fn is_nightly(semver: &str) -> bool {
    semver.contains(".dev.")
}

/// The app's SemVer as the Python package writes it: `0.4.0-rc.1` is `0.4.0rc1` (scripts/release_notes.py).
pub fn python_version(semver: &str) -> String {
    if let Some((before, day)) = semver.split_once(".dev.") {
        // the one it leads to: the number after the candidate that is out
        let next = match before.rsplit_once('.') {
            Some((front, n)) if !before.ends_with("-0") => {
                python_version(&format!("{front}.{}", n.parse::<u32>().unwrap_or(0) + 1))
            }
            _ => before.trim_end_matches("-0").to_string(),
        };
        return format!("{next}.dev{day}");
    }
    let Some((base, pre)) = semver.split_once('-') else {
        return semver.to_string();
    };
    let (kind, number) = pre.split_once('.').unwrap_or((pre, "0"));
    // A small release: 0.4.8-0.1 comes after 0.4.7 and is 0.4.7.1 (scripts/app_version.py).
    if let ("0", Some((front, Ok(patch @ 1..)))) = (
        kind,
        base.rsplit_once('.').map(|(a, z)| (a, z.parse::<u32>())),
    ) {
        return format!("{front}.{}.{number}", patch - 1);
    }
    let kind = match kind {
        "alpha" => "a",
        "beta" => "b",
        other => other,
    };
    format!("{base}{kind}{number}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_engine_in_range_is_accepted() {
        for v in SUPPORTED_API {
            assert_eq!(check(Some(v)), Ok(()));
        }
        assert!(SUPPORTED_API.contains(&API));
    }

    #[test]
    fn the_old_side_is_named() {
        assert_eq!(check(Some(SUPPORTED_API.end() + 1)), Err(Old::App));
        assert_eq!(check(Some(SUPPORTED_API.start() - 1)), Err(Old::Engine));
        assert_eq!(check(None), Err(Old::Engine));
    }

    #[test]
    fn versions_are_written_the_python_way() {
        assert_eq!(python_version("0.3.1"), "0.3.1");
        assert_eq!(python_version("0.4.0-rc.1"), "0.4.0rc1");
        assert_eq!(python_version("1.0.0-beta.12"), "1.0.0b12");
        assert_eq!(python_version("1.0.0-alpha.2"), "1.0.0a2");
        assert_eq!(python_version("0.4.8-0.1"), "0.4.7.1");
        for (ours, theirs) in [
            ("0.5.0-0.dev.20270102", "0.5.0.dev20270102"),
            ("0.5.0-rc.1.dev.20270102", "0.5.0rc2.dev20270102"),
        ] {
            assert_eq!(python_version(ours), theirs);
            assert!(is_nightly(ours) && !is_nightly(theirs));
        }
        assert!(!is_nightly("0.5.0") && !is_nightly("0.4.8-0.1"));
    }
}
