//! The desktop downloads the studio may ask for. Only this fixed vocabulary crosses
//! the bridge, never a file name, command, destination or URL.

use crate::environment::find_program;
use crate::updates::has_key;
use serde::Serialize;
use std::env;
use std::ffi::{OsStr, OsString};
use std::path::Path;

pub const ASKS: &str = "/desktop/parts/";

/// Keep the user's PATH unless a broken program would shadow a working managed pair.
pub fn ffmpeg_path(path: &OsStr, folder: &Path, runs: impl Fn(&Path) -> bool) -> Option<OsString> {
    let works = |path: &OsStr| {
        ["ffmpeg", "ffprobe"]
            .iter()
            .all(|name| find_program(name, path).is_some_and(|program| runs(&program)))
    };
    if works(path) {
        return Some(path.to_owned());
    }
    if !works(folder.as_os_str()) {
        return None;
    }
    let others = env::split_paths(path).filter(|p| p != folder);
    env::join_paths(std::iter::once(folder.to_owned()).chain(others)).ok()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Part {
    Nvidia,
    Processor,
    Ffmpeg,
    Extras,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Connection {
    Online,
    Offline,
    Metered,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ask {
    Hello(Connection),
    FfmpegSize,
    Start(Part),
    Pause,
    Resume,
    Cancel,
}

pub fn ask(path: &str, query: Option<&str>, key: &str) -> Option<Ask> {
    if !has_key(query, key) {
        return None;
    }
    Some(match path.strip_prefix(ASKS)? {
        "hello" => Ask::Hello(Connection::Online),
        "hello-offline" => Ask::Hello(Connection::Offline),
        "hello-metered" => Ask::Hello(Connection::Metered),
        "ffmpeg-size" => Ask::FfmpegSize,
        "nvidia" => Ask::Start(Part::Nvidia),
        "processor" => Ask::Start(Part::Processor),
        "ffmpeg" => Ask::Start(Part::Ffmpeg),
        "extras" => Ask::Start(Part::Extras),
        "pause" => Ask::Pause,
        "resume" => Ask::Resume,
        "cancel" => Ask::Cancel,
        _ => return None,
    })
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Nvidia {
    #[default]
    Unavailable,
    Offer,
    Skipped,
    Installed,
    Disabled,
}

impl Nvidia {
    pub fn from_marker(marker: &str, mb: u32) -> Self {
        match marker {
            _ if mb == 0 => Self::Unavailable,
            "cuda" => Self::Installed,
            "disabled" => Self::Disabled,
            "cpu" => Self::Offer,
            _ => Self::Skipped,
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Phase {
    #[default]
    Downloading,
    Paused,
    Checking,
    Waiting,
    Failed,
    Cancelled,
    Done,
}

#[derive(Clone, Debug, Serialize)]
pub struct Job {
    pub part: Part,
    pub state: Phase,
    pub message: &'static str,
    pub done: u64,
    pub total: u64,
    pub log: Vec<String>,
    #[serde(skip)]
    pub cancel: bool,
    #[serde(skip)]
    publishing: bool,
}

impl Job {
    fn new(part: Part, state: Phase, message: &'static str) -> Self {
        Self {
            part,
            state,
            message,
            done: 0,
            total: 0,
            log: Vec::new(),
            cancel: false,
            publishing: false,
        }
    }

    /// Under the same lock as the buttons. Once the checked files are being put in
    /// place it is too late to cancel, but the updater must still wait for that move.
    pub fn publish(&mut self) -> bool {
        if self.cancel || self.state == Phase::Paused {
            return false;
        }
        self.publishing = true;
        true
    }

    /// FFmpeg knows the byte count. uv only reports package names.
    pub fn line(&mut self, line: String) {
        if self.part == Part::Ffmpeg {
            if matches!(line.as_str(), "archive ffmpeg" | "archive ffprobe") {
                if self.state == Phase::Downloading {
                    self.message = if line == "archive ffmpeg" {
                        "Downloading FFmpeg, file 1 of 2."
                    } else {
                        "Downloading FFprobe, file 2 of 2."
                    };
                }
                return;
            }
            if line == "ready ffmpeg" {
                return;
            }
            if line == "checking ffmpeg" {
                self.check("Checking that FFmpeg can run here.");
                return;
            }
            if let Some((Some(done), Some(total))) = line
                .strip_prefix("bytes ")
                .and_then(|text| text.split_once(' '))
                .map(|(a, b)| (a.parse::<u64>().ok(), b.parse::<u64>().ok()))
            {
                if total == 0 || total >= done {
                    self.done = done;
                    self.total = total;
                    return;
                }
            }
        }
        self.log.push(line.chars().take(500).collect());
        if self.log.len() > 8 {
            self.log.remove(0);
        }
    }

    /// A last line of progress arriving after Pause cannot start a check.
    pub fn check(&mut self, message: &'static str) -> bool {
        if self.cancel || self.state == Phase::Paused {
            return false;
        }
        self.say(Phase::Checking, message);
        true
    }

    pub fn say(&mut self, state: Phase, message: &'static str) {
        self.state = state;
        self.message = message;
        self.done = 0;
        self.total = 0;
    }
}

#[derive(Debug, Default, Serialize)]
pub struct Parts {
    pub nvidia: Nvidia,
    pub mb: u32,
    pub ffmpeg: bool,
    /// Unknown until the owner asks. Zero if the server did not supply a length.
    pub ffmpeg_bytes: Option<u64>,
    pub checking_size: bool,
    pub extras: bool,
    pub job: Option<Job>,
    #[serde(skip)]
    pub connection: Option<Connection>,
}

impl Parts {
    /// Wait for the studio to report a usable connection before any automatic lookup.
    pub fn allows_background_checks(&self) -> bool {
        self.connection == Some(Connection::Online)
    }

    /// The studio's greeting and post-draw discovery can arrive in either order.
    /// A job stays here even after failure or cancellation. Only a button retries it.
    pub fn auto_ffmpeg(&mut self, without_ffmpeg: bool) -> bool {
        if !self.ffmpeg || without_ffmpeg || self.job.is_some() || self.checking_size {
            return false;
        }
        match self.connection {
            None | Some(Connection::Metered) => false,
            Some(Connection::Online) => self.begin(Part::Ffmpeg),
            Some(Connection::Offline) => {
                self.job = Some(Job::new(
                    Part::Ffmpeg,
                    Phase::Failed,
                    "Connect to the internet to download FFmpeg.",
                ));
                false
            }
        }
    }

    pub fn busy(&self) -> bool {
        self.job.as_ref().is_some_and(|j| {
            matches!(
                j.state,
                Phase::Downloading | Phase::Paused | Phase::Checking
            )
        })
    }

    pub fn begin(&mut self, part: Part) -> bool {
        if self.busy() || self.job.as_ref().is_some_and(|j| j.state == Phase::Waiting) {
            return false;
        }
        let message = match part {
            Part::Processor
                if matches!(
                    self.nvidia,
                    Nvidia::Installed | Nvidia::Offer | Nvidia::Skipped
                ) =>
            {
                "Choosing the processor."
            }
            Part::Nvidia if self.nvidia == Nvidia::Disabled => "Turning NVIDIA support back on.",
            Part::Nvidia if matches!(self.nvidia, Nvidia::Offer | Nvidia::Skipped) => {
                "Downloading NVIDIA support."
            }
            Part::Ffmpeg if self.ffmpeg => "Downloading FFmpeg.",
            Part::Extras if self.extras => "Downloading extra tools for cutting silences.",
            _ => return false,
        };
        self.job = Some(Job::new(part, Phase::Downloading, message));
        true
    }

    /// Return the cancelled part only when the worker can still honour Cancel.
    pub fn control(&mut self, ask: Ask) -> Option<Part> {
        if let Ask::Hello(connection) = ask {
            self.connection = Some(connection);
            return None;
        }
        if !self.busy() {
            return None;
        }
        let job = self.job.as_mut().filter(|j| !j.cancel && !j.publishing)?;
        match ask {
            Ask::Pause if job.state == Phase::Downloading => {
                job.state = Phase::Paused;
                job.message = "Paused. The current file may start again when you resume.";
            }
            Ask::Resume if job.state == Phase::Paused => {
                job.say(Phase::Downloading, "Resuming the download.");
            }
            // Remain busy until the worker has stopped and cleaned up.
            Ask::Cancel => {
                job.cancel = true;
                return Some(job.part);
            }
            _ => {}
        }
        None
    }

    pub fn tell(&self) -> String {
        let data = serde_json::to_string(self)
            .unwrap_or_else(|_| "null".into())
            .replace('<', "\\u003c")
            .replace('\u{2028}', "\\u2028")
            .replace('\u{2029}', "\\u2029");
        format!("window.__RUSHES_PARTS__?.({data})")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_current_key_and_fixed_actions_are_accepted() {
        for path in [
            "nvidia",
            "processor",
            "extras",
            "ffmpeg",
            "ffmpeg-size",
            "pause",
            "resume",
            "cancel",
            "hello",
            "hello-offline",
            "hello-metered",
        ] {
            let route = format!("{ASKS}{path}");
            assert!(ask(&route, Some("key=abc"), "abc").is_some());
            assert!(ask(&route, Some("key=old"), "abc").is_none());
            assert!(ask(&route, Some("key=abc&file=bad"), "abc").is_none());
            assert!(ask(&route, None, "abc").is_none());
        }
        assert!(ask(&format!("{ASKS}extras/more"), Some("key=abc"), "abc").is_none());
    }

    #[test]
    fn ffmpeg_starts_once_when_the_drawn_studio_and_discovery_are_both_ready() {
        for greeting_first in [false, true] {
            let mut parts = Parts {
                nvidia: Nvidia::Offer,
                extras: true,
                ..Parts::default()
            };
            if greeting_first {
                parts.control(Ask::Hello(Connection::Online));
            } else {
                parts.ffmpeg = true;
            }
            assert!(!parts.auto_ffmpeg(false));
            assert!(parts.job.is_none());
            parts.ffmpeg = true;
            parts.control(Ask::Hello(Connection::Online));
            assert!(parts.auto_ffmpeg(false));
            assert_eq!(parts.job.as_ref().unwrap().part, Part::Ffmpeg);
            assert!(parts.busy());
            assert!(!parts.begin(Part::Nvidia));
            assert!(!parts.begin(Part::Extras));
            assert!(!parts.auto_ffmpeg(false));
            parts.job.as_mut().unwrap().state = Phase::Failed;
            parts.control(Ask::Hello(Connection::Online));
            assert!(!parts.auto_ffmpeg(false));
            assert!(parts.begin(Part::Ffmpeg));
        }
    }

    #[test]
    fn cancelling_ffmpeg_leaves_only_manual_retry_even_after_reopening() {
        let mut parts = Parts::default();
        parts.ffmpeg = true;
        parts.control(Ask::Hello(Connection::Online));
        assert!(parts.auto_ffmpeg(false));
        parts.control(Ask::Pause);
        assert_eq!(parts.control(Ask::Cancel), Some(Part::Ffmpeg));
        parts.job.as_mut().unwrap().state = Phase::Cancelled;
        assert!(!parts.auto_ffmpeg(false));
        let mut reopened = Parts {
            ffmpeg: true,
            ..Parts::default()
        };
        reopened.control(Ask::Hello(Connection::Online));
        assert!(!reopened.auto_ffmpeg(true));
        assert!(reopened.begin(Part::Ffmpeg));
        assert!(reopened.job.as_mut().unwrap().publish());
        assert_eq!(reopened.control(Ask::Cancel), None);
    }

    #[test]
    fn wait_for_an_unmetered_connection_before_checking_for_updates() {
        let mut parts = Parts::default();
        assert!(!parts.allows_background_checks());
        for connection in [Connection::Offline, Connection::Metered] {
            parts.control(Ask::Hello(connection));
            assert!(!parts.allows_background_checks());
            parts.control(Ask::Hello(Connection::Online));
            assert!(parts.allows_background_checks());
        }
    }

    #[test]
    fn offline_and_metered_connections_leave_the_download_to_the_user() {
        for connection in [Connection::Offline, Connection::Metered] {
            let mut parts = Parts {
                ffmpeg: true,
                ..Parts::default()
            };
            parts.control(Ask::Hello(connection));
            assert!(!parts.auto_ffmpeg(false));
            assert!(!parts.busy());
            if connection == Connection::Offline {
                let job = parts.job.as_ref().unwrap();
                assert_eq!(job.state, Phase::Failed);
                assert_eq!(job.message, "Connect to the internet to download FFmpeg.");
                assert!(job.log.is_empty());
            } else {
                assert!(parts.job.is_none());
            }
            assert!(parts.begin(Part::Ffmpeg));
        }
    }

    #[test]
    fn a_working_ffmpeg_and_ffprobe_prevent_any_install() {
        let bin = crate::state::tests::folder("video-tools");
        let managed = bin.join("managed");
        let path = env::join_paths([&bin, &managed]).unwrap();
        let program = |dir: &Path, name: &str| {
            let file = dir.join(format!("{name}{}", env::consts::EXE_SUFFIX));
            std::fs::write(&file, "").unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o755)).unwrap();
            }
            file
        };
        let ffmpeg = program(&bin, "ffmpeg");
        assert!(ffmpeg_path(&path, &managed, |_| true).is_none());
        let ffprobe = program(&bin, "ffprobe");
        assert!(ffmpeg_path(&path, &managed, |p| p != ffmpeg).is_none());
        assert!(ffmpeg_path(&path, &managed, |p| p != ffprobe).is_none());
        let own = ffmpeg_path(&path, &managed, |_| true);
        assert_eq!(own.as_ref(), Some(&path));
        let mut parts = Parts {
            ffmpeg: own.is_none(),
            ..Parts::default()
        };
        parts.control(Ask::Hello(Connection::Online));
        assert!(!parts.auto_ffmpeg(false));
        assert!(!parts.begin(Part::Ffmpeg));
        assert!(parts.job.is_none());

        std::fs::create_dir(&managed).unwrap();
        program(&managed, "ffmpeg");
        program(&managed, "ffprobe");
        let fallback = ffmpeg_path(&path, &managed, |p| p != ffmpeg).unwrap();
        assert_eq!(env::split_paths(&fallback).next().unwrap(), managed);
        assert_eq!(ffmpeg_path(&path, &managed, |_| true), Some(path));
    }

    #[test]
    fn only_one_available_download_can_be_changed_until_it_finishes() {
        let mut parts = Parts::default();
        assert!(!parts.begin(Part::Nvidia));
        assert!(!parts.begin(Part::Extras));
        assert!(!parts.begin(Part::Ffmpeg));
        parts.ffmpeg = true;
        parts.nvidia = Nvidia::Skipped;
        assert!(parts.begin(Part::Nvidia));
        parts.control(Ask::Pause);
        assert!(parts.busy());
        assert!(!parts.begin(Part::Ffmpeg));
        assert_eq!(parts.job.as_ref().unwrap().state, Phase::Paused);
        parts.control(Ask::Resume);
        assert_eq!(parts.job.as_ref().unwrap().state, Phase::Downloading);
        parts.control(Ask::Cancel);
        assert!(parts.job.as_ref().unwrap().cancel);
        assert!(!parts.begin(Part::Ffmpeg));
        parts.job.as_mut().unwrap().state = Phase::Cancelled;
        assert!(parts.begin(Part::Ffmpeg));
        parts.job.as_mut().unwrap().line("archive ffprobe".into());
        assert!(parts.job.as_ref().unwrap().message.contains("2 of 2"));
        parts.job.as_mut().unwrap().line("bytes 182 201".into());
        assert_eq!(parts.job.as_ref().unwrap().done, 182);
        parts.job.as_mut().unwrap().line("</script>".into());
        assert!(!parts.tell().contains("</script>"));
        parts.job.as_mut().unwrap().state = Phase::Waiting;
        parts.control(Ask::Cancel);
        assert!(!parts.job.as_ref().unwrap().cancel);
        assert!(!parts.begin(Part::Nvidia));
        assert!(!parts.busy());
    }

    #[test]
    fn cancellation_during_a_check_prevents_the_move_and_the_updater_waits_for_a_move() {
        let mut parts = Parts {
            nvidia: Nvidia::Offer,
            ..Parts::default()
        };
        assert!(parts.begin(Part::Nvidia));
        parts.control(Ask::Pause);
        assert!(!parts.job.as_mut().unwrap().publish());
        assert!(!parts.job.as_mut().unwrap().check("Checking"));
        parts.control(Ask::Resume);
        assert!(parts.job.as_mut().unwrap().check("Checking"));
        parts.control(Ask::Cancel);
        assert!(!parts.job.as_mut().unwrap().publish());
        parts.job.as_mut().unwrap().state = Phase::Cancelled;
        assert!(parts.begin(Part::Nvidia));
        assert!(parts.job.as_mut().unwrap().publish());
        parts.control(Ask::Cancel);
        assert!(!parts.job.as_ref().unwrap().cancel);
        assert!(parts.busy());
    }

    #[test]
    fn a_declined_offer_stays_in_hardware_and_a_disabled_install_can_be_reenabled() {
        assert_eq!(Nvidia::from_marker("cpu", 0), Nvidia::Unavailable);
        assert_eq!(Nvidia::from_marker("cpu", 100), Nvidia::Offer);
        assert_eq!(Nvidia::from_marker("failed", 100), Nvidia::Skipped);
        assert_eq!(Nvidia::from_marker("skipped", 100), Nvidia::Skipped);
        let mut parts = Parts {
            nvidia: Nvidia::from_marker("cuda", 100),
            ..Parts::default()
        };
        assert!(!parts.begin(Part::Nvidia));
        assert!(parts.begin(Part::Processor));
        parts.job.as_mut().unwrap().state = Phase::Done;
        parts.nvidia = Nvidia::from_marker("disabled", 100);
        assert!(parts.begin(Part::Nvidia));
    }
}
