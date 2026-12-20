//! When an engine that ended by itself is started again.

use std::time::{Duration, Instant};

const WINDOW: Duration = Duration::from_secs(120);
const MOST: usize = 3;

/// Three restarts in two minutes; after that the window says what is wrong instead of trying for ever.
#[derive(Debug, Default)]
pub struct Restarts(Vec<Instant>);

impl Restarts {
    pub fn allow(&mut self, now: Instant) -> bool {
        self.0
            .retain(|t| now.saturating_duration_since(*t) < WINDOW);
        if self.0.len() >= MOST {
            return false;
        }
        self.0.push(now);
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_crash_loop_ends_and_an_old_crash_is_forgotten() {
        let mut restarts = Restarts::default();
        let now = Instant::now();
        for i in 0..MOST as u64 {
            assert!(restarts.allow(now + Duration::from_secs(i)));
        }
        assert!(!restarts.allow(now + Duration::from_secs(10)));
        assert!(restarts.allow(now + WINDOW + Duration::from_secs(10)));
    }
}
