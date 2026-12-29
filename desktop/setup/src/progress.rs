//! How far Windows Installer is, from the messages it sends while it works.
//!
//! Only the execution pass counts actual work. Planning, rollback and the separate
//! WebView2 bootstrapper have no useful total, so the bar moves without a number.

#[derive(Default)]
pub struct Progress {
    planning: bool,
    external: bool,
    total: i64,
    done: i64,
    step: i64,
    each: bool,
    /// Windows Installer is putting back what was there.
    pub back: bool,
}

impl Progress {
    /// A new action starts.
    pub fn action(&mut self, name: &str) {
        self.external = name == "GetWebView2";
        self.each = false;
    }

    /// One thing of the action is done.
    pub fn data(&mut self) {
        if self.each {
            self.done += self.step;
        }
    }

    /// The four numbers of INSTALLMESSAGE_PROGRESS.
    pub fn message(&mut self, [kind, a, b, phase]: [i32; 4]) {
        let a = i64::from(a);
        match kind {
            0 => {
                self.planning = phase != 0;
                self.total = a;
                self.done = 0;
                self.back = b == 1;
                self.each = false;
            }
            1 => {
                self.each = b != 0;
                self.step = a;
            }
            2 => self.done += a,
            3 => self.total += a,
            _ => {}
        }
    }

    /// The fraction of the execution ticks completed, when Windows can measure it.
    pub fn share(&self) -> Option<f64> {
        if self.planning
            || self.external
            || self.back
            || self.total <= 0
            || !(0..=self.total).contains(&self.done)
        {
            return None;
        }
        Some(self.done as f64 / self.total as f64)
    }
}

/// The left edge and width of the white part, as fractions of the track.
/// Without animations the unknown segment rests in the middle.
pub fn bar(share: Option<f32>, seconds: Option<f32>) -> (f32, f32) {
    if let Some(at) = share {
        return (0.0, at.clamp(0.0, 1.0));
    }
    let travel = seconds.map_or(0.0, |s| (s * std::f32::consts::PI / 1.8).cos());
    (0.35 * (1.0 - travel), 0.3)
}

/// What an action of Windows Installer means to a person. `None`: keep saying what was said before.
pub fn doing(action: &str) -> Option<&'static str> {
    Some(match action {
        "CloseRushes" => "Closing Rushes",
        "RemoveExistingProducts" => "Removing the version before",
        "InstallFiles" => "Copying files",
        "GetWebView2" => "Getting WebView2, which shows the window, from Microsoft",
        "RemoveFiles" => "Removing files",
        "CreateShortcuts" => "Adding Rushes to the Start menu",
        "Rollback" => "Putting everything back",
        "InstallFinalize" => "Finishing",
        _ => return None,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_bar_reports_execution_ticks_only() {
        let mut p = Progress::default();
        assert_eq!(p.share(), None);
        p.message([0, 100, 0, 1]); // The planning pass is an estimate.
        p.message([2, 50, 0, 0]);
        assert_eq!(p.share(), None);
        p.message([0, 1000, 0, 0]);
        assert_eq!(p.share(), Some(0.0));
        p.message([1, 10, 1, 0]);
        for _ in 0..50 {
            p.data();
        }
        assert_eq!(p.share(), Some(0.5));
        p.action("GetWebView2");
        assert_eq!(p.share(), None);
        p.data(); // This action did not say how much one thing is.
        p.action("InstallFiles");
        assert_eq!(p.share(), Some(0.5));
        p.message([3, 1000, 0, 0]); // More work became known.
        assert_eq!(p.share(), Some(0.25));
        p.message([0, 1000, 1, 0]); // Rollback.
        assert!(p.back);
        assert_eq!(p.share(), None);
    }

    #[test]
    fn bad_counts_are_indeterminate() {
        let mut p = Progress::default();
        for m in [
            [2, 5, 0, 0],
            [0, 0, 0, 0],
            [2, -5, 0, 0],
            [9, 1, 1, 1],
            [3, i32::MIN, 0, 0],
        ] {
            p.message(m);
            assert_eq!(p.share(), None);
        }
        p.message([0, 8, 0, 0]);
        p.message([2, 9, 0, 0]);
        assert_eq!(p.share(), None);
    }

    #[test]
    fn only_unknown_totals_move_and_respect_reduced_motion() {
        assert_eq!(bar(None, None), (0.35, 0.3));
        assert_ne!(bar(None, Some(0.0)), bar(None, Some(1.0)));
        for i in 0..400 {
            let time = Some(i as f32 / 40.0);
            let (x, width) = bar(None, time);
            assert!(x >= 0.0 && x + width <= 1.0);
            assert_eq!(bar(Some(0.42), time), (0.0, 0.42));
        }
    }
}
