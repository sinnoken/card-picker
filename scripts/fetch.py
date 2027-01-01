"""抓取 data/cards.json 列出的官方頁，轉成純文字存到 pages/<卡片>/<序號>.txt。不使用 AI。

用法：python scripts/fetch.py [卡片 id ...]
"""
import hashlib
import io
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from validate import ROOT, homepage, load_catalog, official

UA = "card-picker/1.0 (+https://github.com/sinnoken/card-picker)"
MIN_CHARS = 300
YEARS = [y for n in (0, 1) for y in (str(date.today().year + n), f"{date.today().year + n - 1911}年")]  # 今年與明年，西元與民國
LINK_WORDS = re.compile("|".join(["一般消費", "不回饋", "手續費", "約定條款", "注意事項", "權益", "公告", "回饋", *YEARS]))
WALL = re.compile(r"安全驗證|Security Check|請稍候|Just a moment|人機驗證")  # 銀行網站的驗證頁；只辨認，不繞過
WALL_CHARS = 2000  # 正常頁面也可能提到「安全驗證」，只有很短的頁面才算
_robots = {}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-TW"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.geturl(), r.headers.get("content-type", ""), r.read(15_000_000)


def render(url):
    """用一般的無頭瀏覽器開啟，取得 JavaScript 載入後的內容。"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            tab = browser.new_page(locale="zh-TW", viewport={"width": 1280, "height": 1600})
            tab.goto(url, wait_until="domcontentloaded", timeout=60_000)
            try:
                tab.wait_for_load_state("networkidle", timeout=20_000)
            except Exception:
                pass  # 有些頁面會持續連線，內容仍可能已載入
            tab.wait_for_timeout(2000)
            frames = [f.content() for f in tab.frames[1:] if urlparse(f.url).netloc == urlparse(tab.url).netloc]
            return tab.url, "text/html; charset=utf-8", (tab.content() + "\n".join(frames)).encode()
        finally:
            browser.close()


def allowed(url):
    p = urlparse(url)
    host = f"{p.scheme}://{p.netloc}"
    if host not in _robots:
        rp = RobotFileParser()
        try:
            rp.parse(get(host + "/robots.txt")[2].decode("utf-8", "ignore").splitlines())
        except Exception:
            rp.allow_all = True
        _robots[host] = rp
    return _robots[host].can_fetch(UA, url)


def table_rows(table):
    """展開合併儲存格，讓每一列都帶完整欄位。"""
    rows, carry = [], {}  # carry[欄] = (還要延續幾列, 文字)
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = [c for c in tr.find_all(["td", "th"]) if c.find_parent("tr") is tr]
        row, nxt, col = [], {}, 0
        while cells or any(c >= col for c in carry):
            if col in carry:
                left, text = carry[col]
                if left > 1:
                    nxt[col] = (left - 1, text)
                row.append(text)
                col += 1
            elif cells:
                cell = cells.pop(0)
                text = " ".join(cell.get_text(" ", strip=True).split())
                down, across = (min(int(re.sub(r"\D", "", str(cell.get(k, 1))) or 1), 60) for k in ("rowspan", "colspan"))
                for _ in range(max(across, 1)):
                    row.append(text)
                    if down > 1:
                        nxt[col] = (down - 1, text)
                    col += 1
            else:
                row.append("")
                col += 1
        rows.append(row)
        carry = nxt
    return rows


def to_text(html, url):
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "svg", "template"]):
        t.decompose()
    title = soup.title.get_text(strip=True) if soup.title else ""
    links = {}
    for a in soup.find_all("a", href=True):
        label = " ".join(a.get_text(" ", strip=True).split())[:60]
        href = a["href"].strip()
        if href == "#" and a.get("openurl"):  # 一銀把活動網址放在 openurl，由程式開新視窗
            href = a["openurl"].strip()
        if label and not href.lower().startswith(("javascript:", "mailto:", "tel:", "#")):
            links[urljoin(url, href).split("#")[0]] = label
    for table in reversed(soup.find_all("table")):
        rows = ["｜".join(dict.fromkeys(r)) if len(set(r)) == 1 else "｜".join(r) for r in table_rows(table)]
        table.replace_with("\n" + "\n".join(rows) + "\n")
    text = unicodedata.normalize("NFKC", soup.get_text("\n"))
    lines, prev = [], None
    for line in (" ".join(x.split()) for x in text.splitlines()):
        if line and line != prev:
            lines.append(line)
            prev = line
    return title, "\n".join(lines), links


def register_link(links):
    """活動頁上的登錄網址。剛好只有一個才採用，有好幾個就分不出是哪個活動的。"""
    found = {u for u, t in links.items() if "登錄" in t and "查詢" not in t and u.startswith("https://")}
    return found.pop() if len(found) == 1 else ""


def fetch_page(page, domains):
    out = {**page, "ok": False, "chars": 0, "links": {}}
    url = page["url"]
    try:
        if not allowed(url):
            return {**out, "error": "robots.txt 不允許"}, ""
        final, ctype, body = render(url) if page.get("render") else get(url)
    except urllib.error.HTTPError as e:
        return {**out, "error": f"HTTP {e.code}", "retry": e.code >= 500}, ""
    except Exception as e:
        return {**out, "error": f"銀行網站沒有回應（{type(e).__name__}: {e}"[:200] + "）", "retry": True}, ""
    if not official(final, domains) or homepage(final):
        return {**out, "error": f"被導向 {final}"}, ""
    if body[:5] == b"%PDF-":
        from pypdf import PdfReader
        text = unicodedata.normalize("NFKC", "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(body)).pages))
        title, links = "PDF", {}
    else:
        m = re.search(rb"charset=[\"']?([\w-]+)", ctype.encode() + body[:3000])
        title, text, links = to_text(body.decode((m[1].decode() if m else "utf-8"), "replace"), final)
    out.update(final_url=final, title=title, chars=len(text), head=text[:200], nearby={u: t for u, t in links.items() if official(u, domains)},
               links={u: t for u, t in links.items() if LINK_WORDS.search(t)}, register=register_link(links), sha=hashlib.sha256(text.encode()).hexdigest()[:16])
    if len(text) < WALL_CHARS and WALL.search(f"{title} {text[:200]}"):
        out.update(error="被銀行網站的安全驗證擋下", blocked=True)
    elif len(text) < MIN_CHARS:
        out["error"] = "內容過少，可能需要 JavaScript 才會顯示"
    elif page["must"] not in text:
        out["error"] = f"找不到必含字串「{page['must']}」"
    else:
        out["ok"] = True
    return out, text


def fetch_card(cfg):
    folder = ROOT / "pages" / cfg["id"]
    folder.mkdir(parents=True, exist_ok=True)
    index, walled = [], set()
    for i, page in enumerate(cfg["pages"], 1):
        host = urlparse(page["url"]).netloc
        if host in walled:
            meta, text = {**page, "ok": False, "chars": 0, "links": {}, "blocked": True, "error": "同網站已被安全驗證擋下，略過"}, ""
        else:
            meta, text = fetch_page(page, cfg["domains"])
            if meta.get("blocked"):
                walled.add(host)
        meta["n"] = i
        (folder / f"{i}.txt").write_text(text, "utf-8")
        index.append(meta)
        print(f"{cfg['id']:14} P{i} {'OK ' if meta['ok'] else 'NG '} {meta['chars']:>7} 字 {meta.get('error', '')} {page['url']}", flush=True)
        time.sleep(1)
    (folder / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), "utf-8")
    return index


if __name__ == "__main__":
    want = sys.argv[1:]
    for card in load_catalog()[1]["cards"]:
        if not want or card["id"] in want:
            fetch_card(card)
