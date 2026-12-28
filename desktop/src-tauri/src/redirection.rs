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

/// Says that the desktop opened the app, so it never asks twice.
const OPENED_AGAIN: &str = "--opened-again";

/// Whether the desktop opens the app instead: this process then has nothing left to do.
pub fn handed_over() -> bool {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.iter().any(|a| a == OPENED_AGAIN) || !is_held() {
        return false;
    }
    let Ok(program) = std::env::current_exe() else {
        return false;
    };
    open_from_desktop(&program.to_string_lossy(), &command_line(&args)).is_ok()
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
fn command_line(args: &[String]) -> String {
    let mut line = OPENED_AGAIN.to_owned();
    for arg in args {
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
        assert_eq!(command_line(&[]), "--opened-again");
        let args = ["--hidden".into(), r"C:\my clips\".into()];
        assert_eq!(
            command_line(&args),
            r#"--opened-again "--hidden" "C:\my clips\\""#
        );
    }

    #[test]
    fn a_program_started_from_a_terminal_is_not_held() {
        assert!(!is_held());
    }
}
