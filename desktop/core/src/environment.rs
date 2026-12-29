//! The environment an engine started from a desktop app needs.
//!
//! An app opened from the Finder, the Start menu or a launcher does not get the PATH of a terminal, so FFmpeg from
//! Homebrew or winget and the agent programs in `~/.local/bin` would be missing. An AppImage has the opposite problem:
//! its start script points library paths into the image, which breaks a Python that is not part of it.

use std::env;
use std::ffi::{OsStr, OsString};
use std::path::{Path, PathBuf};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Os {
    Linux,
    Mac,
    Windows,
}

impl Os {
    pub fn current() -> Os {
        if cfg!(windows) {
            Os::Windows
        } else if cfg!(target_os = "macos") {
            Os::Mac
        } else {
            Os::Linux
        }
    }
}

/// Variables that would change which engine, studio or Python libraries run. `RUSHES_UI_DIR` is the important one: the
/// app must show the studio of the engine it started, whatever a developer's shell exports.
pub const NEVER_INHERITED: [&str; 8] = [
    "RUSHES_UI_DIR",
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "RUSHES_GRAPHICS_MB",
    "RUSHES_MANAGED",
    "RUSHES_UPDATE_METHOD",
    "RUSHES_UV",
];

/// Where programs are installed that a desktop session's PATH may not name, most specific first.
pub fn program_folders(os: Os, home: &Path, local_app_data: Option<&Path>) -> Vec<PathBuf> {
    match os {
        Os::Mac => vec![
            // ffmpeg-full is "keg-only": Homebrew never links it into bin. Plain ffmpeg has no caption renderer.
            "/opt/homebrew/opt/ffmpeg-full/bin".into(),
            "/usr/local/opt/ffmpeg-full/bin".into(),
            "/opt/homebrew/bin".into(),
            "/usr/local/bin".into(),
            home.join(".local/bin"),
        ],
        Os::Linux => vec![home.join(".local/bin"), "/usr/local/bin".into()],
        Os::Windows => {
            let mut v = vec![home.join(".local").join("bin")];
            if let Some(local) = local_app_data {
                v.insert(0, local.join("Microsoft").join("WinGet").join("Links"));
            }
            v
        }
    }
}

/// `path` with `extra` folders after its own, each once. The user's own order always wins, except for ffmpeg-full on
/// a Mac, which has to come before the plain ffmpeg beside it.
pub fn extended_path(path: &OsStr, extra: &[PathBuf]) -> OsString {
    let own: Vec<PathBuf> = env::split_paths(path)
        .filter(|p| !p.as_os_str().is_empty())
        .collect();
    let (first, last): (Vec<_>, Vec<_>) = extra
        .iter()
        .filter(|p| !own.contains(p))
        .cloned()
        .partition(|p| p.to_string_lossy().contains("ffmpeg-full"));
    let all = first.into_iter().chain(own).chain(last);
    env::join_paths(all).unwrap_or_else(|_| path.to_os_string())
}

/// Whether a Mac runs the app from where it was downloaded to and not from where it was installed, given its program:
/// from the disk image, or from the hidden read-only copy macOS makes of an app nobody has moved yet ("translocation").
/// Neither can be updated, and both are gone when the disk image is. `is_link` says whether a path is a symlink: only
/// a disk image has the one to Applications beside the app, a drive with programs of its own does not.
pub fn not_installed(os: Os, program: &Path, is_link: impl Fn(&Path) -> bool) -> bool {
    if os != Os::Mac {
        return false;
    }
    if program
        .components()
        .any(|c| c.as_os_str() == "AppTranslocation")
    {
        return true;
    }
    let bundle = program
        .ancestors()
        .find(|p| p.extension().is_some_and(|e| e == "app"));
    let Some(folder) = bundle.and_then(Path::parent) else {
        return false;
    };
    folder.parent() == Some(Path::new("/Volumes")) && is_link(&folder.join("Applications"))
}

/// The end of the folder in which the AppImage's start script links the computer's own libraries, for the window only
/// (desktop/src-tauri/linux/system-libraries.sh).
const WINDOW_LIBRARIES: &str = "/cloud.rushes.desktop/system-libraries";

/// What to change in the variables an AppImage's start script set, given its mount folder: entries inside the image and
/// the window's libraries go, and a variable with nothing else left is removed (`None`).
pub fn without_appimage<I>(vars: I, appdir: &str) -> Vec<(String, Option<String>)>
where
    I: IntoIterator<Item = (String, String)>,
{
    if appdir.is_empty() {
        return Vec::new();
    }
    let mut changes = Vec::new();
    for (key, value) in vars {
        if key == "APPDIR" || key == "APPIMAGE" || !value.contains(appdir) {
            continue;
        }
        let kept: Vec<&str> = value
            .split(':')
            .filter(|part| {
                !part.is_empty() && !part.starts_with(appdir) && !part.ends_with(WINDOW_LIBRARIES)
            })
            .collect();
        changes.push((
            key,
            if kept.is_empty() {
                None
            } else {
                Some(kept.join(":"))
            },
        ));
    }
    changes
}

/// The program `name` in the folders of `path`, as a shell would find it.
pub fn find_program(name: &str, path: &OsStr) -> Option<PathBuf> {
    let file = if cfg!(windows) {
        format!("{name}.exe")
    } else {
        name.to_string()
    };
    env::split_paths(path)
        .filter(|dir| !dir.as_os_str().is_empty())
        .map(|dir| dir.join(&file))
        .find(|p| is_program(p))
}

#[cfg(unix)]
fn is_program(p: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    p.metadata()
        .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
}

#[cfg(not(unix))]
fn is_program(p: &Path) -> bool {
    p.is_file()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn joined(parts: &[&str]) -> OsString {
        env::join_paths(parts).unwrap()
    }

    #[test]
    fn folders_are_added_once_and_after_the_users_own() {
        let path = joined(&["/a", "/b"]);
        let extra = [PathBuf::from("/b"), PathBuf::from("/c")];
        assert_eq!(extended_path(&path, &extra), joined(&["/a", "/b", "/c"]));
        assert_eq!(extended_path(OsStr::new(""), &extra), joined(&["/b", "/c"]));
    }

    #[test]
    fn a_mac_finds_the_ffmpeg_with_captions_first() {
        let folders = program_folders(Os::Mac, Path::new("/mac/me"), None);
        let path = extended_path(&joined(&["/opt/homebrew/bin", "/usr/bin"]), &folders);
        let found: Vec<_> = env::split_paths(&path).collect();
        assert_eq!(found[0], PathBuf::from("/opt/homebrew/opt/ffmpeg-full/bin"));
        assert_eq!(
            found.iter().filter(|p| p.ends_with("homebrew/bin")).count(),
            1
        );
        assert_eq!(found.last().unwrap(), &PathBuf::from("/mac/me/.local/bin"));
    }

    #[test]
    fn a_mac_app_that_was_never_moved_is_noticed() {
        let program = "Rushes.app/Contents/MacOS/rushes-desktop";
        let image = |p: &Path| p == Path::new("/Volumes/Rushes 1/Applications");
        let at = |folder: &str| not_installed(Os::Mac, &Path::new(folder).join(program), image);
        assert!(at("/Volumes/Rushes 1"));
        assert!(at("/private/var/folders/x1/T/AppTranslocation/0F-1/d"));
        for fine in [
            "/Applications",
            "/Users/1/Applications",
            "/Users/1/Downloads",
            "/Volumes/Drive",         // a drive with programs on it
            "/Volumes/Rushes 1/more", // not beside the link
            "/Users/1/target/release",
        ] {
            assert!(!at(fine), "{fine}");
        }
        let there = Path::new("/Volumes/Rushes 1").join(program);
        assert!(!not_installed(Os::Linux, &there, image));
        assert!(!not_installed(
            Os::Mac,
            Path::new("/Volumes/Rushes 1/rushes-desktop"),
            image
        ));
    }

    #[test]
    fn windows_finds_what_winget_installed_while_the_app_was_open() {
        let folders = program_folders(Os::Windows, Path::new("home"), Some(Path::new("local")));
        assert_eq!(
            folders[0],
            Path::new("local")
                .join("Microsoft")
                .join("WinGet")
                .join("Links")
        );
    }

    #[test]
    fn an_appimages_own_paths_do_not_reach_the_engine() {
        let vars = [
            (
                "LD_LIBRARY_PATH",
                "/srv/a/.cache/cloud.rushes.desktop/system-libraries:/tmp/.mount_r/usr/lib:/opt/cuda/lib",
            ),
            ("GTK_PATH", "/tmp/.mount_r/usr/lib/gtk-3.0"),
            ("APPDIR", "/tmp/.mount_r"),
            ("LANG", "C.UTF-8"),
        ]
        .map(|(k, v)| (k.to_string(), v.to_string()));
        assert_eq!(
            without_appimage(vars, "/tmp/.mount_r"),
            [
                (
                    "LD_LIBRARY_PATH".to_string(),
                    Some("/opt/cuda/lib".to_string())
                ),
                ("GTK_PATH".to_string(), None),
            ]
        );
        assert!(without_appimage([("A".to_string(), "b".to_string())], "").is_empty());
    }
}
