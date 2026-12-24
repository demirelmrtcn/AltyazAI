"""Ollama durum ve indirme: yerel sahte sunucu."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from altyazai import ollama as O
from altyazai.config import Config


@pytest.fixture
def server():
    state = {"lines": [], "hang": False, "closed": threading.Event()}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"models": [{"name": "a:latest"}]}).encode())

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            for line in state["lines"]:
                self.wfile.write(json.dumps(line).encode() + b"\n")
            self.wfile.flush()
            if state["hang"]:  # akış durdu: istemci kapatınca okuma biter
                self.connection.settimeout(10)
                if self.connection.recv(1) == b"":
                    state["closed"].set()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["cfg"] = Config(ollama_url=f"http://127.0.0.1:{srv.server_address[1]}")
    yield state
    srv.shutdown()
    srv.server_close()


def layer(d, done, total):
    return {"status": f"pulling {d}", "digest": d, "total": total, "completed": done}


def test_status(server):
    assert O.status(server["cfg"], "a") == "ok" and O.status(server["cfg"], "b") == "no_model"
    assert O.status(Config(ollama_url="http://127.0.0.1:1"), "a") == "no_server"


def test_pull_progress_is_aggregated_and_monotonic(server):
    server["lines"] = [{"status": "pulling manifest"}, layer("x", 50, 100), layer("x", 100, 100), layer("y", 0, 100),
                       layer("y", 100, 100), {"status": "success"}]
    got = []
    O.pull(server["cfg"], "a", lambda s, f: got.append((s, f)), lambda: False)
    assert [f for _, f in got] == [None, 0.5, 1.0, 1.0, 1.0, 1.0] and got[0][0] == "Model bilgisi alınıyor"


@pytest.mark.parametrize("err, match", [("pull model manifest: file does not exist", "bulunamadı"),
                                        ("write: no space left on device", "yer yok"), ("boom", "indirilemedi: boom")])
def test_pull_stream_errors(server, err, match):
    server["lines"] = [{"status": "pulling manifest"}, {"error": err}]
    with pytest.raises(RuntimeError, match=match):
        O.pull(server["cfg"], "a", lambda *a: None, lambda: False)


def test_pull_truncated_and_no_server(server):
    with pytest.raises(RuntimeError, match="yarıda"):
        O.pull(server["cfg"], "a", lambda *a: None, lambda: False)
    with pytest.raises(RuntimeError, match="ulaşılamadı"):
        O.pull(Config(ollama_url="http://127.0.0.1:1"), "a", lambda *a: None, lambda: False)


def test_pull_cancel_closes_stalled_connection(server):
    server["lines"], server["hang"] = [layer("x", 1, 100)], True
    seen = threading.Event()
    t = time.monotonic()
    O.pull(server["cfg"], "a", lambda *a: seen.set(), seen.is_set)
    assert time.monotonic() - t < 3 and server["closed"].wait(3)
