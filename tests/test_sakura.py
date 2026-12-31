"""在临时端口模拟本机 SakuraFrp 转发，不依赖公网或真实账号。"""
import json
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect


HOST = "solo.example.nyat.app:12345"


def test_sakura_origin(monkeypatch, request):
    monkeypatch.setenv("SOLOCHAT_SAKURA_HOST", HOST)
    url, _ = request.getfixturevalue("service")
    port = urlsplit(url).port
    origin = "https://" + HOST

    def login(host=HOST, proto="https", origins=(origin,)):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.putrequest("POST", "/api/token", skip_host=True)
            conn.putheader("Host", host)
            conn.putheader("X-Forwarded-Proto", proto)
            for value in origins:
                conn.putheader("Origin", value)
            conn.putheader("Content-Length", "0")
            conn.endheaders()
            reply = conn.getresponse()
            reply.read()
            return reply
        finally:
            conn.close()

    for origins in [(), (origin, origin), ("http://" + HOST,), (origin + "0",), ("https://example.org",)]:
        assert login(origins=origins).status == 403
    assert login(host="127.0.0.1").status == 403
    assert login(host=HOST.split(":")[0]).status == 403
    assert login(proto="http").status == 403
    reply = login()
    assert reply.status == 200
    assert "wss://" + HOST in reply.getheader("Content-Security-Policy")
    cookie = reply.getheader("Set-Cookie")
    assert cookie.startswith("__Host-solo=")
    assert all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"))

    # 实际 TCP 仅连接本机测试服务，WebSocket 的 Host 保持公网值。
    def socket(source):
        return connect("ws://" + HOST + "/ws", address=("127.0.0.1", port), proxy=None,
                       origin=source, additional_headers={"Cookie": cookie.split(";")[0],
                                                         "X-Forwarded-Proto": "https"})

    with pytest.raises(InvalidStatus) as error:
        socket("https://example.org")
    assert error.value.response.status_code == 403
    with socket(origin) as ws:
        ws.send("ping")
        assert json.loads(ws.recv(timeout=3))["event"] == "pong"


def test_sakura_translation(monkeypatch, request):
    monkeypatch.setenv("SOLOCHAT_SAKURA_HOST", HOST)
    monkeypatch.setenv("SOLOCHAT_SAKURA_TRANSLATION", "1")
    url, _ = request.getfixturevalue("service")
    port = urlsplit(url).port

    def get(path, method="GET"):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True)
            conn.putheader("Host", HOST)
            conn.putheader("X-Forwarded-Proto", "https")
            conn.endheaders()
            reply = conn.getresponse()
            reply.read()
            return reply
        finally:
            conn.close()

    manifest = json.loads(Path("src/translation/manifest.json").read_text(encoding="utf-8"))
    allowed = next(iter(manifest["enzh"]["files"].values()))["hash"]
    reply = get("/models/" + allowed, "HEAD")
    assert reply.status == 200
    csp = reply.getheader("Content-Security-Policy")
    assert "worker-src 'self' blob:" in csp and "'wasm-unsafe-eval'" in csp
    assert get("/models/not-in-manifest.bin").status == 404
