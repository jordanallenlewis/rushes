//! How far Windows Installer is, from the messages it sends while it works.
//!
//! It counts twice: first while it writes its plan, then while it does it. A failure counts backwards. The bar only
//! ever moves forward, and stays short of the end until the installer says it is finished.

/// The share of the bar that the plan gets: it takes a moment, the work takes the rest.
const PLAN: f64 = 0.08;

#[derive(Default)]
pub struct Progress {
    phase: u32,
    total: i64,
    done: i64,
    step: i64,
    each: bool,
    /// Windows Installer is putting back what was there.
    pub back: bool,
    shown: f64,
}

impl Progress {
    /// A new action starts.
    pub fn action(&mut self) {
        self.each = false;
    }

    /// One thing of the action is done.
    pub fn data(&mut self) {
        if self.each {
            self.done += self.step;
        }
    }

    /// The four numbers of INSTALLMESSAGE_PROGRESS.
    pub fn message(&mut self, [kind, a, b, _]: [i32; 4]) {
        let a = i64::from(a);
        match kind {
            0 => {
                self.phase += 1;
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

    /// 0 to 1.
    pub fn share(&mut self) -> f64 {
        let part = if self.total > 0 {
            (self.done as f64 / self.total as f64).clamp(0.0, 1.0)
        } else {
            0.0
        };
        let now = match self.phase {
            0 => 0.0,
            1 => part * PLAN,
            _ => PLAN + part * (0.98 - PLAN),
        };
        if !self.back {
            self.shown = self.shown.max(now);
        }
        self.shown
    }
}

/// What an action of Windows Installer means to a person. `None`: keep saying what was said before.
pub fn doing(action: &str) -> Option<&'static str> {
    Some(match action {
        "CloseRushes" => "Closing Rushes",
        "RemoveExistingProducts" => "Replacing the version before",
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
    fn the_bar_moves_forward_only_and_never_claims_the_end() {
        let mut p = Progress::default();
        let mut last = p.share();
        let mut go = |p: &mut Progress| {
            let now = p.share();
            assert!(now >= last && now < 1.0, "{last} -> {now}");
            last = now;
            now
        };
        p.message([0, 100, 0, 1]);
        p.message([2, 500, 0, 0]); // the plan's total is an estimate
        assert!((go(&mut p) - PLAN).abs() < 1e-9);
        p.message([0, 1000, 0, 0]);
        go(&mut p);
        p.message([1, 10, 1, 0]);
        for _ in 0..50 {
            p.data();
            go(&mut p);
        }
        assert!((0.5..0.6).contains(&go(&mut p)));
        p.action();
        p.data(); // not counted: this action did not say how much one thing is
        let before = go(&mut p);
        p.message([0, 1000, 1, 0]);
        assert!(p.back);
        assert_eq!(p.share(), before);
    }

    #[test]
    fn it_survives_numbers_that_make_no_sense() {
        let mut p = Progress::default();
        for m in [
            [2, 5, 0, 0],
            [0, 0, 0, 0],
            [2, -5, 0, 0],
            [9, 1, 1, 1],
            [3, i32::MIN, 0, 0],
        ] {
            p.message(m);
            assert!((0.0..1.0).contains(&p.share()));
        }
    }
}
