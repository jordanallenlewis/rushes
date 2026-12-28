//! An AppImage's window plays video with the computer's own media plugins (linux/system-libraries.sh says why).

use rushes_desktop_core::environment::without_appimage;
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::Command;

/// Set for the second start only, and taken away again at once: an update starts the app with these variables.
const DONE: &str = "RUSHES_SYSTEM_LIBRARIES";

/// The first thing the app does. In an AppImage this starts it once more, in the same process, with the libraries this
/// computer has. Comes back when there is nothing to do, or when that start was not possible.
pub fn start_again_with_the_computers() {
    if std::env::var_os(DONE).is_some() {
        std::env::remove_var(DONE);
        return;
    }
    let Ok(appdir) = std::env::var("APPDIR") else {
        return;
    };
    let script = Path::new(&appdir).join("usr/share/rushes/system-libraries.sh");
    let ours = std::env::current_exe().is_ok_and(|program| program.starts_with(&appdir));
    if !ours || !script.is_file() {
        return;
    }
    let mut again = Command::new("bash");
    again
        .arg(script)
        .args(std::env::args_os().skip(1))
        .env(DONE, "1");
    let vars = std::env::vars_os()
        .filter_map(|(k, v)| Some((k.into_string().ok()?, v.into_string().ok()?)));
    for (key, value) in without_appimage(vars, &appdir) {
        // the shell and its programs run with the computer's libraries; the script adds the image's behind them
        if key == "LD_LIBRARY_PATH" || key.starts_with("GST_") {
            match value {
                Some(value) => again.env(key, value),
                None => again.env_remove(key),
            };
        }
    }
    let error = again.exec(); // comes back only when it failed
    eprintln!("Rushes starts with its own libraries, so video may not play: {error}");
}
