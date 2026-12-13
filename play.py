"""Launch only the local Bandori Chess web app."""
import argparse
import json
from pathlib import Path
from urllib.request import ProxyHandler, build_opener
import webbrowser

from bandori_chess.server import BandoriChessApp, create_http_server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18484)
    parser.add_argument("--no-browser", action="store_true")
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
            webbrowser.open(url)
        return

    app = BandoriChessApp(Path(__file__).resolve().parent)
    try:
        with create_http_server(app, port=options.port) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"Bandori Chess: {url}  |  {app.engine.engine_name}  |  Ctrl+C to quit", flush=True)
            if not options.no_browser:
                webbrowser.open(url)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()


if __name__ == "__main__":
    main()
