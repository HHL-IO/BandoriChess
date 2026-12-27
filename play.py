"""Launch only the local Bandori Chess web app."""
import argparse
import json
from pathlib import Path
import time
from urllib.request import ProxyHandler, build_opener

from bandori_chess.server import BandoriChessApp, create_http_server
from threading import Thread
from client.browser import open_external


def open_browser(url: str) -> None:
    try:
        open_external(url)
    except OSError as exc:
        print(exc, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18484)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-warmup", action="store_true")
    options = parser.parse_args()
    url = f"http://127.0.0.1:{options.port}/"
    try:
        with build_opener(ProxyHandler({})).open(url + "api/health", timeout=1) as response:
            health = json.load(response)
    except (OSError, ValueError):
        health = None
    if isinstance(health, dict) and health.get("app") == "bandori-chess-web":
        print("Bandori Chess:", url)
        if not options.no_browser:
            open_browser(url)
        return

    app = BandoriChessApp(Path(__file__).resolve().parent)
    try:
        if not options.no_warmup:
            t0 = time.monotonic()
            try:
                warmed = app.warmup_voice(
                    on_status=lambda msg: print(f"[Local TTS] {msg}", flush=True)
                )
                if warmed:
                    print(f"[Local TTS] 本地语音模型已就绪（耗时 {time.monotonic() - t0:.1f}s），正在打开页面…", flush=True)
            except Exception as exc:
                print(f"[Local TTS] 预加载失败：{exc}，将继续启动页面", flush=True)
        with create_http_server(app, port=options.port) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"Bandori Chess: {url}  |  {app.engine.engine_name}  |  Ctrl+C to quit", flush=True)
            if not options.no_browser:
                Thread(target=open_browser, args=(url,), daemon=True).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()


if __name__ == "__main__":
    main()
