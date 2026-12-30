#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

struct HelperState {
    child: Mutex<Option<Child>>,
    shutting_down: Arc<AtomicBool>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct NotepadWindowInfo {
    handle: u64,
    title: String,
}

#[derive(Debug, Deserialize)]
struct WindowsPayload {
    windows: Vec<NotepadWindowInfo>,
}

fn project_root() -> PathBuf {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    manifest_dir
        .parent()
        .and_then(|p| p.parent())
        .map(|p| p.to_path_buf())
        .unwrap_or(manifest_dir)
}

fn python_and_script() -> (PathBuf, PathBuf, PathBuf) {
    let root = project_root();
    let python = root.join(".venv").join("Scripts").join("python.exe");
    let script = root.join("diagram_helper.py");
    (root, python, script)
}

fn kill_helper(state: &HelperState) {
    state.shutting_down.store(true, Ordering::SeqCst);
    if let Ok(mut guard) = state.child.lock() {
        if let Some(mut child) = guard.take() {
            drop(child.stdin.take());
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

#[tauri::command]
fn list_windows() -> Result<Vec<NotepadWindowInfo>, String> {
    let (root, python, script) = python_and_script();
    let mut cmd = Command::new(&python);
    cmd.arg(&script)
        .arg("--list-windows")
        .current_dir(&root)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let output = cmd
        .output()
        .map_err(|e| format!("Failed to run Python helper ({}): {}", python.display(), e))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!("Helper failed listing windows: {}", stderr.trim()));
    }

    let stdout = String::from_utf8_lossy(&output.stdout);
    let line = stdout
        .lines()
        .next()
        .ok_or_else(|| "Helper returned no output when listing windows.".to_string())?;

    let payload: WindowsPayload = serde_json::from_str(line)
        .map_err(|e| format!("Invalid JSON from helper: {e}"))?;
    Ok(payload.windows)
}

#[tauri::command]
fn stop_watching(state: State<'_, HelperState>) -> Result<(), String> {
    kill_helper(&state);
    Ok(())
}

#[tauri::command]
fn start_watching(
    app: AppHandle,
    state: State<'_, HelperState>,
    handle: Option<u64>,
) -> Result<(), String> {
    // Always stop any previous watcher first.
    kill_helper(&state);
    state.shutting_down.store(false, Ordering::SeqCst);

    let (root, python, script) = python_and_script();
    let mut cmd = Command::new(&python);
    cmd.arg(&script)
        .arg("--mode")
        .arg("Auto")
        .current_dir(&root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    if let Some(hwnd) = handle {
        cmd.arg("--handle").arg(hwnd.to_string());
    }

    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start Python helper ({}): {}", python.display(), e))?;

    if let Some(stdout) = child.stdout.take() {
        let app_handle = app.clone();
        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            for line in reader.lines().map_while(Result::ok) {
                let _ = app_handle.emit("helper-message", line);
            }
        });
    }

    if let Some(stderr) = child.stderr.take() {
        let app_handle = app.clone();
        thread::spawn(move || {
            let reader = BufReader::new(stderr);
            for line in reader.lines().map_while(Result::ok) {
                eprintln!("[helper stderr] {line}");
                if line.contains("Traceback") || line.contains("Error") {
                    let _ = app_handle.emit("helper-error", line);
                }
            }
        });
    }

    let shutting_down = state.shutting_down.clone();
    let app_handle = app.clone();
    if let Ok(mut guard) = state.child.lock() {
        *guard = Some(child);
    }

    thread::spawn(move || {
        loop {
            thread::sleep(std::time::Duration::from_millis(250));
            if shutting_down.load(Ordering::SeqCst) {
                return;
            }
            let state = app_handle.state::<HelperState>();
            let exited = match state.child.lock() {
                Ok(mut guard) => match guard.as_mut() {
                    Some(c) => match c.try_wait() {
                        Ok(Some(status)) => {
                            *guard = None;
                            if status.success() {
                                None
                            } else {
                                Some(format!("Python helper exited unexpectedly ({status})."))
                            }
                        }
                        Ok(None) => None,
                        Err(e) => {
                            *guard = None;
                            Some(format!("Failed checking Python helper status: {e}"))
                        }
                    },
                    None => return,
                },
                Err(_) => return,
            };
            if let Some(msg) = exited {
                if !shutting_down.load(Ordering::SeqCst) {
                    let _ = app_handle.emit("helper-error", msg);
                }
                return;
            }
        }
    });

    Ok(())
}

fn main() {
    let helper_state = HelperState {
        child: Mutex::new(None),
        shutting_down: Arc::new(AtomicBool::new(false)),
    };

    let app = tauri::Builder::default()
        .manage(helper_state)
        .invoke_handler(tauri::generate_handler![
            list_windows,
            start_watching,
            stop_watching
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            let state = app_handle.state::<HelperState>();
            kill_helper(&state);
        }
    });
}
