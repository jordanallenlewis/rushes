//! The desktop downloads the studio may ask for. Only this fixed vocabulary crosses
//! the bridge, never a file name, command, destination or URL.

use crate::updates::has_key;
use serde::Serialize;

pub const ASKS: &str = "/desktop/parts/";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Part {
    Nvidia,
    Processor,
    Ffmpeg,
    Extras,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ask {
    Hello,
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
        "hello" => Ask::Hello,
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
                if total >= done {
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
}

impl Parts {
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
        self.job = Some(Job {
            part,
            state: Phase::Downloading,
            message,
            done: 0,
            total: 0,
            log: Vec::new(),
            cancel: false,
            publishing: false,
        });
        true
    }

    pub fn control(&mut self, ask: Ask) {
        if !self.busy() {
            return;
        }
        let Some(job) = self.job.as_mut().filter(|j| !j.cancel && !j.publishing) else {
            return;
        };
        match ask {
            Ask::Pause if job.state == Phase::Downloading => {
                job.state = Phase::Paused;
                job.message = "Paused. The current file may start again when you resume.";
            }
            Ask::Resume if job.state == Phase::Paused => {
                job.say(Phase::Downloading, "Resuming the download.");
            }
            // Remain busy until the worker has stopped and cleaned up.
            Ask::Cancel => job.cancel = true,
            _ => {}
        }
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
