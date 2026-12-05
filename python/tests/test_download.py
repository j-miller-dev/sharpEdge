import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sharpedge.moneypuck.download import fetch

STAMP = "Fri, 04 Dec 2026 08:40:35 GMT"


@pytest.fixture
def server(tmp_path):
    zpath = tmp_path / "data.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("data.csv", "a,b\n1,2\n")
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(dict(self.headers))
            if self.headers.get("If-Modified-Since") == STAMP:
                self.send_response(304)
                self.end_headers()
                return
            body = zpath.read_bytes()
            self.send_response(200)
            self.send_header("Last-Modified", STAMP)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/data.zip", hits
    srv.shutdown()


def test_download_unzips_then_skips_when_not_modified(server, tmp_path):
    url, hits = server
    cache = tmp_path / "cache"

    first = fetch(url, cache)
    assert first.changed and first.last_modified == STAMP
    assert first.path.read_text() == "a,b\n1,2\n"
    assert "sharpedge" in hits[0]["User-Agent"]

    second = fetch(url, cache, last_modified=first.last_modified)
    assert not second.changed
    assert hits[1]["If-Modified-Since"] == STAMP
    assert second.path == first.path and second.path.exists()


def test_force_ignores_conditional_headers(server, tmp_path):
    url, hits = server
    cache = tmp_path / "cache"
    fetch(url, cache)
    again = fetch(url, cache, last_modified=STAMP, force=True)
    assert again.changed
    assert "If-Modified-Since" not in hits[1]
