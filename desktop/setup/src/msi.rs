//! What Windows Installer calls: the three functions of an embedded user interface, and the two actions of the package.
//!
//! The installer runs all of this in a process of its own with the person's own rights. It says what it does; the
//! windows only show it and answer.

use std::panic::catch_unwind;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};
use windows::core::{w, HSTRING, PCWSTR, PWSTR};
use windows::Win32::System::ApplicationInstallationAndServicing::*;
use windows::Win32::UI::WindowsAndMessaging::*;

use crate::pages::{may_be_held, newer, problem, Facts, Job, Page};
use crate::progress::{doing, Progress};
use crate::system;
use crate::window::{Answer, Look, Ui};

const OK: u32 = 0;
const STOPPED_BY_PERSON: u32 = 1602; // ERROR_INSTALL_USEREXIT
/// The parts of the user interface level (msi.h, INSTALLUILEVEL).
const LEVEL: u32 = 0x7;
const LEVEL_NONE: u32 = 2;
const LEVEL_BASIC: u32 = 3;
const HIDE_CANCEL: u32 = 0x20;
const PROGRESS_ONLY: u32 = 0x40;
/// How often an update that nobody watches tries a held file again, 2 seconds apart.
const TRIES: u32 = 10;

struct Session {
    ui: Ui,
    progress: Progress,
    product: String,
    /// Somebody looks at it and can answer. Not so when it was started to run by itself.
    asks: bool,
    /// The app started it for an update and is gone: when that fails, somebody has to say so.
    from_app: bool,
    /// How often it tried again by itself, because another program held a file.
    tries: u32,
    /// The first thing that went wrong.
    wrong: Option<String>,
}

static SESSION: Mutex<Option<Session>> = Mutex::new(None);

fn session() -> MutexGuard<'static, Option<Session>> {
    SESSION.lock().unwrap_or_else(|e| e.into_inner())
}

fn get(install: MSIHANDLE, name: &str) -> String {
    let name = HSTRING::from(name);
    let mut n = 0;
    let mut none = [0u16; 1];
    unsafe {
        MsiGetPropertyW(install, &name, Some(PWSTR(none.as_mut_ptr())), Some(&mut n));
        let mut wide = vec![0u16; n as usize + 1];
        n += 1;
        if MsiGetPropertyW(install, &name, Some(PWSTR(wide.as_mut_ptr())), Some(&mut n)) != OK {
            return String::new();
        }
        String::from_utf16_lossy(&wide[..n as usize])
    }
}

fn set(install: MSIHANDLE, name: &str, value: &str) {
    unsafe { MsiSetPropertyW(install, &HSTRING::from(name), &HSTRING::from(value)) };
}

/// A line in the installer's log (`msiexec /l*v`).
fn log(install: MSIHANDLE, text: &str) {
    unsafe {
        let record = MsiCreateRecord(1);
        MsiRecordSetStringW(record, 0, &HSTRING::from(format!("Rushes: {text}")));
        MsiProcessMessage(install, INSTALLMESSAGE_INFO, record);
        MsiCloseHandle(record);
    }
}

fn is_installed(product: &str) -> bool {
    unsafe { MsiQueryProductStateW(&HSTRING::from(product)) == INSTALLSTATE_DEFAULT }
}

fn product_info(product: &str, what: PCWSTR) -> Option<String> {
    let mut wide = vec![0u16; 1024];
    let mut n = wide.len() as u32;
    let product = HSTRING::from(product);
    let r =
        unsafe { MsiGetProductInfoW(&product, what, Some(PWSTR(wide.as_mut_ptr())), Some(&mut n)) };
    (r == OK && n > 0).then(|| String::from_utf16_lossy(&wide[..n as usize]))
}

/// The number of another version of Rushes that an MSI installed.
fn number_there(upgrade_code: &str, this: &str) -> Option<String> {
    let code = HSTRING::from(upgrade_code);
    (0..32)
        .map_while(|i| {
            let mut guid = [0u16; 39];
            let r = unsafe { MsiEnumRelatedProductsW(&code, None, i, PWSTR(guid.as_mut_ptr())) };
            (r == OK).then(|| String::from_utf16_lossy(&guid[..38]))
        })
        .filter(|p| p != this)
        .find_map(|p| product_info(&p, w!("VersionString")))
}

/// The file a repair copies from: the one that was opened, or the one Rushes was installed from.
fn source(product: &str, opened: &str) -> Option<PathBuf> {
    let opened = PathBuf::from(opened);
    if opened.is_file() && !is_windows_copy(&opened) {
        return Some(opened);
    }
    let folder = product_info(product, w!("LastUsedSource"))?; // n;1;D:\Downloads\
    let folder = folder.splitn(3, ';').nth(2)?.to_string();
    let file = Path::new(&folder).join(product_info(product, w!("PackageName"))?);
    file.is_file().then_some(file)
}

/// Windows keeps a copy of every installed package, and starts that from Settings.
fn is_windows_copy(file: &Path) -> bool {
    let windows = std::env::var_os("WINDIR")
        .map(PathBuf::from)
        .unwrap_or_default();
    let lower = |p: &Path| p.to_string_lossy().to_lowercase();
    lower(file).starts_with(&lower(&windows.join("Installer")))
}

fn start(install: MSIHANDLE, resources: PathBuf, level: &mut u32) -> u32 {
    let has = |name: &str| !get(install, name).is_empty();
    let product = get(install, "ProductCode");
    let number = get(install, "ProductVersion");
    let version = get(install, "RUSHES_VERSION");
    let there = is_installed(&product);
    let basic = *level & LEVEL <= LEVEL_BASIC;
    let removes = get(install, "REMOVE").eq_ignore_ascii_case("ALL");
    let from_app = has("AUTOLAUNCHAPP");
    // `msiexec /x` and `/f`, which our own Repair runs, are basic ones, but somebody is there
    let asks = !from_app
        && *level & (PROGRESS_ONLY | HIDE_CANCEL) == 0
        && (!basic || removes || has("REINSTALL"));

    let before = number_there(&get(install, "UpgradeCode"), &product);
    let from = before.is_some().then(system::version_there).flatten();
    let from = from
        .or_else(system::version_of_setup_program)
        .or(before.clone());
    let job = match from {
        _ if there && removes => Job::Remove,
        _ if there && has("REINSTALL") => Job::Repair,
        _ if there => Job::Choose,
        Some(from) if before.is_some_and(|b| newer(&b, &number)) => Job::GoBack { from },
        Some(from) => Job::Update { from },
        None => Job::Install,
    };
    let opened = get(install, "OriginalDatabase");
    let file = there.then(|| source(&product, &opened)).flatten();
    let folder = Some(get(install, "INSTALLDIR"))
        .filter(|f| !f.is_empty())
        .or_else(|| system::folder().map(|f| f.to_string_lossy().into_owned()))
        .unwrap_or_default();
    let begins = if !asks || job == Job::Repair {
        Page::Working
    } else {
        Page::Start
    };
    log(install, &format!("{job:?}, level {level:#x}, asks {asks}"));
    let facts = Facts {
        job: job.clone(),
        version,
        folder: folder.clone(),
        desktop: true,
        projects: system::projects(),
        data: None,
        remove_data: has("RUSHES_REMOVE_DATA"),
        can_repair: file.is_some(),
    };
    let ui = match Ui::open(begins.clone(), facts, resources, Look::default()) {
        Ok(ui) => ui,
        Err(e) => {
            // Windows Installer goes on with its own windows, because this leaves the level as it was
            log(install, &format!("no window: {e}"));
            return OK;
        }
    };

    if begins == Page::Start {
        if job == Job::Remove {
            ui.count();
        }
        if ui.answer() != Answer::Go {
            ui.close();
            return STOPPED_BY_PERSON;
        }
        let facts = ui.facts();
        match &facts.job {
            Job::Remove => {
                set(install, "REMOVE", "ALL");
                set(
                    install,
                    "RUSHES_REMOVE_DATA",
                    if facts.remove_data { "1" } else { "" },
                );
            }
            Job::Repair => match file.filter(|f| !is_windows_copy(f)) {
                // Only the command line can replace Windows' own copy of the package as well (/fv). Without that a
                // file that has another name than the first one is refused.
                Some(file) if file.as_os_str() == opened.as_str() => {
                    ui.close();
                    repair(&file);
                    return STOPPED_BY_PERSON;
                }
                _ => {
                    set(install, "REINSTALL", "ALL");
                    set(install, "REINSTALLMODE", "amus");
                }
            },
            job => {
                if facts.folder != folder {
                    set(install, "INSTALLDIR", &facts.folder);
                }
                set(
                    install,
                    "RUSHES_DESKTOP",
                    if facts.desktop { "1" } else { "" },
                );
                if matches!(job, Job::GoBack { .. }) {
                    set(install, "RUSHES_GO_BACK", "1");
                }
            }
        }
    }
    *session() = Some(Session {
        ui,
        progress: Progress::default(),
        product,
        asks,
        from_app,
        tries: 0,
        wrong: None,
    });
    *level = LEVEL_NONE;
    OK
}

fn repair(file: &Path) {
    use windows::Win32::UI::Shell::ShellExecuteW;
    let parameters = HSTRING::from(format!("/fvamus \"{}\"", file.display()));
    unsafe {
        ShellExecuteW(
            None,
            w!("open"),
            w!("msiexec.exe"),
            &parameters,
            None,
            SW_SHOWNORMAL,
        )
    };
}

fn text_of(record: MSIHANDLE) -> String {
    let mut n = 0;
    let mut none = [0u16; 1];
    unsafe {
        MsiFormatRecordW(
            MSIHANDLE(0),
            record,
            Some(PWSTR(none.as_mut_ptr())),
            Some(&mut n),
        );
        let mut wide = vec![0u16; n as usize + 1];
        n += 1;
        if MsiFormatRecordW(
            MSIHANDLE(0),
            record,
            Some(PWSTR(wide.as_mut_ptr())),
            Some(&mut n),
        ) != OK
        {
            return String::new();
        }
        String::from_utf16_lossy(&wide[..n as usize])
    }
}

fn field(record: MSIHANDLE, i: u32) -> String {
    let mut wide = [0u16; 256];
    let mut n = wide.len() as u32;
    let r = unsafe { MsiRecordGetStringW(record, i, Some(PWSTR(wide.as_mut_ptr())), Some(&mut n)) };
    if r == OK {
        String::from_utf16_lossy(&wide[..n as usize])
    } else {
        String::new()
    }
}

/// Answer one message. 0 leaves it to Windows Installer.
fn message(kind: u32, record: MSIHANDLE) -> i32 {
    let mut session = session();
    let Some(s) = session.as_mut() else { return 0 };
    let buttons = kind & 0xf;
    let kind = INSTALLMESSAGE((kind & 0xff00_0000) as i32);
    let number = |i| {
        let n = unsafe { MsiRecordGetInteger(record, i) };
        if n == i32::MIN {
            0
        } else {
            n
        } // MSI_NULL_INTEGER
    };
    let go_on = |s: &Session| {
        if s.ui.stopped() && !s.progress.back {
            IDCANCEL.0
        } else {
            IDOK.0
        }
    };
    match kind {
        INSTALLMESSAGE_ACTIONSTART => {
            let name = field(record, 1);
            s.progress.action(&name);
            let note = doing(&name);
            let share = s.progress.share();
            s.ui.progress(share, note);
            go_on(s)
        }
        INSTALLMESSAGE_ACTIONDATA => {
            s.progress.data();
            let share = s.progress.share();
            s.ui.progress(share, None);
            go_on(s)
        }
        INSTALLMESSAGE_PROGRESS => {
            s.progress
                .message([number(1), number(2), number(3), number(4)]);
            let share = s.progress.share();
            let back = s.progress.back.then(|| doing("Rollback")).flatten();
            s.ui.progress(share, back);
            go_on(s)
        }
        INSTALLMESSAGE_ERROR | INSTALLMESSAGE_FATALEXIT | INSTALLMESSAGE_OUTOFDISKSPACE => {
            let code = if kind == INSTALLMESSAGE_OUTOFDISKSPACE {
                1601
            } else {
                number(1)
            };
            let own = text_of(record);
            let own = own.strip_prefix(&format!("Error {code}. ")).unwrap_or(&own);
            let text = problem(code, own);
            // try again, or give up; "ignore" would leave half a program
            let (retry, give_up) = match buttons {
                2 => (true, IDABORT.0),
                5 => (true, IDCANCEL.0),
                _ => (false, IDOK.0),
            };
            if retry && s.asks {
                s.ui.show(Page::Problem(text.clone()));
                loop {
                    match s.ui.answer() {
                        Answer::Retry => return IDRETRY.0,
                        Answer::Stop | Answer::Leave => return give_up,
                        Answer::Go => {}
                    }
                }
            }
            // nobody to ask: a virus scanner lets go of a file by itself
            if retry && may_be_held(code) && s.tries < TRIES && !s.ui.stopped() {
                s.tries += 1;
                std::thread::sleep(Duration::from_secs(2));
                return IDRETRY.0;
            }
            if code != STOPPED_BY_PERSON as i32 {
                s.wrong.get_or_insert(text);
            }
            give_up
        }
        // CloseRushes has ended Rushes by now. A file that something else holds is replaced at the next restart.
        INSTALLMESSAGE_FILESINUSE | INSTALLMESSAGE_RMFILESINUSE => IDIGNORE.0,
        INSTALLMESSAGE_WARNING | INSTALLMESSAGE_USER => match buttons {
            3 | 4 => IDNO.0,
            _ => IDOK.0,
        },
        INSTALLMESSAGE_RESOLVESOURCE => {
            s.wrong.get_or_insert(problem(1706, ""));
            0
        }
        INSTALLMESSAGE_INFO
        | INSTALLMESSAGE_COMMONDATA
        | INSTALLMESSAGE_INITIALIZE
        | INSTALLMESSAGE_TERMINATE
        | INSTALLMESSAGE_SHOWDIALOG
        | INSTALLMESSAGE_INSTALLSTART
        | INSTALLMESSAGE_INSTALLEND => IDOK.0,
        _ => 0,
    }
}

fn end() {
    let Some(s) = session().take() else { return };
    let there = is_installed(&s.product);
    let worked = match s.ui.facts().job {
        Job::Remove => !there,
        Job::Repair => s.wrong.is_none() && !s.ui.stopped(),
        _ => there,
    };
    let page = if worked {
        Page::Done
    } else if s.ui.stopped() {
        Page::Stopped
    } else {
        Page::Failed(s.wrong.unwrap_or_else(|| problem(1603, "")))
    };
    if s.asks || (s.from_app && page != Page::Done) {
        s.ui.show(page);
        while s.ui.answer() != Answer::Leave {}
    }
    s.ui.close();
}

/// # Safety
/// Windows Installer calls it with a handle, a folder and a level that it owns.
#[no_mangle]
pub unsafe extern "system" fn InitializeEmbeddedUI(
    install: MSIHANDLE,
    resources: PCWSTR,
    level: *mut u32,
) -> u32 {
    let folder = PathBuf::from(resources.to_string().unwrap_or_default());
    let Some(level) = level.as_mut() else {
        return OK;
    };
    let mut now = *level;
    match catch_unwind(move || (start(install, folder, &mut now), now)) {
        Ok((result, after)) => {
            *level = after;
            result
        }
        Err(_) => OK, // with Windows Installer's own windows
    }
}

/// # Safety
/// Windows Installer calls it with a record that it owns.
#[no_mangle]
pub unsafe extern "system" fn EmbeddedUIHandler(kind: u32, record: MSIHANDLE) -> i32 {
    catch_unwind(move || message(kind, record)).unwrap_or(0)
}

#[no_mangle]
pub extern "system" fn ShutdownEmbeddedUI() -> u32 {
    let _ = catch_unwind(end);
    OK
}

/// End a Rushes that is open, before its files change, and wait until nothing holds them. The person was asked when there
/// was one to ask.
#[no_mangle]
pub extern "system" fn CloseRushes(install: MSIHANDLE) -> u32 {
    let _ = catch_unwind(move || {
        let by = Instant::now() + Duration::from_secs(20);
        for name in ["INSTALLDIR", "RUSHES_FOLDER", "RUSHES_SETUP_FOLDER"] {
            let folder = get(install, name);
            if !folder.is_empty() {
                let folder = Path::new(&folder);
                system::close(folder);
                for file in system::wait_for_files(folder, by) {
                    log(install, &format!("still held: {}", file.display()));
                }
            }
        }
    });
    OK
}

/// After Rushes is gone: what no table of the package knows about.
#[no_mangle]
pub extern "system" fn AfterRemove(install: MSIHANDLE) -> u32 {
    let _ = catch_unwind(move || {
        system::forget_start_at_login();
        if get(install, "RUSHES_REMOVE_DATA") == "1" {
            system::remove_saved();
        }
    });
    OK
}
