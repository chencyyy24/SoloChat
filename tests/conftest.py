import os
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

import pytest
from playwright.sync_api import sync_playwright


@pytest.fixture
def service(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    data = tmp_path / "server"
    env = dict(os.environ, SOLOCHAT_DATA=str(data))
    proc = None
    def restart():
        nonlocal proc
        if proc:
            proc.terminate()
            proc.wait()
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "server:app", "--port", str(port),
                                 "--no-access-log", "--no-proxy-headers", "--ws-max-size", "32768"], env=env)
        for _ in range(100):
            with socket.socket() as s:
                if not s.connect_ex(("127.0.0.1", port)):
                    break
            time.sleep(.1)
        else:
            raise RuntimeError("测试服务启动失败")

    try:
        restart()
        def query(sql, args=()):
            with closing(sqlite3.connect(data / "chat.sqlite3")) as db, db:
                return db.execute(sql, args).fetchall()

        query.restart = restart
        query.data = data
        yield f"http://127.0.0.1:{port}", query
    finally:
        if proc:
            proc.terminate()
            proc.wait()


@pytest.fixture
def browser_profile(tmp_path):
    with sync_playwright() as p:
        contexts = []

        def launch(name, width=1280):
            ctx = p.chromium.launch_persistent_context(tmp_path / name,
                viewport={"width": width, "height": 800}, headless=True,
                channel=os.getenv("SOLOCHAT_TEST_BROWSER") or None)
            contexts.append(ctx)
            page = ctx.pages[0]
            page.set_default_timeout(8000)
            page.on("pageerror", lambda exc: print("浏览器异常", exc))
            return page

        yield launch
        for ctx in contexts:
            ctx.close()
