// Vorbix Clipper desktop shell.
//
// Starts the bundled clipping engine (Python, packaged with PyInstaller) on a free localhost port, shows a
// loading screen until the engine answers, then points the window at the engine's web UI. When the window
// closes, the engine and anything it started (ffmpeg, yt-dlp) are stopped.
//
// Data folder: $VORBIX_DATA, else the path in <app config dir>/data_dir.txt, else <local app data>/data.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::os::windows::process::CommandExt;
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const ENGINE_START_TIMEOUT: Duration = Duration::from_secs(180);

struct Engine(Mutex<Option<Child>>);

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(48765)
}

/// True once GET /api/meta answers 200.
fn engine_ready(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) else {
        return false;
    };
    let _ = s.set_read_timeout(Some(Duration::from_secs(10)));
    let req = format!("GET /api/meta HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n");
    if s.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut buf = [0u8; 12];
    match s.read(&mut buf) {
        Ok(n) => {
            let head = &buf[..n];
            head.starts_with(b"HTTP/1.0 200") || head.starts_with(b"HTTP/1.1 200")
        }
        Err(_) => false,
    }
}

fn data_dir(app: &tauri::AppHandle) -> PathBuf {
    if let Ok(d) = std::env::var("VORBIX_DATA") {
        if !d.trim().is_empty() {
            return PathBuf::from(d);
        }
    }
    if let Ok(cfg) = app.path().app_config_dir() {
        if let Ok(s) = fs::read_to_string(cfg.join("data_dir.txt")) {
            let s = s.trim();
            if !s.is_empty() {
                return PathBuf::from(s);
            }
        }
    }
    app.path()
        .app_local_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join("data")
}

/// Stop the engine and everything it started.
fn kill_tree(child: &mut Child) {
    #[cfg(windows)]
    {
        let _ = Command::new("taskkill")
            .args(["/PID", &child.id().to_string(), "/T", "/F"])
            .creation_flags(CREATE_NO_WINDOW)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn show_error(window: &tauri::WebviewWindow, text: &str) {
    // {:?} gives a double-quoted, escaped string, which is also a valid JS string literal here
    let _ = window.eval(&format!("showError({:?})", text));
}

fn start_engine(app: &tauri::AppHandle, port: u16) -> Result<(Child, PathBuf), String> {
    let res = app.path().resource_dir().map_err(|e| e.to_string())?;
    let engine_dir = res.join("engine");
    let exe = engine_dir.join(if cfg!(windows) { "vorbix-engine.exe" } else { "vorbix-engine" });
    let data = data_dir(app);
    fs::create_dir_all(data.join("logs")).map_err(|e| format!("Can't create the data folder {}: {e}", data.display()))?;
    let log_path = data.join("logs").join("engine.log");
    let log = fs::File::create(&log_path).map_err(|e| e.to_string())?;
    let log2 = log.try_clone().map_err(|e| e.to_string())?;

    // bundled ffmpeg first on PATH, then the user's own PATH
    let mut paths = vec![res.join("ffmpeg")];
    if let Some(p) = std::env::var_os("PATH") {
        paths.extend(std::env::split_paths(&p));
    }
    let path = std::env::join_paths(paths).map_err(|e| e.to_string())?;

    let mut cmd = Command::new(&exe);
    cmd.env("PORT", port.to_string())
        .env("HOST", "127.0.0.1")
        .env("VORBIX_DATA", &data)
        .env("VORBIX_UNLIMITED", "1")
        .env("PATH", path)
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTHONUNBUFFERED", "1")
        .current_dir(&engine_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(log2));
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let child = cmd
        .spawn()
        .map_err(|e| format!("Couldn't start the clipping engine ({}): {e}", exe.display()))?;
    Ok((child, log_path))
}

fn main() {
    let app = tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Vorbix Clipper")
                .inner_size(1360.0, 900.0)
                .min_inner_size(900.0, 600.0)
                .build()?;
            let port = free_port();
            match start_engine(&handle, port) {
                Err(e) => show_error(&window, &e),
                Ok((child, log_path)) => {
                    app.manage(Engine(Mutex::new(Some(child))));
                    thread::spawn(move || {
                        let started = Instant::now();
                        loop {
                            if engine_ready(port) {
                                let url = format!("http://127.0.0.1:{port}/");
                                match url.parse::<tauri::Url>() {
                                    Ok(u) => {
                                        let _ = window.navigate(u);
                                    }
                                    Err(e) => show_error(&window, &e.to_string()),
                                }
                                return;
                            }
                            {
                                let state = handle.state::<Engine>();
                                let mut guard = state.0.lock().unwrap();
                                if let Some(c) = guard.as_mut() {
                                    if let Ok(Some(status)) = c.try_wait() {
                                        show_error(
                                            &window,
                                            &format!(
                                                "The clipping engine stopped ({status}). Details are in {}",
                                                log_path.display()
                                            ),
                                        );
                                        return;
                                    }
                                }
                            }
                            if started.elapsed() > ENGINE_START_TIMEOUT {
                                show_error(
                                    &window,
                                    &format!("The clipping engine took too long to start. Details are in {}", log_path.display()),
                                );
                                return;
                            }
                            thread::sleep(Duration::from_millis(300));
                        }
                    });
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the Vorbix Clipper window");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = handle.try_state::<Engine>() {
                if let Some(mut child) = state.0.lock().unwrap().take() {
                    kill_tree(&mut child);
                }
            }
        }
    });
}
