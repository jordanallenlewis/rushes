//! The app's own files: read, replaced and removed while another program looks at them.
//!
//! Windows refuses to replace, remove or even read a file while another program has it open and does not share it. A
//! virus scanner, a backup or a sync program does that for a moment with every new file. Such a refusal is waited out
//! here, about 2 seconds in all, as the engine does (`rushes.cache`). One that lasts is an error whose text a person can
//! act on. Other systems do not refuse, so there an error is real and comes back at once, as it was.

use std::fs::{self, File};
use std::io::{self, Write};
use std::path::Path;
use std::thread;
use std::time::Duration;

/// The pauses between the tries, in milliseconds: a scanner is done after a few of them.
const WAITS: [u64; 11] = [5, 10, 20, 40, 80, 160, 320, 400, 400, 400, 400];

/// The pauses to make between tries at something that is refused.
pub fn waits() -> impl Iterator<Item = Duration> {
    WAITS.into_iter().map(Duration::from_millis)
}

/// What Windows says about a file or folder that something still uses. "Access is denied" is among them: it is the
/// answer when the name to replace is open, and also when the account has no right to it, so it may last.
fn is_refusal(e: &io::Error) -> bool {
    const ACCESS_DENIED: i32 = 5;
    const SHARING_VIOLATION: i32 = 32;
    const LOCK_VIOLATION: i32 = 33;
    const DIR_NOT_EMPTY: i32 = 145; // a file in it is on its way out, and still open somewhere
    const DELETE_PENDING: i32 = 303;
    const USER_MAPPED_FILE: i32 = 1224;
    matches!(
        e.raw_os_error(),
        Some(
            ACCESS_DENIED
                | SHARING_VIOLATION
                | LOCK_VIOLATION
                | DIR_NOT_EMPTY
                | DELETE_PENDING
                | USER_MAPPED_FILE
        )
    )
}

/// `op`, tried again after each of `waits` while Windows refuses it. `sleep` is a parameter so that a test does not wait.
fn patiently<T>(
    path: &Path,
    windows: bool,
    mut waits: impl Iterator<Item = Duration>,
    mut sleep: impl FnMut(Duration),
    mut op: impl FnMut() -> io::Result<T>,
) -> io::Result<T> {
    loop {
        match op() {
            Err(e) if windows && is_refusal(&e) => match waits.next() {
                Some(wait) => sleep(wait),
                None => return Err(io::Error::new(e.kind(), in_use(path, &e))),
            },
            result => return result,
        }
    }
}

fn in_use(path: &Path, e: &io::Error) -> String {
    format!(
        "Windows does not let Rushes use {}. Another program probably has it open, for example a virus scanner, a backup or a sync program. Close that program, or wait until it has finished, and try again. ({e})",
        path.display()
    )
}

fn here<T>(path: &Path, op: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    patiently(path, cfg!(windows), waits(), thread::sleep, op)
}

fn once<T>(path: &Path, op: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    patiently(path, cfg!(windows), std::iter::empty(), thread::sleep, op)
}

pub fn read(path: &Path) -> io::Result<String> {
    here(path, || fs::read_to_string(path))
}

/// `read` without waiting, where the window waits for the answer.
pub fn read_now(path: &Path) -> io::Result<String> {
    once(path, || fs::read_to_string(path))
}

/// `path` holds `content` afterwards, or what it held before: never a part of it.
pub fn replace(path: &Path, content: &[u8]) -> io::Result<()> {
    replace_after(path, content, true)
}

/// `replace` without waiting, where the window waits for the answer.
pub fn replace_now(path: &Path, content: &[u8]) -> io::Result<()> {
    replace_after(path, content, false)
}

fn replace_after(path: &Path, content: &[u8], wait: bool) -> io::Result<()> {
    let waits = || waits().take(if wait { WAITS.len() } else { 0 });
    let mut name = path.file_name().unwrap_or_default().to_os_string();
    name.push(".tmp");
    let temporary = path.with_file_name(name);
    let written = patiently(path, cfg!(windows), waits(), thread::sleep, || {
        File::create(&temporary)
    })
    .and_then(|mut file| {
        file.write_all(content)?;
        file.sync_all()
    })
    .and_then(|()| {
        patiently(path, cfg!(windows), waits(), thread::sleep, || {
            fs::rename(&temporary, path)
        })
    });
    if written.is_err() {
        let _ = fs::remove_file(&temporary);
    }
    written
}

/// Rename a file; one that has the name already is replaced.
pub fn rename(from: &Path, to: &Path) -> io::Result<()> {
    here(to, || fs::rename(from, to))
}

/// An empty file to write into.
pub fn create(path: &Path) -> io::Result<File> {
    here(path, || File::create(path))
}

/// Remove a file. One that is not there is fine.
pub fn remove(path: &Path) -> io::Result<()> {
    here(path, || gone(fs::remove_file(path)))
}

/// Remove a folder and all that is in it. One that is not there is fine.
pub fn remove_folder(path: &Path) -> io::Result<()> {
    here(path, || gone(fs::remove_dir_all(path)))
}

fn gone(result: io::Result<()>) -> io::Result<()> {
    match result {
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        result => result,
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::state::tests::folder;

    /// Refuses `times` times with `code`, as Windows does, then lets it happen.
    fn refusing(times: u32, code: i32) -> impl FnMut() -> io::Result<&'static str> {
        let mut left = times;
        move || {
            if left == 0 {
                return Ok("done");
            }
            left -= 1;
            Err(io::Error::from_raw_os_error(code))
        }
    }

    #[test]
    fn a_refusal_that_passes_is_waited_out() {
        for code in [5, 32, 33, 145, 303, 1224] {
            let mut waits = Vec::new();
            let got = patiently(
                Path::new("state.json"),
                true,
                super::waits(),
                |d| waits.push(d),
                refusing(4, code),
            );
            assert_eq!(got.unwrap(), "done");
            assert_eq!(waits, [5, 10, 20, 40].map(Duration::from_millis));
        }
    }

    #[test]
    fn a_refusal_that_lasts_ends_and_says_what_to_do() {
        let mut waited = Duration::ZERO;
        let mut asked = 0;
        let path = Path::new("AppData").join("state.json");
        let got: io::Result<()> = patiently(
            &path,
            true,
            waits(),
            |d| waited += d,
            || {
                asked += 1;
                Err(io::Error::from_raw_os_error(32))
            },
        );
        assert_eq!(asked, WAITS.len() + 1);
        assert!(waited > Duration::from_secs(2) && waited < Duration::from_secs(3));
        let said = got.unwrap_err().to_string();
        assert!(said.contains(&path.display().to_string()), "{said}");
        assert!(said.contains("Another program") && said.contains("try again"));
    }

    #[test]
    fn any_other_error_and_any_other_system_come_back_at_once() {
        let never = |_| panic!("nothing to wait for");
        let full = patiently(Path::new("a"), true, waits(), never, refusing(1, 112)).unwrap_err();
        assert_eq!(full.raw_os_error(), Some(112)); // the disk is full
        let real = patiently(Path::new("a"), false, waits(), never, refusing(1, 5)).unwrap_err();
        assert_eq!(real.raw_os_error(), Some(5));
    }

    #[test]
    fn a_file_is_replaced_whole_and_leaves_nothing_beside_it() {
        let folder = folder("files-replace");
        let path = folder.join("a.json");
        replace(&path, b"one").unwrap();
        replace(&path, b"two").unwrap();
        assert_eq!(read(&path).unwrap(), "two");
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 1);
        // it is written beside the file first: where that cannot be done, the file is not touched
        let beside = folder.join("a.json.tmp");
        fs::create_dir(&beside).unwrap();
        assert!(replace(&path, b"three").is_err());
        assert_eq!(read(&path).unwrap(), "two");
        fs::remove_dir(&beside).unwrap();
        // a folder has the name: nothing can take its place, and the temporary file goes
        let taken = folder.join("taken");
        fs::create_dir_all(taken.join("full")).unwrap();
        assert!(replace(&taken, b"x").is_err());
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 2);
    }

    #[test]
    fn what_is_not_there_is_removed() {
        let folder = folder("files-remove");
        remove(&folder.join("none")).unwrap();
        remove_folder(&folder.join("none")).unwrap();
        fs::create_dir_all(folder.join("some").join("deeper")).unwrap();
        remove_folder(&folder.join("some")).unwrap();
        assert!(!folder.join("some").exists());
    }

    /// Real refusals, on Windows only: a program that opens the file and shares nothing.
    #[cfg(windows)]
    pub(crate) mod held {
        use super::*;
        use std::os::windows::fs::OpenOptionsExt;

        pub(crate) fn hold(path: &Path) -> File {
            fs::OpenOptions::new()
                .read(true)
                .share_mode(0)
                .open(path)
                .unwrap()
        }

        pub(crate) fn hold_for(path: &Path, time: Duration) -> thread::JoinHandle<()> {
            let file = hold(path);
            thread::spawn(move || {
                thread::sleep(time);
                drop(file);
            })
        }

        const MOMENT: Duration = Duration::from_millis(300);

        #[test]
        fn a_file_in_use_for_a_moment_is_read_replaced_and_removed() {
            let folder = folder("files-held");
            let path = folder.join("a.json");
            replace(&path, b"one").unwrap();
            let other = hold_for(&path, MOMENT);
            assert_eq!(read(&path).unwrap(), "one");
            other.join().unwrap();
            let other = hold_for(&path, MOMENT);
            replace(&path, b"two").unwrap();
            other.join().unwrap();
            assert_eq!(read(&path).unwrap(), "two");
            let other = hold_for(&path, MOMENT);
            remove(&path).unwrap();
            other.join().unwrap();
            fs::create_dir_all(folder.join("full")).unwrap();
            fs::write(folder.join("full").join("b"), "").unwrap();
            let other = hold_for(&folder.join("full").join("b"), MOMENT);
            remove_folder(&folder.join("full")).unwrap();
            other.join().unwrap();
            assert_eq!(fs::read_dir(&folder).unwrap().count(), 0);
        }

        #[test]
        fn a_file_that_stays_in_use_keeps_what_it_held() {
            let folder = folder("files-kept");
            let path = folder.join("a.json");
            replace(&path, b"one").unwrap();
            let other = hold(&path);
            let began = std::time::Instant::now();
            assert!(replace_now(&path, b"two").is_err() && read_now(&path).is_err());
            assert!(began.elapsed() < Duration::from_secs(1)); // replace waits for two
            let said = replace(&path, b"two").unwrap_err().to_string();
            assert!(said.contains("Another program") && said.contains("a.json"));
            drop(other);
            assert_eq!(read(&path).unwrap(), "one");
            assert_eq!(fs::read_dir(&folder).unwrap().count(), 1);
        }
    }
}
