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
pub const NEVER_INHERITED: [&str; 4] =
    ["RUSHES_UI_DIR", "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"];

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

/// What to change in the variables an AppImage's start script set, given its mount folder: entries inside the image go,
/// and a variable with nothing else left is removed (`None`).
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
            .filter(|part| !part.is_empty() && !part.starts_with(appdir))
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

/// How FFmpeg is installed on this system: a command the app may run when the user presses the button, or one to copy.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FfmpegHelp {
    /// Program and arguments that need no administrator password, or `None`.
    pub run: Option<(PathBuf, Vec<String>)>,
    /// The same, or the command for a terminal, as text.
    pub command: String,
}

pub fn ffmpeg_help(os: Os, path: &OsStr) -> FfmpegHelp {
    let runnable = |program: &str, args: &[&str]| {
        find_program(program, path).map(|p| (p, args.iter().map(|a| a.to_string()).collect()))
    };
    match os {
        Os::Windows => FfmpegHelp {
            run: runnable(
                "winget",
                &[
                    "install",
                    "--id",
                    "Gyan.FFmpeg",
                    "--exact",
                    "--accept-source-agreements",
                    "--accept-package-agreements",
                ],
            ),
            command: "winget install Gyan.FFmpeg".into(),
        },
        Os::Mac => FfmpegHelp {
            run: runnable("brew", &["install", "ffmpeg-full"]),
            command: "brew install ffmpeg-full".into(),
        },
        // needs an administrator password, so it is for a terminal
        Os::Linux => FfmpegHelp {
            run: None,
            command: if find_program("apt", path).is_some() {
                "sudo apt install ffmpeg".into()
            } else if find_program("dnf", path).is_some() {
                "sudo dnf install ffmpeg".into()
            } else if find_program("pacman", path).is_some() {
                "sudo pacman -S ffmpeg".into()
            } else {
                "Install the package \"ffmpeg\" with your package manager".into()
            },
        },
    }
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
        let folders = program_folders(Os::Mac, Path::new("/Users/me"), None);
        let path = extended_path(&joined(&["/opt/homebrew/bin", "/usr/bin"]), &folders);
        let found: Vec<_> = env::split_paths(&path).collect();
        assert_eq!(found[0], PathBuf::from("/opt/homebrew/opt/ffmpeg-full/bin"));
        assert_eq!(
            found.iter().filter(|p| p.ends_with("homebrew/bin")).count(),
            1
        );
        assert_eq!(
            found.last().unwrap(),
            &PathBuf::from("/Users/me/.local/bin")
        );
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
            ("LD_LIBRARY_PATH", "/tmp/.mount_r/usr/lib:/opt/cuda/lib"),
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

    #[test]
    fn linux_never_runs_a_command_that_needs_a_password() {
        assert_eq!(ffmpeg_help(Os::Linux, OsStr::new("")).run, None);
        assert!(ffmpeg_help(Os::Mac, OsStr::new(""))
            .command
            .contains("ffmpeg-full"));
    }
}
