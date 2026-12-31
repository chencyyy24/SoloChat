import json
import time
from pathlib import Path

from playwright.sync_api import expect

OUT = Path("output/playwright")


def click(page, label):
    page.get_by_role("button", name=label, exact=True).click()


def start(browser_profile, url, name, width=1280, drop=None):
    page = browser_profile(name, width)
    if drop:
        def route(ws):
            upstream = ws.connect_to_server()

            def relay(raw):
                if json.loads(raw)["event"] not in drop:
                    ws.send(raw)
            upstream.on_message(relay)
        page.route_web_socket("**/ws", route)
    page.goto(url)
    page.locator(".shell").wait_for()
    expect(page.locator(".toast")).to_have_count(0)
    return page


def create(page):
    click(page, "新建或加入聊天")
    page.locator("dialog").get_by_text("创建聊天").click()
    click(page, "3 天")
    expect(page.get_by_text("聊天有效期从创建时开始计算")).to_have_count(0)
    click(page, "生成通讯号码")
    return page.locator(".code").inner_text()


def join(page, code):
    click(page, "加入聊天")
    page.locator("#code").fill(code)
    click(page, "确认加入")
    page.locator("textarea").wait_for()


def send(page, text):
    page.locator("textarea").fill(text)
    page.locator("textarea").press("Enter")
    expect(page.locator(".bubble").last).to_have_text(text)


def test_responsive_layout(browser_profile, service):
    """空首页、弹窗和长消息在窄屏不应挤出视口。"""
    url, _ = service
    a = start(browser_profile, url, "creator", 320)
    expect(a.locator(".list-title")).to_have_text("消息")
    expect(a.locator(".welcome h1")).to_have_text("SoloChat")
    expect(a.locator("aside footer, .welcome > p")).to_have_count(0)

    def check_width(page):
        assert page.evaluate("""() => [...document.querySelectorAll(
            'body, .shell, .welcome, .invitation, dialog[open], .composer, .stream, .settings-body, .settings-content'
        )].every(el => el.scrollWidth <= el.clientWidth)""")

    for width, height in [(320, 568), (667, 375), (768, 1024), (1440, 900)]:
        a.set_viewport_size({"width": width, "height": height})
        check_width(a)
        for label in ("创建聊天", "加入聊天"):
            expect(a.get_by_role("button", name=label, exact=True)).to_be_in_viewport(ratio=1)
    a.set_viewport_size({"width": 320, "height": 568})
    click(a, "设置")
    expect(a.locator("dialog[open]")).to_have_count(1)
    for sub in ("项目地址", "联系作者"):
        click(a, sub)
        check_width(a)
        click(a, "返回设置")
    click(a, "关闭")
    click(a, "更换头像和代称")
    check_width(a)
    click(a, "关闭")
    code = create(a)
    expect(a.locator(".code")).to_be_in_viewport()
    expect(a.locator(".invitation h2, .invitation p")).to_have_count(0)
    expect(a.get_by_role("button", name="复制号码")).to_be_in_viewport()
    check_width(a)
    a.screenshot(path=OUT / "waiting.png")
    b = start(browser_profile, url, "guest", 375)
    join(b, code)
    a.locator("textarea").wait_for()
    expect(a.locator(".stream .secure")).to_have_count(0)
    send(b, "我还有五分钟就到。")
    expect(a.locator(".bubble")).to_have_count(1)
    send(a, "好，我到门口等你。")
    a.get_by_label("对方已读").wait_for()
    a.locator("textarea").fill("明天见！\n" + "a" * 200)
    expect(a.locator(".composer small")).to_have_count(0)
    check_width(a)
    expect(a.get_by_role("button", name="发送", exact=True)).to_be_in_viewport()
    a.screenshot(path=OUT / "narrow-chat.png")
    a.locator("textarea").fill("")
    a.set_viewport_size({"width": 1024, "height": 768})
    click(a, "设置")
    expect(a.locator("dialog[open]")).to_have_count(0)
    expect(a.locator("aside")).to_be_visible()
    expect(a.locator("main.settings-main")).to_be_visible()
    for sub in ("项目地址", "联系作者"):
        click(a, sub)
        check_width(a)
        click(a, "返回设置")
    a.locator(".row").first.click()
    expect(a.locator("main.settings-main")).to_have_count(0)
    a.set_viewport_size({"width": 1280, "height": 800})
    expect(a.locator(".row[aria-current=true]")).to_be_visible()
    expect(a.locator(".list-title")).to_have_text("消息")
    a.screenshot(path=OUT / "threads-desktop.png")
    b.screenshot(path=OUT / "threads-mobile.png")


def test_offline(browser_profile, service):
    url, query = service
    a = start(browser_profile, url, "a")
    a.screenshot(path=OUT / "home.png")
    code = create(a)
    a.reload()
    a.locator(".row").click()
    expect(a.locator(".code")).to_have_text(code)
    a.context.close()
    b = start(browser_profile, url, "b", 375, {"ack"})
    b.screenshot(path=OUT / "mobile.png")
    join(b, code)
    text = "离线测试☀"
    begin = time.monotonic()
    send(b, text)
    b.get_by_label("发送成功").wait_for()
    assert 5 <= time.monotonic() - begin < 9
    rows = query("select payload from pending")
    assert len(rows) == 1 and text not in rows[0][0]
    b.context.close()
    a = start(browser_profile, url, "a")
    expect(a.locator(".badge")).to_have_text("1")
    assert not query("select * from pending")
    assert query("select seq,seen from deliveries") == [(1, None)]
    a.context.close()
    a = start(browser_profile, url, "a")
    b = start(browser_profile, url, "b", 375)
    b.locator(".row").click()
    b.get_by_label("发送成功").wait_for()
    expect(a.locator(".badge")).to_have_text("1")
    a.locator(".row").click()
    expect(a.locator(".bubble")).to_have_text(text)
    b.get_by_label("对方已读").wait_for()
    send(a, "收到 <b>原样展示</b>")
    a.get_by_label("对方已读").wait_for()
    expect(b.locator(".bubble")).to_have_count(2)
    assert b.evaluate("document.body.scrollWidth") == 375
    b.screenshot(path=OUT / "mobile-chat.png")
    a.screenshot(path=OUT / "desktop-chat.png")
    c = start(browser_profile, url, "c")
    expect(c.locator(".row")).to_have_count(0)
    rid = query("select id from rooms")[0][0]
    origin = {"Origin": url}
    assert c.request.delete(f"{url}/api/rooms/{rid}", headers=origin).status == 404
    assert c.request.get(f"{url}/api/rooms/{rid}/pending").status == 404
    assert c.request.patch(url + "/api/profile", data={"alias": 300, "avatar": 1}, headers=origin).status == 400
    assert c.request.post(url + "/api/token", headers={"Origin": "https://example.org"}).status == 403
    click(b, "销毁聊天")
    click(b, "取消")
    expect(b.locator(".bubble")).to_have_count(2)
    click(b, "销毁聊天")
    click(b, "确认销毁")
    for page in [a, b]:
        expect(page.locator(".row")).to_have_count(0)
        expect(page.locator(".bubble")).to_have_count(0)
    assert not query("select * from deliveries")


def test_tabs_and_receipt_before_reconciliation(browser_profile, service):
    url, query = service
    a = start(browser_profile, url, "a")
    click(a, "更换头像和代称")
    a.locator(".avatars button").first.click()
    click(a, "小鹿")
    click(a, "保存")
    expect(a.locator(".profile")).to_contain_text("小鹿")
    code = create(a)
    b = start(browser_profile, url, "b", 390, {"ack"})
    join(b, code)
    expect(b.locator(".chat-header")).to_contain_text("小鹿")
    a.locator("textarea").wait_for()
    b.locator("textarea").fill("🌱" * 2001)
    expect(b.get_by_role("button", name="发送", exact=True)).to_be_disabled()
    send(b, "🌱" * 2000)
    expect(a.locator(".bubble")).to_have_text("🌱" * 2000)
    for _ in range(25):
        if query("select seen from deliveries")[0][0]:
            break
        a.wait_for_timeout(100)
    assert not query("select * from pending")
    expect(b.get_by_text("确认中")).to_be_visible()
    b.get_by_label("对方已读").wait_for()
    assert len(query("select * from deliveries")) == 1
    tab = a.context.new_page()
    tab.goto(url)
    tab.locator(".row").click()
    send(a, "本机标签一")
    send(tab, "本机标签二")
    for page in [a, b, tab]:
        expect(page.locator(".bubble")).to_have_count(3)
    assert query("select seq from deliveries order by seq") == [(1,), (2,), (3,)]
    assert len(query("select * from devices")) == 2
    b.context.set_offline(True)
    click(a, "销毁聊天")
    click(a, "确认销毁")
    expect(tab.locator(".row")).to_have_count(0)
    b.context.set_offline(False)
    b.reload()
    expect(b.locator(".shell")).to_be_visible()
    expect(b.locator(".row")).to_have_count(0)


def test_retry_and_corruption(browser_profile, service):
    url, query = service
    a = start(browser_profile, url, "a")
    code = create(a)
    a.context.close()
    b = start(browser_profile, url, "b")
    join(b, code)
    b.route("**/prepare", lambda route: route.fulfill(status=429, json={"error": "测试拒绝"}))
    send(b, "手动重试")
    b.get_by_label("发送失败，点击重试").wait_for()
    assert not query("select * from pending")
    b.unroute("**/prepare")
    click(b, "发送失败，点击重试")
    b.get_by_label("发送成功").wait_for()
    expect(b.locator(".bubble")).to_have_count(1)
    payload = query("select payload from pending")[0][0]
    query("update pending set payload=?", (payload[:-10] + "AAAAAAAAAA",))
    a = start(browser_profile, url, "a")
    a.locator(".row").click()
    expect(a.locator(".error")).to_contain_text("校验")
    assert query("select received,seen from deliveries") == [(None, None)]
    expect(a.locator(".bubble")).to_have_count(0)
    query("update pending set payload=?", (payload,))
    a.route("**/receipt", lambda route: route.abort())
    a.reload()
    a.get_by_text("手动重试").first.wait_for()
    assert query("select received,seen from deliveries") == [(None, None)]
    a.unroute("**/receipt")
    a.reload()
    expect(a.locator(".badge")).to_have_text("1")
    a.locator(".row").click()
    expect(a.locator(".bubble")).to_have_count(1)
    b.get_by_label("对方已读").wait_for()
    assert not query("select * from pending")


def test_storage_failure_and_restart(browser_profile, service):
    url, query = service
    a = start(browser_profile, url, "a")
    b = start(browser_profile, url, "b")
    join(b, create(a))
    a.locator("textarea").wait_for()
    # 在真实浏览器中强制终止接收端的本地写事务。
    a.evaluate("""() => {
      const original = IDBObjectStore.prototype.put
      IDBObjectStore.prototype.put = function(...args) {
        const req = original.apply(this, args)
        this.transaction.abort()
        return req
      }
    }""")
    text = "本机存储中断测试-501"
    send(b, text)
    expect(a.locator(".error")).to_contain_text("本地保存失败")
    expect(a.locator(".bubble")).to_have_count(0)
    assert query("select received,seen from deliveries") == [(None, None)]
    assert len(query("select * from pending")) == 1
    a.context.close()
    b.context.close()
    query.restart()
    a = start(browser_profile, url, "a")
    expect(a.locator(".badge")).to_have_text("1")
    assert not query("select * from pending")
    a.context.close()
    b = start(browser_profile, url, "b")
    b.locator(".row").click()
    send(b, "到期前未接收")
    expect(b.get_by_label("发送成功")).to_have_count(2)
    b.context.close()
    assert len(query("select * from pending")) == 1
    for path in query.data.glob("chat.sqlite3*"):
        assert text.encode() not in path.read_bytes()
    query("update rooms set expires=0")
    query.restart()
    for table in ["pending", "deliveries", "rooms", "attempts"]:
        assert not query(f"select * from {table}")
    a = start(browser_profile, url, "a")
    expect(a.locator(".row")).to_have_count(0)
