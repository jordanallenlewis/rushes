//! Drawing with Direct2D and DirectWrite: shapes and letters are drawn for the screen they are on, so nothing is a
//! picture that has to be stretched at 125 or 150 %.

use std::cell::Cell;
use std::os::windows::ffi::OsStrExt;
use std::path::Path;
use windows::core::{w, Interface, Result, HSTRING, PCWSTR};
use windows::Win32::Foundation::{COLORREF, RECT};
use windows::Win32::Graphics::Direct2D::Common::*;
use windows::Win32::Graphics::Direct2D::*;
use windows::Win32::Graphics::DirectWrite::*;
use windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM;
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::UI::Accessibility::{HCF_HIGHCONTRASTON, HIGHCONTRASTW};
use windows::Win32::UI::WindowsAndMessaging::*;
use windows_numerics::{Matrix3x2, Vector2};

use crate::mark::{self, Step};

/// The colours of docs/assets/brand/README.md, or the person's own when Windows is set to high contrast.
#[derive(Clone, Copy, Debug)]
pub struct Colours {
    pub ground: u32,
    pub surface: u32,
    pub line: u32,
    pub ink: u32,
    pub muted: u32,
    /// The main button.
    pub main: u32,
    pub on_main: u32,
    /// What Rushes built and keeps: a full clip in the text colour.
    pub kept: u32,
    /// What is cut out: a dim clip of half the height.
    pub gone: u32,
    /// The selected clip and keyboard focus.
    pub you: u32,
    pub high_contrast: bool,
}

const RUSHES: Colours = Colours {
    ground: 0x0b0b0c,
    surface: 0x141416,
    line: 0x2e2e33,
    ink: 0xededef,
    muted: 0x8b8b95,
    main: 0xededef,
    on_main: 0x0b0b0c,
    kept: 0xededef,
    gone: 0x8b8b95,
    you: 0x6cc5ff,
    high_contrast: false,
};

impl Colours {
    pub fn now() -> Colours {
        let mut hc = HIGHCONTRASTW {
            cbSize: std::mem::size_of::<HIGHCONTRASTW>() as u32,
            ..Default::default()
        };
        let asked = unsafe {
            SystemParametersInfoW(
                SPI_GETHIGHCONTRAST,
                hc.cbSize,
                Some((&mut hc as *mut HIGHCONTRASTW).cast()),
                SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0),
            )
        };
        if asked.is_err() || !hc.dwFlags.contains(HCF_HIGHCONTRASTON) {
            return RUSHES;
        }
        Colours::of_windows()
    }

    /// Only pairs that Windows keeps readable together.
    pub fn of_windows() -> Colours {
        let sys = |i| {
            let c = unsafe { GetSysColor(i) };
            (c & 0xff) << 16 | (c & 0xff00) | (c >> 16 & 0xff)
        };
        let (ground, ink) = (sys(COLOR_WINDOW), sys(COLOR_WINDOWTEXT));
        let (main, on_main) = (sys(COLOR_HIGHLIGHT), sys(COLOR_HIGHLIGHTTEXT));
        Colours {
            ground,
            surface: ground,
            line: ink,
            ink,
            muted: ink,
            main,
            on_main,
            kept: main,
            gone: ink,
            you: main,
            high_contrast: true,
        }
    }
}

pub fn colorref(rgb: u32) -> COLORREF {
    COLORREF((rgb & 0xff) << 16 | (rgb & 0xff00) | (rgb >> 16 & 0xff))
}

fn colour(rgb: u32) -> D2D1_COLOR_F {
    let part = |shift: u32| (rgb >> shift & 0xff) as f32 / 255.0;
    D2D1_COLOR_F {
        r: part(16),
        g: part(8),
        b: part(0),
        a: 1.0,
    }
}

/// Size, line height, weight.
#[derive(Clone, Copy, Debug)]
pub struct Type(pub f32, pub f32, pub i32);

pub const TITLE: Type = Type(27.0, 34.0, 700);
pub const BODY: Type = Type(15.0, 22.0, 400);
pub const SMALL: Type = Type(13.0, 18.0, 400);
pub const BUTTON: Type = Type(14.0, 20.0, 500);

/// Left, top, width, height, in pixels at 100 %.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Box4(pub f32, pub f32, pub f32, pub f32);

impl Box4 {
    pub fn inset(self, by: f32) -> Box4 {
        Box4(
            self.0 + by,
            self.1 + by,
            self.2 - 2.0 * by,
            self.3 - 2.0 * by,
        )
    }

    fn rect(self) -> D2D_RECT_F {
        D2D_RECT_F {
            left: self.0,
            top: self.1,
            right: self.0 + self.2,
            bottom: self.1 + self.3,
        }
    }
}

pub struct Canvas {
    target: ID2D1DCRenderTarget,
    write: IDWriteFactory,
    inter: Option<IDWriteFontCollection1>,
    mark: Option<ID2D1PathGeometry>,
    scale: Cell<f32>,
}

impl Canvas {
    /// `resources` is where Windows Installer put Inter. Without it the text is in Segoe UI.
    pub fn new(resources: &Path) -> Result<Canvas> {
        unsafe {
            let factory: ID2D1Factory = D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, None)?;
            let target = factory.CreateDCRenderTarget(&D2D1_RENDER_TARGET_PROPERTIES {
                r#type: D2D1_RENDER_TARGET_TYPE_DEFAULT,
                pixelFormat: D2D1_PIXEL_FORMAT {
                    format: DXGI_FORMAT_B8G8R8A8_UNORM,
                    alphaMode: D2D1_ALPHA_MODE_IGNORE,
                },
                dpiX: 96.0,
                dpiY: 96.0,
                ..Default::default()
            })?;
            let write: IDWriteFactory = DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED)?;
            let _ = smooth(&write).map(|how| target.SetTextRenderingParams(&how));
            Ok(Canvas {
                inter: inter(&write, resources).ok(),
                mark: shape(&factory).ok(),
                target,
                write,
                scale: Cell::new(1.0),
            })
        }
    }

    /// Draw into `dc`, `size` pixels wide and high. Sizes in `draw` are for 100 %.
    pub fn paint(
        &self,
        dc: HDC,
        size: (i32, i32),
        scale: f32,
        ground: u32,
        draw: impl FnOnce(&Canvas),
    ) {
        let area = RECT {
            left: 0,
            top: 0,
            right: size.0,
            bottom: size.1,
        };
        unsafe {
            if size.0 <= 0 || size.1 <= 0 || self.target.BindDC(dc, &area).is_err() {
                return;
            }
            self.scale.set(scale);
            self.target.SetDpi(96.0 * scale, 96.0 * scale);
            self.target.BeginDraw();
            self.target.SetTransform(&Matrix3x2::identity());
            self.target
                .SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE);
            self.target.Clear(Some(&colour(ground)));
            draw(self);
            let _ = self.target.EndDraw(None, None);
        }
    }

    fn brush(&self, rgb: u32, share: f32) -> Result<ID2D1SolidColorBrush> {
        let mut c = colour(rgb);
        c.a = share;
        unsafe { self.target.CreateSolidColorBrush(&c, None) }
    }

    /// A filled box with round corners. `share` is how much of what is behind it is covered.
    pub fn fill(&self, at: Box4, radius: f32, rgb: u32, share: f32) {
        if let Ok(brush) = self.brush(rgb, share) {
            let round = D2D1_ROUNDED_RECT {
                rect: at.rect(),
                radiusX: radius,
                radiusY: radius,
            };
            unsafe { self.target.FillRoundedRectangle(&round, &brush) };
        }
    }

    /// The outline of a box, inside its edge.
    pub fn outline(&self, at: Box4, radius: f32, rgb: u32, width: f32) {
        if let Ok(brush) = self.brush(rgb, 1.0) {
            // a whole number of pixels, so a thin line is not smeared over two
            let scale = self.scale.get();
            let width = (width * scale).round().max(1.0) / scale;
            let round = D2D1_ROUNDED_RECT {
                rect: at.inset(width / 2.0).rect(),
                radiusX: radius,
                radiusY: radius,
            };
            unsafe {
                self.target
                    .DrawRoundedRectangle(&round, &brush, width, None)
            };
        }
    }

    /// The tick of a checkbox and of the end.
    pub fn tick(&self, at: Box4, rgb: u32, width: f32) {
        if let Ok(brush) = self.brush(rgb, 1.0) {
            let p = |x: f32, y: f32| Vector2 {
                X: at.0 + at.2 * x,
                Y: at.1 + at.3 * y,
            };
            unsafe {
                self.target
                    .DrawLine(p(0.24, 0.52), p(0.43, 0.70), &brush, width, None);
                self.target
                    .DrawLine(p(0.43, 0.70), p(0.77, 0.31), &brush, width, None);
            }
        }
    }

    /// The Rushes mark on its canvas, `size` wide, always in one colour.
    pub fn mark(&self, x: f32, y: f32, size: f32, rgb: u32) {
        if let (Some(mark), Ok(brush)) = (&self.mark, self.brush(rgb, 1.0)) {
            let s = size / mark::CANVAS;
            unsafe {
                self.target.SetTransform(&Matrix3x2 {
                    M11: s,
                    M12: 0.0,
                    M21: 0.0,
                    M22: s,
                    M31: x,
                    M32: y,
                });
                self.target.FillGeometry(mark, &brush, None);
                self.target.SetTransform(&Matrix3x2::identity());
            }
        }
    }

    fn layout(&self, text: &str, at: Box4, t: Type, one_line: bool) -> Result<IDWriteTextLayout> {
        unsafe {
            let family = if self.inter.is_some() {
                w!("Inter")
            } else {
                w!("Segoe UI")
            };
            let collection = self
                .inter
                .as_ref()
                .and_then(|c| c.cast::<IDWriteFontCollection>().ok());
            let format = self.write.CreateTextFormat(
                family,
                collection.as_ref(),
                DWRITE_FONT_WEIGHT(t.2),
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                t.0,
                w!("en-us"),
            )?;
            format.SetLineSpacing(
                DWRITE_LINE_SPACING_METHOD_UNIFORM,
                t.1,
                t.1 * 0.5 + t.0 * 0.36,
            )?;
            if one_line {
                format.SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP)?;
                let dots = self.write.CreateEllipsisTrimmingSign(&format)?;
                let trim = DWRITE_TRIMMING {
                    granularity: DWRITE_TRIMMING_GRANULARITY_CHARACTER,
                    ..Default::default()
                };
                format.SetTrimming(&trim, &dots)?;
            }
            let wide: Vec<u16> = text.encode_utf16().collect();
            self.write
                .CreateTextLayout(&wide, &format, at.2.max(1.0), at.3.max(1.0))
        }
    }

    pub fn text(&self, text: &str, at: Box4, t: Type, rgb: u32) {
        self.write(text, at, t, rgb, false, false);
    }

    /// One line in the middle of its height; `middle`: of its width too.
    pub fn line(&self, text: &str, at: Box4, t: Type, rgb: u32, middle: bool) {
        self.write(text, at, t, rgb, true, middle);
    }

    fn write(&self, text: &str, at: Box4, t: Type, rgb: u32, one_line: bool, middle: bool) {
        if let (Ok(layout), Ok(brush)) = (self.layout(text, at, t, one_line), self.brush(rgb, 1.0))
        {
            unsafe {
                if one_line {
                    let _ = layout.SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER);
                }
                if middle {
                    let _ = layout.SetTextAlignment(DWRITE_TEXT_ALIGNMENT_CENTER);
                }
                self.target.DrawTextLayout(
                    Vector2 { X: at.0, Y: at.1 },
                    &layout,
                    &brush,
                    D2D1_DRAW_TEXT_OPTIONS_NONE,
                );
            }
        }
    }

    /// How wide one line of text is.
    pub fn width(&self, text: &str, t: Type) -> f32 {
        let mut m = DWRITE_TEXT_METRICS::default();
        self.layout(text, Box4(0.0, 0.0, 2000.0, 100.0), t, true)
            .and_then(|l| unsafe { l.GetMetrics(&mut m) })
            .map_or(100.0, |()| m.width.ceil())
    }

    /// How many lines the text takes in this width.
    pub fn lines(&self, text: &str, width: f32, t: Type) -> u32 {
        let mut m = DWRITE_TEXT_METRICS::default();
        self.layout(text, Box4(0.0, 0.0, width, 1000.0), t, false)
            .and_then(|l| unsafe { l.GetMetrics(&mut m) })
            .map_or(1, |()| m.lineCount)
    }
}

/// The shapes of the letters as they were drawn. Small ones are bent to whole pixels otherwise and look narrow at 100 %.
unsafe fn smooth(write: &IDWriteFactory) -> Result<IDWriteRenderingParams> {
    let own = write.CreateRenderingParams()?;
    let factory: IDWriteFactory3 = write.cast()?;
    let how = factory.CreateCustomRenderingParams(
        own.GetGamma(),
        own.GetEnhancedContrast(),
        1.0,
        0.0,
        DWRITE_PIXEL_GEOMETRY_FLAT,
        DWRITE_RENDERING_MODE1_NATURAL_SYMMETRIC,
        DWRITE_GRID_FIT_MODE_DISABLED,
    )?;
    how.cast()
}

/// Inter from the files that came with the installer. Nothing is installed on the computer.
unsafe fn inter(write: &IDWriteFactory, resources: &Path) -> Result<IDWriteFontCollection1> {
    let factory: IDWriteFactory5 = write.cast()?;
    let set = factory.CreateFontSetBuilder()?;
    for weight in [400, 500, 700] {
        let path: Vec<u16> = resources
            .join(format!("Inter-{weight}.ttf"))
            .as_os_str()
            .encode_wide()
            .chain([0])
            .collect();
        set.AddFontFile(&factory.CreateFontFileReference(PCWSTR(path.as_ptr()), None)?)?;
    }
    let fonts = factory.CreateFontCollectionFromFontSet(&set.CreateFontSet()?)?;
    let (mut at, mut there) = (0, false.into());
    fonts.FindFamilyName(&HSTRING::from("Inter"), &mut at, &mut there)?;
    if there.as_bool() {
        Ok(fonts)
    } else {
        Err(windows::Win32::Foundation::E_FAIL.into())
    }
}

unsafe fn shape(factory: &ID2D1Factory) -> Result<ID2D1PathGeometry> {
    let geometry = factory.CreatePathGeometry()?;
    let sink = geometry.Open()?;
    let p = |x: f32, y: f32| Vector2 { X: x, Y: y };
    for (i, step) in mark::steps().into_iter().enumerate() {
        match step {
            Step::Move(x, y) => {
                if i > 0 {
                    sink.EndFigure(D2D1_FIGURE_END_CLOSED);
                }
                sink.BeginFigure(p(x, y), D2D1_FIGURE_BEGIN_FILLED);
            }
            Step::Line(x, y) => sink.AddLine(p(x, y)),
            Step::Curve([a, b, c, d, x, y]) => sink.AddBezier(&D2D1_BEZIER_SEGMENT {
                point1: p(a, b),
                point2: p(c, d),
                point3: p(x, y),
            }),
        }
    }
    sink.EndFigure(D2D1_FIGURE_END_CLOSED);
    sink.Close()?;
    Ok(geometry)
}
