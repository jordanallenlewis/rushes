//! What a folder or file from the file dialog, a drop or the command line means.
//!
//! The engine serves one folder whose subfolders are projects. Footage is edited where it is and never copied, so
//! opening a folder of footage means: serve the folder above it, and go to that project.

use crate::links::{safe_name, take_route};
use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

/// The engine's own lists (`VIDEO_EXT` and `AUDIO_EXT` in `src/rushes/serve/app.py`; a test compares them).
pub const MEDIA: [&str; 14] = [
    "mp4", "mov", "mkv", "webm", "m4v", "avi", "mts", "wav", "flac", "m4a", "mp3", "aac", "ogg",
    "opus",
];

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Footage {
    /// The folder to serve.
    pub root: PathBuf,
    /// The studio page to show, or the list of projects.
    pub route: Option<String>,
}

pub fn is_media(path: &Path) -> bool {
    path.extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| MEDIA.contains(&e.to_ascii_lowercase().as_str()))
}

/// Setup selects the library itself, even if the folder also contains recordings. Check that a project can
/// be created and saved here before changing the engine's root. Clean up only files created by this check.
pub fn projects_folder(selected: &Path) -> io::Result<PathBuf> {
    let root = plain(fs::canonicalize(selected)?);
    fs::read_dir(&root)?;
    let scratch = root.join(format!(".rushes-check-{}", crate::updates::new_key()));
    fs::create_dir(&scratch)?;
    let file = scratch.join("write");
    let saved = scratch.join("saved");
    let check = (|| {
        fs::File::create_new(&file)?.write_all(b"Rushes")?;
        fs::rename(&file, &saved)?;
        if fs::read(&saved)? != b"Rushes" {
            return Err(io::Error::other("Could not read the saved file."));
        }
        fs::remove_file(&saved)?;
        fs::remove_dir(&scratch)
    })();
    if check.is_err() {
        let _ = fs::remove_file(file);
        let _ = fs::remove_file(saved);
        let _ = fs::remove_dir(scratch);
    }
    check.map(|()| root)
}

/// Where dropped or chosen paths lead. The error is a sentence for the user.
pub fn resolve(paths: &[PathBuf], home: Option<&Path>) -> Result<Footage, String> {
    let first = paths.first().ok_or("Nothing to open.")?;
    let first =
        fs::canonicalize(first).map_err(|_| format!("{} cannot be opened.", first.display()))?;
    let first = plain(first);
    let folder = if first.is_dir() {
        first
    } else if is_media(&first) {
        first
            .parent()
            .ok_or("This file is in no folder.")?
            .to_path_buf()
    } else {
        return Err(format!("{} is not a video or audio file.", name_of(&first)));
    };
    if !is_project(&folder) {
        return Ok(Footage {
            root: folder,
            route: None,
        }); // a folder of projects, or an empty one
    }
    let root = folder
        .parent()
        .ok_or("Footage at the top of a drive cannot be opened. Put it in a folder first.")?;
    if home.is_some_and(|h| plain(h.to_path_buf()) == folder) {
        return Err(
            "Footage directly in your home folder cannot be opened. Put it in a folder of its own."
                .into(),
        );
    }
    let name = name_of(&folder);
    if !safe_name(&name, true) {
        return Err(format!(
            "\"{name}\" cannot be a project name. Use letters, digits, spaces, dots, dashes and underscores."
        ));
    }
    let route = if folder.join("_rushes").is_dir() {
        take_route(&name, "talking-head", "run")
    } else {
        Some(format!("/new/{}", crate::http::segment(&name)))
    };
    Ok(Footage {
        root: root.to_path_buf(),
        route,
    })
}

fn is_project(folder: &Path) -> bool {
    folder.join("_rushes").is_dir()
        || fs::read_dir(folder)
            .map(|entries| {
                entries
                    .flatten()
                    .any(|e| is_media(&e.path()) && e.path().is_file())
            })
            .unwrap_or(false)
}

fn name_of(path: &Path) -> String {
    path.file_name()
        .unwrap_or(path.as_os_str())
        .to_string_lossy()
        .into_owned()
}

/// Windows spells a resolved path `\\?\C:\...`, which few programs understand.
fn plain(path: PathBuf) -> PathBuf {
    match path.to_str().and_then(|p| p.strip_prefix(r"\\?\")) {
        Some(p) if !p.starts_with("UNC") => PathBuf::from(p),
        _ => path,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::tests::folder;

    fn library(name: &str) -> PathBuf {
        let root = plain(fs::canonicalize(folder(name)).unwrap());
        for take in ["Team demo", "seen"] {
            fs::create_dir_all(root.join(take)).unwrap();
            fs::write(root.join(take).join("CAM.MP4"), "").unwrap();
        }
        fs::create_dir_all(root.join("seen").join("_rushes")).unwrap();
        root
    }

    #[test]
    fn setup_uses_the_chosen_folder_and_leaves_existing_files_alone() {
        let library = library("setup-root");
        let root = library.join("Team demo");
        let recording = root.join("CAM.MP4");
        fs::write(&recording, b"original").unwrap();
        assert_eq!(projects_folder(&root).unwrap(), root);
        assert!(projects_folder(&recording).is_err());
        assert!(projects_folder(&root.join("gone")).is_err());
        assert_eq!(fs::read_dir(&root).unwrap().count(), 1);
        assert_eq!(fs::read(&recording).unwrap(), b"original");
    }

    #[test]
    fn a_folder_of_footage_opens_as_a_project_where_it_is() {
        let root = library("project");
        let new = resolve(&[root.join("Team demo")], None).unwrap();
        assert_eq!(
            new,
            Footage {
                root: root.clone(),
                route: Some("/new/Team%20demo".into())
            }
        );
        let seen = resolve(&[root.join("seen")], None).unwrap();
        assert_eq!(seen.route.as_deref(), Some("/take/seen/talking-head/run"));
    }

    #[test]
    fn a_video_opens_its_folder() {
        let root = library("video");
        let file = resolve(&[root.join("Team demo").join("CAM.MP4")], None).unwrap();
        assert_eq!(file.route.as_deref(), Some("/new/Team%20demo"));
        fs::write(root.join("notes.txt"), "").unwrap();
        assert!(resolve(&[root.join("notes.txt")], None)
            .unwrap_err()
            .contains("notes.txt"));
    }

    #[test]
    fn a_folder_of_projects_becomes_the_library() {
        let root = library("library");
        assert_eq!(
            resolve(std::slice::from_ref(&root), None).unwrap(),
            Footage { root, route: None }
        );
    }

    #[test]
    fn what_cannot_be_a_project_is_explained() {
        let root = library("refused");
        assert!(resolve(&[], None).is_err());
        assert!(resolve(&[root.join("missing")], None).is_err());
        assert!(resolve(&[root.join("seen")], Some(&root.join("seen"))).is_err());
        let odd = root.join("été");
        fs::create_dir_all(&odd).unwrap();
        fs::write(odd.join("a.mov"), "").unwrap();
        assert!(resolve(&[odd], None).unwrap_err().contains("project name"));
    }
}
