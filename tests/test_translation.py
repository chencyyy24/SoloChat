"""使用真实浏览器、已固定的同源模型及合成文本，测试不依赖公网。"""
import time
import json
import re

from playwright.sync_api import expect

from test_web import OUT, click, create, join, send, start


def pair(browser_profile, service, width=1280):
    url, query = service
    a = start(browser_profile, url, "a", width)
    b = start(browser_profile, url, "b")
    join(b, create(a))
    a.locator("textarea").wait_for()
    return a, b, query


def manual(page, index=-1, lang=""):
    if lang:
        click(page, "会话设置")
        page.locator("#room-source").select_option(lang)
        click(page, "关闭")
    page.locator(".incoming").nth(index).click(button="right")
    click(page, "翻译")


def test_local_engine(browser_profile, service):
    a, b, query = pair(browser_profile, service)
    urls = []
    a.on("request", lambda r: urls.append(r.url))

    send(b, "How was your day?")
    click(a, "会话设置")
    expect(a.locator("dialog[open]")).to_have_count(0)
    expect(a.locator(".room-settings-card")).to_be_visible()
    a.locator("#source-label").click()
    expect(a.locator("#room-source")).not_to_be_focused()
    a.locator("#room-target-label").click()
    expect(a.locator("#room-target")).not_to_be_focused()
    click(a, "关闭")

    bubble = a.locator(".incoming").last
    bubble.click(button="right", position={"x": 24, "y": 14})
    box = bubble.bounding_box()
    expect(a.locator("dialog[open]")).to_have_count(0)
    expect(a.locator(".context-menu")).to_be_visible()
    expect(a.locator(".context-menu button")).to_have_text(["翻译", "复制"])
    menu_box = a.locator(".context-menu").bounding_box()
    assert abs(menu_box["x"] - (box["x"] + 24)) < 8 and abs(menu_box["y"] - (box["y"] + 14)) < 8
    click(a, "翻译")
    expect(a.locator("dialog[open]")).to_have_count(0)
    expect(a.locator(".top-float #pack-title")).to_be_visible()
    # 验证 3s 后触发 0.5s 渐隐并自动消失，全程不触发模型下载。
    expect(a.locator(".top-float")).to_have_count(0, timeout=4500)
    assert not any("/models/" in u or u.endswith(".wasm") for u in urls)
    manual(a)
    expect(a.locator(".top-float #pack-title")).to_be_visible()
    click(a, "取消")
    expect(a.locator(".top-float")).to_have_count(0)
    assert not any("/models/" in u or u.endswith(".wasm") for u in urls)
    manual(a)
    a.screenshot(path=OUT / "translation-download.png")
    click(a, "下载并翻译")
    expect(a.locator(".translation-badge")).to_be_visible(timeout=30000)
    assert "你" in a.locator(".incoming").inner_text()
    assert not query("select * from pending")
    assert len(query("select * from deliveries")) == 1
    assert all(u.removeprefix("blob:").startswith(service[0] + "/") and "your" not in u for u in urls)
    assert len([u for u in urls if "/models/" in u]) == 4
    click(a, "查看原文")
    expect(a.locator(".bubble")).to_have_text("How was your day?")
    click(a, "查看译文")
    a.reload()
    a.locator(".row").click()
    expect(a.locator(".translation-badge")).to_be_visible()
    send(b, "Good morning, how are you today? 123 😊")
    expect(a.locator(".bubble")).to_have_count(2)
    a.context.set_offline(True)
    manual(a)
    expect(a.locator(".translation-badge")).to_have_count(2, timeout=20000)
    expect(a.locator(".incoming").last).to_contain_text("123 😊")
    assert len([u for u in urls if "/models/" in u]) == 4
    a.context.set_offline(False)


def test_settings_and_messages(browser_profile, service):
    a, b, query = pair(browser_profile, service, 375)
    click(a, "会话设置")
    click(a, "开启")
    expect(a.get_by_role("button", name="开启", exact=True)).to_have_attribute("aria-pressed", "true")
    a.screenshot(path=OUT / "translation-conversation.png")
    click(a, "关闭")
    click(a, "返回消息列表")
    for text in ("Hi", "OK", "Yes", "No", "123.45", "🥰🌎", "你好"):
        send(b, text)
        expect(b.get_by_text("确认中", exact=True)).to_have_count(0)
    expect(a.locator(".badge")).to_have_text("7")
    assert not query("select * from pending")
    assert not query("select * from deliveries where seen is not null")
    a.locator(".row").click()
    expect(a.locator(".translation-badge")).to_have_count(4)
    a.screenshot(path=OUT / "translation-mobile.png")
    expect(a.locator(".incoming").first).to_contain_text("你好")
    click(a, "返回消息列表")
    click(a, "设置")
    expect(a.get_by_role("switch")).to_have_attribute("aria-checked", "false")
    a.screenshot(path=OUT / "translation-settings.png")
    for sid in ("locale", "target"):
        a.locator(f"#{sid}-label").click()
        a.locator(f"#{sid}").locator("xpath=..").click(position={"x": 150, "y": 8})
        expect(a.locator(f"#{sid}")).not_to_be_focused()
    for locale in ("en", "ja", "ko", "zh-CN"):
        a.locator("#locale").select_option(locale)
        expect(a.locator("html")).to_have_attribute("lang", locale)
        assert a.locator("#target").input_value() == "follow"
    a.locator("#target").select_option("en")
    a.locator("#locale").select_option("ko")
    a.reload()
    a.locator(".row").click()
    expect(a.locator(".translation-badge")).to_have_count(0)
    click(a, "채팅 설정")
    expect(a.get_by_role("button", name="켜기", exact=True)).to_have_attribute("aria-pressed", "true")
    click(a, "닫기")
    click(a, "메시지로 돌아가기")
    click(a, "설정")
    assert a.locator("#target").input_value() == "en"
    a.locator("#target").select_option("follow")
    click(a, "닫기")
    a.locator(".row").click()
    expect(a.locator(".incoming").first).to_contain_text("안녕하세요")
    click(b, "销毁聊天")
    click(b, "确认销毁")
    expect(a.locator(".row")).to_have_count(0)
    expect(a.locator(".translation-badge")).to_have_count(0)


def test_directions_and_packs(browser_profile, service):
    a, b, _ = pair(browser_profile, service)
    click(a, "设置")
    expect(a.locator("dialog[open]")).to_have_count(0)
    expect(a.locator("main.settings-main")).to_be_visible()
    click(a, "离线语言包")
    a.screenshot(path=OUT / "translation-packs.png")
    for i in range(5):
        pack = a.locator(".pack").nth(i)
        pack.locator(".pack-action").click()
        pack.locator(".inline-confirm .primary").click()
        expect(pack.locator("strong + small")).to_contain_text("已就绪", timeout=30000)
    click(a, "关闭")
    samples = {
        "zh-CN": "今天天气很好。",
        "en": "The weather is nice today.",
        "ja": "今日はいい天気です。",
        "ko": "오늘 날씨가 좋아요.",
        "es": "Hola, buenos días.",
        "fr": "Bonjour, comment allez-vous ?",
    }
    for text in samples.values():
        send(b, text)
        expect(b.get_by_text("确认中", exact=True)).to_have_count(0)
    expect(a.locator(".incoming")).to_have_count(len(samples))
    rows = []
    for target in samples:
        click(a, "设置")
        a.locator("#target").select_option(target)
        click(a, "关闭")
        for i, source in enumerate(samples):
            if source == target or ({source, target} & {"es", "fr"} and "en" not in (source, target)):
                continue
            bubble = a.locator(".incoming").nth(i)
            begin = time.monotonic()
            manual(a, i)
            expect(bubble.locator(".translation-badge")).to_be_visible(timeout=20000)
            result = bubble.inner_text().removesuffix("译")
            assert result != samples[source] and not re.search(r"[.。]{2}$", result)
            assert re.search({"zh-CN": "[一-鿿]", "ko": "[가-힣]", "ja": "[ぁ-んァ-ン]"}.get(target, "[a-zA-Z]"), result)
            rows.append([source, target, result, round(time.monotonic()-begin, 3)])
            (OUT / "translation-directions.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        if target == "zh-CN":
            a.screenshot(path=OUT / "translation-desktop.png")
    assert len(rows) == 16
    click(a, "设置")
    click(a, "离线语言包")
    click(a, "删除 西班牙语")
    expect(a.locator(".pack").nth(3)).to_contain_text("未准备")
    expect(a.locator(".pack").nth(4)).to_contain_text("已就绪")


def test_auto_override_and_mixed_text(browser_profile, service):
    a, b, _ = pair(browser_profile, service)
    click(a, "设置")
    a.get_by_role("switch").click()
    click(a, "关闭")
    send(b, "Hi 你好 123 👋")
    expect(a.locator(".incoming")).to_contain_text("你好 你好 123 👋")
    click(a, "会话设置")
    click(a, "停用")
    expect(a.get_by_role("button", name="停用", exact=True)).to_have_attribute("aria-pressed", "true")
    click(a, "关闭")
    expect(a.locator(".translation-badge")).to_have_count(0)
    send(b, "Yes")
    expect(a.locator(".incoming").last).to_have_text("Yes")
    c = start(browser_profile, service[0], "third")
    join(c, create(a))
    send(c, "No")
    expect(a.locator(".translation-badge")).to_have_count(1)
    a.locator(".row").filter(has_text="Yes").click()
    expect(a.locator(".translation-badge")).to_have_count(0)
    a.locator(".incoming").last.dispatch_event("touchstart")
    click(a, "翻译")
    expect(a.locator(".incoming").last).to_contain_text("是的")
    click(a, "会话设置")
    a.get_by_role("button", name=re.compile("^跟随全局")).click()
    click(a, "关闭")
    expect(a.locator(".translation-badge")).to_have_count(2)


def test_missing_pack_failure_and_retry(browser_profile, service):
    a, b, query = pair(browser_profile, service)
    click(a, "设置")
    a.get_by_role("switch").click()
    click(a, "关闭")
    for text in ("How was your day?", "Good morning!"):
        send(b, text)
        expect(b.get_by_text("确认中", exact=True)).to_have_count(0)
    expect(a.locator(".pack-banner")).to_have_count(1)
    assert not query("select * from pending")
    a.route("**/models/*", lambda route: route.fulfill(body="invalid"))
    click(a, "下载")
    click(a, "下载并翻译")
    expect(a.get_by_text("翻译失败，点击重试")).to_be_visible()
    expect(a.locator(".incoming").first).to_have_text("How was your day?")
    assert not a.locator("article .retry").count()
    a.unroute("**/models/*")
    click(a, "翻译失败，点击重试")
    click(a, "下载并翻译")
    expect(a.locator(".translation-badge")).to_have_count(2, timeout=20000)
    expect(a.locator(".pack-banner")).to_have_count(0)
    assert not query("select * from pending")


def test_two_tabs_and_destruction(browser_profile, service):
    a, b, _ = pair(browser_profile, service)
    other = a.context.new_page()
    other.goto(service[0])
    other.locator(".row").click()
    requests = []
    a.context.on("request", lambda r: requests.append(r.url) if "/models/" in r.url else None)
    send(b, "How was your day?")
    for page in (a, other):
        manual(page)
    for page in (a, other):
        click(page, "下载并翻译")
    for page in (a, other):
        expect(page.locator(".translation-badge")).to_have_count(1, timeout=20000)
    assert len(set(requests)) == len(requests) == 4
    # 延迟下一条任务，模拟销毁时仍有推理未完成。
    a.evaluate("""() => {
        const post = Worker.prototype.postMessage
        Worker.prototype.postMessage = function(msg, ...args) {
            if (msg.name === 'translate') {
                document.body.dataset.started = '1'
                setTimeout(() => post.call(this, msg, ...args), 1500)
            } else post.call(this, msg, ...args)
        }
    }""")
    send(b, "The weather is nice today.")
    expect(a.locator(".incoming")).to_have_count(2)
    manual(a)
    a.locator("body[data-started]").wait_for()
    click(b, "销毁聊天")
    click(b, "确认销毁")
    for page in (a, other):
        expect(page.locator(".row")).to_have_count(0)
    a.wait_for_timeout(1700)
    assert a.evaluate("""() => new Promise(resolve => {
        const db = indexedDB.open('solo-v1')
        db.onsuccess = () => {
            const req = db.result.transaction('chats').objectStore('chats').count()
            req.onsuccess = () => resolve(req.result)
        }
    })""") == 0
    expect(a.locator(".translation-badge")).to_have_count(0)


def test_cancel_quota_and_target_change(browser_profile, service):
    a, b, _ = pair(browser_profile, service)
    send(b, "The weather is nice today.")
    a.evaluate("""() => {
        window.estimate = navigator.storage.estimate.bind(navigator.storage)
        navigator.storage.estimate = async () => ({quota: 1024, usage: 1000})
    }""")
    manual(a)
    click(a, "下载并翻译")
    expect(a.locator("article")).to_contain_text("空间不足")
    a.evaluate("""() => {
        navigator.storage.estimate = window.estimate
        const fetch = window.fetch
        window.fetch = async (url, options) => {
            if (String(url).includes('/models/') && !document.body.dataset.delayed) {
                document.body.dataset.delayed = true
                await new Promise(resolve => setTimeout(resolve, 1800))
            }
            return fetch(url, options)
        }
    }""")
    manual(a)
    click(a, "下载并翻译")
    a.locator("body[data-delayed]").wait_for()
    click(a, "取消")
    expect(a.locator("article")).to_contain_text("需要语言包")
    assert not a.locator(".translation-badge").count()
    manual(a)
    click(a, "下载并翻译")
    click(a, "设置")
    a.locator("#target").select_option("ja")
    click(a, "关闭")
    expect(a.locator(".incoming")).to_have_text("The weather is nice today.")
    click(a, "设置")
    click(a, "离线语言包")
    expect(a.locator(".pack").first).to_contain_text("缓存未完成", timeout=20000)
    click(a, "关闭")
    expect(a.locator(".translation-badge")).to_have_count(0)


def test_unsupported_device(browser_profile, service):
    a, b, _ = pair(browser_profile, service)
    a.add_init_script("window.Worker = undefined")
    a.reload()
    a.locator(".row").click()
    send(b, "Good morning!")
    manual(a)
    expect(a.locator("article")).to_contain_text("此设备不支持本地翻译")
    expect(a.locator(".incoming")).to_have_text("Good morning!")
    send(a, "收到")
    expect(b.locator(".incoming")).to_have_text("收到")
