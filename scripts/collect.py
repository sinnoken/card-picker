"""把抓下來的官方頁整理成 data/cards/<id>.json，並產生 report.md。

流程：抽取（一次讀完整張卡的頁面）→ 獨立複查找遺漏 → 有問題才修正 → 程式核對證據並評級。
用法：python scripts/collect.py [卡片 id ...]    不帶參數或填 all 則處理全部
登入：GitHub Actions 用工作負載身分聯合（免金鑰）；本機用 ANTHROPIC_API_KEY。
"""
import hashlib
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from clues import clues, finished
from fetch import _robots, fetch_card
from validate import DRAFT, ROOT, check_draft, finalize, load_catalog, obj, squash, validate_card

MODEL = os.environ.get("CLAUDE_MODEL") or "claude-sonnet-5-6"
MAX_TOKENS, MAX_TRIES = 48000, 3
CVS = [c["id"] for c in load_catalog()[0]["channels"] if c["cat"] == "cvs"]
TAIPEI = timezone(timedelta(hours=8))
EXTRACT, REVIEW, PLACES = ((ROOT / f"prompts/{n}.md").read_text("utf-8") for n in ("collect", "review", "places"))
ISSUES = obj({"issues": {"type": "array", "items": obj({
    "page": {"type": "integer"}, "quote": {"type": "string", "maxLength": 300}, "problem": {"type": "string"}, "fix": {"type": "string"}})}})
TOOLS = [
    {"name": "submit_card", "description": "提交整理完成的卡片資料", "input_schema": DRAFT},
    {"name": "report_issues", "description": "提交複查發現的問題；沒有問題時提交空清單", "input_schema": ISSUES},
]


def github_token():
    """向 GitHub 取得新的身分憑證。憑證約 5 分鐘過期且只能用一次，所以每次換發都重新取得。"""
    req = urllib.request.Request(
        os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=https://api.anthropic.com",
        headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["value"]


def make_client():
    import anthropic
    env = os.environ.get
    if not env("ANTHROPIC_FEDERATION_RULE_ID"):
        if env("GITHUB_ACTIONS"):
            raise SystemExit("尚未設定免金鑰登入，請依 README 在 repo 變數填入 ANTHROPIC_FEDERATION_RULE_ID 等值")
        return anthropic.Anthropic(max_retries=4)
    if not env("ACTIONS_ID_TOKEN_REQUEST_URL"):
        raise SystemExit("取不到 GitHub 身分憑證，請確認 workflow 有 id-token: write 權限")
    return anthropic.Anthropic(max_retries=4, credentials=anthropic.WorkloadIdentityCredentials(
        identity_token_provider=github_token,
        federation_rule_id=env("ANTHROPIC_FEDERATION_RULE_ID"),
        organization_id=env("ANTHROPIC_ORGANIZATION_ID"),
        service_account_id=env("ANTHROPIC_SERVICE_ACCOUNT_ID") or None,
        workspace_id=env("ANTHROPIC_WORKSPACE_ID") or None,
    ))


class Session:
    """一張卡的所有 API 呼叫。頁面內容放在共用前綴並快取，後續呼叫只付少量讀取費用。"""

    def __init__(self, client, cfg, channels, pages, meta, today, old):
        self.client, self.usage = client, {"輸入": 0, "快取寫入": 0, "快取讀取": 0, "輸出": 0, "呼叫": 0}
        known = [{"id": c["id"], "text": c["text"]} for c in (old or {}).get("conditions", [])]
        catalog = {"通路": [{"id": c["id"], "name": c["name"], "aliases": c["aliases"]} for c in channels["channels"]],
                   "支付": [{"id": p["id"], "class": p["class"], "name": p["name"], "aliases": p["aliases"]} for p in channels["payments"]], "支付類別": {"class:" + k: v for k, v in channels["classes"].items()},
                   "類別（只用於排除）": ["cat:" + c["id"] for c in channels["categories"]], "萬用": list(channels["wildcards"])}
        places = PLACES if any("since" in c for c in channels["channels"]) else ""  # 大類通路啟用後才需要這段說明
        body = "\n\n".join(f"<page n=\"{m['n']}\" type=\"{m['type']}\" url=\"{m['url']}\">\n{pages[m['n']]}\n</page>" for m in meta if m["ok"])
        self.prefix = [{"type": "text", "cache_control": {"type": "ephemeral"}, "text":
                        f"今天是 {today}。卡片：{cfg['name']}\n{cfg.get('focus', '')}\n\n通路清單：{json.dumps(catalog, ensure_ascii=False)}\n"
                        f"既有條件代號：{json.dumps(known, ensure_ascii=False)}\n{places}\n{body}"}]

    def call(self, instruction, tool, check):
        messages = [{"role": "user", "content": self.prefix + [{"type": "text", "text": instruction}]}]
        for _ in range(MAX_TRIES):
            with self.client.messages.stream(model=MODEL, max_tokens=MAX_TOKENS, system=EXTRACT, tools=TOOLS, messages=messages) as stream:
                msg = stream.get_final_message()
            u = msg.usage
            for k, v in (("輸入", u.input_tokens), ("快取寫入", u.cache_creation_input_tokens), ("快取讀取", u.cache_read_input_tokens), ("輸出", u.output_tokens), ("呼叫", 1)):
                self.usage[k] += v or 0
            if msg.stop_reason not in ("tool_use", "end_turn"):
                parts = [f"{b.type}:{len(b.model_dump_json())}" for b in msg.content]
                raise RuntimeError(f"模型提前停止（{msg.stop_reason}），輸出 {u.output_tokens} token，內容 {parts}")
            calls = [b for b in msg.content if b.type == "tool_use"]
            mine = next((b for b in calls if b.name == tool), None)
            errors = check(mine.input) if mine else [f"請呼叫 {tool}"]
            if not errors:
                return mine.input
            print(f"  退回：{errors[:6]}", flush=True)
            messages.append({"role": "assistant", "content": msg.content})
            text = "以下問題請修正後重新提交完整內容：\n" + "\n".join(errors[:40])
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": b.id, "is_error": True, "content": text} for b in calls] or text})
        raise RuntimeError("多次未通過檢查：" + "；".join(errors[:5]))


def active(places, today):
    """已啟用的通路。since 是開始查證的日期，沒寫就是一直啟用。"""
    return [c for c in places if c.get("since", "") <= today]


def spots(o):
    """這筆權益涵蓋的位置：通路；一定要用指定支付時，連同支付一起算。"""
    return o["channels"] if "card" in o["pay"]["ok"] else [f"{c}＋{p}" for c in o["channels"] for p in o["pay"]["ok"]]


def coverage(card, today):
    """(方案, 通路) → 仍有效或將生效的項目，用來找出這次漏掉的權益。"""
    out = {}
    for o in card["offers"]:
        if o["id"].startswith("default-"):
            continue
        for c in spots(o):
            for p in o["periods"]:
                if p["end"] >= today:
                    out.setdefault((o["kind"], o["plan"], c), []).append((o, p))
    return out


def self_check(new, old, today):
    """程式找出的疑點，連同複查結果一起請模型修正。只給名稱，不給舊的數值，避免照抄。"""
    out = []
    if old and old.get("schema") == 3:
        have, lost = coverage(new, today), {}
        for kind, plan, c in coverage(old, today):
            if (kind, plan, c) not in have:
                lost.setdefault((kind, plan), []).append(c)
        out += [f"上次有{'活動' if k == 'promo' else '方案'}「{p or '不需切換'}」用於 {'、'.join(c)}，這次沒有。請確認頁面是否仍有；有就補上，沒有則不必理會。" for (k, p), c in lost.items()]
    for o in new["offers"]:
        if o["why"] or o["weak_channels"]:
            gap = "；".join(o["why"] + ([f"引文沒有出現通路 {'、'.join(o['weak_channels'])}"] if o["weak_channels"] else []))
            out.append(f"「{o['plan'] or '不需切換'}」{'、'.join(o['channels'])}：{gap}。頁面若有原文請補引用；沒有就維持原樣。")
    return out


def collect(client, cfg, channels, pages, meta, today, old=None):
    s = Session(client, cfg, channels, pages, meta, today, old)
    check = lambda d: check_draft(d, pages, channels)
    draft = s.call("請整理這張卡，呼叫 submit_card。", "submit_card", check)
    texts = {n: squash(t) for n, t in pages.items()}
    shown = json.dumps(draft, ensure_ascii=False)
    found = s.call(f"{REVIEW}\n\n<draft>\n{shown}\n</draft>", "report_issues", lambda d: [] if isinstance(d.get("issues"), list) else ["缺少 issues"])["issues"]
    # 找不到原文的指正不採用
    issues = [i for i in found if len(squash(i["quote"])) >= 3 and squash(i["quote"]) in texts.get(i["page"], "")]
    doubts = self_check(finalize(draft, meta, cfg, channels, today), old, today)
    if issues or doubts:
        draft = s.call(f"這是先前的草稿：\n<draft>\n{shown}\n</draft>\n\n複查發現以下問題，請逐項對照頁面判斷；屬實才修正，其餘保持不變，然後提交完整內容：\n"
                       + json.dumps([{k: i[k] for k in ("page", "quote", "problem", "fix")} for i in issues] + doubts, ensure_ascii=False), "submit_card", check)
    return finalize(draft, meta, cfg, channels, today), issues, s.usage


VOLATILE = ("last_verified", "last_changed", "evidence")


def content_hash(card):
    return hashlib.sha256(json.dumps({k: v for k, v in card.items() if k not in VOLATILE}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def regrouped(rows, key):
    """同方案、同支付改用萬用通路改寫（* ↔ 國內＋海外）時，找出接手的項目；方案不同不算，才不會漏掉整個方案消失。"""
    kind, plan, spot = key
    place, _, pay = spot.partition("＋")
    get = lambda c: rows.get((kind, plan, f"{c}＋{pay}" if pay else c), [])
    if place == "*":
        parts = [get(c) for c in ("domestic", "foreign:online", "foreign:store")]
        return parts[0] if all(parts) else []  # 拿國內的來比，國外多 1% 不算變好
    skip = lambda o: {x for e in o["exclude_channels"] for x in (CVS if e == "cat:cvs" else [e])}
    return [(o, p) for o, p in get("*") if place not in skip(o)]


def gone(old, new, today):
    """這次整筆不見的舊權益。"""
    if not old or old.get("schema") != 3:
        return []
    a, b = coverage(old, min(today, old["last_verified"])), coverage(new, today)
    return [o for key, was in a.items() if not (b.get(key) or regrouped(b, key)) for o, _ in was]


def warnings(old, new, today):
    """會讓回饋變好看、或讓限制消失的變動，需要人工確認。逐方案、逐通路比較，不受分組方式影響。"""
    if not old or old.get("schema") != 3:
        return []
    # 從上次查證日起算：換期當天舊權益剛到期，用今天比會以為是正常結束
    a, b, found = coverage(old, min(today, old["last_verified"])), coverage(new, today), {}
    live = lambda rows: [(o, p) for o, p in rows if p["start"] <= today <= p["end"]]
    best = lambda rows: max([max((v or 0 for v in o.get("rates", {}).values()), default=0) for o, _ in rows], default=0)
    for key, was in a.items():
        now = b.get(key) or regrouped(b, key)
        hit = lambda text: found.setdefault((text, key[1] or ("活動" if key[0] == "promo" else "不需切換")), []).append(key[2])
        if not now:
            hit("尚未到期卻消失" if any(p["end"] >= today for _, p in was) else "到期後整筆消失，沒有下一期")
            continue
        if live(was) and not live(now):
            hit("現行期間消失")
        if live(was) and live(now):
            was, now = live(was), live(now)
        if min(len(o["needs"]) for o, _ in was) > min(len(o["needs"]) for o, _ in now):
            hit("條件減少")
        if all(p["cap"] for _, p in was) and not all(p["cap"] for _, p in now):
            hit("上限消失")
        if key[0] == "main" and best(was) != best(now):
            hit(f"最高回饋率 {best(was) * 100:g}% → {best(now) * 100:g}%")
    out = [f"{text}：「{plan}」{'、'.join(c)}" for (text, plan), c in found.items()]
    cats = lambda card: {x for e in card["base"]["excludes"] for x in (CVS if e == "cat:cvs" else [e])}
    if gone := cats(old) - cats(new):
        out.append("不回饋通路減少：" + "、".join(sorted(gone)))
    if old["base"]["rates"] != new["base"]["rates"]:
        out.append(f"一般回饋改變：{old['base']['rates']} → {new['base']['rates']}")
    return out


def merged(places):
    """四家超商逐一列名與 cat:cvs 是同一件事，統一寫法再比較。"""
    s = {x for e in places for x in (CVS if e == "cat:cvs" else [e])}
    return sorted((s - set(CVS)) | {"cat:cvs"} if s >= set(CVS) else s)


def facts(card, rows):
    """一個通路目前的回饋、上限等事實，供新舊逐項比較。"""
    pct = lambda v: "未知" if v is None else f"{v * 100:g}%"
    cap = lambda p: card["caps"].get(p["cap"]) if p["cap"] else None
    show = {
        "回饋": lambda o, p: "／".join(pct(v) for v in o["rates"].values()) if "rates" in o else (pct(o["reward"]["value"]) if o["reward"]["type"] == "rate" else f"{o['reward']['value']:g} 元"),
        "上限": lambda o, p: f"{cap(p)['type']} {cap(p)['value']:g}" if cap(p) else "無",
        "門檻": lambda o, p: f"{o.get('min_spend') or 0:g}",
        "條件": lambda o, p: "、".join(sorted(o["needs"])) or "無",
        "排除通路": lambda o, p: "、".join(merged(o["exclude_channels"])) or "無",
        "支付": lambda o, p: f"{'、'.join(sorted(o['pay']['ok']))}（其他 {o['pay']['rest']}）",
        "期間": lambda o, p: f"{p['start']}～{p['end']}",
    }
    return {k: "；".join(sorted({f(o, p) for o, p in rows})) for k, f in show.items()}


def changes(old, new, today):
    """新舊逐項對照，不分好壞全部列出，給核對 PR 的 AI 看。相同的改動合成一行。"""
    if not old or old.get("schema") != 3:
        return []
    a, b, out = coverage(old, min(today, old["last_verified"])), coverage(new, today), {}
    for key in dict.fromkeys([*a, *b]):
        was, now = a.get(key) or regrouped(a, key), b.get(key) or regrouped(b, key)
        x, y = facts(old, was) if was else None, facts(new, now) if now else None
        if x and y:
            diff = [f"{k} {x[k]} → {y[k]}" for k in x if x[k] != y[k]]
        else:
            diff = [("新增" if y else "消失") + "：" + "，".join(f"{k} {v}" for k, v in (y or x).items() if v not in ("無", "0"))]
        for text in diff:
            out.setdefault((text, key[1] or ("活動" if key[0] == "promo" else "不需切換")), []).append(key[2])
    lines = [f"「{plan}」{'、'.join(c)}：{text}" for (text, plan), c in out.items()]
    for name, f in (("一般回饋", lambda c: c["base"]["rates"]), ("一般不回饋通路", lambda c: merged(c["base"]["excludes"])), ("一般不回饋支付", lambda c: sorted(c["base"]["pay"]["no"])),
                    ("一般最低消費", lambda c: c["base"]["min_spend"]), ("一般條款到期日", lambda c: c["base"]["valid_until"]), ("海外手續費", lambda c: c["foreign_fee"]["rate"])):
        if f(old) != f(new):
            lines.append(f"{name}：{f(old)} → {f(new)}")
    return lines


def page_changes(meta, before):
    """讀得到、但內容比上次少很多，或被導到別的網址：可能只剩導覽列或分頁沒載入。"""
    out = []
    for m in meta:
        was = before.get(m["url"])
        if m["ok"] and was and m["chars"] * 2 < was["chars"]:
            out.append(f"頁面內容大減 {was['chars']:,} → {m['chars']:,} 字，可能沒載入完整：{m['url']}")
        if m["ok"] and m["final_url"].rstrip("/") != m["url"].rstrip("/"):
            out.append(f"頁面被導到別處：{m['url']} → {m['final_url']}")
    return out


def add_defaults(card, cfg, today):
    """官方頁讀不到的項目，用 data/defaults/<id>.json 補上，一律標為待確認；官方頁有寫就不採用。"""
    path = ROOT / "data/defaults" / f"{cfg['id']}.json"
    if not path.exists():
        return []
    data, added = json.loads(path.read_text("utf-8")), []
    card["conditions"] += [c for c in data.get("conditions", []) if c["id"] not in {x["id"] for x in card["conditions"]}]
    for o in data["offers"]:
        p = o["periods"][0]
        hit = {c for x in card["offers"] if x["kind"] == o["kind"] and x["plan"] == o["plan"] for q in x["periods"]
               if q["start"] <= p["end"] and p["start"] <= q["end"] for c in spots(x)}
        left = [c for c in o["channels"] if not {c, *spots({**o, "channels": [c]})} & hit]
        if p["end"] < today or not left:
            continue
        cap = o.pop("cap", None)
        if cap:
            cid = f"default-{cap['type']}-{cap['value']}-{cap['period']}"
            card["caps"][cid] = cap
            p["cap"] = cid
        base = {"exclude_channels": [], "lock_in": False, "needs": [], "weak_channels": [], "evidence": []}
        new = {**base, **o, "channels": left, "id": f"default-{o['plan'] or o['kind']}-{left[0]}", "why": [data["why"]]}
        if o["kind"] == "main":
            new["rates"] = {l["id"]: o["rates"].get(l["id"], o["rates"].get("*")) for l in card["levels"]}
            new["grades"] = {k: "C" if v is None else "B" for k, v in new["rates"].items()}
        else:
            new["grade"] = "B"
        card["offers"].append(new)
        added.append(f"{o['plan'] or '權益'}（{'、'.join(left)}）")
    return added


def run_card(client, cfg, channels, today):
    path = ROOT / "data/cards" / f"{cfg['id']}.json"
    state = ROOT / "data/state" / f"{cfg['id']}.json"
    old = json.loads(path.read_text("utf-8")) if path.exists() else None
    meta = fetch_card(cfg)
    saved = json.loads(state.read_text("utf-8")) if state.exists() else {}
    known, before = saved.get("links"), saved.get("pages", {})
    bad = [m for m in meta if not m["ok"] and not m.get("optional")]
    if bad:
        e = RuntimeError("必讀頁不完整，未查證：" + "；".join(f"{m['url']}（{m['error']}）" for m in bad))
        e.clues = clues(cfg, meta, old)
        e.retry = all(m.get("retry") for m in bad)
        e.reason = "被銀行網站的安全驗證擋下" if any(m.get("blocked") for m in bad) else "銀行網站沒有回應" if e.retry else "官方頁失效或改版"
        raise e
    pages = {m["n"]: (ROOT / "pages" / cfg["id"] / f"{m['n']}.txt").read_text("utf-8") for m in meta if m["ok"]}
    links = sorted({u for m in meta for u in m["links"] if re.match(r"https://", u)})
    seen = links if known is None else known
    new, issues, usage = collect(client, cfg, channels, pages, meta, today, old)
    added = add_defaults(new, cfg, today)
    if errors := validate_card(new, cfg, channels):
        raise RuntimeError("定稿檢查失敗：" + "；".join(errors[:5]))
    if old and old.get("schema") == 3 and content_hash(old) == content_hash(new):
        new["last_changed"] = old["last_changed"]
    notes = warnings(old, new, today)
    path.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", "utf-8")
    state.parent.mkdir(exist_ok=True)
    state.write_text(json.dumps({"links": links, "pages": {**before, **{m["url"]: {k: m[k] for k in ("chars", "sha", "title")} for m in meta if m["ok"]}}}, ensure_ascii=False, indent=1) + "\n", "utf-8")
    grades = [g for o in new["offers"] for g in (list(o["grades"].values()) if "grades" in o else [o["grade"]])]
    lines = [f"權益 {len((old or new)['offers'])} → {len(new['offers'])} 筆，已確認 {grades.count('A')}／待確認 {grades.count('B')}／未知 {grades.count('C')}（依等級計）"]
    lines += [f"- **請確認**：{x}" for x in notes + page_changes(meta, before)]
    if lost := sorted(set(cfg.get("facts", {})) - {c["id"] for c in new["conditions"]}):
        lines.append(f"- **請確認**：條件代號 {'、'.join(lost)} 不見了，網站會改由使用者勾選；若只是改名，請更新 cards.json 的 facts")
    lines += [f"- 選讀頁讀不到，已略過：{m['url']}（{m['error']}）" for m in meta if not m["ok"]]
    lines += [f"- 官方頁讀不到現行條款，改用預設資料（待確認）：{x}" for x in added]
    lines += [f"- 頁面出現新連結：{u}" for u in links if u not in seen][:10]
    lines += [f"- 待確認：{o['plan'] or '權益'}（{'、'.join(o['channels'])}）：{'；'.join(o['why'] + (['通路無引文：' + '、'.join(o['weak_channels'])] if o['weak_channels'] else []))}"
              for o in new["offers"] if o["why"] or o["weak_channels"]]
    lines += clues(cfg, meta, old, finished(gone(old, new, today), new, meta))
    if diff := changes(old, new, today):
        lines += ["", f"<details><summary>全部改動（{len(diff)} 項，給 AI 核對）</summary>", "", *(f"- {x}" for x in diff), "", "</details>"]
    lines += ["", "<details><summary>複查修正與未能確認</summary>", ""]
    lines += [f"- 複查：{i['problem']}" for i in issues] + [f"- 未能確認：{x}" for x in new["unconfirmed"]]
    lines += ["", "用量：" + "、".join(f"{k} {v:,}" for k, v in usage.items()), "", "</details>"]
    print(f"{cfg['id']} 完成 {usage}", flush=True)
    return lines


def summary(cfg, ok, lines, reason, today):
    """PR 最上方的一列：結果，以及要不要處理。"""
    if ok:
        n = sum("**請確認**" in x for x in lines)
        return f"| {cfg['name']} | ✅ 已更新 | {f'看 {n} 項「請確認」' if n else '不用處理'} |"
    if cfg.get("manual"):
        return f"| {cfg['name']} | ✋ 人工維護 | 不在這次查證範圍 |"
    path = ROOT / "data/cards" / f"{cfg['id']}.json"
    offers = json.loads(path.read_text("utf-8"))["offers"] if path.exists() else []
    live = sum(any(p["start"] <= today <= p["end"] for p in o["periods"]) for o in offers)
    state = f"舊資料 {len(offers)} 筆中 {live} 筆仍有效" if live else "**舊的加碼已全部到期，網站暫時不會推薦，優先處理**"
    return f"| {cfg['name']} | ❌ {reason} | {state} |"


def main(argv):
    channels, config = load_catalog()
    argv = [] if argv == ["all"] else argv
    if bad := set(argv) - {c["id"] for c in config["cards"]}:
        raise SystemExit(f"未知卡片：{', '.join(sorted(bad))}")
    import anthropic
    client = make_client()
    today = datetime.now(TAIPEI).date().isoformat()
    channels["channels"] = active(channels["channels"], today)
    cards = [c for c in config["cards"] if not argv or c["id"] in argv]
    stop, reasons, later = [], {}, []

    def work(cfg):
        if cfg.get("manual"):
            return False, [cfg["manual"]]
        if stop:
            return False, ["API 餘額不足，未查證。請到 Claude Console 確認額度後重跑。"]
        try:
            return True, run_card(client, cfg, channels, today)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.WorkloadIdentityError):
            raise
        except Exception as e:
            print(f"{cfg['id']} 失敗：{e}", file=sys.stderr, flush=True)
            if "credit balance" in str(e):
                stop.append(1)
            reasons[cfg["id"]] = getattr(e, "reason", "查證沒有完成")
            if getattr(e, "retry", False):
                later.append(cfg["id"])
            return False, [f"**查證失敗，保留舊資料**：{str(e)[:600]}", *getattr(e, "clues", [])]

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(work, cards))
    # 網站暫時沒回應的卡，等其他卡跑完再試一次；還沒呼叫過模型，不會重複花費
    _robots.clear()
    for cid in list(later):
        i = next(i for i, c in enumerate(cards) if c["id"] == cid)
        ok, lines = work(cards[i])
        results[i] = ok, [*lines, "", "第一次網站沒有回應，已重試一次。"]
    report = [f"# 權益查證 {today}", "", "<!--TEST-->", "", "| 卡片 | 結果 | 要做什麼 |", "|---|---|---|"]
    report += [summary(c, ok, lines, reasons.get(c["id"], "未查證"), today) for c, (ok, lines) in zip(cards, results)]
    report += ["", "<!--DIFF-->", "", f"模型：{MODEL}"]
    for cfg, (_, lines) in zip(cards, results):
        report += ["", f"## {cfg['name']}", *lines]
    # 網頁文字不應在 PR 中觸發 GitHub 通知
    (ROOT / "report.md").write_text("\n".join(report).replace("@", "＠")[:60000] + "\n", "utf-8")
    if not any(ok for ok, _ in results):
        raise SystemExit("沒有任何卡片查證成功")


if __name__ == "__main__":
    main(sys.argv[1:])
