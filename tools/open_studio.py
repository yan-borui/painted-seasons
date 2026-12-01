"""Open the bundled painting studio in a browser using a local static server."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import webbrowser


class StudioFiles(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript",
    }

    def log_request(self, code="-", size="-"):
        # Keep the studio address visible. The base handler still prints errors.
        pass


def main():
    web_dir = Path(__file__).resolve().parents[1] / "web"
    if not (web_dir / "index.html").is_file():
        raise SystemExit("请先完整解压代码包，再打开画室。")
    handler = partial(StudioFiles, directory=str(web_dir))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"画中四时  {url}", flush=True)
        print("作画时请保留此窗口。导出作品后可按 Ctrl+C 结束。", flush=True)
        Thread(target=webbrowser.open_new_tab, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
