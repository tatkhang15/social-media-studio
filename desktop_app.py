import ctypes
import importlib.util
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import requests
import uvicorn


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def get_work_area() -> tuple[int, int, int, int]:
    if os.name == "nt":
        try:
            rect = _RECT()
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w > 300 and h > 300:
                    return int(rect.left), int(rect.top), int(w), int(h)
        except Exception:  # noqa: BLE001
            pass
    return 0, 0, 1280, 680


def compute_window_geometry() -> tuple[int, int, int, int, tuple[int, int]]:
    work_left, work_top, work_w, work_h = get_work_area()
    win_w = min(1080, max(740, int(work_w * 0.88)))
    win_h = min(720, max(480, int(work_h * 0.90)))
    win_w = min(win_w, work_w - 20)
    win_h = min(win_h, work_h - 20)
    x = work_left + max(0, (work_w - win_w) // 2)
    y = work_top + max(0, (work_h - win_h) // 2)
    min_size = (min(700, win_w), min(440, win_h))
    return win_w, win_h, x, y, min_size


def find_available_port(preferred: int = 8000) -> int:
    for port in (preferred, 8001, 8080, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return 8000


def wait_for_server(url: str, timeout: float = 12.0) -> bool:
    deadline = time.time() + timeout
    sess = requests.Session()
    sess.trust_env = False
    try:
        while time.time() < deadline:
            try:
                r = sess.get(f"{url}/api/health", timeout=1.0)
                if r.status_code == 200:
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.15)
    finally:
        sess.close()
    return False


def load_backend_module(app_dir: Path) -> Any:
    """Hot-load external app.py next to EXE if present (no EXE rebuild needed!), else use bundled app."""
    # 1. Hot-load updated yt-dlp.zip from bin/ if user clicked "Update yt-dlp"
    ytdlp_zip = app_dir / "bin" / "yt-dlp.zip"
    if ytdlp_zip.exists() and ytdlp_zip.is_file():
        zpath = str(ytdlp_zip)
        if zpath not in sys.path:
            sys.path.insert(0, zpath)

    # 2. Hot-load external app.py if placed beside the EXE
    external_app = app_dir / "app.py"
    if getattr(sys, "frozen", False) and external_app.exists() and external_app.is_file():
        try:
            spec = importlib.util.spec_from_file_location("app", str(external_app))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules["app"] = mod
                spec.loader.exec_module(mod)
                mod.HOT_LOADED_CODE = True
                return mod
        except Exception:  # noqa: BLE001
            # Fallback cleanly to bundled copy if external app.py has a syntax error
            sys.modules.pop("app", None)

    import app as bundled_app  # noqa: PLC0415

    bundled_app.HOT_LOADED_CODE = False
    return bundled_app


def main() -> None:
    app_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )
    os.environ["PATH"] = (
        str(app_dir / "bin") + os.pathsep + str(app_dir) + os.pathsep + os.environ.get("PATH", "")
    )

    backend_app = load_backend_module(app_dir)

    port = find_available_port(8000)
    backend_app.SERVER_PORT = port
    base_url = f"http://127.0.0.1:{port}"

    # Bind 0.0.0.0 so LAN QR transfer endpoints (/lan/*) work from phones on same Wi-Fi;
    # all control endpoints (/api/*, /) remain strictly locked to 127.0.0.1 by middleware!
    config = uvicorn.Config(
        backend_app.app,
        host="0.0.0.0",
        port=port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None

    restart_requested = threading.Event()
    window_ref: dict[str, Any] = {"win": None}

    def request_restart() -> None:
        restart_requested.set()
        win = window_ref.get("win")
        if win is not None:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass
        server.should_exit = True

    backend_app.REQUEST_RESTART_CALLBACK = request_restart

    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    if not wait_for_server(base_url):
        server.should_exit = True
        sys.exit(1)

    win_w, win_h, x, y, min_size = compute_window_geometry()

    try:
        import webview

        window = webview.create_window(
            title="Social Media Studio",
            url=base_url,
            width=win_w,
            height=win_h,
            x=x,
            y=y,
            min_size=min_size,
            resizable=True,
            background_color="#0d1017",
            confirm_close=False,
        )
        window_ref["win"] = window
        webview.start(private_mode=False)
        window_ref["win"] = None
    except Exception:  # noqa: BLE001
        webbrowser.open(base_url)
        try:
            while server_thread.is_alive() and not restart_requested.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    finally:
        server.should_exit = True
        server_thread.join(timeout=3.0)

    if restart_requested.is_set():
        clean_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("_MEI")}
        if os.name == "nt":
            creation = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            if getattr(sys, "frozen", False):
                cmd_str = f'ping -n 3 127.0.0.1 >nul & start "" /D "{app_dir}" "{sys.executable}"'
            else:
                cmd_str = f'ping -n 3 127.0.0.1 >nul & start "" /D "{app_dir}" "{sys.executable}" "{Path(__file__).resolve()}"'
            subprocess.Popen(["cmd.exe", "/c", cmd_str], cwd=str(app_dir), env=clean_env, creationflags=creation, close_fds=True)
        elif getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable], cwd=str(app_dir), env=clean_env)
        else:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve())], cwd=str(app_dir), env=clean_env)


if __name__ == "__main__":
    main()
