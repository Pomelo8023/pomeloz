"""PomeloZ 启动器 - 双击运行，无黑窗口，带托盘"""
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path


def get_base_dir():
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS)
    return Path(__file__).parent


def main():
    base = get_base_dir()
    port = 8765

    sys.path.insert(0, str(base))
    os.environ["POMELOZ_DATA_DIR"] = str(Path.home() / ".pomeloz" / "data")

    # 启动后端
    import uvicorn
    from backend.main import app

    server_started = threading.Event()

    def run_server():
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")

    t = threading.Thread(target=run_server, daemon=True)
    t.start()

    # 等待启动
    time.sleep(2)
    webbrowser.open(f"http://127.0.0.1:{port}")

    # 托盘
    try:
        import pystray
        from PIL import Image

        icon_path = base / "app.ico"
        if not icon_path.exists():
            icon_path = base / "app.png"

        def open_browser(icon, item):
            webbrowser.open(f"http://127.0.0.1:{port}")

        def quit_app(icon, item):
            icon.stop()
            os._exit(0)

        image = Image.open(str(icon_path))
        menu = pystray.Menu(
            pystray.MenuItem("打开 PomeloZ", open_browser),
            pystray.MenuItem("退出", quit_app),
        )
        tray = pystray.Icon("PomeloZ", image, "PomeloZ", menu)
        tray.run()
    except ImportError:
        # 没有 pystray，保持运行
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
