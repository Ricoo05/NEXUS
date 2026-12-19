//! NEXUS native shell (Tauri v2).
//!
//! Wraps the built frontend (`frontend/dist`) in a frameless `#07090D` window. The UI talks to the
//! loopback coordinator (`http://127.0.0.1:8765`, started by `Start-NEXUS.ps1`); this shell never
//! reads provider credentials and exposes no filesystem or shell capability to the webview.
//!
//! * System tray: built here with `TrayIconBuilder` (deliberately NOT declared in `tauri.conf.json`,
//!   which would create a second tray icon).
//! * Global shortcut `Ctrl+Shift+N`: shows the window and focuses the command composer. A conflict
//!   with another app is logged, never fatal.

use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, RunEvent, WindowEvent};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

const MAIN_WINDOW: &str = "main";
/// UI events (listened to in `frontend/src/App.tsx`).
const EVENT_RESCAN: &str = "nexus://rescan";
const EVENT_FOCUS_COMPOSER: &str = "nexus://focus-composer";
const MIN_API_TOKEN_LEN: usize = 32;

fn default_api_token_path() -> Option<PathBuf> {
    if let Some(explicit) = std::env::var_os("NEXUS_API_TOKEN_FILE") {
        let p = PathBuf::from(explicit);
        if !p.as_os_str().is_empty() {
            return Some(p);
        }
    }
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))?;
    Some(
        PathBuf::from(home)
            .join(".nexus")
            .join("runtime")
            .join("api_token"),
    )
}

fn read_api_token_header_from(path: &std::path::Path) -> Option<String> {
    let raw = std::fs::read_to_string(path).ok()?;
    let trimmed = raw.trim();
    if trimmed.len() < MIN_API_TOKEN_LEN {
        return None;
    }
    Some(format!("Bearer {trimmed}"))
}

#[tauri::command]
fn get_api_token_header() -> Option<String> {
    let path = default_api_token_path()?;
    read_api_token_header_from(&path)
}

/// Set once the tray icon exists. Without a tray there is no way to bring a hidden window back,
/// so closing the window then quits instead of hiding to the tray.
static TRAY_READY: AtomicBool = AtomicBool::new(false);

fn hotkey_mods() -> Modifiers {
    Modifiers::CONTROL | Modifiers::SHIFT
}

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN_WINDOW) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn toggle_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN_WINDOW) {
        let visible = window.is_visible().unwrap_or(false);
        let minimized = window.is_minimized().unwrap_or(false);
        if visible && !minimized {
            let _ = window.hide();
        } else {
            show_main(app);
        }
    }
}

/// Locate `.nexus/logs`: `NEXUS_LOG_DIR`, else walk up from the executable and the working directory.
fn find_logs_dir() -> Option<PathBuf> {
    if let Some(explicit) = std::env::var_os("NEXUS_LOG_DIR") {
        let path = PathBuf::from(explicit);
        if path.is_dir() {
            return Some(path);
        }
    }
    let mut starts: Vec<PathBuf> = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        starts.push(exe);
    }
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    for start in starts {
        for ancestor in start.ancestors() {
            let candidate = ancestor.join(".nexus").join("logs");
            if candidate.is_dir() {
                return Some(candidate);
            }
        }
    }
    None
}

fn open_logs() {
    let Some(dir) = find_logs_dir() else {
        eprintln!("[nexus] .nexus/logs not found; set NEXUS_LOG_DIR or start NEXUS once with Start-NEXUS.ps1");
        return;
    };
    #[cfg(windows)]
    let result = std::process::Command::new("explorer").arg(&dir).spawn();
    #[cfg(target_os = "macos")]
    let result = std::process::Command::new("open").arg(&dir).spawn();
    #[cfg(all(unix, not(target_os = "macos")))]
    let result = std::process::Command::new("xdg-open").arg(&dir).spawn();
    if let Err(err) = result {
        eprintln!("[nexus] could not open {}: {err}", dir.display());
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "Show NEXUS", true, None::<&str>)?;
    let rescan = MenuItem::with_id(app, "rescan", "Rescan Projects", true, None::<&str>)?;
    let logs = MenuItem::with_id(app, "logs", "Open Logs", true, None::<&str>)?;
    let separator = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &rescan, &logs, &separator, &quit])?;

    let mut builder = TrayIconBuilder::with_id("nexus-tray")
        .tooltip("NEXUS // Industrial Command Matrix")
        .menu(&menu)
        // Left click toggles/focuses the window; the menu belongs to the right click.
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => show_main(app),
            "rescan" => {
                show_main(app);
                if let Err(err) = app.emit(EVENT_RESCAN, ()) {
                    eprintln!("[nexus] could not request a rescan: {err}");
                }
            }
            "logs" => open_logs(),
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                toggle_main(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    builder.build(app)?;
    Ok(())
}

fn register_global_shortcut(app: &AppHandle) {
    let shortcut = Shortcut::new(Some(hotkey_mods()), Code::KeyN);
    match app.global_shortcut().register(shortcut) {
        Ok(()) => eprintln!("[nexus] global shortcut Ctrl+Shift+N registered"),
        // Another application may already own the key combination: carry on without it.
        Err(err) => eprintln!("[nexus] global shortcut Ctrl+Shift+N unavailable ({err}); continuing without it"),
    }
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state() == ShortcutState::Pressed && shortcut.matches(hotkey_mods(), Code::KeyN) {
                        show_main(app);
                        let _ = app.emit(EVENT_FOCUS_COMPOSER, ());
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![get_api_token_header])
        .setup(|app| {
            match build_tray(app.handle()) {
                Ok(()) => TRAY_READY.store(true, Ordering::SeqCst),
                Err(err) => eprintln!("[nexus] system tray unavailable ({err}); the window will quit on close"),
            }
            register_global_shortcut(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == MAIN_WINDOW && TRAY_READY.load(Ordering::SeqCst) {
                    // Close = hide to tray. "Quit" in the tray menu really exits.
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("failed to build the NEXUS desktop shell");

    app.run(|app, event| {
        if let RunEvent::Exit = event {
            if let Err(err) = app.global_shortcut().unregister_all() {
                eprintln!("[nexus] could not unregister global shortcuts: {err}");
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::read_api_token_header_from;

    #[test]
    fn reads_valid_api_token_header_only() {
        let dir = std::env::temp_dir().join(format!("nexus-tauri-tok-test-{}", std::process::id()));
        let _ = std::fs::create_dir_all(&dir);
        let file = dir.join("api_token");
        assert!(read_api_token_header_from(&file).is_none());
        std::fs::write(&file, "short\n").unwrap();
        assert!(read_api_token_header_from(&file).is_none());
        std::fs::write(&file, "0123456789abcdef0123456789abcdef0123\n").unwrap();
        assert_eq!(
            read_api_token_header_from(&file).as_deref(),
            Some("Bearer 0123456789abcdef0123456789abcdef0123")
        );
        let _ = std::fs::remove_file(&file);
        let _ = std::fs::remove_dir(&dir);
    }
}
