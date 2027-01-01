"""畫面測試。操作行為用固定的假資料，不受每月權益更新影響；真實資料只檢查版面與錯誤。"""
import functools
import json
import os
import re
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

if os.environ.get("CI"):
    import playwright.sync_api as pw  # CI 一定要跑，缺少就失敗
else:
    pw = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build  # noqa: E402
from validate import check_accepts, load_catalog  # noqa: E402

CH, CFG = load_catalog()
PAY = [{k: p[k] for k in ("id", "class", "name", "quick") if k in p} for p in CH["payments"]]
DAY = "2026-12-23"


def offer(id, channels, rate, pay=("card",), **kw):
    return {"id": id, "kind": "main", "plan": "", "channels": channels, "exclude_channels": [], "rates": {"L1": rate}, "grades": {"L1": "A"}, "lock_in": False,
            "pay": {"ok": list(pay), "no": [], "rest": "unknown" if "card" in pay else "no"}, "pay_text": "、".join(pay), "periods": [{"start": "2026-01-01", "end": "2026-12-31", "cap": None}],
            "needs": [], "weak_channels": [], "why": [], "exclusions": "分期", "note": "", "source_url": "https://bank.example/a", **kw}


def card(id, name, bank, base, offers, **kw):
    return {"schema": 3, "card_id": id, "name": name, "bank": bank, "default_plan": "", "last_verified": DAY, "levels": [{"id": "L1", "label": "一般", "how": ""}], "conditions": [], "caps": {},
            "base": {"rates": {"L1": base}, "grades": {"L1": "A"}, "excludes": [], "min_spend": 0, "valid_until": None, "source_url": "https://bank.example/b", "pay": {"ok": ["card"], "no": [], "rest": "unknown"}},
            "foreign_fee": {"rate": 0.015, "grade": "A"}, "offers": offers, "unconfirmed": [], **kw}


CARDS = [
    card("cube", "甲卡", "國泰", 0.01, [offer("a1", ["shop1"], 0.02), offer("a2", ["foreign:store"], 0.03), offer("a3", ["foreign:store"], 0.06, needs=["jp"])],
         conditions=[{"id": "jp", "text": "在日本消費", "regions": ["JP"], "ref": [{"url": "https://bank.example/jp"}], "register": "https://bank.example/join"}]),
    card("bt21", "乙卡", "兆豐", 0.005, [offer("b1", ["*"], 0.04, ["applepay"]), offer("b2", ["domestic"], 0.03, ["linepay"])]),
    card("richart", "丙卡", "台新", 0.003, [offer("c1", ["shop1"], 0.015, plan="常用"), offer("c2", ["shop1"], 0.05, plan="別的")], default_plan="常用"),
]
CATS = [{"id": "cvs", "name": "超商", "short": "超商"}, {"id": "shop", "name": "網購", "short": "網購"}, {"id": "cross", "name": "海外", "short": "海外"}, {"id": "general", "name": "其他", "short": "一般"}]
ACCEPTS = {"store1": {"linepay": {"accept": "yes", "banks": {"ok": ["國泰"], "no": [], "rest": "no"}, "source": "media", "source_url": "https://news.example/", "checked": DAY}},
           "shop2": {"linepay": {"accept": "some", "note": "只限 App", "source": "self", "checked": DAY}}}
PLACES = [{"id": "store1", "name": "超商一", "cat": "cvs"}, {"id": "shop1", "name": "商店一", "cat": "shop"}, {"id": "shop2", "name": "商店二", "cat": "shop"},
          {"id": "abroad", "name": "國外店", "cat": "cross", "foreign": "store", "region": True}, {"id": "general", "name": "一般消費", "cat": "general"}]
FAKE = {
    "index.html": {"categories": CATS, "channels": [{**p, "accepts": ACCEPTS.get(p["id"], {})} for p in PLACES], "payments": PAY, "cards": CARDS, "tracked": []},
    "edit.html": {"categories": CATS, "channels": PLACES, "payments": PAY, "accepts": ACCEPTS, "banks": ["國泰", "兆豐", "台新", "玉山"], "mine": 3},
}


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def site():
    build.main()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "_site")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def open_page(site, browser):
    """開頁並攔下外部連線；測試結束時確認沒有 JavaScript 錯誤。"""
    errors, contexts = [], []

    def go(name, fake=True, width=390, saved=None):
        ctx = browser.new_context(viewport={"width": width, "height": 844})
        contexts.append(ctx)
        ctx.route(lambda u: not u.startswith(site), lambda r: r.abort())
        if fake:
            html, n = re.subn(r"const DATA=.*;</script>", lambda _: f"const DATA={json.dumps(FAKE[name], ensure_ascii=False)};</script>", (ROOT / "_site" / name).read_text("utf-8"), count=1)
            assert n == 1
            ctx.route(site + name, lambda r: r.fulfill(body=html, content_type="text/html; charset=utf-8"))
        page = ctx.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto(site + name)
        if saved:
            page.evaluate("s=>localStorage.setItem('card-picker',JSON.stringify(s))", saved)
            page.reload()
        if name == "index.html" and fake:
            page.fill("#date", DAY)
        return page

    yield go
    for c in contexts:
        c.close()
    assert errors == []


def choose(page, tab, name=None):
    page.locator("#tabs button", has_text=tab).click()
    if name:
        page.locator("#chips").get_by_role("button", name=name, exact=True).click()


def rows(page):
    """畫面上每張卡的（名稱, 百分比）。"""
    return [tuple(x) for x in page.eval_on_selector_all("#result>.card", "l=>l.map(d=>[d.querySelector('.nm').textContent,d.querySelector('.rate').textContent])")]


wide = "document.documentElement.scrollWidth>innerWidth"


# ---------- 選卡頁 ----------

def test_first_card_open_and_all_cards_share_one_style(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店一")
    assert rows(m)[0] == ("甲卡", "2%")
    assert m.eval_on_selector_all("#result>.card", "l=>l.map(d=>d.open)") == [True] + [False] * (len(rows(m)) - 1)
    assert len(set(m.eval_on_selector_all("#result>.card>summary", "l=>l.map(e=>getComputedStyle(e).padding+getComputedStyle(e).color)"))) == 1


def test_opened_cards_stay_open_while_typing_amount(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店一")
    m.locator("#result>.card>summary").nth(1).click()
    m.fill("#amount", "2000")
    assert m.eval_on_selector_all("#result>.card", "l=>l.slice(0,2).map(d=>d.open)") == [True, True]
    choose(m, "網購", "商店二")
    assert m.locator("#result>.card[open]").count() == 1


def test_payment_tab_equals_general_plus_payment(open_page):
    m = open_page("index.html")
    choose(m, "支付", "LINE Pay")
    quick = rows(m)
    assert quick[0] == ("乙卡", "3%") and not m.locator("#pay").is_visible()
    choose(m, "一般")
    assert m.locator("#pay").input_value() == ""
    m.select_option("#pay", "linepay")
    assert rows(m) == quick


def test_payment_filter_is_kept_or_dropped_with_notice(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店二")
    m.select_option("#pay", "linepay")
    choose(m, "網購", "商店一")
    assert m.locator("#pay").input_value() == "linepay"
    choose(m, "海外")  # 只有一個通路的分頁會直接選取
    assert m.locator("#pay").input_value() == "" and "不能用 LINE Pay" in m.locator("#hint").inner_text()


def test_leaving_payment_tab_clears_filter_and_choice_survives_reload(open_page):
    m = open_page("index.html")
    choose(m, "支付", "LINE Pay")
    m.reload()
    assert m.locator("#chips [aria-pressed=true]").inner_text() == "LINE Pay"
    choose(m, "網購", "商店一")
    assert m.locator("#pay").input_value() == ""


def test_confirming_a_payment_changes_ranking_and_can_be_reset(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店二")
    assert rows(m)[0] == ("甲卡", "1%")
    m.locator("#result>.card>summary", has_text="4%").click()
    m.get_by_role("button", name="可用 Apple Pay").click()
    assert rows(m)[0] == ("乙卡", "4%")
    m.reload()
    m.fill("#date", DAY)
    assert rows(m)[0] == ("乙卡", "4%")
    m.get_by_role("button", name="重設").click()
    assert rows(m)[0] == ("甲卡", "1%")


def test_switching_plan_updates_setting(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店一")
    m.locator("#result>.card>summary", has_text="切別的").click()
    m.get_by_role("button", name="已切換，更新設定").click()
    assert rows(m)[0] == ("丙卡", "5%")


def test_foreign_fee_is_listed_separately(open_page):
    m = open_page("index.html")
    choose(m, "海外", "國外店")
    top = m.locator("#result>.card").first.inner_text()
    assert "乙卡\n2.5%" in top and "4% − 1.5%" in top and "回饋 40 元 − 手續費 15 元" in top and "實拿 NT$25" in top


def test_convenience_store_checks_issuing_bank(open_page):
    m = open_page("index.html")
    choose(m, "超商", "超商一")
    m.select_option("#pay", "linepay")
    m.evaluate("document.querySelectorAll('#result details').forEach(d=>d.open=true)")
    shown = dict(m.eval_on_selector_all("#result .card", "l=>l.map(d=>[d.querySelector('.nm').textContent,d.querySelector('.rate').textContent])"))
    assert shown == {"甲卡（待確認）": "1%", "乙卡": "0%", "丙卡": "0%"}


def test_old_saved_settings_still_open(open_page):
    m = open_page("index.html", saved={"channel": "linepay", "settings": {}, "tool": {"shop1": True}})
    assert m.locator("#tabs [aria-pressed=true]").inner_text() == "支付"
    assert m.locator("#chips [aria-pressed=true]").inner_text() == "LINE Pay"


def test_country_is_asked_only_abroad_and_not_remembered(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店一")
    assert not m.locator("#region").is_visible()
    choose(m, "海外")
    assert rows(m)[0] == ("乙卡", "2.5%")
    m.locator("#result>.card>summary", has_text="4.5%").click()
    assert m.get_by_role("link", name="條件出處").get_attribute("href") == "https://bank.example/jp"
    assert m.get_by_role("link", name="登錄頁").first.get_attribute("href") == "https://bank.example/join"
    m.get_by_role("button", name="這筆在日本").click()
    assert m.locator("#region").input_value() == "JP" and rows(m)[0] == ("甲卡", "4.5%")
    m.select_option("#region", "other")
    assert rows(m)[0] == ("乙卡", "2.5%") and not m.get_by_text("在日本消費").count()
    choose(m, "網購", "商店一")
    choose(m, "海外")
    assert m.locator("#region").input_value() == ""


def settings(page, name):
    if not page.locator("#dlg").is_visible():
        page.get_by_role("button", name="設定", exact=True).click()
    page.locator("#setTabs").get_by_role("button", name=name, exact=True).click()


def test_hidden_card_is_not_compared_and_is_remembered(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店一")
    assert rows(m)[0] == ("甲卡", "2%")
    settings(m, "卡片")
    m.get_by_label("列入比較：甲卡").uncheck()
    m.click("#close")
    assert rows(m)[0] == ("丙卡", "1.5%") and "甲卡" not in m.locator("#result").inner_text()
    m.reload()
    m.fill("#date", DAY)
    assert rows(m)[0] == ("丙卡", "1.5%")
    settings(m, "卡片")
    m.get_by_label("列入比較：乙卡").uncheck()
    m.get_by_label("列入比較：丙卡").click()
    assert m.get_by_label("列入比較：丙卡").is_checked() and "至少要留一張卡" in m.locator("#setHint").inner_text()


def test_hidden_place_only_removes_its_button(open_page):
    m = open_page("index.html")
    choose(m, "網購", "商店二")
    before = rows(m)
    settings(m, "通路")
    m.locator("#settings").get_by_role("button", name="商店一", exact=True).click()
    m.locator("#settings").get_by_role("button", name="國外店", exact=True).click()
    m.click("#close")
    assert m.locator("#chips button").all_inner_texts() == ["商店二"] and rows(m) == before
    assert "海外" not in m.locator("#tabs").inner_text()
    settings(m, "通路")
    m.locator("#settings").get_by_role("button", name="商店二", exact=True).click()  # 關掉正在看的通路
    m.click("#close")
    assert "網購" not in m.locator("#tabs").inner_text() and m.locator("#chips [aria-pressed=true]").count() == 1


def test_hidden_payment_is_not_suggested(open_page):
    m = open_page("index.html")
    choose(m, "支付", "LINE Pay")
    settings(m, "支付")
    for name in ("LINE Pay", "Apple Pay"):
        m.locator("#settings").get_by_role("button", name=name, exact=True).click()
    m.click("#close")
    assert "LINE Pay" not in m.locator("#pay").inner_text() and m.locator("#chips [aria-pressed=true]").inner_text() == "一般消費"
    assert "4%" not in m.locator("#result").inner_text()
    choose(m, "支付")
    assert "LINE Pay" not in m.locator("#chips").inner_text()


# ---------- 編輯頁 ----------

def output(page):
    return json.loads(page.locator("#json").input_value())


def test_editor_marks_banks_and_undo(open_page):
    m = open_page("edit.html")
    press = lambda pid, name: m.locator(f"#row-{pid}").get_by_role("button", name=name, exact=True).click()
    assert output(m) == ACCEPTS
    press("card", "可用")
    press("card", "只有部分銀行")
    press("card", "兆豐")
    x = output(m)["store1"]["card"]
    assert x["accept"] == "yes" and x["source"] == "self" and x["banks"] == {"ok": ["兆豐"], "no": [], "rest": "unknown"}
    m.locator("#row-card").get_by_label("沒勾的都不能用").check()
    assert output(m)["store1"]["card"]["banks"]["rest"] == "no"
    m.reload()
    assert m.locator("#count").inner_text() == "改了 1 項"
    press("card", "可用")
    assert "card" not in output(m)["store1"]
    press("linepay", "不可用")
    assert set(output(m)["store1"]["linepay"]) == {"accept", "source", "checked"}  # 不沿用舊來源
    m.click("#undo")
    assert output(m) == ACCEPTS


def test_editor_output_passes_validation(open_page):
    m = open_page("edit.html", fake=False)
    original = json.loads((ROOT / "data/accepts.json").read_text("utf-8"))
    assert output(m) == original
    place = CH["channels"][0]["id"]
    m.select_option("#place", place)
    m.locator("#row-card").get_by_role("button", name="可用", exact=True).click()
    if m.locator("#row-card").get_by_role("button", name="只有部分銀行").count():
        m.locator("#row-card").get_by_role("button", name="只有部分銀行").click()
    assert check_accepts(output(m), CH, CFG) == []


def test_editor_imports_answers_from_picker(open_page):
    m = open_page("edit.html", saved={"channel": "shop1", "settings": {}, "accepts": {"shop1": {"applepay": True}, "store1": {"card@兆豐": False}}})
    m.get_by_role("button", name="帶入你在選卡頁確認過的 2 項").click()
    out = output(m)
    assert out["shop1"]["applepay"]["accept"] == "yes" and out["store1"]["card"]["banks"]["no"] == ["兆豐"]


# ---------- 真實資料：版面與錯誤 ----------

@pytest.mark.parametrize("width", [320, 390, 1100])
def test_real_data_fits_every_place(open_page, width):
    m = open_page("index.html", fake=False, width=width)
    for i in range(m.locator("#tabs button").count()):
        m.locator("#tabs button").nth(i).click()
        for j in range(m.locator("#chips button").count()):
            chip = m.locator("#chips button").nth(j)
            chip.click()
            m.evaluate("document.querySelectorAll('#result details').forEach(d=>d.open=true)")
            assert not m.evaluate(wide), chip.inner_text()
            assert m.locator("#result").inner_text().strip(), chip.inner_text()
    assert m.evaluate("Math.min(...[...document.querySelectorAll('main *')].filter(e=>e.textContent.trim()).map(e=>parseFloat(getComputedStyle(e).fontSize)))") >= 15
    for t in ("卡片", "通路", "支付"):
        settings(m, t)
        m.evaluate("document.querySelectorAll('dialog details').forEach(d=>d.open=true)")
        assert not m.evaluate("(d=>d.scrollWidth>d.clientWidth)(document.querySelector('dialog'))"), t
    e = open_page("edit.html", fake=False, width=width)
    for c in CH["channels"]:
        e.select_option("#place", c["id"])
        assert not e.evaluate(wide), c["name"]
