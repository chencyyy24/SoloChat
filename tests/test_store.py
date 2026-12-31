import base64
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

import store
from store import Transaction as Tx

# 仅验证事务和权限。浏览器测试另行生成真实密钥、签名和密文。
def packet(tag):
    return base64.b64encode(bytes([192 | tag]) + uuid4().bytes * 8).decode()


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'DATA', tmp_path)
    store.initialize()


def user():
    return store.run(Tx.login, ip="local")[0]["cookie"]


def create(token):
    return store.run(Tx.create, token, key=packet(6), days=1)[0]


def join(token, code):
    return store.run(Tx.join, token, code=code, key=packet(6))[0]


def test_race():
    a, b, c = user(), user(), user()
    r = create(a)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda token: join(token, r['code']), [b, c]))
    assert sum('id' in row for row in results) == 1
    assert 'error' in join(user(), r['code'])
    for _ in range(8):
        create(a)
    other = create(b)
    with ThreadPoolExecutor(2) as pool:
        tasks = [pool.submit(create, a), pool.submit(join, a, other['code'])]
        assert sum('id' in task.result() for task in tasks) == 1
    assert len(store.run(Tx.snapshot, a)[0]['rooms']) == 10


def test_late_and_duplicate():
    a, b = user(), user()
    r = create(a)
    join(b, r["code"])
    room = store.run(Tx.get_room, a, rid=r["id"])[0]
    args = dict(room=room, mid=str(uuid4()), attempt=str(uuid4()))
    def operation(op):
        return store.run(Tx.submit, a, op=op, payload=packet(1), **args)[0]
    operation("prepare")
    assert operation("cancel")["failed"]
    assert "error" in operation("send")
    args['attempt'] = str(uuid4())
    operation("prepare")
    assert operation("send")["seq"] == 1
    ack = dict(room=room, seq=1, mid=args['mid'])
    assert 'error' in store.run(Tx.receipt, a, read=False, **ack)[0]
    assert 'error' in store.run(Tx.receipt, b, read=True, **ack)[0]
    for read in [False, False, True]:
        assert store.run(Tx.receipt, b, read=read, **ack)[0] == {}
    assert operation("cancel")["seen"]
    assert operation("send")["seq"] == 1
    assert not store.run(Tx.deliveries, b, room=room, cursor=0, pending=True)[0]


def test_join_limit_and_session_renewal(monkeypatch):
    at = store.now()
    monkeypatch.setattr(store, "now", lambda: at)
    token = user()
    for minutes in (30, 60):
        for _ in range(5):
            assert join(token, "000000")["status"] == 409
        store.run(Tx.login, token, ip="local")
        at += minutes * store.MINUTE - 1
        assert join(token, "000000")["status"] == 429
        at += 1
    owner = user()
    for _ in range(5):
        assert "id" in join(token, create(owner)["code"])
    assert join(token, create(owner)["code"])["status"] == 429


def test_ip_and_quota_release():
    tokens = [user() for _ in range(30)]
    assert store.run(Tx.login, ip="local")[0]["status"] == 429
    a, b = tokens[:2]
    r = create(a)
    join(b, r["code"])
    room = store.run(Tx.get_room, a, rid=r["id"])[0]
    assert room["code"] is None
    for _ in range(9):
        create(a)
        create(b)
    assert "error" in create(a) and "error" in create(b)
    store.run(Tx.destroy, b, room=room)
    assert "id" in create(a) and "id" in create(b)


def test_expiry_reuse_and_permissions(monkeypatch):
    from server import authorized
    at = store.now()
    monkeypatch.setattr(store, "now", lambda: at)
    a, b, c = user(), user(), user()
    monkeypatch.setattr(store.secrets, "randbelow", lambda _: 7)
    old = create(a)
    assert old["code"] == "000007"
    at += 10 * store.MINUTE
    assert "error" in join(b, old["code"])
    assert not store.run(Tx.snapshot, a)[0]["rooms"]
    for days in (1, 3, 7):
        r = store.run(Tx.create, a, key=packet(6), days=days)[0]
        assert r["id"] != old["id"] and r["code"] == old["code"]
        at += 9 * store.MINUTE
        assert join(b, r["code"])["id"] == r["id"]
        args = dict(rid=r["id"], mid=str(uuid4()), attempt=str(uuid4()))
        for action in [Tx.destroy, Tx.submit, Tx.receipt, Tx.deliveries]:
            result = store.run(authorized, c, method=action, rid=r["id"])[0]
            assert result["status"] == 404
        for op in ["prepare", "send"]:
            assert "error" not in store.run(authorized, a, method=Tx.submit, op=op,
                                            payload=packet(1), **args)[0]
        at += days * store.DAY - 9 * store.MINUTE
        store.initialize()
        assert store.run(authorized, a, method=Tx.submit, op="send", **args)[0]["status"] == 404
        assert not store.run(Tx.snapshot, b)[0]["rooms"]
        for table in ["pending", "deliveries", "attempts", "rooms"]:
            assert store.run(Tx.one, a, sql=f"SELECT count(*) FROM {table}")[0][0] == 0


def test_send_limit_queue_and_timeout(monkeypatch):
    from server import authorized
    at = store.now()
    monkeypatch.setattr(store, "now", lambda: at)
    a, b = user(), user()
    r = create(a)
    join(b, r["code"])
    def operation(op):
        return store.run(authorized, a, method=Tx.submit, op=op, rid=r["id"],
                         payload=packet(1), mid=mid, attempt=str(attempt))[0]
    mid, attempt = str(uuid4()), uuid4()
    operation("prepare")
    at += 5000
    assert "error" in operation("send")
    for i in range(500):
        mid, attempt = str(uuid4()), uuid4()
        if i and i % 10 == 0:
            assert operation("prepare")["status"] == 429
            at += 5000
        operation("prepare")
        assert operation("send")["seq"] == i + 1
    mid, attempt = str(uuid4()), uuid4()
    at += 5000
    operation("prepare")
    assert "已满" in operation("send")["error"]
    assert store.run(Tx.one, a, sql="SELECT count(*) FROM pending")[0][0] == 500
