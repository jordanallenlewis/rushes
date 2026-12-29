//! The Rushes desktop app: a window around the studio that `rushes serve` serves. What it decides is in
//! `rushes-desktop-core` (../core), where it is tested; this crate connects those decisions to Tauri.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod boot;
#[cfg(target_os = "linux")]
mod libraries;
mod menu;
mod parts;
#[cfg(windows)]
mod redirection;
mod shared;
mod tray;
mod update;
mod window;

use rushes_desktop_core::background::HIDDEN_ARG;
use shared::{lock, Shared};
use tauri::{Manager, RunEvent};
use tauri_plugin_deep_link::DeepLinkExt;
use tauri_plugin_notification::NotificationExt;

fn main() {
    #[cfg(target_os = "linux")]
    libraries::start_again_with_the_computers();
    #[cfg(windows)]
    if redirection::handed_over() {
        return;
    }
    tauri::Builder::default()
        // first, so a second start ends here and hands its arguments to the window that is already open
        .plugin(tauri_plugin_single_instance::init(|app, args, _folder| {
            window::opened_again(app, &args)
        }))
        .plugin(
            tauri_plugin_autostart::Builder::new()
                .arg(HIDDEN_ARG)
                .build(),
        )
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            boot::boot_state,
            boot::boot_action
        ])
        .on_menu_event(|app, event| menu::chosen(app, event.id().as_ref()))
        .on_window_event(window::on_event)
        .setup(|app| {
            let handle = app.handle().clone();
            let shared = Shared::new(&handle)?;
            shared.change(|state| state.begin_start(&shared.version));
            let auto_update = lock(&shared.state).auto_update;
            let show = lock(&shared.state).show_next;
            if show {
                shared.change(|state| state.show_next = false);
            }
            let hidden = !show && std::env::args().any(|a| a == HIDDEN_ARG);
            app.manage(shared);
            app.manage(update::Updates::new(&handle));

            // An installer registers rushes:// itself; an AppImage and a development build have none.
            #[cfg(any(windows, target_os = "linux"))]
            if cfg!(debug_assertions) || std::env::var_os("APPIMAGE").is_some() {
                if let Err(e) = app.deep_link().register_all() {
                    handle
                        .state::<Shared>()
                        .log(&format!("rushes:// links were not registered: {e}"));
                }
            }
            let links = handle.clone();
            app.deep_link()
                .on_open_url(move |event| window::open_links(&links, &event.urls()));
            if let Ok(Some(urls)) = app.deep_link().get_current() {
                window::open_links(&handle, &urls);
            }

            app.set_menu(menu::build(&handle, auto_update)?)?;
            if let Err(e) = tray::build(&handle) {
                handle
                    .state::<Shared>()
                    .log(&format!("no icon, so closing the window quits: {e}"));
            }
            window::build(&handle, hidden)?;
            tray::follow(&handle);
            let opens = handle.clone();
            app.notification()
                .on_action(move |_| window::bring_forward(&opens))?;
            let paths = window::paths_in(std::env::args().skip(1));
            if paths.is_empty() {
                boot::launch(&handle);
            } else {
                window::open_paths(&handle, paths);
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("the Rushes app could not start")
        .run(|app, event| match event {
            // Quit from the system: the app asks first when a run is going (window::quit), then exits with a code.
            RunEvent::ExitRequested {
                api, code: None, ..
            } => {
                api.prevent_exit();
                window::quit(app);
            }
            RunEvent::Exit => app.state::<Shared>().close(),
            // a click on the Dock icon
            #[cfg(target_os = "macos")]
            RunEvent::Reopen { .. } => window::bring_forward(app),
            #[cfg(target_os = "macos")]
            RunEvent::Opened { urls } => {
                let paths: Vec<_> = urls.iter().filter_map(|u| u.to_file_path().ok()).collect();
                if !paths.is_empty() {
                    window::open_paths(app, paths);
                }
            }
            _ => {}
        });
}
