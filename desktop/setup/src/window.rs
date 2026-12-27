//! The one window of the installer. It runs in a thread of its own, because Windows Installer's calls block.
//!
//! Every button, text, checkbox and the bar is a real control of Windows with its text in it: the keyboard, screen
//! readers and automation know them as such. Only their picture is ours.

use std::cell::{Cell, RefCell};
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::Duration;
use windows::core::{w, Error, Interface, Result, BOOL, BSTR, HSTRING, PCSTR, PCWSTR};
use windows::Win32::Foundation::*;
use windows::Win32::Graphics::Dwm::*;
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::System::Com::*;
use windows::Win32::System::LibraryLoader::*;
use windows::Win32::UI::Accessibility::*;
use windows::Win32::UI::Controls::*;
use windows::Win32::UI::HiDpi::*;
use windows::Win32::UI::Input::KeyboardAndMouse::*;
use windows::Win32::UI::Shell::*;
use windows::Win32::UI::WindowsAndMessaging::*;

use crate::canvas::{colorref, Box4, Canvas, Colours, BODY, BUTTON, SMALL, TITLE};
use crate::pages::{view, Act, Check, Facts, Job, Page, View};
use crate::system;

const LICENCE: &str = include_str!("../../../LICENSE");
pub const CLASS: PCWSTR = w!("RushesSetup");

/// What the person decided, for the thread that waits.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Answer {
    Go,
    Retry,
    Stop,
    Leave,
}

struct Shared {
    page: Mutex<Page>,
    facts: Mutex<Facts>,
    note: Mutex<String>,
    /// 0 to 1000.
    share: AtomicU32,
    stop: AtomicBool,
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

/// The window, from the outside.
pub struct Ui {
    shared: Arc<Shared>,
    answers: Receiver<Answer>,
    window: isize,
    thread: Option<JoinHandle<()>>,
}

const SHOW: u32 = WM_APP + 1;
const MOVE: u32 = WM_APP + 2;
const END: u32 = WM_APP + 3;
const PRESS: u32 = WM_APP + 4;

/// How the window opens. The tests ask for a scaling and for high contrast; people get what their Windows says.
#[derive(Clone, Copy, Debug, Default)]
pub struct Look {
    pub scale: Option<f32>,
    pub high_contrast: bool,
}

impl Ui {
    /// Open the window on `page`. An error means that it is not on the screen.
    pub fn open(page: Page, facts: Facts, resources: PathBuf, look: Look) -> Result<Ui> {
        let shared = Arc::new(Shared {
            page: Mutex::new(page),
            facts: Mutex::new(facts),
            note: Mutex::new(String::new()),
            share: AtomicU32::new(0),
            stop: AtomicBool::new(false),
        });
        let (answer, answers) = channel();
        let (opened, open) = channel();
        let theirs = shared.clone();
        let thread = std::thread::spawn(move || unsafe {
            run(theirs, answer, &resources, look, &opened);
        });
        let window = open.recv().map_err(|_| Error::from(E_FAIL))??;
        Ok(Ui {
            shared,
            answers,
            window,
            thread: Some(thread),
        })
    }

    pub fn window(&self) -> HWND {
        HWND(self.window as *mut _)
    }

    fn tell(&self, message: u32) {
        let _ = unsafe { PostMessageW(Some(self.window()), message, WPARAM(0), LPARAM(0)) };
    }

    pub fn show(&self, page: Page) {
        *lock(&self.shared.page) = page;
        self.tell(SHOW);
    }

    pub fn progress(&self, share: f64, note: Option<&str>) {
        self.shared
            .share
            .store((share * 1000.0) as u32, Ordering::SeqCst);
        if let Some(note) = note {
            *lock(&self.shared.note) = note.into();
        }
        self.tell(MOVE);
    }

    /// Wait for a button. A window that is gone means that the person left.
    pub fn answer(&self) -> Answer {
        self.answers.recv().unwrap_or(Answer::Leave)
    }

    pub fn answer_within(&self, time: Duration) -> Option<Answer> {
        match self.answers.recv_timeout(time) {
            Ok(a) => Some(a),
            Err(RecvTimeoutError::Timeout) => None,
            Err(RecvTimeoutError::Disconnected) => Some(Answer::Leave),
        }
    }

    pub fn facts(&self) -> Facts {
        lock(&self.shared.facts).clone()
    }

    /// Cancel was pressed while it worked.
    pub fn stopped(&self) -> bool {
        self.shared.stop.load(Ordering::SeqCst)
    }

    /// Count how much Rushes has saved; thousands of files take a moment.
    pub fn count(&self) {
        count(&self.shared, self.window);
    }

    pub fn close(mut self) {
        self.tell(END);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

fn count(shared: &Arc<Shared>, window: isize) {
    let shared = shared.clone();
    std::thread::spawn(move || {
        let bytes = system::saved().iter().map(|f| system::size_of(f)).sum();
        lock(&shared.facts).data = Some(bytes);
        if *lock(&shared.page) == Page::Start {
            let _ =
                unsafe { PostMessageW(Some(HWND(window as *mut _)), SHOW, WPARAM(0), LPARAM(0)) };
        }
    });
}

// --------------------------------------------------------------------------------------------------- inside the window

const WIDTH: f32 = 600.0;
const HEIGHT: f32 = 392.0;
const EDGE: f32 = 40.0;
const STRIP: Box4 = Box4(0.0, 238.0, WIDTH, 38.0);
/// Room around a button for the line that shows where the keyboard is.
const RING: f32 = 4.0;

/// The strip is a timeline with clips, and the bar at the same time. Their widths, and a colour for a few of them.
const CLIPS: [f32; 14] = [
    28.0, 66.0, 34.0, 88.0, 22.0, 52.0, 40.0, 74.0, 18.0, 58.0, 30.0, 46.0, 24.0, 60.0,
];
const GAP: f32 = 3.0;
/// The windows crate has no name for it: an & in a text is an &.
const SS_NOPREFIX: u32 = 0x80;

#[derive(Clone, Copy, PartialEq, Eq)]
#[repr(u16)]
enum Id {
    Main = 101,
    Other,
    Side,
    Folder,
    Check,
    Title,
    Text,
    Where,
    Note,
    Licence,
    Bar,
}

const ALL: [Id; 11] = [
    // the order of the Tab key
    Id::Main,
    Id::Other,
    Id::Folder,
    Id::Check,
    Id::Side,
    Id::Licence,
    Id::Title,
    Id::Text,
    Id::Where,
    Id::Note,
    Id::Bar,
];

struct Inside {
    window: HWND,
    shared: Arc<Shared>,
    answer: Sender<Answer>,
    canvas: Canvas,
    look: Look,
    colours: Cell<Colours>,
    scale: Cell<f32>,
    view: RefCell<View>,
    hot: Cell<HWND>,
    /// What the strip shows; it slides to where it is.
    shown: Cell<f32>,
    ground: Cell<HBRUSH>,
    small: Cell<HFONT>,
}

thread_local! {
    static INSIDE: RefCell<Option<Rc<Inside>>> = const { RefCell::new(None) };
}

fn inside() -> Option<Rc<Inside>> {
    INSIDE.with(|i| i.try_borrow().ok().and_then(|i| i.clone()))
}

unsafe fn module() -> HINSTANCE {
    let mut m = HMODULE::default();
    let _ = GetModuleHandleExW(
        GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
        PCWSTR(module as *const () as *const u16),
        &mut m,
    );
    m.into()
}

unsafe fn run(
    shared: Arc<Shared>,
    answer: Sender<Answer>,
    resources: &Path,
    look: Look,
    opened: &Sender<Result<isize>>,
) {
    // this thread's windows only; msiexec's own stay as they are
    SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
    match build(shared, answer, resources, look) {
        Err(e) => drop(opened.send(Err(e))),
        Ok(me) => {
            let window = me.window;
            let _ = opened.send(Ok(window.0 as isize));
            drop(me);
            let mut m = MSG::default();
            while GetMessageW(&mut m, None, 0, 0).as_bool() {
                if !key(&m) && !IsDialogMessageW(window, &m).as_bool() {
                    let _ = TranslateMessage(&m);
                    DispatchMessageW(&m);
                }
            }
            INSIDE.with(|i| *i.borrow_mut() = None); // closes the channel: nobody waits for a window that is gone
        }
    }
    CoUninitialize();
}

/// Enter presses the button that has the keyboard, else the main one.
unsafe fn key(m: &MSG) -> bool {
    if m.message != WM_KEYDOWN || m.wParam.0 != VK_RETURN.0 as usize {
        return false;
    }
    let Some(me) = inside() else { return false };
    let at = GetFocus();
    let id = GetDlgCtrlID(at) as u16;
    let button = [Id::Main, Id::Other, Id::Side, Id::Folder]
        .iter()
        .any(|i| *i as u16 == id);
    let press = if button { at } else { me.control(Id::Main) };
    SendMessageW(press, BM_CLICK, None, None);
    true
}

unsafe fn build(
    shared: Arc<Shared>,
    answer: Sender<Answer>,
    resources: &Path,
    look: Look,
) -> Result<Rc<Inside>> {
    let canvas = Canvas::new(resources)?;
    let _ = InitCommonControlsEx(&INITCOMMONCONTROLSEX {
        dwSize: std::mem::size_of::<INITCOMMONCONTROLSEX>() as u32,
        dwICC: ICC_PROGRESS_CLASS | ICC_STANDARD_CLASSES,
    });
    let icon = system::wide(&resources.join("Rushes.ico"));
    let icon = |size| {
        LoadImageW(
            None,
            PCWSTR(icon.as_ptr()),
            IMAGE_ICON,
            size,
            size,
            LR_LOADFROMFILE,
        )
        .map(|h| HICON(h.0))
        .unwrap_or_default()
    };
    let class = WNDCLASSEXW {
        cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
        lpfnWndProc: Some(on_window),
        hInstance: module(),
        hIcon: icon(64),
        hIconSm: icon(GetSystemMetrics(SM_CXSMICON)),
        hCursor: LoadCursorW(None, IDC_ARROW)?,
        lpszClassName: CLASS,
        ..Default::default()
    };
    RegisterClassExW(&class); // a second window of the same process finds the class there
    let style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_CLIPCHILDREN;
    let window = CreateWindowExW(
        WS_EX_CONTROLPARENT,
        CLASS,
        w!("Rushes"),
        style,
        CW_USEDEFAULT,
        CW_USEDEFAULT,
        100,
        100,
        None,
        None,
        Some(module()),
        None,
    )?;
    let me = Rc::new(Inside {
        window,
        shared,
        answer,
        canvas,
        look,
        colours: Cell::new(Colours::now()),
        scale: Cell::new(1.0),
        view: RefCell::default(),
        hot: Cell::default(),
        shown: Cell::new(0.0),
        ground: Cell::default(),
        small: Cell::default(),
    });
    INSIDE.with(|i| *i.borrow_mut() = Some(me.clone()));
    for id in ALL {
        me.make(id)?;
    }
    me.scale
        .set(look.scale.unwrap_or(GetDpiForWindow(window) as f32 / 96.0));
    me.dress();
    // in the middle of the screen the mouse is on
    let mut at = POINT::default();
    let _ = GetCursorPos(&mut at);
    let mut screen = MONITORINFO {
        cbSize: std::mem::size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    let _ = GetMonitorInfoW(MonitorFromPoint(at, MONITOR_DEFAULTTOPRIMARY), &mut screen);
    let (r, (w, h)) = (screen.rcWork, me.outer());
    let (x, y) = ((r.left + r.right - w) / 2, (r.top + r.bottom - h) / 2);
    let _ = SetWindowPos(
        window,
        None,
        x.max(r.left),
        y.max(r.top),
        w,
        h,
        SWP_NOZORDER | SWP_NOACTIVATE,
    );
    if look.scale.is_none() {
        me.fit(GetDpiForWindow(window)); // it may have moved to another screen
        let (w, h) = me.outer();
        let _ = SetWindowPos(
            window,
            None,
            0,
            0,
            w,
            h,
            SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOMOVE,
        );
    }
    me.change();
    SendMessageW(
        window,
        WM_CHANGEUISTATE,
        Some(WPARAM(UIS_INITIALIZE as usize)),
        None,
    );
    let _ = ShowWindow(window, SW_SHOWNORMAL);
    let _ = SetForegroundWindow(window);
    let _ = SetFocus(Some(me.control(Id::Main)));
    Ok(me)
}

impl Inside {
    unsafe fn control(&self, id: Id) -> HWND {
        GetDlgItem(Some(self.window), id as i32).unwrap_or_default()
    }

    unsafe fn make(&self, id: Id) -> Result<()> {
        let (class, style) = match id {
            Id::Main | Id::Other | Id::Side | Id::Folder => {
                (w!("BUTTON"), WS_TABSTOP.0 | BS_PUSHBUTTON as u32)
            }
            Id::Check => (w!("BUTTON"), WS_TABSTOP.0 | BS_AUTOCHECKBOX as u32),
            Id::Title | Id::Text | Id::Where | Id::Note => (w!("STATIC"), SS_NOPREFIX),
            Id::Bar => (PROGRESS_CLASSW, 0),
            Id::Licence => (
                w!("EDIT"),
                WS_TABSTOP.0 | WS_VSCROLL.0 | (ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL) as u32,
            ),
        };
        let name = if id == Id::Licence {
            HSTRING::from(licence())
        } else {
            HSTRING::new()
        };
        let h = CreateWindowExW(
            WINDOW_EX_STYLE(0),
            class,
            &name,
            WS_CHILD | WINDOW_STYLE(style),
            0,
            0,
            10,
            10,
            Some(self.window),
            Some(HMENU(id as usize as *mut _)),
            Some(module()),
            None,
        )?;
        match id {
            Id::Licence => {
                let _ = SetWindowTheme(h, w!("DarkMode_Explorer"), None); // a dark scroll bar
            }
            Id::Bar => {
                // the control gives itself a frame while it is made
                let frame = GetWindowLongPtrW(h, GWL_EXSTYLE) & !(WS_EX_STATICEDGE.0 as isize);
                SetWindowLongPtrW(h, GWL_EXSTYLE, frame);
                let _ = SetWindowPos(
                    h,
                    None,
                    0,
                    0,
                    0,
                    0,
                    SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
                );
                SendMessageW(h, PBM_SETRANGE32, Some(WPARAM(0)), Some(LPARAM(1000)));
                let _ = SetWindowSubclass(h, Some(on_control), 1, 0);
            }
            _ => {
                let _ = SetWindowSubclass(h, Some(on_control), 1, 0);
            }
        }
        Ok(())
    }

    fn px(&self, v: f32) -> i32 {
        (v * self.scale.get()).round() as i32
    }

    /// The window with its frame, for the page's size.
    unsafe fn outer(&self) -> (i32, i32) {
        let mut r = RECT {
            left: 0,
            top: 0,
            right: self.px(WIDTH),
            bottom: self.px(HEIGHT),
        };
        let style = WINDOW_STYLE(GetWindowLongPtrW(self.window, GWL_STYLE) as u32);
        let dpi = GetDpiForWindow(self.window);
        let _ = AdjustWindowRectExForDpi(&mut r, style, false, WS_EX_CONTROLPARENT, dpi);
        (r.right - r.left, r.bottom - r.top)
    }

    /// Take the scaling of the screen, or less when the window would not fit: nobody could reach its buttons.
    unsafe fn fit(&self, dpi: u32) {
        self.scale.set(dpi as f32 / 96.0);
        let mut screen = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        let on = MonitorFromWindow(self.window, MONITOR_DEFAULTTONEAREST);
        if GetMonitorInfoW(on, &mut screen).as_bool() {
            let (r, (w, h)) = (screen.rcWork, self.outer());
            let share =
                ((r.right - r.left) as f32 / w as f32).min((r.bottom - r.top) as f32 / h as f32);
            self.scale.set(self.scale.get() * share.clamp(0.4, 1.0));
        }
        self.dress();
    }

    /// Everything that depends on the scaling and on Windows' colours.
    unsafe fn dress(&self) {
        let c = if self.look.high_contrast {
            Colours::of_windows()
        } else {
            Colours::now()
        };
        self.colours.set(c);
        let _ = DeleteObject(
            self.ground
                .replace(CreateSolidBrush(colorref(c.surface)))
                .into(),
        );
        let font = CreateFontW(
            -self.px(13.0),
            0,
            0,
            0,
            400,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            OUT_DEFAULT_PRECIS,
            CLIP_DEFAULT_PRECIS,
            CLEARTYPE_QUALITY,
            0,
            w!("Segoe UI"),
        );
        SendMessageW(
            self.control(Id::Licence),
            WM_SETFONT,
            Some(WPARAM(font.0 as usize)),
            Some(LPARAM(1)),
        );
        let _ = DeleteObject(self.small.replace(font).into());
        if !c.high_contrast {
            // each is ignored by a Windows that does not know it
            let dark = BOOL::from(true);
            let caption = colorref(c.ground);
            let set = |what, value: *const std::ffi::c_void| {
                let _ = DwmSetWindowAttribute(self.window, what, value, 4);
            };
            set(DWMWA_USE_IMMERSIVE_DARK_MODE, (&dark as *const BOOL).cast());
            set(DWMWA_CAPTION_COLOR, (&caption as *const COLORREF).cast());
        }
    }

    /// Put the page on the window.
    unsafe fn change(&self) {
        let page = lock(&self.shared.page).clone();
        let facts = lock(&self.shared.facts).clone();
        let v = view(&page, &facts);
        let before = self.view.replace(v.clone());
        let new_page = before.title != v.title || before.main != v.main;
        if page != Page::Working {
            self.shown.set(0.0);
        }

        self.set(Id::Main, v.main.map(|b| b.0));
        self.set(Id::Other, v.other.map(|b| b.0));
        self.set(Id::Side, v.side.map(|b| b.0));
        self.set(Id::Folder, v.folder.as_ref().map(|_| "Change"));
        self.set(Id::Check, v.check.as_ref().map(|c| c.0.as_str()));
        self.set(Id::Title, Some(&v.title));
        self.set(Id::Text, Some(v.text.as_str()).filter(|t| !t.is_empty()));
        self.set(Id::Where, v.folder.as_deref());
        self.set(Id::Note, Some(v.note.as_str()).filter(|t| !t.is_empty()));
        let _ = ShowWindow(
            self.control(Id::Licence),
            if v.licence { SW_SHOW } else { SW_HIDE },
        );
        self.set(Id::Bar, v.bar.then_some("How far it is"));
        if let Some((_, what)) = &v.check {
            let on = match what {
                Check::Desktop => facts.desktop,
                Check::RemoveData => facts.remove_data,
            };
            SendMessageW(
                self.control(Id::Check),
                BM_SETCHECK,
                Some(WPARAM(on as usize)),
                None,
            );
        }
        for id in [Id::Main, Id::Other] {
            let _ = EnableWindow(self.control(id), true);
        }
        self.place(&v);
        let _ = SetWindowTextW(
            self.window,
            &HSTRING::from(if v.bar { v.title.as_str() } else { "Rushes" }),
        );
        let _ = InvalidateRect(Some(self.window), None, false);
        if new_page {
            let first = if v.licence {
                Id::Licence
            } else if v.main.is_some() {
                Id::Main
            } else {
                Id::Other
            };
            let _ = SetFocus(Some(self.control(first)));
            if first == Id::Licence {
                SendMessageW(
                    self.control(first),
                    EM_SETSEL,
                    Some(WPARAM(0)),
                    Some(LPARAM(0)),
                );
            }
            announce(
                self.control(Id::Title),
                &format!("{}. {} {}", v.title, v.text, v.note),
            );
        }
        if v.bar {
            SetTimer(Some(self.window), 1, 16, None);
        }
    }

    unsafe fn set(&self, id: Id, text: Option<&str>) {
        let h = self.control(id);
        if let Some(text) = text {
            if text_of(h) != text {
                let _ = SetWindowTextW(h, &HSTRING::from(text));
            }
            let _ = InvalidateRect(Some(h), None, false);
        }
        let _ = ShowWindow(h, if text.is_some() { SW_SHOWNA } else { SW_HIDE });
    }

    unsafe fn place(&self, v: &View) {
        let at = |id: Id, b: Box4| {
            let _ = SetWindowPos(
                self.control(id),
                None,
                self.px(b.0),
                self.px(b.1),
                self.px(b.0 + b.2) - self.px(b.0),
                self.px(b.1 + b.3) - self.px(b.1),
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
        };
        let wide = WIDTH - 2.0 * EDGE;
        at(Id::Title, Box4(EDGE, 92.0, wide, 36.0));
        at(Id::Where, Box4(EDGE, 172.0, wide - 100.0, 38.0));
        at(Id::Licence, Box4(EDGE, 136.0, wide, 176.0));
        let (side, top) = (self.px(14.0), self.px(12.0));
        let inner = RECT {
            left: side,
            top,
            right: self.px(wide)
                - side
                - GetSystemMetricsForDpi(SM_CXVSCROLL, GetDpiForWindow(self.window)),
            bottom: self.px(176.0) - top,
        };
        SendMessageW(
            self.control(Id::Licence),
            EM_SETRECT,
            None,
            Some(LPARAM(&inner as *const RECT as isize)),
        );
        at(Id::Bar, STRIP);
        at(Id::Note, Box4(EDGE, 292.0, wide, 20.0));
        // The checkbox follows the text, however many lines that takes.
        let lines = self.canvas.lines(&v.text, wide, BODY).min(4) as f32;
        at(Id::Text, Box4(EDGE, 134.0, wide, lines * BODY.1 + 2.0));
        let check = if v.folder.is_some() {
            222.0
        } else {
            134.0 + lines * BODY.1 + 12.0
        };
        let button = |id: Id, label: &str| {
            let w = (self.canvas.width(label, BUTTON) + 36.0).max(if id == Id::Main {
                112.0
            } else {
                88.0
            });
            w + if matches!(id, Id::Check) {
                0.0
            } else {
                2.0 * RING
            }
        };
        let height = 36.0 + 2.0 * RING;
        let top = HEIGHT - 28.0 - 36.0 - RING;
        let mut right = WIDTH - EDGE + RING;
        for (id, b) in [(Id::Main, v.main), (Id::Other, v.other)] {
            if let Some((label, _)) = b {
                let w = button(id, label);
                at(id, Box4(right - w, top, w, height));
                right -= w;
            }
        }
        if let Some((label, _)) = v.side {
            at(
                Id::Side,
                Box4(EDGE - RING, top, button(Id::Side, label), height),
            );
        }
        if v.folder.is_some() {
            let w = button(Id::Folder, "Change");
            at(
                Id::Folder,
                Box4(WIDTH - EDGE + RING - w, 172.0 + 1.0 - RING, w, height),
            );
        }
        if let Some((label, _)) = &v.check {
            let w = (self.canvas.width(label, SMALL) + 28.0 + 3.0 * RING).min(wide + RING);
            at(Id::Check, Box4(EDGE - RING, check, w, 28.0));
        }
    }

    // ------------------------------------------------------------------------------------------------------- buttons

    unsafe fn press(&self, act: Act) {
        let go = |page: Page| {
            *lock(&self.shared.page) = page;
            self.change();
        };
        let job = |job: Job| lock(&self.shared.facts).job = job;
        match act {
            Act::Go | Act::ChooseRepair => {
                if act == Act::ChooseRepair {
                    job(Job::Repair);
                }
                let folder = PathBuf::from(lock(&self.shared.facts).folder.clone());
                // where it is now counts, not only where it goes
                let open = system::is_running(&folder)
                    || system::folder().is_some_and(|f| system::is_running(&f));
                if open {
                    go(Page::Running);
                } else {
                    go(Page::Working);
                    let _ = self.answer.send(Answer::Go);
                }
            }
            Act::CloseRushes => {
                go(Page::Working);
                let _ = self.answer.send(Answer::Go); // the installer closes it (msi.rs, CloseRushes)
            }
            Act::ChooseRemove => {
                job(Job::Remove);
                go(Page::Start);
                count(&self.shared, self.window.0 as isize);
            }
            Act::Options => go(Page::Options),
            Act::Licence => go(Page::Licence),
            Act::Back => go(Page::Start),
            Act::Folder => {
                if let Some(folder) = self.pick() {
                    lock(&self.shared.facts).folder = folder;
                    self.change();
                }
            }
            Act::Stop => {
                self.shared.stop.store(true, Ordering::SeqCst);
                let _ = self.answer.send(Answer::Stop);
                let _ = EnableWindow(self.control(Id::Other), false);
                self.set(Id::Note, Some("Stopping, and putting everything back"));
            }
            Act::Retry => {
                go(Page::Working);
                let _ = self.answer.send(Answer::Retry);
            }
            Act::Download => {
                system::open(system::DOWNLOADS);
                self.leave();
            }
            Act::OpenRushes => {
                if let Some(folder) = system::folder() {
                    system::open(&folder.join(system::PROGRAM).to_string_lossy());
                }
                self.leave();
            }
            Act::Leave => self.leave(),
        }
    }

    unsafe fn leave(&self) {
        let _ = self.answer.send(Answer::Leave);
        let _ = DestroyWindow(self.window);
    }

    /// The close button of the window and Escape.
    unsafe fn way_out(&self, escape: bool) {
        let page = lock(&self.shared.page).clone();
        match page {
            Page::Working | Page::Problem(_) => {
                if IsWindowEnabled(self.control(Id::Other)).as_bool() {
                    self.press(Act::Stop);
                }
            }
            Page::Options if escape => self.press(Act::Back),
            Page::Licence if escape => self.press(Act::Options),
            _ => self.leave(),
        }
    }

    unsafe fn pick(&self) -> Option<String> {
        let dialog: IFileOpenDialog =
            CoCreateInstance(&FileOpenDialog, None, CLSCTX_INPROC_SERVER).ok()?;
        dialog
            .SetOptions(FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM)
            .ok()?;
        let _ = dialog.SetTitle(w!("Where to install Rushes"));
        dialog.Show(Some(self.window)).ok()?;
        let name = dialog
            .GetResult()
            .ok()?
            .GetDisplayName(SIGDN_FILESYSPATH)
            .ok()?;
        let chosen = PathBuf::from(name.to_string().unwrap_or_default());
        CoTaskMemFree(Some(name.0 as *const _));
        // a folder of its own, so removing Rushes never touches somebody else's files
        let own = chosen
            .file_name()
            .is_some_and(|n| n.eq_ignore_ascii_case("Rushes"));
        let folder = if own { chosen } else { chosen.join("Rushes") };
        if system::can_write(&folder) {
            return Some(folder.to_string_lossy().into_owned());
        }
        let text = format!(
            "You cannot write to {} without an administrator. Choose another folder.",
            folder.display()
        );
        MessageBoxW(
            Some(self.window),
            &HSTRING::from(text),
            w!("Rushes"),
            MB_OK | MB_ICONINFORMATION,
        );
        None
    }

    // ------------------------------------------------------------------------------------------------------- drawing

    unsafe fn paint_window(&self) {
        let c = self.colours.get();
        let v = self.view.borrow().clone();
        self.paint(self.window, c.ground, |p| {
            // the r starts at the left edge: its canvas has clear space around it
            const MARK: f32 = 54.0;
            p.mark(EDGE - 80.4 / 512.0 * MARK, 26.0, MARK, c.ink);
            if !v.bar && !v.licence && v.folder.is_none() {
                self.strip(p, 0.0, STRIP.1);
            }
        });
    }

    unsafe fn paint(&self, h: HWND, ground: u32, draw: impl FnOnce(&Canvas)) {
        let mut ps = PAINTSTRUCT::default();
        let dc = BeginPaint(h, &mut ps);
        let mut r = RECT::default();
        let _ = GetClientRect(h, &mut r);
        self.canvas
            .paint(dc, (r.right, r.bottom), self.scale.get(), ground, draw);
        let _ = EndPaint(h, &ps);
    }

    /// The timeline. `share` of it is filled; when nothing is going a few clips say what Rushes does: one kept (full,
    /// in the text colour), one cut out (dim, half as high), one the person picked (a green outline).
    fn strip(&self, p: &Canvas, share: f32, top: f32) {
        let c = self.colours.get();
        let (page, job) = (
            lock(&self.shared.page).clone(),
            lock(&self.shared.facts).job.clone(),
        );
        let working = page == Page::Working;
        let fill = if job == Job::Remove { c.gone } else { c.kept };
        let end = share * WIDTH;
        let mut x = -10.0;
        for (i, w) in CLIPS.iter().cycle().enumerate() {
            if x > WIDTH {
                break;
            }
            let clip = Box4(x, top, *w, STRIP.3);
            if c.high_contrast {
                p.outline(clip, 4.0, c.line, 1.0);
            } else {
                p.fill(clip, 4.0, c.surface, 1.0);
                p.outline(clip, 4.0, c.line, 1.0);
            }
            if working {
                let part = (end - x).clamp(0.0, *w);
                if part > 1.0 {
                    p.fill(
                        Box4(x, top, part, STRIP.3),
                        4.0f32.min(part / 2.0),
                        fill,
                        1.0,
                    );
                }
            } else {
                let accent = match (&page, i) {
                    (Page::Done, _) if job != Job::Remove => Some((c.kept, clip)),
                    (Page::Start, 10) => {
                        let half = STRIP.3 / 2.0;
                        Some((c.gone, Box4(x, top + half, *w, half)))
                    }
                    (Page::Start, _) if job == Job::Remove => None,
                    (Page::Start, 3) => Some((c.kept, clip)),
                    _ => None,
                };
                if let Some((colour, part)) = accent {
                    p.fill(part, 4.0, colour, 1.0);
                }
                if page == Page::Start && job != Job::Remove && i == 6 {
                    p.outline(clip, 4.0, c.you, 2.0);
                }
            }
            x += w + GAP;
        }
        if working && end > 0.0 {
            // the playhead
            p.fill(Box4(end - 1.0, top, 2.0, STRIP.3), 0.0, c.ink, 1.0);
        }
    }

    unsafe fn paint_control(&self, h: HWND, id: Id) {
        let c = self.colours.get();
        let mut r = RECT::default();
        let _ = GetClientRect(h, &mut r);
        let s = self.scale.get();
        let all = Box4(0.0, 0.0, r.right as f32 / s, r.bottom as f32 / s);
        let text = text_of(h);
        let ui = SendMessageW(h, WM_QUERYUISTATE, None, None).0 as u32;
        let focus = GetFocus() == h && ui & UISF_HIDEFOCUS == 0;
        let hot = self.hot.get() == h;
        let state = |what: u32| SendMessageW(h, BM_GETSTATE, None, None).0 as u32 & what != 0;
        let on = IsWindowEnabled(h).as_bool();
        self.paint(h, c.ground, |p| match id {
            Id::Title => p.line(&text, all, TITLE, c.ink, false),
            Id::Text => p.text(&text, all, BODY, c.muted),
            Id::Note => p.line(&text, all, SMALL, c.muted, false),
            Id::Where => {
                p.fill(all, 10.0, c.surface, 1.0);
                p.outline(all, 10.0, c.line, 1.0);
                p.line(
                    &text,
                    Box4(12.0, 0.0, all.2 - 24.0, all.3),
                    SMALL,
                    c.ink,
                    false,
                );
            }
            Id::Bar => self.strip(p, self.shown.get(), 0.0),
            Id::Check => {
                let edge = Box4(RING, (all.3 - 18.0) / 2.0, 18.0, 18.0);
                if state(BST_CHECKED.0) {
                    p.fill(edge, 5.0, c.main, 1.0);
                    p.tick(edge, c.on_main, 2.0);
                } else {
                    p.fill(edge, 5.0, c.surface, 1.0);
                    p.outline(edge, 5.0, if hot { c.ink } else { c.muted }, 1.0);
                }
                let label = Box4(RING + 28.0, 0.0, all.2 - RING - 28.0, all.3);
                p.line(&text, label, SMALL, c.ink, false);
                if focus {
                    p.outline(edge.inset(-RING), 8.0, c.ink, 2.0);
                }
            }
            _ => {
                let pill = all.inset(RING);
                let down = state(BST_PUSHED);
                let words = if id == Id::Main {
                    p.fill(
                        pill,
                        10.0,
                        c.main,
                        if down {
                            0.78
                        } else if hot {
                            0.9
                        } else {
                            1.0
                        },
                    );
                    c.on_main
                } else {
                    let (back, share) = if hot || down {
                        (c.line, if down { 0.6 } else { 1.0 })
                    } else {
                        (c.surface, 1.0)
                    };
                    if !c.high_contrast {
                        p.fill(pill, 10.0, back, share);
                    }
                    p.outline(
                        pill,
                        10.0,
                        if hot && c.high_contrast {
                            c.main
                        } else {
                            c.line
                        },
                        1.0,
                    );
                    if on {
                        c.ink
                    } else {
                        c.muted
                    }
                };
                p.line(&text, pill, BUTTON, words, true);
                if focus {
                    p.outline(all, 13.0, if c.high_contrast { c.main } else { c.ink }, 2.0);
                }
            }
        });
    }
}

/// The licence for a text field: without the empty first line, its left margin and the spaces that put its title in the
/// middle, which only works in a font where every letter is as wide.
fn licence() -> String {
    let lines = LICENCE.trim_start().lines().map(|line| {
        let text = line.trim_start();
        if line.len() - text.len() > 12 {
            text
        } else {
            line.strip_prefix("   ").unwrap_or(line)
        }
    });
    lines.collect::<Vec<_>>().join("\r\n") // lines() takes the \r of a checkout on Windows as well
}

unsafe fn text_of(h: HWND) -> String {
    let mut wide = vec![0u16; GetWindowTextLengthW(h) as usize + 1];
    let n = GetWindowTextW(h, &mut wide);
    String::from_utf16_lossy(&wide[..n as usize])
}

/// Have a screen reader say what changed. The function came with Windows 10 1709; without it nothing is said twice.
unsafe fn announce(h: HWND, text: &str) {
    type Raise = unsafe extern "system" fn(
        *mut std::ffi::c_void,
        i32,
        i32,
        *mut std::ffi::c_void,
        *mut std::ffi::c_void,
    ) -> i32;
    let Ok(uia) = LoadLibraryExW(
        w!("UIAutomationCore.dll"),
        None,
        LOAD_LIBRARY_SEARCH_SYSTEM32,
    ) else {
        return;
    };
    let (Some(raise), Ok(host)) = (
        GetProcAddress(uia, PCSTR(c"UiaRaiseNotificationEvent".as_ptr().cast())),
        UiaHostProviderFromHwnd(h),
    ) else {
        return;
    };
    let raise: Raise = std::mem::transmute(raise);
    let (text, id) = (BSTR::from(text), BSTR::from("RushesSetupPage"));
    raise(
        host.as_raw(),
        NotificationKind_ActionCompleted.0,
        NotificationProcessing_MostRecent.0,
        text.as_ptr() as *mut _,
        id.as_ptr() as *mut _,
    );
}

unsafe extern "system" fn on_window(h: HWND, m: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    let Some(me) = inside().filter(|me| me.window == h) else {
        return DefWindowProcW(h, m, w, l);
    };
    match m {
        WM_ERASEBKGND => return LRESULT(1),
        WM_PAINT => {
            me.paint_window();
            return LRESULT(0);
        }
        WM_COMMAND => {
            let (id, what) = (w.0 as u16, (w.0 >> 16) as u32);
            if id == IDCANCEL.0 as u16 {
                me.way_out(true);
            } else if what == BN_CLICKED {
                let v = me.view.borrow().clone();
                let act = match id {
                    x if x == Id::Main as u16 => v.main.map(|b| b.1),
                    x if x == Id::Other as u16 => v.other.map(|b| b.1),
                    x if x == Id::Side as u16 => v.side.map(|b| b.1),
                    x if x == Id::Folder as u16 => Some(Act::Folder),
                    x if x == Id::Check as u16 => {
                        let on =
                            SendMessageW(me.control(Id::Check), BM_GETCHECK, None, None).0 == 1;
                        let mut facts = lock(&me.shared.facts);
                        match v.check {
                            Some((_, Check::Desktop)) => facts.desktop = on,
                            Some((_, Check::RemoveData)) => facts.remove_data = on,
                            None => {}
                        }
                        None
                    }
                    _ => None,
                };
                if let Some(act) = act {
                    // after the button has finished with its click: the page changes and it may be gone
                    let _ = PostMessageW(Some(h), PRESS, WPARAM(act as usize), LPARAM(id as isize));
                }
            }
            return LRESULT(0);
        }
        WM_GETMINMAXINFO if me.look.scale.is_some() => {
            // a picture for a larger screen than this one
            (*(l.0 as *mut MINMAXINFO)).ptMaxTrackSize = POINT { x: 8000, y: 8000 };
            return LRESULT(0);
        }
        WM_CLOSE => {
            me.way_out(false);
            return LRESULT(0);
        }
        WM_CTLCOLORSTATIC | WM_CTLCOLOREDIT => {
            let c = me.colours.get();
            let dc = HDC(w.0 as *mut _);
            SetTextColor(dc, colorref(c.muted));
            SetBkColor(dc, colorref(c.surface));
            return LRESULT(me.ground.get().0 as isize);
        }
        WM_DPICHANGED if me.look.scale.is_none() => {
            me.fit(w.0 as u16 as u32);
            let r = &*(l.0 as *const RECT);
            let (wide, high) = me.outer();
            let _ = SetWindowPos(
                h,
                None,
                r.left,
                r.top,
                wide,
                high,
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
            me.change();
            return LRESULT(0);
        }
        WM_SETTINGCHANGE | WM_SYSCOLORCHANGE | WM_THEMECHANGED => {
            me.dress();
            for id in ALL {
                let _ = InvalidateRect(Some(me.control(id)), None, true);
            }
            let _ = InvalidateRect(Some(h), None, false);
        }
        WM_TIMER => {
            let to = me.shared.share.load(Ordering::SeqCst) as f32 / 1000.0;
            let mut moves = BOOL::from(true);
            let _ = SystemParametersInfoW(
                SPI_GETCLIENTAREAANIMATION,
                0,
                Some((&mut moves as *mut BOOL).cast()),
                SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0),
            );
            let now = me.shown.get();
            let next = if moves.as_bool() {
                now + (to - now) * 0.14
            } else {
                to
            };
            if (next - now).abs() > 0.0002 {
                me.shown.set(next);
                let _ = InvalidateRect(Some(me.control(Id::Bar)), None, false);
            }
            if !me.view.borrow().bar {
                let _ = KillTimer(Some(h), 1);
            }
            return LRESULT(0);
        }
        SHOW => {
            me.change();
            return LRESULT(0);
        }
        MOVE => {
            let share = me.shared.share.load(Ordering::SeqCst);
            SendMessageW(
                me.control(Id::Bar),
                PBM_SETPOS,
                Some(WPARAM(share as usize)),
                None,
            );
            let note = lock(&me.shared.note).clone();
            if me.view.borrow().bar && !note.is_empty() && !me.shared.stop.load(Ordering::SeqCst) {
                me.set(Id::Note, Some(&note));
            }
            return LRESULT(0);
        }
        PRESS => {
            let v = me.view.borrow().clone();
            // the page may have changed since the click
            let all = [v.main, v.other, v.side, v.folder.map(|_| ("", Act::Folder))];
            if let Some((_, act)) = all.into_iter().flatten().find(|b| b.1 as usize == w.0) {
                me.press(act);
            }
            return LRESULT(0);
        }
        END => {
            let _ = DestroyWindow(h);
            return LRESULT(0);
        }
        WM_DESTROY => {
            PostQuitMessage(0);
            return LRESULT(0);
        }
        _ => {}
    }
    DefWindowProcW(h, m, w, l)
}

/// The controls keep their behaviour; only what they look like is replaced.
unsafe extern "system" fn on_control(
    h: HWND,
    m: u32,
    w: WPARAM,
    l: LPARAM,
    _: usize,
    _: usize,
) -> LRESULT {
    let Some(me) = inside() else {
        return DefSubclassProc(h, m, w, l);
    };
    match m {
        WM_ERASEBKGND => LRESULT(1),
        WM_PAINT => {
            let id = GetDlgCtrlID(h) as u16;
            if let Some(id) = ALL.into_iter().find(|i| *i as u16 == id) {
                me.paint_control(h, id);
            }
            LRESULT(0)
        }
        WM_MOUSEMOVE => {
            if me.hot.get() != h {
                me.hot.set(h);
                let _ = TrackMouseEvent(&mut TRACKMOUSEEVENT {
                    cbSize: std::mem::size_of::<TRACKMOUSEEVENT>() as u32,
                    dwFlags: TME_LEAVE,
                    hwndTrack: h,
                    dwHoverTime: 0,
                });
                let _ = InvalidateRect(Some(h), None, false);
            }
            DefSubclassProc(h, m, w, l)
        }
        WM_MOUSELEAVE => {
            me.hot.set(HWND::default());
            let _ = InvalidateRect(Some(h), None, false);
            DefSubclassProc(h, m, w, l)
        }
        // On these a control of Windows draws itself at once, in its own look. It must not.
        BM_SETSTATE | BM_SETCHECK | BM_SETSTYLE | WM_SETFOCUS | WM_KILLFOCUS | WM_ENABLE
        | WM_SETTEXT | WM_UPDATEUISTATE | PBM_SETPOS => {
            let visible = IsWindowVisible(h).as_bool();
            if visible {
                DefSubclassProc(h, WM_SETREDRAW, WPARAM(0), LPARAM(0));
            }
            let r = DefSubclassProc(h, m, w, l);
            if visible {
                DefSubclassProc(h, WM_SETREDRAW, WPARAM(1), LPARAM(0));
                let _ = InvalidateRect(Some(h), None, false);
            }
            r
        }
        _ => DefSubclassProc(h, m, w, l),
    }
}
