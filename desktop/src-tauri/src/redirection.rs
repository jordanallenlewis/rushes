//! Windows Installer runs with redirection trust: a program under it may not follow a folder link that was made without
//! administrator rights, and everything it starts inherits that. uv makes such a link for its Python, so an app the
//! installer opened could never set up its engine ("untrusted mount point", os error 448). The app then asks the desktop
//! to open it once more, as a click in the Start menu would, and ends.

use windows::core::{Interface, BSTR, HRESULT};
use windows::Win32::Foundation::HWND;
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoUninitialize, IDispatch, IServiceProvider,
    CLSCTX_LOCAL_SERVER, COINIT_APARTMENTTHREADED,
};
use windows::Win32::System::Threading::{
    GetCurrentProcess, GetProcessMitigationPolicy, ProcessRedirectionTrustPolicy,
};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::UI::Shell::{
    IShellBrowser, IShellDispatch2, IShellFolderViewDual, IShellWindows, SID_STopLevelBrowser,
    ShellWindows, SVGIO_BACKGROUND, SWC_DESKTOP, SWFO_NEEDDISPATCH,
};
use windows::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

/// Says that the desktop opened the app, and when, so it never asks twice in a row. The time matters: the updater hands
/// the arguments of the running app to the one it installs, and that one must be able to ask for itself.
const OPENED_AGAIN: &str = "--opened-again";
/// The desktop opens the app in a moment, even on a slow computer.
const JUST_NOW_S: u64 = 120;

/// Whether the desktop opens the app instead: this process then has nothing left to do.
pub fn handed_over() -> bool {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |t| t.as_secs());
    if opened_just_now(&args, now) || !is_held() {
        return false;
    }
    let Ok(program) = std::env::current_exe() else {
        return false;
    };
    open_from_desktop(&program.to_string_lossy(), &command_line(&args, now)).is_ok()
}

/// Without a time it was Rushes 0.4.2 or older that said so, before an update.
fn opened_just_now(args: &[String], now: u64) -> bool {
    args.iter()
        .filter_map(|a| {
            a.strip_prefix(OPENED_AGAIN)?
                .strip_prefix('=')?
                .parse::<u64>()
                .ok()
        })
        .any(|then| now.abs_diff(then) < JUST_NOW_S)
}

/// Bit 0 of the policy: links made without administrator rights are refused, not only counted.
fn is_held() -> bool {
    let mut flags = 0u32;
    let read = unsafe {
        GetProcessMitigationPolicy(
            GetCurrentProcess(),
            ProcessRedirectionTrustPolicy,
            (&raw mut flags).cast(),
            size_of::<u32>(),
        )
    };
    read.is_ok() && flags & 1 != 0
}

/// The arguments as one line. A path cannot hold a quote; a backslash before the closing quote is doubled.
fn command_line(args: &[String], now: u64) -> String {
    let mut line = format!("{OPENED_AGAIN}={now}");
    for arg in args.iter().filter(|a| !a.starts_with(OPENED_AGAIN)) {
        let end = arg.len() - arg.trim_end_matches('\\').len();
        line += &format!(" \"{arg}{}\"", "\\".repeat(end));
    }
    line
}

/// The way Microsoft describes to start a program as the desktop: ask Explorer's own desktop window to do it.
fn open_from_desktop(program: &str, line: &str) -> windows::core::Result<()> {
    unsafe {
        let ready: HRESULT = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let opened = ask_explorer(program, line);
        if ready.is_ok() {
            CoUninitialize();
        }
        opened
    }
}

unsafe fn ask_explorer(program: &str, line: &str) -> windows::core::Result<()> {
    let windows: IShellWindows = CoCreateInstance(&ShellWindows, None, CLSCTX_LOCAL_SERVER)?;
    let mut window = 0i32;
    let desktop = windows.FindWindowSW(
        &VARIANT::from(0i32), // CSIDL_DESKTOP
        &VARIANT::default(),
        SWC_DESKTOP,
        &mut window,
        SWFO_NEEDDISPATCH,
    )?;
    let browser: IShellBrowser = desktop
        .cast::<IServiceProvider>()?
        .QueryService(&SID_STopLevelBrowser)?;
    let background: IDispatch = browser
        .QueryActiveShellView()?
        .GetItemObject(SVGIO_BACKGROUND)?;
    let shell: IShellDispatch2 = background
        .cast::<IShellFolderViewDual>()?
        .Application()?
        .cast()?;
    // the new window may come to the front, which only the process in front can allow
    let _ = windows::Win32::UI::WindowsAndMessaging::AllowSetForegroundWindow(process_of(HWND(
        window as isize as *mut _,
    )));
    shell.ShellExecute(
        &BSTR::from(program),
        &VARIANT::from(BSTR::from(line)),
        &VARIANT::default(),
        &VARIANT::default(),
        &VARIANT::from(SW_SHOWNORMAL.0),
    )
}

unsafe fn process_of(window: HWND) -> u32 {
    let mut id = 0;
    windows::Win32::UI::WindowsAndMessaging::GetWindowThreadProcessId(window, Some(&mut id));
    id
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_arguments_go_along_and_the_app_never_asks_twice() {
        assert_eq!(command_line(&[], 1000), "--opened-again=1000");
        let args = ["--hidden".into(), r"C:\my clips\".into()];
        assert_eq!(
            command_line(&args, 1000),
            r#"--opened-again=1000 "--hidden" "C:\my clips\\""#
        );
        assert!(opened_just_now(&["--opened-again=1000".into()], 1003));
    }

    #[test]
    fn an_updated_app_asks_for_itself() {
        // the updater hands on what the app before it was started with
        for old in [
            "--opened-again",
            "--opened-again=1000",
            "--opened-again=soon",
        ] {
            assert!(!opened_just_now(&[old.into()], 90_000), "{old}");
            assert_eq!(command_line(&[old.into()], 90_000), "--opened-again=90000");
        }
    }

    #[test]
    fn a_program_started_from_a_terminal_is_not_held() {
        assert!(!is_held());
    }
}
