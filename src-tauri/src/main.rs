// Prevents additional console window on Windows in release, DO NOT REMOVE!!
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::sync::Mutex;
use tauri::Manager;

const PORT: &str = "8765";
/// 绑 0.0.0.0 才能让手机在局域网里扫码连接；只绑 127.0.0.1 时手机永远连不上。
const HOST: &str = "0.0.0.0";

struct BackendState {
    child: Mutex<Option<Child>>,
}

/// 从可执行文件所在目录逐级向上找，直到找到 backend/main.py。
/// 开发时 exe 在 src-tauri/target/debug，原来直接 parent().parent() 会停在 src-tauri，
/// 导致 python 在错误的工作目录启动、import backend 失败。
fn find_project_root() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let mut dir = exe.parent()?.to_path_buf();
    for _ in 0..6 {
        if dir.join("backend").join("main.py").exists() {
            return Some(dir);
        }
        if !dir.pop() {
            break;
        }
    }
    // 兜底：用当前工作目录
    let cwd = std::env::current_dir().ok()?;
    if cwd.join("backend").join("main.py").exists() {
        return Some(cwd);
    }
    None
}

/// 前端静态目录：优先用安装目录里随包带的 dist，找不到再用 exe 自带的。
/// 这样改前端只要重新 npm run build + 覆盖 dist，不必重打 100MB 的后端 exe。
fn resolve_dist_dir(resource_dir: &Path) -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = vec![
        // Tauri 打包：src-tauri 之外的资源会落到 _up_ 下
        resource_dir.join("_up_").join("dist"),
        resource_dir.join("dist"),
    ];
    if let Some(parent) = resource_dir.parent() {
        candidates.push(parent.join("dist"));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("dist"));
            candidates.push(dir.join("_up_").join("dist"));
        }
    }
    candidates.into_iter().find(|d| d.join("index.html").is_file())
}

fn spawn_python_backend(root: &Path) -> Result<Child, String> {
    // 优先用项目自带的虚拟环境，其次用 PATH 里的 python
    let venv_py = root.join(".venv").join("Scripts").join("python.exe");
    let python = if venv_py.exists() {
        venv_py
    } else {
        PathBuf::from("python")
    };
    let mut cmd = Command::new(python);
    cmd.current_dir(root)
        .args([
            "-m", "uvicorn", "backend.main:app", "--host", HOST, "--port", PORT,
        ]);
    let dev_dist = root.join("dist");
    if dev_dist.join("index.html").is_file() {
        cmd.env("POMELOZ_DIST_DIR", &dev_dist);
    }
    cmd.spawn()
        .map_err(|e| format!("启动 Python 后端失败: {}", e))
}

fn spawn_backend(app: &tauri::AppHandle) -> Result<Child, String> {
    let resource_dir = app.path().resource_dir().map_err(|e| e.to_string())?;
    // Tauri 会把 resources/xxx 保留子目录：安装后是 <安装目录>\resources\backend.exe，
    // 以前只看 <安装目录>\backend.exe，找不到就以为没打包后端 —— 打包版因此完全起不来。
    let mut candidates: Vec<PathBuf> = vec![
        resource_dir.join("backend.exe"),
        resource_dir.join("resources").join("backend.exe"),
    ];
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("resources").join("backend.exe"));
            candidates.push(dir.join("backend.exe"));
        }
    }
    if let Some(backend_exe) = candidates.into_iter().find(|p| p.is_file()) {
        let mut cmd = Command::new(&backend_exe);
        // 工作目录固定在安装根目录，日志、相对路径都落在用户看得见的地方
        cmd.current_dir(&resource_dir);
        match resolve_dist_dir(&resource_dir) {
            Some(dist) => {
                cmd.env("POMELOZ_DIST_DIR", &dist);
            }
            None => {
                eprintln!("[PomeloZ] 没找到前端 dist 目录，界面会显示“前端未构建”");
            }
        }
        return cmd
            .env("POMELOZ_RESOURCE_DIR", &resource_dir)
            .spawn()
            .map_err(|e| format!("启动 backend.exe 失败: {}", e));
    }
    let root = find_project_root()
        .ok_or_else(|| "找不到项目根目录（backend/main.py）".to_string())?;
    spawn_python_backend(&root)
}

#[tauri::command]
fn start_backend(
    state: tauri::State<BackendState>,
    app_handle: tauri::AppHandle,
) -> Result<String, String> {
    let mut guard = state.child.lock().map_err(|e| e.to_string())?;
    if guard.is_some() {
        return Ok("后端已在运行".into());
    }
    let child = spawn_backend(&app_handle)?;
    let pid = child.id();
    *guard = Some(child);
    Ok(format!("后端已启动，PID: {}", pid))
}

#[tauri::command]
fn stop_backend(state: tauri::State<BackendState>) -> Result<String, String> {
    let mut guard = state.child.lock().map_err(|e| e.to_string())?;
    if let Some(mut child) = guard.take() {
        let _ = child.kill();
        let _ = child.wait();
        Ok("后端已停止".into())
    } else {
        Ok("没有正在运行的后端".into())
    }
}

#[tauri::command]
fn get_backend_url() -> String {
    format!("http://127.0.0.1:{}", PORT)
}

fn kill_child(state: &BackendState) {
    if let Ok(mut guard) = state.child.lock() {
        if let Some(mut child) = guard.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_process::init())
        .manage(BackendState {
            child: Mutex::new(None),
        })
        .invoke_handler(tauri::generate_handler![
            start_backend,
            stop_backend,
            get_backend_url,
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let state: tauri::State<BackendState> = app.state();

            let child = match spawn_backend(&handle) {
                Ok(c) => Some(c),
                Err(e) => {
                    // 不 unwrap：启动失败也要让窗口起来，用户能看到错误而不是闪退
                    eprintln!("[PomeloZ] {}", e);
                    None
                }
            };
            if let Ok(mut guard) = state.child.lock() {
                *guard = child;
            }

            // 等后端就绪后导航到后端 URL（同源，无跨域），最多轮询 20 秒
            if let Some(window) = app.get_webview_window("main") {
                let url = format!("http://127.0.0.1:{}", PORT);
                std::thread::spawn(move || {
                    for _ in 0..40 {
                        std::thread::sleep(std::time::Duration::from_millis(500));
                        let ok = std::net::TcpStream::connect_timeout(
                            &format!("127.0.0.1:{}", PORT).parse().expect("addr"),
                            std::time::Duration::from_millis(300),
                        )
                        .is_ok();
                        if ok {
                            if let Ok(u) = tauri::Url::parse(&url) {
                                let _ = window.navigate(u);
                            }
                            return;
                        }
                    }
                    eprintln!("[PomeloZ] 后端 20 秒内未就绪");
                });
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                // 没有实现托盘菜单，隐藏后就再也唤不回来了：
                // 这里改为真正退出，并先杀掉后端子进程，避免留下孤儿 python 占着 8765。
                api.prevent_close();
                let app = window.app_handle().clone();
                let state: tauri::State<BackendState> = app.state();
                kill_child(&state);
                app.exit(0);
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running PomeloZ application");
}
