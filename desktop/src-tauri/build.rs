fn main() {
    // Naming the commands here puts them under Tauri's access control: only a page that a capability names may call them,
    // and capabilities/boot.json names the app's own start page, never the studio.
    let commands = tauri_build::AppManifest::new().commands(&["boot_state", "boot_action"]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(commands))
        .expect("tauri-build");
}
