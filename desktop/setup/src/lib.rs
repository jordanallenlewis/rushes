//! The windows of the Windows installer.
//!
//! Windows Installer lets a package bring its own user interface: a DLL in the MSI's MsiEmbeddedUI table, which gets
//! every message while Windows Installer does the work
//! (<https://learn.microsoft.com/windows/win32/msi/using-an-embedded-ui>). So the windows look like Rushes and are sharp
//! at every scaling, and the package stays an ordinary MSI: `msiexec /qn` never loads them, and what the installer does
//! is all in windows/main.wxs. The two small actions that tables cannot do are in `msi` too.
//!
//! When these windows cannot open, Windows Installer shows its own plain ones and goes on.

pub mod mark;
pub mod pages;
pub mod progress;

#[cfg(windows)]
mod canvas;
#[cfg(windows)]
mod msi;
#[cfg(windows)]
pub mod system;
#[cfg(windows)]
pub mod window;
