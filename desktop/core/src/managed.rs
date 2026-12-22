//! The engine the app installs and updates by itself.
//!
//! The app carries three things for this: the `rushes` wheel built from the same commit, the exact versions and hashes
//! of everything that wheel needs (exported from uv.lock), and the `uv` program. On the first launch, and after each
//! update of the app, uv builds a private environment from them, one folder per version:
//!
//! ```text
//! <app data>/engines/0.4.0/     the engine of this app version
//! <app data>/engines/0.3.1/     the one before it, kept until the new one has shown the studio
//! <app data>/ffmpeg             FFmpeg, on a computer that has none
//! <app data>/python, uv-cache   uv's own files, so uninstalling is deleting one folder
//! ```
//!
//! A folder counts as installed only with its marker file, which is written last: an install that was cut short is
//! deleted and done again.

use crate::engine::{Invocation, Launcher};
use serde::Deserialize;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

const MARKER: &str = "rushes-engine.json";

/// `engine.json` beside the wheel in the app's resources (written by scripts/desktop_stage.py).
#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct Bundle {
    /// The Python package's version.
    pub version: String,
    /// The Python version the engine runs on, for example `3.13`.
    pub python: String,
    pub wheel: String,
    pub wheel_sha256: String,
    pub requirements: String,
    /// Tools the engine works without, in a file of their own: not every supported system has a package for them.
    #[serde(default)]
    pub optional: Option<String>,
}

impl Bundle {
    pub fn read(folder: &Path) -> io::Result<Bundle> {
        let text = fs::read_to_string(folder.join("engine.json"))?;
        serde_json::from_str(&text).map_err(io::Error::from)
    }
}

/// One step of an install, with what the window says meanwhile.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Step {
    pub says: &'static str,
    pub invocation: Invocation,
    /// The install goes on when this step fails.
    pub optional: bool,
}

#[derive(Clone, Debug)]
pub struct Engines {
    data: PathBuf,
}

impl Engines {
    /// `data` is the app's own data folder.
    pub fn new(data: impl Into<PathBuf>) -> Self {
        Engines { data: data.into() }
    }

    fn all(&self) -> PathBuf {
        self.data.join("engines")
    }

    pub fn folder(&self, version: &str) -> PathBuf {
        self.all().join(version)
    }

    pub fn python(&self, version: &str) -> PathBuf {
        let folder = self.folder(version);
        if cfg!(windows) {
            folder.join("Scripts").join("python.exe")
        } else {
            folder.join("bin").join("python")
        }
    }

    pub fn launcher(&self, version: &str) -> Launcher {
        Launcher::Python(self.python(version))
    }

    /// Whether this version was installed to the end. With `bundle`, also from the same wheel: a rebuilt app of the same
    /// version brings its own engine.
    pub fn is_installed(&self, version: &str, bundle: Option<&Bundle>) -> bool {
        let Ok(text) = fs::read_to_string(self.folder(version).join(MARKER)) else {
            return false;
        };
        let same = bundle.is_none_or(|b| text.trim() == b.wheel_sha256);
        same && self.python(version).exists()
    }

    fn uv(&self, program: &Path) -> Invocation {
        Invocation::new(program)
            .env("UV_NO_CONFIG", "1") // a uv.toml of the user's must not change what is installed
            .env("UV_CACHE_DIR", self.data.join("uv-cache"))
            .env("UV_PYTHON_INSTALL_DIR", self.data.join("python"))
            .env("UV_PYTHON_PREFERENCE", "only-managed")
    }

    /// Where the app puts the FFmpeg it downloaded.
    pub fn ffmpeg_folder(&self) -> PathBuf {
        self.data.join("ffmpeg")
    }

    /// Download FFmpeg, for a computer without it. It needs no administrator and no terminal.
    pub fn ffmpeg_step(&self, bundle: &Bundle, resources: &Path, uv: &Path) -> Step {
        Step {
            says: "Getting FFmpeg, the free program that reads and writes the video files",
            optional: false,
            invocation: self
                .uv(uv)
                .args(["run", "--no-project", "--python"])
                .arg(&bundle.python)
                .arg(resources.join("get_ffmpeg.py"))
                .arg("--to")
                .arg(self.ffmpeg_folder()),
        }
    }

    /// Delete what an earlier try left, and return the steps that install the engine in `resources`.
    pub fn install_steps(
        &self,
        bundle: &Bundle,
        resources: &Path,
        uv: &Path,
    ) -> io::Result<Vec<Step>> {
        let folder = self.folder(&bundle.version);
        if folder.exists() {
            fs::remove_dir_all(&folder)?;
        }
        fs::create_dir_all(self.all())?;
        let uv = || self.uv(uv);
        let python = self.python(&bundle.version);
        let mut steps = vec![
            Step {
                says: "Getting Python",
                optional: false,
                invocation: uv()
                    .args(["venv", "--no-project", "--python"])
                    .arg(&bundle.python)
                    .arg(&folder),
            },
            Step {
                says: "Getting what the engine needs",
                optional: false,
                invocation: uv()
                    .args(["pip", "install", "--python"])
                    .arg(&python)
                    .args(["--require-hashes", "-r"])
                    .arg(resources.join(&bundle.requirements)),
            },
            Step {
                says: "Installing the engine",
                optional: false,
                invocation: uv()
                    .args(["pip", "install", "--python"])
                    .arg(&python)
                    .arg("--no-deps")
                    .arg(resources.join(&bundle.wheel)),
            },
        ];
        if let Some(optional) = &bundle.optional {
            steps.push(Step {
                says: "Getting extra tools",
                optional: true,
                invocation: uv()
                    .args(["pip", "install", "--python"])
                    .arg(&python)
                    .args(["--no-deps", "--only-binary", ":all:"])
                    .args(["--require-hashes", "-r"])
                    .arg(resources.join(optional)),
            });
        }
        Ok(steps)
    }

    /// The last thing an install does.
    pub fn mark_installed(&self, bundle: &Bundle) -> io::Result<()> {
        fs::write(
            self.folder(&bundle.version).join(MARKER),
            &bundle.wheel_sha256,
        )
    }

    /// Treat a version as not installed, so the next start installs it again.
    pub fn forget(&self, version: &str) {
        let _ = fs::remove_file(self.folder(version).join(MARKER));
    }

    /// Every version that was installed to the end.
    pub fn installed(&self) -> Vec<String> {
        let Ok(entries) = fs::read_dir(self.all()) else {
            return Vec::new();
        };
        let mut versions: Vec<String> = entries
            .flatten()
            .filter_map(|e| e.file_name().into_string().ok())
            .filter(|v| self.is_installed(v, None))
            .collect();
        versions.sort();
        versions
    }

    /// Delete every engine but these.
    pub fn prune(&self, keep: &[&str]) {
        let Ok(entries) = fs::read_dir(self.all()) else {
            return;
        };
        for entry in entries.flatten() {
            let name = entry.file_name();
            if !keep.iter().any(|k| name == *k) {
                let _ = fs::remove_dir_all(entry.path());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::tests::folder;

    fn bundle() -> Bundle {
        serde_json::from_str(
            r#"{"version": "0.4.0", "python": "3.13", "wheel": "rushes-0.4.0-py3-none-any.whl", "wheel_sha256": "aa", "requirements": "requirements.txt"}"#,
        )
        .unwrap()
    }

    fn pretend_installed(engines: &Engines, version: &str, sha: &str) {
        let python = engines.python(version);
        fs::create_dir_all(python.parent().unwrap()).unwrap();
        fs::write(python, "").unwrap();
        fs::write(engines.folder(version).join(MARKER), sha).unwrap();
    }

    #[test]
    fn an_install_that_was_cut_short_is_not_one() {
        let engines = Engines::new(folder("cut-short"));
        let python = engines.python("0.4.0");
        fs::create_dir_all(python.parent().unwrap()).unwrap();
        fs::write(&python, "").unwrap();
        assert!(!engines.is_installed("0.4.0", None));
        engines.mark_installed(&bundle()).unwrap();
        assert!(engines.is_installed("0.4.0", Some(&bundle())));
        engines.forget("0.4.0");
        assert!(!engines.is_installed("0.4.0", None));
        // and doing it again starts from nothing
        engines
            .install_steps(&bundle(), Path::new("res"), Path::new("uv"))
            .unwrap();
        assert!(!python.exists());
    }

    #[test]
    fn another_wheel_of_the_same_version_is_installed_again() {
        let engines = Engines::new(folder("rebuilt"));
        pretend_installed(&engines, "0.4.0", "bb");
        assert!(engines.is_installed("0.4.0", None));
        assert!(!engines.is_installed("0.4.0", Some(&bundle())));
    }

    #[test]
    fn every_package_is_pinned_by_hash_and_comes_from_the_apps_own_list() {
        let engines = Engines::new(folder("steps"));
        let steps = engines
            .install_steps(&bundle(), Path::new("res"), Path::new("uv"))
            .unwrap();
        let args = |i: usize| -> Vec<String> {
            steps[i]
                .invocation
                .args
                .iter()
                .map(|a| a.to_string_lossy().into_owned())
                .collect()
        };
        assert_eq!(steps.len(), 3);
        assert!(args(0).contains(&"3.13".to_string()));
        assert!(args(1).contains(&"--require-hashes".to_string()));
        assert!(args(2).contains(&"--no-deps".to_string()));
        assert!(args(2)
            .last()
            .unwrap()
            .ends_with("rushes-0.4.0-py3-none-any.whl"));
        for step in &steps {
            assert!(step.invocation.env.iter().any(|(k, _)| k == "UV_NO_CONFIG"));
        }
    }

    #[test]
    fn ffmpeg_comes_with_the_apps_own_python_into_the_apps_own_folder() {
        let engines = Engines::new(folder("ffmpeg"));
        let step = engines.ffmpeg_step(&bundle(), Path::new("res"), Path::new("uv"));
        let args = &step.invocation.args;
        assert!(args.iter().any(|a| a == "3.13"));
        assert!(args.contains(&Path::new("res").join("get_ffmpeg.py").into_os_string()));
        assert_eq!(args.last().unwrap(), engines.ffmpeg_folder().as_os_str());
        assert!(step.invocation.env.iter().any(|(k, _)| k == "UV_NO_CONFIG"));
    }

    #[test]
    fn only_the_extra_tools_may_fail() {
        let engines = Engines::new(folder("optional"));
        let with = Bundle {
            optional: Some("optional.txt".into()),
            ..bundle()
        };
        let steps = engines
            .install_steps(&with, Path::new("res"), Path::new("uv"))
            .unwrap();
        let may_fail: Vec<bool> = steps.iter().map(|s| s.optional).collect();
        assert_eq!(may_fail, [false, false, false, true]);
        let args = &steps[3].invocation.args;
        assert!(args.iter().any(|a| a == "--require-hashes"));
        assert!(args
            .last()
            .unwrap()
            .to_string_lossy()
            .ends_with("optional.txt"));
    }

    #[test]
    fn pruning_keeps_the_engine_to_go_back_to() {
        let engines = Engines::new(folder("prune"));
        for version in ["0.2.0", "0.3.1", "0.4.0"] {
            pretend_installed(&engines, version, "aa");
        }
        engines.prune(&["0.4.0", "0.3.1"]);
        assert_eq!(engines.installed(), ["0.3.1", "0.4.0"]);
    }
}
