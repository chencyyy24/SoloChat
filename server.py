import asyncio
import json
import logging
import os
import re
import sqlite3
from contextlib import asynccontextmanager, suppress
from ipaddress import ip_address
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

import store
from store import Transaction as Tx

connections: dict[WebSocket, str] = {}

# 仅专用进程启用穿透，避免把本机版的房间和凭证暴露给隧道。
SAKURA_HOST = os.environ.get("SOLOCHAT_SAKURA_HOST", "")
TRANSLATION_ENABLED = not SAKURA_HOST or os.environ.get("SOLOCHAT_SAKURA_TRANSLATION") == "1"
if SAKURA_HOST:
    if not re.fullmatch(r"[a-z0-9-]+\.[a-z0-9-]+\.nyat\.app:[1-9][0-9]{0,4}", SAKURA_HOST):
        raise ValueError("请配置 Sakura 子域名和公网端口")
    if int(SAKURA_HOST.split(":")[1]) > 65535 or store.DATA.resolve() == Path(".local").resolve():
        raise ValueError("请检查公网端口和独立数据目录")
# Cookie 不按端口隔离，同时运行翻译体验版时，避免覆盖 8765 的匿名凭证。
COOKIE = "__Host-solo" if SAKURA_HOST else ("solo-preview" if os.getenv("SOLOCHAT_PREVIEW") == "1" else "solo")


async def push(ws, event):
    try:
        await asyncio.wait_for(ws.send_json({"v": 1, **event}), 2)
    except (RuntimeError, OSError, TimeoutError):
        connections.pop(ws, None)


async def execute(action, token="", **params):
    result, events = await asyncio.to_thread(store.run, action, token, **params)
    # 推送仅提示重新同步，鉴权后的 HTTP 接口负责分页补漏。
    for users, event, rid in events:
        await asyncio.gather(*(push(ws, {"event": event, "room": rid})
                               for ws, uid in list(connections.items()) if uid in users))
    return result


async def sweep():
    while True:
        await asyncio.sleep(10)
        try:
            await execute(Tx.cleanup)
        except sqlite3.Error:
            logging.error("过期清理失败，将在下个周期重试")


@asynccontextmanager
async def lifespan(app):
    store.initialize()
    await execute(Tx.cleanup)
    task = asyncio.create_task(sweep())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=(
    [SAKURA_HOST.split(":")[0]] if SAKURA_HOST else ["localhost", "127.0.0.1"]))


def valid_tunnel(req):
    # 自动 HTTPS 在本机 frpc 终止 TLS。限定直连来源、外部 Host（含端口）和协议。
    return (req.client and req.client.host == "127.0.0.1"
            and req.headers.getlist("host") == [SAKURA_HOST]
            and req.headers.getlist("x-forwarded-proto") == ["https"])


def same_origin(req):
    scheme = "https" if SAKURA_HOST or req.url.scheme in ("https", "wss") else "http"
    host = req.headers.get("host")
    return bool(host) and req.headers.getlist("origin") == [f"{scheme}://{host}"]


@app.middleware("http")
async def protect(request: Request, call_next):
    if SAKURA_HOST and not valid_tunnel(request):
        return JSONResponse({"error": "隧道来源无效"}, 403)
    if request.method not in ("GET", "HEAD"):
        if not same_origin(request):
            return JSONResponse({"error": "来源无效"}, 403)
        length = request.headers.get("content-length", "0")
        if len(length) > 6 or not length.isdecimal() or int(length) > 16384 or "transfer-encoding" in request.headers:
            return JSONResponse({"error": "请求过大"}, 413)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    sockets = f"wss://{SAKURA_HOST}" if SAKURA_HOST else "ws://127.0.0.1:* ws://localhost:*"
    worker_policy = "script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; " if TRANSLATION_ENABLED else ""
    response.headers["Content-Security-Policy"] = (
        f"default-src 'self'; {worker_policy}connect-src 'self' {sockets}; "
        "style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"error": "输入格式有误"}, 422)


def response(data):
    if "error" in data:
        return JSONResponse({"error": data["error"]}, data["status"])
    return data


def authorized(tx, method, rid=None, **params):
    if not tx.uid:
        return store.error(401, "身份已失效，请刷新")
    if rid is None:
        return method(tx, **params)
    room = tx.get_room(str(rid))
    if not room or (not room["guest"] and method != Tx.destroy):
        return store.error(404, "聊天已结束或不可用")
    return method(tx, room, **params)


async def api(req, method, rid=None, **params):
    return response(await execute(authorized, req.cookies.get(COOKIE), method=method, rid=rid, **params))


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Profile(Input):
    avatar: int
    alias: int


class Key(Input):
    key: str = Field(max_length=4096)


class Create(Key):
    days: Literal[1, 3, 7]


class Join(Key):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Attempt(Input):
    mid: UUID = Field(strict=False)
    attempt: UUID = Field(strict=False)


class Message(Attempt):
    v: Literal[1]
    event: Literal["message"]
    room: UUID
    payload: str = Field(max_length=20000)


class Receipt(Input):
    seq: int = Field(gt=0, le=2**53)
    mid: UUID = Field(strict=False)
    read: bool


@app.post("/api/token")
async def login(request: Request):
    token = request.cookies.get(COOKIE)
    ip = request.client.host
    if SAKURA_HOST:
        # 仅使用最后一跳 frpc 追加的地址做限流，不采信客户端提供的前缀。
        with suppress(ValueError, IndexError):
            ip = str(ip_address(request.headers.getlist("x-forwarded-for")[-1].split(",")[-1].strip()))
    data = await execute(Tx.login, token, ip=ip)
    if "error" in data:
        return response(data)
    cookie = data.pop("cookie", token)
    res = JSONResponse(data)
    res.set_cookie(COOKIE, cookie, httponly=True, samesite="strict", max_age=30*86400,
                   secure=bool(SAKURA_HOST) or request.url.scheme == "https")
    return res


@app.get("/api/profile/assets")
def assets():
    return {"avatars": store.AVATARS, "names": store.NAMES}


@app.patch("/api/profile")
async def profile(request: Request, body: Profile):
    return await api(request, Tx.update, **body.model_dump())


@app.get("/api/conversations")
async def snapshot(request: Request):
    return await api(request, Tx.snapshot)


@app.post("/api/rooms")
async def create(request: Request, body: Create):
    return await api(request, Tx.create, **body.model_dump())


@app.post("/api/rooms/join")
async def join(request: Request, body: Join):
    return await api(request, Tx.join, **body.model_dump())


@app.delete("/api/rooms/{rid}")
async def destroy(request: Request, rid: UUID):
    return await api(request, Tx.destroy, rid)


@app.get("/api/rooms/{rid}/{collection}")
async def deliveries(request: Request, rid: UUID, collection: Literal["pending", "deliveries"], cursor: int = 0):
    if not 0 <= cursor <= 2**53:
        return JSONResponse({"error": "分页位置无效"}, 422)
    return await api(request, Tx.deliveries, rid, pending=collection == "pending", cursor=cursor)


@app.post("/api/rooms/{rid}/receipt")
async def receipt(request: Request, rid: UUID, body: Receipt):
    return await api(request, Tx.receipt, rid, **body.model_dump(mode="json"))


@app.post("/api/rooms/{rid}/{op}")
async def attempt(request: Request, rid: UUID, op: Literal["prepare", "cancel"], body: Attempt):
    return await api(request, Tx.submit, rid, op=op, **body.model_dump(mode="json"))


def socket_login(tx):
    if tx.uid and tx.limit("ws:"+tx.uid, 60):
        return tx.uid


@app.websocket("/ws")
async def socket(ws: WebSocket):
    if SAKURA_HOST and not valid_tunnel(ws):
        await ws.close(code=1008)
        return
    token = ws.cookies.get(COOKIE)
    uid = await execute(socket_login, token) if same_origin(ws) else None
    if not uid:
        await ws.close(code=1008)
        return
    await ws.accept()
    connections[ws] = uid
    try:
        while ws in connections:
            raw = await ws.receive_text()
            if raw == "ping":
                await push(ws, {"event": "pong"})
                continue
            msg = Message.model_validate_json(raw)
            result = await execute(authorized, token, method=Tx.submit, rid=msg.room, op="send",
                                   mid=str(msg.mid), attempt=str(msg.attempt), payload=msg.payload)
            await push(ws, {"event": "ack", "room": str(msg.room), "mid": str(msg.mid),
                            "attempt": str(msg.attempt), **result})
    except (ValidationError, KeyError):
        await ws.close(code=1008)
    except WebSocketDisconnect:
        pass
    finally:
        connections.pop(ws, None)


class ModelFiles(StaticFiles):
    """只开放版本清单中的资源，拦截临时下载文件和目录下的其他内容。"""

    def __init__(self):
        super().__init__(directory="models", check_dir=False)
        manifest = json.loads(Path("src/translation/manifest.json").read_text(encoding="utf-8"))
        self.allowed = {item["hash"] for pair in manifest.values() for item in pair["files"].values()}

    async def get_response(self, path, scope):
        if path not in self.allowed:
            return JSONResponse({"error": "资源不可用"}, 404)
        return await super().get_response(path, scope)


# 外网版单独构建，保留 dist 供回退。常规本机构建不会替换线上页面。
if TRANSLATION_ENABLED:
    app.mount("/models", ModelFiles())
frontend = "dist-local"
if SAKURA_HOST:
    frontend = "dist-sakura" if TRANSLATION_ENABLED else "dist"
app.mount("/", StaticFiles(directory=frontend, html=True, check_dir=False))
