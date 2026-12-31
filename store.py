"""SQLite 是房间、限流和投递状态的唯一事实源。时间统一用 UTC 毫秒。"""
import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

DATA = Path(os.getenv("SOLOCHAT_DATA", ".local"))
MINUTE = 60_000
DAY = 1440 * MINUTE
NAMES = ["西瓜", "小熊", "橘子", "兔子", "星河", "青柠", "云朵", "海盐", "松果", "布丁", "桃子", "小鹿"]
AVATARS = ["🐻", "🐰", "🐱", "🐧", "🦊", "🐼", "🐨", "🐳", "🐸", "🐶", "🐯", "🐹"]
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS devices(
 id TEXT PRIMARY KEY, token BLOB UNIQUE, until INTEGER, avatar INTEGER, alias INTEGER,
 blocked INTEGER DEFAULT 0, strikes INTEGER DEFAULT 0, last_success INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rates(scope TEXT, at INTEGER);
CREATE INDEX IF NOT EXISTS window ON rates(scope,at);
CREATE TABLE IF NOT EXISTS rooms(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, guest TEXT, owner_key TEXT, guest_key TEXT,
 code BLOB UNIQUE, created INTEGER, join_until INTEGER, expires INTEGER, seq INTEGER DEFAULT 0,
 CHECK(owner != guest), CHECK((guest IS NULL) = (code IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS owned ON rooms(owner);
CREATE INDEX IF NOT EXISTS joined ON rooms(guest);
CREATE TABLE IF NOT EXISTS attempts(
 room TEXT REFERENCES rooms ON DELETE CASCADE, sender TEXT, mid TEXT, attempt TEXT, until INTEGER,
 PRIMARY KEY(room,sender,mid,attempt)
);
CREATE TABLE IF NOT EXISTS deliveries(
 room TEXT REFERENCES rooms ON DELETE CASCADE, seq INTEGER, sender TEXT, mid TEXT,
 accepted INTEGER, received INTEGER, seen INTEGER,
 PRIMARY KEY(room,seq), UNIQUE(room,sender,mid)
);
CREATE TABLE IF NOT EXISTS pending(
 room TEXT, seq INTEGER, payload TEXT NOT NULL, PRIMARY KEY(room,seq),
 FOREIGN KEY(room,seq) REFERENCES deliveries ON DELETE CASCADE
);
"""


def now():
    return time.time_ns() // 1_000_000


def connect():
    db = sqlite3.connect(DATA / "chat.sqlite3", timeout=4)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA secure_delete=ON")
    return db


def initialize():
    DATA.mkdir(exist_ok=True, parents=True)
    key_file = DATA / "server.key"
    if not key_file.exists():
        with key_file.open("xb") as f:
            f.write(secrets.token_bytes(32))
    global pepper
    pepper = key_file.read_bytes()
    with closing(connect()) as db:
        db.executescript(SCHEMA)


def digest(value):
    return hmac.digest(pepper, value.encode(), hashlib.sha256)


def valid_packet(encoded, tag):
    try:
        data = base64.b64decode(encoded, validate=True)
        return len(data) >= 100 and data[0] == (192 | tag)
    except ValueError:
        return False


def run(action, token="", **params):
    with closing(connect()) as db, db:
        # 先取得写锁再读取时间、资格与名额。业务拒绝仍提交限流和过期清理。
        db.execute("BEGIN IMMEDIATE")
        tx = Transaction(db, token)
        result = action(tx, **params)
        return result, tx.events


def error(status, detail):
    return {"error": detail, "status": status}


class Transaction:
    def __init__(self, db, token):
        self.db = db
        self.at = now()
        self.events = []
        self.device = self.one("SELECT * FROM devices WHERE token=? AND until>?",
                               digest(token), self.at) if token else None
        self.uid = self.device["id"] if self.device else None
        for room in db.execute("SELECT * FROM rooms WHERE expires<=? OR (guest IS NULL AND join_until<=?)",
                               (self.at, self.at)):
            self.notify(room, "room_expired")
        db.execute("DELETE FROM rooms WHERE expires<=? OR (guest IS NULL AND join_until<=?)",
                   (self.at, self.at))

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def notify(self, room, event):
        self.events.append(([room["owner"], room["guest"]], event, room["id"]))

    def limit(self, scope, count, window=MINUTE):
        hits = self.one("SELECT count(*) FROM rates WHERE scope=? AND at>?", scope, self.at-window)[0]
        if hits >= count:
            return False
        self.db.execute("INSERT INTO rates VALUES(?,?)", (scope, self.at))
        return True

    def cleanup(self):
        self.db.execute("DELETE FROM rates WHERE at<=?", (self.at-5*MINUTE,))
        self.db.execute("DELETE FROM attempts WHERE until<?", (self.at-MINUTE,))
        self.db.execute("DELETE FROM devices WHERE until<=?", (self.at,))
        return {}

    def profile(self, uid):
        return dict(self.one("SELECT avatar,alias FROM devices WHERE id=?", uid))

    def login(self, ip):
        if self.uid:
            if not self.limit("renew:"+self.uid, 60):
                return error(429, "请求频繁，请稍后再试")
            self.db.execute("UPDATE devices SET until=? WHERE id=?", (self.at+30*DAY, self.uid))
            return {"id": self.uid}
        if not self.limit("issue:"+digest(ip).hex(), 30, 5*MINUTE):
            return error(429, "当前网络申请身份过于频繁")
        token = secrets.token_urlsafe(32)
        uid = str(uuid.uuid4())
        self.db.execute("INSERT INTO devices(id,token,until,avatar,alias) VALUES(?,?,?,?,?)",
                        (uid, digest(token), self.at+30*DAY, secrets.randbelow(len(AVATARS)),
                         secrets.randbelow(len(NAMES))))
        return {"id": uid, "cookie": token}

    def update(self, avatar, alias):
        if avatar not in range(len(AVATARS)) or alias not in range(len(NAMES)):
            return error(400, "请选择内置素材")
        self.db.execute("UPDATE devices SET avatar=?, alias=? WHERE id=?", (avatar, alias, self.uid))
        for r in self.rooms():
            self.notify(r, "profile")
        return {}

    def rooms(self):
        return self.db.execute("SELECT * FROM rooms WHERE owner=? OR guest=?", (self.uid, self.uid))

    def get_room(self, rid):
        return self.one("SELECT * FROM rooms WHERE id=? AND (owner=? OR guest=?)", rid, self.uid, self.uid)

    def snapshot(self):
        rooms = []
        for r in self.rooms():
            creator = r["owner"] == self.uid
            peer = r["guest"] if creator else r["owner"]
            rooms.append(dict(id=r["id"], created=r["created"], expires=r["expires"],
                              joinUntil=r["join_until"], peer=self.profile(peer) if peer else None,
                              publicKey=r["owner_key" if creator else "guest_key"],
                              peerKey=r["guest_key" if creator else "owner_key"], seq=r["seq"]))
        return dict(id=self.uid, profile=self.profile(self.uid), rooms=rooms, time=self.at)

    def create(self, days, key):
        if not self.limit("create:"+self.uid, 20, 5*MINUTE):
            return error(429, "创建过于频繁，请稍后再试")
        if len(list(self.rooms())) >= 10:
            return error(409, "有效聊天已达 10 个")
        if not valid_packet(key, 6):
            return error(400, "无效公钥")
        rid = str(uuid.uuid4())
        for _ in range(20):
            code = f"{secrets.randbelow(1_000_000):06d}"
            if not self.one("SELECT 1 FROM rooms WHERE code=?", digest(code)):
                break
        else:
            return error(503, "请稍后重试")
        self.db.execute("""INSERT INTO rooms(id,owner,owner_key,code,created,join_until,expires)
                           VALUES(?,?,?,?,?,?,?)""",
                        (rid, self.uid, key, digest(code), self.at, self.at+10*MINUTE, self.at+days*DAY))
        self.notify(self.get_room(rid), "created")
        return {"id": rid, "code": code}

    def join(self, code, key):
        scope = "join:"+self.uid
        if self.at < self.device["blocked"] or not self.limit(scope, 5, 5*MINUTE):
            return error(429, "加入过于频繁，请稍后再试")
        r = self.one("SELECT * FROM rooms WHERE code=?", digest(code))
        if (not r or r["owner"] == self.uid or len(list(self.rooms())) >= 10
                or not valid_packet(key, 6) or key == r["owner_key"]):
            failures = self.one("SELECT count(*) FROM rates WHERE scope=? AND at>?",
                                scope, max(self.at-5*MINUTE, self.device["last_success"]))[0]
            if failures >= 5:
                delay = min(30 * MINUTE * 2 ** min(self.device["strikes"], 6), DAY)
                self.db.execute("UPDATE devices SET blocked=?, strikes=strikes+1 WHERE id=?",
                                (self.at+delay, self.uid))
            return error(409, "无法加入，请检查号码或稍后再试")
        changed = self.db.execute("""UPDATE rooms SET guest=?,guest_key=?,code=NULL
                                    WHERE id=? AND guest IS NULL AND join_until>?""",
                                  (self.uid, key, r["id"], now()))
        if not changed.rowcount:
            return error(409, "无法加入，请检查号码或稍后再试")
        self.db.execute("UPDATE devices SET last_success=? WHERE id=?", (self.at, self.uid))
        self.notify(self.get_room(r["id"]), "peer_joined")
        return {"id": r["id"]}

    def destroy(self, room):
        self.db.execute("DELETE FROM rooms WHERE id=?", (room["id"],))
        self.notify(room, "room_destroyed")
        return {}

    def deliveries(self, room, cursor, pending):
        # 两个方向均只返回元数据。只有收件人能另外拉取未签收的密文。
        cols = "d.seq,d.mid,d.sender=? AS mine,d.accepted,d.received,d.seen"
        sql = f"SELECT {cols} FROM deliveries d WHERE d.room=? AND d.seq>?"
        if pending:
            sql = f"""SELECT {cols}, p.payload FROM deliveries d JOIN pending p USING(room,seq)
                      WHERE d.room=? AND d.seq>? AND d.sender<>?"""
        args = [self.uid, room["id"], cursor]
        if pending:
            args.append(self.uid)
        return [dict(r) for r in self.db.execute(sql+" ORDER BY d.seq LIMIT 100", args)]

    def submit(self, room, mid, attempt, op, payload=None):
        rid = room["id"]
        args = (rid, self.uid, mid, attempt)
        result = self.one("SELECT seq,accepted,seen FROM deliveries WHERE room=? AND sender=? AND mid=?",
                          *args[:3])
        if result:
            return dict(result)
        # 对账和取消原子化。即使 prepare 迟到也不能重开同一次尝试。
        if op == "cancel":
            if not self.limit("cancel:"+self.uid, 120):
                return error(429, "对账频繁，请稍后重试")
            self.db.execute("INSERT OR REPLACE INTO attempts VALUES(?,?,?,?,?)", (*args, self.at))
            return {"failed": True}
        if op == "prepare":
            if not self.limit("send:"+self.uid, 10, 5000):
                return error(429, "发送过快，请稍后重试")
            self.db.execute("INSERT OR IGNORE INTO attempts VALUES(?,?,?,?,?)", (*args, self.at+5000))
            return {}
        ticket = self.one("SELECT until FROM attempts WHERE room=? AND sender=? AND mid=? AND attempt=?", *args)
        if not ticket or ticket[0] <= now():
            return error(409, "本次发送已超时")
        self.db.execute("DELETE FROM attempts WHERE room=? AND sender=? AND mid=? AND attempt=?", args)
        if not valid_packet(payload, 1):
            return error(400, "密文格式错误")
        if self.one("SELECT count(*) FROM pending WHERE room=?", rid)[0] >= 500:
            return error(409, "待接收队列已满")
        seq = room["seq"] + 1
        self.db.execute("UPDATE rooms SET seq=? WHERE id=?", (seq, rid))
        self.db.execute("INSERT INTO deliveries VALUES(?,?,?,?,?,NULL,NULL)", (rid, seq, self.uid, mid, self.at))
        self.db.execute("INSERT INTO pending VALUES(?,?,?)", (rid, seq, payload))
        if now() >= min(ticket[0], room["expires"]):
            self.db.rollback()
            self.events.clear()
            return error(409, "本次发送已超时")
        self.notify(room, "message")
        return {"seq": seq, "accepted": self.at}

    def receipt(self, room, seq, mid, read):
        args = (room["id"], seq)
        d = self.one("SELECT * FROM deliveries WHERE room=? AND seq=?", *args)
        if not d or d["sender"] == self.uid or d["mid"] != mid:
            return error(404, "投递不存在")
        if read:
            if not d["received"]:
                return error(409, "等待接收确认")
            if not d["seen"]:
                self.db.execute("UPDATE deliveries SET seen=? WHERE room=? AND seq=?", (self.at, *args))
                self.notify(room, "read_receipt")
        elif not d["received"]:
            self.db.execute("UPDATE deliveries SET received=? WHERE room=? AND seq=?", (self.at, *args))
            self.db.execute("DELETE FROM pending WHERE room=? AND seq=?", args)
            self.notify(room, "receive_confirmed")
        return {}
