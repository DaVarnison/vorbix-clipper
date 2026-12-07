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

/// A small text file written by the installer or Settings: UTF-16LE with a BOM (any folder name survives), or
/// UTF-8 if someone edits it by hand.
fn read_text(path: &std::path::Path) -> Option<String> {
    let b = fs::read(path).ok()?;
    let s = if b.starts_with(&[0xFF, 0xFE]) {
        let units: Vec<u16> = b[2..].chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
        String::from_utf16_lossy(&units)
    } else {
        String::from_utf8_lossy(b.strip_prefix(&[0xEF, 0xBB, 0xBF]).unwrap_or(&b)).into_owned()
    };
    Some(s.trim().trim_matches('\0').to_string())
}

fn data_dir(app: &tauri::AppHandle) -> PathBuf {
    if let Ok(d) = std::env::var("VORBIX_DATA") {
        if !d.trim().is_empty() {
            return PathBuf::from(d);
        }
    }
    if let Ok(cfg) = app.path().app_config_dir() {
        if let Some(s) = read_text(&cfg.join("data_dir.txt")) {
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

/// The Windows installer's answer to "Also set up free local AI?" (desktop/src-tauri/windows/hooks.nsh), read
/// once and handed to the engine, which remembers it.
fn installer_local_ai_answer(app: &tauri::AppHandle) -> Option<String> {
    let path = app.path().app_config_dir().ok()?.join("local_ai.txt");
    let answer = fs::read_to_string(&path).ok()?.trim().to_lowercase();
    let _ = fs::remove_file(&path);
    (answer == "yes" || answer == "no").then_some(answer)
}

/// Stop the engine and everything it started (ffmpeg, yt-dlp, the app's own Ollama).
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
    #[cfg(unix)]
    {
        // the engine leads its own process group (see start_engine), so this reaches its children too
        let group = format!("-{}", child.id());
        let _ = Command::new("kill").args(["-TERM", "--", &group]).status();
        let started = Instant::now();
        while started.elapsed() < Duration::from_secs(5) {
            if let Ok(Some(_)) = child.try_wait() {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
        let _ = Command::new("kill").args(["-KILL", "--", &group]).status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn stop_engine(handle: &tauri::AppHandle) {
    if let Some(state) = handle.try_state::<Engine>() {
        if let Some(mut child) = state.0.lock().unwrap().take() {
            kill_tree(&mut child);
        }
    }
}

/// A full-window note over the web UI while an update downloads (the engine page can't show it: it's stopping).
fn update_overlay(window: &tauri::WebviewWindow, text: &str) {
    let js = format!(
        "(()=>{{let d=document.getElementById('vxupd');if(!d){{d=document.createElement('div');d.id='vxupd';\
         d.style.cssText='position:fixed;inset:0;z-index:99999;display:flex;align-items:center;justify-content:center;\
         background:rgba(8,12,28,.92);color:#e8ecff;font:600 18px system-ui,sans-serif';document.body.appendChild(d)}}\
         d.textContent={:?}}})()",
        text
    );
    let _ = window.eval(&js);
}

/// Look for a newer release (signed by our key, see plugins.updater in tauri.conf.json) and offer to install it.
fn check_for_update(handle: tauri::AppHandle, window: tauri::WebviewWindow) {
    use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
    use tauri_plugin_updater::UpdaterExt;
    tauri::async_runtime::spawn(async move {
        let Ok(updater) = handle.updater() else { return };
        let update = match updater.check().await {
            Ok(Some(u)) => u,
            _ => return, // up to date, offline, or no release yet
        };
        let notes: String = update.body.clone().unwrap_or_default().chars().take(600).collect();
        let msg = format!(
            "Vorbix Clipper {} is available (you have {}).{}\n\nUpdate now? It takes a minute, then the app restarts. \
             Your projects, clips and settings are kept.",
            update.version,
            update.current_version,
            if notes.trim().is_empty() { String::new() } else { format!("\n\n{}", notes.trim()) }
        );
        let h = handle.clone();
        let yes = tauri::async_runtime::spawn_blocking(move || {
            h.dialog()
                .message(msg)
                .title("Update available")
                .kind(MessageDialogKind::Info)
                .buttons(MessageDialogButtons::OkCancelCustom("Update now".into(), "Later".into()))
                .blocking_show()
        })
        .await
        .unwrap_or(false);
        if !yes {
            return;
        }
        let mut got: usize = 0;
        let w = window.clone();
        let result = update
            .download(
                move |chunk, total| {
                    got += chunk;
                    let pct = total.map(|t| got as f64 * 100.0 / t as f64).unwrap_or(0.0);
                    update_overlay(&w, &format!("Downloading the update… {pct:.0}%"));
                },
                || {},
            )
            .await;
        match result {
            Ok(bytes) => {
                update_overlay(&window, "Installing the update…");
                stop_engine(&handle); // Windows can't replace the engine's files while it runs
                if let Err(e) = update.install(bytes) {
                    show_error(&window, &format!("The update couldn't be installed: {e}. Reopen the app to try again."));
                    return;
                }
                handle.restart();
            }
            Err(e) => {
                let _ = window.eval("document.getElementById('vxupd')?.remove()");
                let h = handle.clone();
                let text = format!("The update couldn't be downloaded: {e}\n\nYou'll be asked again next time you open the app.");
                let _ = tauri::async_runtime::spawn_blocking(move || {
                    h.dialog().message(text).title("Update").kind(MessageDialogKind::Warning).blocking_show()
                })
                .await;
            }
        }
    });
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
        .env("VORBIX_DESKTOP", "1")
        .env("VORBIX_VERSION", app.package_info().version.to_string())
        // for Settings > Storage, which changes the folder by rewriting <config>/data_dir.txt
        .env("VORBIX_CONFIG_DIR", app.path().app_config_dir().unwrap_or_default())
        .env(
            "VORBIX_DEFAULT_DATA",
            app.path().app_local_data_dir().map(|d| d.join("data")).unwrap_or_default(),
        )
        .current_dir(&engine_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(log2));
    if let Some(answer) = installer_local_ai_answer(app) {
        cmd.env("VORBIX_LOCAL_AI", answer);
    }
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    let child = cmd
        .spawn()
        .map_err(|e| format!("Couldn't start the clipping engine ({}): {e}", exe.display()))?;
    Ok((child, log_path))
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_dialog::init())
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
                                thread::sleep(Duration::from_secs(3)); // let the page load first
                                check_for_update(handle.clone(), window.clone());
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
            stop_engine(handle);
        }
    });
}
