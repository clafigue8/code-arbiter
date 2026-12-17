import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from arbiter import llm
from arbiter.config import Provider


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.seen = {"path": self.path, "auth": self.headers.get("Authorization"), "model": body["model"]}
        if body["model"] == "boom":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"fallo")
            return
        out = {"choices": [{"message": {"content": '{"ok": true}'}}],
               "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 500_000}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_chat_ok_with_cost_and_auth(server, monkeypatch):
    monkeypatch.setenv("TEST_KEY", "sk-test")
    p = Provider(name="p", base_url=server, model="m", api_key_env="TEST_KEY",
                 input_usd_per_mtok=2, output_usd_per_mtok=10)
    r = llm.chat(p, "sys", "user")
    assert llm.extract_json(r.text) == {"ok": True}
    assert r.cost_usd == pytest.approx(2 + 5)
    assert Handler.seen == {"path": "/v1/chat/completions", "auth": "Bearer sk-test", "model": "m"}


def test_chat_http_error(server):
    with pytest.raises(llm.LLMError, match="HTTP 500"):
        llm.chat(Provider(name="p", base_url=server, model="boom"), "s", "u")


def test_chat_unreachable():
    with pytest.raises(llm.LLMError, match="no se pudo conectar"):
        llm.chat(Provider(name="p", base_url="http://127.0.0.1:9/v1", model="m", timeout=2), "s", "u")
