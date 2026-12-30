//! What the Rushes desktop app decides, without any window code, so every rule here is tested with `cargo test` on a
//! machine that has no WebKit. The app around it is `../src-tauri`. The design is docs/design/desktop-app.md.

pub mod background;
pub mod compat;
pub mod drawn;
pub mod engine;
pub mod environment;
pub mod footage;
pub mod http;
pub mod links;
pub mod managed;
pub mod parts;
pub mod restarts;
pub mod runs;
pub mod signin;
pub mod state;
pub mod updates;
