# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Loopback-only fixture server. Counts every request per path so "zero
additional fetches" is a measured claim, and serves /resume.html as v1 or v2
according to a control file another process may flip."""
from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class _Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "MaezFixture/0"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(FIXTURES), **kw)

    def log_message(self, *_):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        with self.server.lock:
            self.server.counts[path] = self.server.counts.get(path, 0) + 1
        if path == "/redirect-to-long":
            # artifact-ingestion A5: redirect evidence must be preserved
            self.send_response(302)
            self.send_header("Location", "/long.html")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path.startswith("/ingest/"):
            # artifact-ingestion fixtures served with a DECLARED content type that
            # may disagree with the bytes (A9), from the sibling research package
            name = path.rsplit("/", 1)[-1]
            src = FIXTURES.parent.parent / "artifact_ingestion_v0" / "fixtures" / name
            if not src.is_file():
                self.send_error(404)
                return
            data = src.read_bytes()
            ctype = {"photo.jpg": "application/json", "data.json": "application/json",
                     "long.txt": "text/plain; charset=utf-8", "page.html": "text/html; charset=utf-8",
                     "pattern.png": "image/png"}.get(name, "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Fixture-Serial", str(self.server.counts[path]))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/resume.html":
            version = "v2" if self.server.control.is_file() and \
                self.server.control.read_text().strip() == "v2" else "v1"
            data = (FIXTURES / f"resume_{version}.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_header_no_cache = True
        super().do_GET()

    def end_headers(self):
        if getattr(self, "send_header_no_cache", False):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()


class FixtureServer:
    def __init__(self, *, control_file: Path):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.counts = {}
        self.httpd.lock = threading.Lock()
        self.httpd.control = Path(control_file)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self._t.start()
        return self

    def counts(self) -> dict:
        with self.httpd.lock:
            return dict(self.httpd.counts)

    def set_resume_version(self, version: str):
        self.httpd.control.write_text(version)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def main():
    """Standalone mode for the B6 interrupted phase: prints the port as JSON."""
    import sys, time
    srv = FixtureServer(control_file=Path(sys.argv[1])).start()
    print(json.dumps({"port": srv.port}), flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
