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
use crate::files;
use serde::Deserialize;
use std::collections::HashMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

const MARKER: &str = "rushes-engine.json";
/// Every process of an engine holds a lock on a byte of this file in its folder (`rushes.engine_use`), also an edit that
/// was started in a terminal, which the app knows nothing of.
const IN_USE: &str = "in-use";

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
    #[serde(default)]
    pub graphics: HashMap<String, Download>,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct Download {
    pub requirements: String,
    pub mb: u32,
}

impl Bundle {
    pub fn nvidia_mb(&self, system: &str, cards: &str) -> Option<u32> {
        let download = self.graphics.get(system)?;
        cards
            .lines()
            .any(|line| line.starts_with("GPU "))
            .then_some(download.mb)
    }

    pub fn read(folder: &Path) -> io::Result<Bundle> {
        let text = files::read(&folder.join("engine.json"))?;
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
        let Ok(text) = files::read(&self.folder(version).join(MARKER)) else {
            return false;
        };
        let same = bundle.is_none_or(|b| text.lines().next() == Some(b.wheel_sha256.as_str()));
        same && self.python(version).exists()
    }

    /// A process runs from this version's folder. The system lets go of the lock when the process ends, however it ends.
    pub fn is_in_use(&self, version: &str) -> bool {
        fs::File::options()
            .read(true)
            .write(true)
            .open(self.folder(version).join(IN_USE))
            .is_ok_and(|f| matches!(f.try_lock(), Err(fs::TryLockError::WouldBlock)))
    }

    /// Whether to start the engine that is there. One of the same version from another wheel is replaced first, unless
    /// something still runs from it: then it stays for now, and a later start replaces it.
    pub fn may_start(&self, bundle: &Bundle) -> bool {
        self.is_installed(&bundle.version, Some(bundle))
            || (self.is_installed(&bundle.version, None) && self.is_in_use(&bundle.version))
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

    /// Delete what an earlier try left, and return the steps that install the engine in `resources`. None: it is there.
    pub fn install_steps(
        &self,
        bundle: &Bundle,
        resources: &Path,
        uv: &Path,
    ) -> io::Result<Vec<Step>> {
        let folder = self.folder(&bundle.version);
        // An engine whose marker another program had open looked like none. It is never downloaded again for that.
        match files::read(&folder.join(MARKER)) {
            Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
            _ if self.is_installed(&bundle.version, Some(bundle)) => return Ok(Vec::new()),
            _ => {}
        }
        if self.is_in_use(&bundle.version) {
            return Err(io::Error::other(
                "An edit that was started outside the app still uses this engine. Try again when it has finished.",
            ));
        }
        self.delete(&bundle.version)?;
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

    /// Old markers contain just the wheel hash. Replace the marker atomically so a failed
    /// graphics write cannot invalidate the already installed processor engine.
    pub fn mark_installed(&self, bundle: &Bundle) -> io::Result<()> {
        self.mark_graphics(bundle, "cpu")
    }

    pub fn mark_graphics(&self, bundle: &Bundle, set: &str) -> io::Result<()> {
        let marker = self.folder(&bundle.version).join(MARKER);
        files::replace(
            &marker,
            format!("{}\n{set}\n", bundle.wheel_sha256).as_bytes(),
        )
    }

    pub fn graphics(&self, version: &str) -> String {
        files::read(&self.folder(version).join(MARKER))
            .unwrap_or_default()
            .lines()
            .nth(1)
            .unwrap_or("cpu")
            .to_owned()
    }

    fn graphics_folder(&self, version: &str) -> PathBuf {
        self.folder(version).join("graphics")
    }

    /// The two runtimes own the same module. Only the checked target precedes site-packages.
    /// The processor copy stays intact even on cancellation, disk full or offline recovery.
    pub fn graphics_env(&self, version: &str, mut invocation: Invocation) -> Invocation {
        let folder = self.graphics_folder(version);
        let nvidia = folder.join("nvidia");
        let (key, dirs) = if cfg!(windows) {
            ("PATH", ["cu13/bin/x86_64", "cudnn/bin", "cublas/bin"])
        } else {
            ("LD_LIBRARY_PATH", ["cu13/lib", "cudnn/lib", "cublas/lib"])
        };
        let old = invocation
            .env
            .iter()
            .rev()
            .find(|(k, _)| k == key)
            .map(|(_, v)| v.clone())
            .or_else(|| {
                if invocation.env_remove.iter().any(|k| k == key) {
                    None
                } else {
                    std::env::var_os(key)
                }
            })
            .unwrap_or_default();
        let paths = dirs
            .map(|dir| nvidia.join(dir))
            .into_iter()
            .chain(std::env::split_paths(&old).filter(|p| !p.as_os_str().is_empty()));
        if let Ok(value) = std::env::join_paths(paths) {
            invocation = invocation.env(key, value);
        }
        invocation
            .env("PYTHONPATH", folder)
            .env("RUSHES_DESKTOP", "cuda")
    }

    pub fn discard_graphics(&self, bundle: &Bundle) {
        let _ = self.mark_graphics(bundle, "failed");
        let _ = files::remove_folder(&self.graphics_folder(&bundle.version));
    }

    pub fn install_graphics(
        &self,
        bundle: &Bundle,
        system: &str,
        resources: &Path,
        uv: &Path,
        mut run: impl FnMut(Invocation) -> bool,
    ) {
        let Some(download) = bundle.graphics.get(system) else {
            return;
        };
        let folder = self.graphics_folder(&bundle.version);
        self.discard_graphics(bundle);
        let install = self
            .uv(uv)
            .args(["pip", "install", "--python"])
            .arg(self.python(&bundle.version))
            .arg("--target")
            .arg(&folder)
            .args([
                "--no-deps",
                "--only-binary",
                ":all:",
                "--require-hashes",
                "-r",
            ])
            .arg(resources.join(&download.requirements));
        let check = Invocation::new(self.python(&bundle.version)).args([
            "-P",
            "-c",
            "from rushes.devices import check_desktop_cuda; check_desktop_cuda()",
        ]);
        if fs::create_dir(&folder).is_err()
            || !run(install)
            || !run(check)
            || self.mark_graphics(bundle, "cuda").is_err()
        {
            self.discard_graphics(bundle);
        }
    }

    /// Treat a version as not installed, so the next start installs it again.
    pub fn forget(&self, version: &str) -> io::Result<()> {
        files::remove(&self.folder(version).join(MARKER))
    }

    /// The marker goes first: a folder that could only be removed in part must not count as installed.
    fn delete(&self, version: &str) -> io::Result<()> {
        self.forget(version)?;
        files::remove_folder(&self.folder(version))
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

    /// Delete every engine but these and the ones something still runs from.
    pub fn prune(&self, keep: &[&str]) {
        let Ok(entries) = fs::read_dir(self.all()) else {
            return;
        };
        for entry in entries.flatten() {
            let name = entry.file_name();
            let used = name.to_str().is_some_and(|v| self.is_in_use(v));
            if !used && !keep.iter().any(|k| name == *k) {
                let _ = match name.to_str() {
                    Some(version) => self.delete(version),
                    None => files::remove_folder(&entry.path()),
                };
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
    fn an_engine_that_is_there_is_not_installed_again() {
        let engines = Engines::new(folder("there-already"));
        let python = engines.python("0.4.0");
        fs::create_dir_all(python.parent().unwrap()).unwrap();
        fs::write(&python, "").unwrap();
        engines.mark_graphics(&bundle(), "cuda").unwrap();
        let steps = || engines.install_steps(&bundle(), Path::new("res"), Path::new("uv"));
        assert!(steps().unwrap().is_empty() && python.exists());
        assert_eq!(engines.graphics("0.4.0"), "cuda");
        // a marker that is there and cannot be read: what is there is not known, so nothing is deleted
        let marker = engines.folder("0.4.0").join(MARKER);
        fs::remove_file(&marker).unwrap();
        fs::create_dir(&marker).unwrap();
        assert!(steps().is_err() && python.exists());
    }

    #[cfg(windows)]
    #[test]
    fn a_marker_in_use_is_waited_for_and_costs_no_engine() {
        use crate::files::tests::held::{hold, hold_for};
        use std::time::Duration;
        let engines = Engines::new(folder("marker-held"));
        let python = engines.python("0.4.0");
        fs::create_dir_all(python.parent().unwrap()).unwrap();
        fs::write(&python, "").unwrap();
        engines.mark_installed(&bundle()).unwrap();
        let marker = engines.folder("0.4.0").join(MARKER);
        let moment = Duration::from_millis(300);
        let other = hold_for(&marker, moment);
        assert!(engines.is_installed("0.4.0", Some(&bundle())));
        other.join().unwrap();
        let other = hold_for(&marker, moment);
        engines.mark_graphics(&bundle(), "cuda").unwrap();
        other.join().unwrap();
        assert_eq!(engines.graphics("0.4.0"), "cuda");
        let other = hold(&marker);
        let said = engines
            .install_steps(&bundle(), Path::new("res"), Path::new("uv"))
            .unwrap_err()
            .to_string();
        assert!(said.contains("Another program") && python.exists());
        drop(other);
        // free again while the install begins: it must not go on to delete what it could not look at
        let other = hold_for(&marker, Duration::from_secs(3));
        let _ = engines.install_steps(&bundle(), Path::new("res"), Path::new("uv"));
        other.join().unwrap();
        assert!(python.exists() && engines.is_installed("0.4.0", Some(&bundle())));
    }

    /// Windows: a file of the old engine stays open. What is left of it must not be taken for an engine.
    #[cfg(windows)]
    #[test]
    fn an_engine_removed_in_part_does_not_count_as_installed() {
        use crate::files::tests::held::hold;
        let engines = Engines::new(folder("removed-in-part"));
        let python = engines.python("0.4.0");
        fs::create_dir_all(python.parent().unwrap()).unwrap();
        fs::write(&python, "").unwrap();
        engines.mark_installed(&bundle()).unwrap();
        let rebuilt = Bundle {
            wheel_sha256: "another".into(),
            ..bundle()
        };
        // it comes before the marker in the folder, so the removal ends there
        let early = engines.folder("0.4.0").join("Lib").join("a.py");
        fs::create_dir_all(early.parent().unwrap()).unwrap();
        fs::write(&early, "").unwrap();
        let other = hold(&early);
        let said = engines
            .install_steps(&rebuilt, Path::new("res"), Path::new("uv"))
            .unwrap_err()
            .to_string();
        assert!(said.contains("Another program"), "{said}");
        drop(other);
        assert!(early.exists() && !engines.is_installed("0.4.0", None));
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
        engines.forget("0.4.0").unwrap();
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

    #[test]
    fn an_engine_something_runs_from_is_neither_deleted_nor_replaced() {
        let engines = Engines::new(folder("in-use"));
        for version in ["0.3.1", "0.4.0"] {
            pretend_installed(&engines, version, "bb");
        }
        let hold = |version: &str| {
            let file = fs::File::create(engines.folder(version).join(IN_USE)).unwrap();
            file.lock_shared().unwrap();
            file
        };
        let (old, same) = (hold("0.3.1"), hold("0.4.0"));
        engines.prune(&["0.4.0"]);
        assert_eq!(engines.installed(), ["0.3.1", "0.4.0"]);
        // a rebuilt app of the same version goes on with the engine that is there
        assert!(engines.may_start(&bundle()));
        let steps = || engines.install_steps(&bundle(), Path::new("res"), Path::new("uv"));
        assert!(steps().unwrap_err().to_string().contains("still uses"));
        assert!(engines.python("0.4.0").exists());
        // the file stays when the process has ended, and says nothing then
        drop((old, same));
        engines.prune(&["0.4.0"]);
        assert_eq!(engines.installed(), ["0.4.0"]);
        assert!(!engines.may_start(&bundle()));
        assert!(steps().is_ok());
    }

    #[test]
    fn only_a_detected_card_with_a_matching_download_has_a_size() {
        let mut bundle = bundle();
        bundle.graphics.insert(
            "windows".into(),
            Download {
                requirements: "cuda.txt".into(),
                mb: 1500,
            },
        );
        assert_eq!(
            bundle.nvidia_mb("windows", "GPU 0: NVIDIA card"),
            Some(1500)
        );
        assert_eq!(bundle.nvidia_mb("macos", "GPU 0: NVIDIA card"), None);
        assert_eq!(bundle.nvidia_mb("windows", "No devices were found"), None);
        assert_eq!(bundle.nvidia_mb("windows", ""), None);
    }

    #[test]
    fn a_failed_download_never_activates_a_partial_target() {
        let engines = Engines::new(folder("partial-cuda"));
        let mut bundle = bundle();
        bundle.graphics.insert(
            "windows".into(),
            Download {
                requirements: "cuda.txt".into(),
                mb: 1500,
            },
        );
        pretend_installed(&engines, &bundle.version, "aa");
        assert_eq!(engines.graphics(&bundle.version), "cpu");
        engines.install_graphics(&bundle, "macos", Path::new("res"), Path::new("uv"), |_| {
            panic!("no download")
        });
        engines.install_graphics(&bundle, "windows", Path::new("res"), Path::new("uv"), |i| {
            assert_eq!(i.program, Path::new("uv"));
            fs::write(engines.graphics_folder(&bundle.version).join("partial"), "").unwrap();
            false
        });
        assert!(!engines.graphics_folder(&bundle.version).exists());
        assert!(engines.is_installed(&bundle.version, Some(&bundle)));
        assert_eq!(engines.graphics(&bundle.version), "failed");
    }

    #[test]
    fn failed_graphics_check_leaves_the_cpu_engine_and_a_manual_retry() {
        let engines = Engines::new(folder("graphics"));
        let bundle: Bundle = serde_json::from_str(r#"{"version":"1","python":"3.13","wheel":"app","wheel_sha256":"hash","requirements":"base","graphics":{"linux":{"requirements":"cuda.txt","mb":1500}}}"#).unwrap();
        let python = engines.python("1");
        fs::create_dir_all(python.parent().unwrap()).unwrap();
        fs::write(&python, "").unwrap();
        engines.mark_installed(&bundle).unwrap();
        let mut steps = vec![];
        let run = |i: Invocation| {
            steps.push(i);
            steps.len() == 1
        };
        engines.install_graphics(&bundle, "linux", Path::new("res"), Path::new("uv"), run);
        assert_eq!(steps.len(), 2);
        assert!(steps[0].args.iter().any(|a| a == "--require-hashes"));
        assert!(steps[0].args.iter().any(|a| a == "--target"));
        assert_eq!(steps[1].program, python);
        assert!(engines.is_installed("1", Some(&bundle)));
        assert_eq!(engines.graphics("1"), "failed");
        assert!(!engines.graphics_folder("1").exists());
        engines.install_graphics(&bundle, "linux", Path::new("res"), Path::new("uv"), |_| {
            true
        });
        assert_eq!(engines.graphics("1"), "cuda");
        let gpu = engines.graphics_env("1", Invocation::new(&python));
        assert!(gpu
            .env
            .iter()
            .any(|(k, v)| k == "PYTHONPATH" && v == engines.graphics_folder("1").as_os_str()));
        assert!(gpu
            .env
            .iter()
            .any(|(k, v)| k == "RUSHES_DESKTOP" && v == "cuda"));
        engines.discard_graphics(&bundle);
        assert!(engines.is_installed("1", Some(&bundle)));
        assert!(!engines.graphics_folder("1").exists());
    }
}
