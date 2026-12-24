//! What the installer asks Windows and the files of Rushes: which version is there, whether it runs, how much it has
//! saved.

use std::ffi::OsString;
use std::fs;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use windows::core::{w, BOOL, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::*;
use windows::Win32::Storage::FileSystem::DELETE;
use windows::Win32::System::Diagnostics::ToolHelp::*;
use windows::Win32::System::Registry::*;
use windows::Win32::System::Threading::*;
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::*;

pub const PROGRAM: &str = "rushes-desktop.exe";
pub const DOWNLOADS: &str = "https://github.com/jordanallenlewis/rushes/releases/latest";
/// Where this installer writes what it did (windows/main.wxs).
const OURS: PCWSTR = w!(r"Software\Rushes\Rushes");
/// The entry of the setup program that Rushes had before the MSI.
const BEFORE: PCWSTR = w!(r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Rushes");
const RUN: PCWSTR = w!(r"Software\Microsoft\Windows\CurrentVersion\Run");
const RUN_ALLOWED: PCWSTR =
    w!(r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run");

fn user_text(key: PCWSTR, name: PCWSTR) -> Option<String> {
    let mut wide = vec![0u16; 2048];
    let mut bytes = (wide.len() * 2) as u32;
    let read = unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            key,
            name,
            RRF_RT_REG_SZ,
            None,
            Some(wide.as_mut_ptr().cast()),
            Some(&mut bytes),
        )
    };
    let text = OsString::from_wide(&wide[..(bytes as usize / 2).saturating_sub(1).min(wide.len())])
        .to_string_lossy()
        .trim_end_matches('\0')
        .to_string();
    (read == ERROR_SUCCESS && !text.is_empty()).then_some(text)
}

/// Where Rushes is, or where it goes on a computer without it.
pub fn folder() -> Option<PathBuf> {
    // the setup program wrote its folder as the key's own value; this installer gives it a name
    [w!("InstallDir"), PCWSTR::null()]
        .into_iter()
        .filter_map(|name| user_text(OURS, name))
        .map(PathBuf::from)
        .find(|f| f.join(PROGRAM).is_file())
        .or_else(|| Some(local()?.join("Programs").join("Rushes")))
}

/// The version as people know it, from this installer or the setup program.
pub fn version_there() -> Option<String> {
    user_text(OURS, w!("Version")).or_else(version_of_setup_program)
}

/// The version that the setup program before the MSI installed, while it is there.
pub fn version_of_setup_program() -> Option<String> {
    user_text(BEFORE, w!("DisplayVersion"))
}

fn local() -> Option<PathBuf> {
    std::env::var_os("LOCALAPPDATA").map(PathBuf::from)
}

fn app_data() -> Option<PathBuf> {
    Some(local()?.join("cloud.rushes.desktop"))
}

/// What the app and its engine downloaded and saved. Projects are never in here, nor are the profiles somebody made
/// (they are in the home folder under .config/rushes).
pub fn saved() -> Vec<PathBuf> {
    let Some(local) = local() else {
        return Vec::new();
    };
    let engine = local.join("rushes"); // Windows does not mind capitals: the setup program's folder has this name too
    let mut all = vec![local.join("cloud.rushes.desktop")];
    if let Some(roaming) = std::env::var_os("APPDATA") {
        all.push(PathBuf::from(roaming).join("cloud.rushes.desktop"));
    }
    all.extend(["cache", "data", "leases"].map(|f| engine.join(f)));
    all.retain(|f| f.is_dir());
    all
}

/// The folder with the projects, from what the app remembers.
pub fn projects() -> Option<String> {
    let state = fs::read(app_data()?.join("state.json")).ok()?;
    let state: serde_json::Value = serde_json::from_slice(&state).ok()?;
    let root = state["root"].as_str()?;
    Path::new(root).is_dir().then(|| root.to_string())
}

/// The space the files take. Links are not followed.
pub fn size_of(folder: &Path) -> u64 {
    let Ok(entries) = fs::read_dir(folder) else {
        return 0;
    };
    entries
        .flatten()
        .map(|e| match e.metadata() {
            Ok(m) if m.is_dir() => size_of(&e.path()),
            Ok(m) if m.is_file() => m.len(),
            _ => 0,
        })
        .sum()
}

/// Remove what the app saved. A file another program holds stays; everything else goes.
pub fn remove_saved() {
    for folder in saved() {
        if fs::remove_dir_all(&folder).is_err() {
            std::thread::sleep(Duration::from_secs(2)); // a program that has just ended may still hold a file
            clear(&folder);
        }
    }
    if let Some(local) = local() {
        let _ = fs::remove_dir(local.join("rushes")); // only when nothing is left in it
    }
}

fn clear(folder: &Path) {
    for e in fs::read_dir(folder).into_iter().flatten().flatten() {
        match e.file_type() {
            Ok(t) if t.is_dir() => clear(&e.path()),
            _ => drop(fs::remove_file(e.path())),
        }
    }
    let _ = fs::remove_dir(folder);
}

/// "Start Rushes with This Computer" writes this; the setup program's uninstaller removed it as well.
pub fn forget_start_at_login() {
    for key in [RUN, RUN_ALLOWED] {
        let _ = unsafe { RegDeleteKeyValueW(HKEY_CURRENT_USER, key, w!("Rushes")) };
    }
}

/// Whether Windows lets this person write there. Creates nothing that stays.
pub fn can_write(folder: &Path) -> bool {
    let mut there = folder;
    while !there.exists() {
        match there.parent() {
            Some(up) => there = up,
            None => return false,
        }
    }
    let probe = there.join(format!(".rushes-{}", std::process::id()));
    let made = fs::create_dir(&probe).is_ok();
    let _ = fs::remove_dir(&probe);
    made
}

pub fn open(what: &str) -> bool {
    let what = HSTRING::from(what);
    let r = unsafe { ShellExecuteW(None, w!("open"), &what, None, None, SW_SHOWNORMAL) };
    r.0 as isize > 32
}

// ---------------------------------------------------------------------------------------------- running programs

/// The programs that run from `folder` itself. Its subfolders do not count: the engine keeps its tools in one of them.
fn running_from(folder: &Path) -> Vec<(u32, bool)> {
    let mut found = Vec::new();
    unsafe {
        let Ok(all) = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) else {
            return found;
        };
        let mut p = PROCESSENTRY32W {
            dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32,
            ..Default::default()
        };
        let mut more = Process32FirstW(all, &mut p).is_ok();
        while more {
            if let Some(path) = program_of(p.th32ProcessID) {
                if path.parent().is_some_and(|f| same(f, folder)) {
                    let app = path
                        .file_name()
                        .is_some_and(|n| n.eq_ignore_ascii_case(PROGRAM));
                    found.push((p.th32ProcessID, app));
                }
            }
            more = Process32NextW(all, &mut p).is_ok();
        }
        let _ = CloseHandle(all);
    }
    found
}

fn same(a: &Path, b: &Path) -> bool {
    let plain = |p: &Path| p.to_string_lossy().trim_end_matches('\\').to_lowercase();
    plain(a) == plain(b)
}

unsafe fn program_of(pid: u32) -> Option<PathBuf> {
    let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
    let mut wide = [0u16; 1024];
    let mut n = wide.len() as u32;
    let r = QueryFullProcessImageNameW(
        process,
        PROCESS_NAME_WIN32,
        PWSTR(wide.as_mut_ptr()),
        &mut n,
    );
    let _ = CloseHandle(process);
    r.ok()?;
    Some(PathBuf::from(OsString::from_wide(&wide[..n as usize])))
}

pub fn is_running(folder: &Path) -> bool {
    running_from(folder).iter().any(|(_, app)| *app)
}

/// End Rushes the way a shutdown of the computer does: the app stops its engine, which keeps what is finished
/// (desktop/core/src/background.rs, `Event::SystemEnds`). What does not end by itself is ended; the engine notices
/// that the app is gone and ends too.
pub fn close(folder: &Path) {
    for (pid, app) in running_from(folder) {
        if app {
            unsafe {
                let _ = EnumWindows(Some(end_session), LPARAM(pid as isize));
            }
        }
    }
    let by = Instant::now() + Duration::from_secs(12);
    while is_running(folder) && Instant::now() < by {
        std::thread::sleep(Duration::from_millis(200));
    }
    for (pid, _) in running_from(folder) {
        unsafe {
            if let Ok(process) = OpenProcess(PROCESS_TERMINATE | PROCESS_SYNCHRONIZE, false, pid) {
                let _ = TerminateProcess(process, 1);
                WaitForSingleObject(process, 5000);
                let _ = CloseHandle(process);
            }
        }
    }
}

/// Wait until nothing holds the files that are about to change, and say which are still held. A program that has just
/// ended, or a virus scanner that looks at it, holds them for a moment; Windows Installer would then leave the change
/// for the next restart of the computer.
pub fn wait_for_files(folder: &Path, by: Instant) -> Vec<PathBuf> {
    let mut files: Vec<PathBuf> = [PROGRAM, "rushes-uv.exe", "uninstall.exe"]
        .map(|f| folder.join(f))
        .into();
    let engine = fs::read_dir(folder.join("engine"));
    files.extend(engine.into_iter().flatten().flatten().map(|e| e.path()));
    loop {
        files.retain(|f| is_held(f));
        if files.is_empty() || Instant::now() >= by {
            return files;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
}

/// Whether another program has this file open. Changes nothing in it.
fn is_held(file: &Path) -> bool {
    let alone = fs::OpenOptions::new()
        .access_mode(GENERIC_WRITE.0 | DELETE.0)
        .share_mode(0)
        .open(file);
    alone.is_err_and(|e| e.raw_os_error() == Some(ERROR_SHARING_VIOLATION.0 as i32))
}

unsafe extern "system" fn end_session(window: HWND, pid: LPARAM) -> BOOL {
    const CLOSE_APP: isize = 1; // ENDSESSION_CLOSEAPP: only this program ends, as the Restart Manager asks
    let mut owner = 0;
    GetWindowThreadProcessId(window, Some(&mut owner));
    if owner == pid.0 as u32 {
        for (message, yes) in [(WM_QUERYENDSESSION, 0), (WM_ENDSESSION, 1)] {
            SendMessageTimeoutW(
                window,
                message,
                WPARAM(yes),
                LPARAM(CLOSE_APP),
                SMTO_ABORTIFHUNG,
                8000,
                None,
            );
        }
    }
    true.into()
}

/// A path as Windows' own functions take it.
pub fn wide(path: &Path) -> Vec<u16> {
    path.as_os_str().encode_wide().chain([0]).collect()
}
