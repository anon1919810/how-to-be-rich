"""Serve only the board and its read-only snapshot on the loopback interface."""
import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from snapshot import snapshot

WEB = Path(__file__).resolve().with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/board.css": ("board.css", "text/css"),
}


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, project=None, **kwargs):
        self.project = project
        super().__init__(*args, **kwargs)

    def reply(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}",
                        "127.0.0.1", "localhost"}:
            self.reply(403, "text/plain", b"Loopback hosts only")
            return
        path = urlsplit(self.path).path
        if path in ASSETS:
            name, content_type = ASSETS[path]
            self.reply(200, content_type, (WEB / name).read_bytes())
        elif path == "/api/strategy-board":
            try:
                body = json.dumps(snapshot(self.project), ensure_ascii=False, allow_nan=False)
                status = 200
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                status = 503
                body = json.dumps({"error": f"无法核验本地策略输出：{exc}"}, ensure_ascii=False)
            self.reply(status, "application/json", body.encode("utf-8"))
        else:
            self.reply(404, "text/plain", b"Unknown route")


def make_server(port, project=None):
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, project=project))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--project", type=Path, help="Local project containing outputs/ (default: synthetic demo)")
    args = parser.parse_args()
    with make_server(args.port, args.project) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
