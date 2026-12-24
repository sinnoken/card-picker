"""頁面失效或活動到期時，整理線索寫進查證報告，讓接手的人或 AI 找得到新網址。不使用 AI，也不自動改設定。"""
import re
from difflib import SequenceMatcher
from urllib.parse import urlparse

from fetch import LINK_WORDS, fetch_page
from validate import official

SHOW, PARENTS = 8, 2
clean = lambda s, n: " ".join(str(s).replace("`", "'").split())[:n]
shape = lambda url: re.sub(r"\d+", "#", urlparse(url).path.rstrip("/"))  # 115q4ftc 與 116q1ftc 視為同型


def parents(url):
    """上層的列表頁，例如 …/event/overview/115q4ftc → …/event/overview。"""
    p = urlparse(url)
    parts = [x for x in p.path.split("/") if x]
    return [f"{p.scheme}://{p.netloc}/{'/'.join(parts[:-i])}" for i in range(1, PARENTS + 1) if len(parts) - i >= 2]


def candidates(url, links, known, seen):
    """依網址相似度排序。links：{網址: 連結文字}；known：已在設定裡的網址；seen：上次就有的連結。"""
    rows = []
    for u, label in links.items():
        if u in known or u.rstrip("/") == url.rstrip("/"):
            continue
        same = shape(u) == shape(url)
        near = SequenceMatcher(None, shape(u), shape(url)).ratio()
        if same or near >= 0.6:
            rows.append((same * 3 + near + (u not in seen) * 0.5 + bool(LINK_WORDS.search(label)) * 0.3, u, label, u not in seen))
    return [(u, label, new) for _, u, label, new in sorted(rows, key=lambda r: -r[0])[:SHOW]]


def finished(old, new, meta, lost=False):
    """讀得到、但原有權益這次全都沒了的頁面。活動頁多半是到期；其他頁在有權益無故消失（lost）時才算，可能是下架或改版。"""
    urls = lambda card: {o["source_url"] for o in (card or {}).get("offers", [])}
    return [m for m in meta if m["ok"] and (lost or m["type"] == "promo") and m["url"] in urls(old) - urls(new)]


def clues(cfg, meta, old, seen, ended=()):
    """每個有問題的頁面一段：壞在哪、影響哪些權益、可能的新網址。"""
    bad = [m for m in meta if not m["ok"]]
    if not bad and not ended:
        return []
    links, tried = {}, {m["url"] for m in meta}
    for m in meta:
        links.update(m.get("nearby", {}))
    for m in [*bad, *ended]:
        for up in parents(m["url"]):
            if up not in tried:
                tried.add(up)
                found, _ = fetch_page({"url": up, "must": "", "type": "list", "render": m.get("render", False)}, cfg["domains"])
                links.update(found.get("nearby", {}))
    links = {u: t for u, t in links.items() if official(u, cfg["domains"])}
    known = {m["url"] for m in meta} | {m.get("final_url") for m in meta}
    out = ["", "<details open><summary>線索：頁面失效或活動結束（處理方式見 CLAUDE.md「頁面失效時」）</summary>", ""]
    for m in [*bad, *ended]:
        out += [f"**第 {m['n']} 頁（{m['type']}，{'選讀' if m.get('optional') else '必讀'}）** {m['url']}",
                f"- 狀況：{clean(m['error'], 200) if not m['ok'] else '讀得到，但原有的權益這次都沒有了，可能已結束、下架、換新一期，或網頁改版造成漏讀'}"]
        if m.get("final_url") and m["final_url"] != m["url"]:
            out.append(f"- 實際開啟：{m['final_url']}")
        if not m["ok"] and m.get("chars"):
            out.append(f"- 讀到 {m['chars']} 字，標題 `{clean(m.get('title', ''), 60)}`，開頭 `{clean(m.get('head', ''), 160)}`")
        hit = [f"{o['plan'] or ('活動' if o['kind'] == 'promo' else '不需切換')}（{'、'.join(o['channels'][:4])}）" for o in (old or {}).get("offers", []) if o["source_url"] == m["url"]]
        if hit:
            out.append(f"- 這頁提供的權益：{'；'.join(dict.fromkeys(hit))}")
        rows = candidates(m["url"], links, known, seen)
        out += [f"- 可能的新網址{'（這次新出現）' if new else ''}：{u} `{clean(label, 40)}`" for u, label, new in rows] or ["- 沒找到相似的網址，請從銀行官網的活動列表或站內搜尋找"]
        out.append("")
    return out + ["</details>"]
