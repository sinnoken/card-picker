"""用 Claude API 查證各卡權益，寫入 data/cards/*.json，並產生 report.md。

用法：python scripts/collect.py [卡片 id ...]    不帶參數或填 all 則查全部
登入：GitHub Actions 用工作負載身分聯合（免金鑰）；本機用 ANTHROPIC_API_KEY。
環境變數 CLAUDE_MODEL 可更換模型。
"""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from validate import ROOT, SCHEMA, load_catalog, validate_card

MODEL = os.environ.get("CLAUDE_MODEL") or "claude-sonnet-5-6"
MAX_SEARCH, MAX_FETCH, MAX_TURNS, MAX_REJECTS = 8, 8, 14, 3
TAIPEI = timezone(timedelta(hours=8))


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


def squash(text):
    return re.sub(r"[\s*_|#\\]+", "", text)


class Seen:
    """記錄實際出現在工具結果中的網址與內文，用來擋掉編造的來源。"""

    def __init__(self):
        self.found, self.fetched = set(), {}

    def add(self, content):
        for b in content:
            b = b if isinstance(b, dict) else b.model_dump()
            c = b.get("content")
            if b["type"] == "web_search_tool_result" and isinstance(c, list):
                self.found |= {r["url"] for r in c if r.get("url")}
            elif b["type"] == "web_fetch_tool_result" and c.get("type") == "web_fetch_result":
                src = c["content"]["source"]
                self.fetched[c["url"]] = squash(src["data"]) if src["type"] == "text" else None


def provenance(card, seen):
    errors = []
    for name, item in [(k, card[k]) for k in ("foreign_fee", "points", "base")] + [(o["id"], o) for o in card["offers"]]:
        url = item["source_url"]
        if item["status"] == "A" and url not in seen.fetched:
            errors.append(f"{name}：A 級來源沒有實際讀取過，請用 web_fetch 讀取或改標 B")
        elif item["status"] == "B" and url not in seen.found | set(seen.fetched):
            errors.append(f"{name}：來源網址沒有出現在搜尋結果中")
        elif item["status"] == "A" and "evidence" in item:
            page, quote = seen.fetched[url], squash(item["evidence"])
            # PDF 沒有可比對的文字，保留 A 級，由人工在 PR 中確認
            if page is not None and (len(quote) < 6 or quote not in page):
                errors.append(f"{name}：evidence 在來源頁找不到，請原樣複製或改標 B")
    return errors


def collect(client, cfg, channels, today, old=None):
    tools = [
        {"type": "web_search_20250305", "name": "web_search", "max_uses": MAX_SEARCH, "allowed_domains": cfg["domains"]},
        {"type": "web_fetch_20250910", "name": "web_fetch", "max_uses": MAX_FETCH, "allowed_domains": cfg["domains"], "max_content_tokens": 40000},
        {"name": "submit_card", "description": "提交查證完成的卡片資料", "input_schema": SCHEMA},
    ]
    current = [o for o in (old or {}).get("offers", []) if o["end"] >= today]
    urls = list(dict.fromkeys(cfg["seed_urls"] + [o["source_url"] for o in current]))
    task = "\n".join([
        f"今天是 {today}。請查證：{cfg['name']}",
        f"重點：{cfg['focus']}" if cfg.get("focus") else "",
        "官方網域：" + "、".join(cfg["domains"]),
        "先讀這些頁面：\n" + "\n".join(urls) if urls else "",
        "可用通路：" + json.dumps(channels, ensure_ascii=False),
        "上次資料（需重新查證）：" + json.dumps([{k: v for k, v in o.items() if k != "evidence"} for o in current], ensure_ascii=False) if current else "",
    ])
    messages = [{"role": "user", "content": task}]
    seen, usage, rejects = Seen(), {"in": 0, "cache_write": 0, "cache_read": 0, "out": 0, "search": 0}, 0
    system = (ROOT / "prompts/collect.md").read_text("utf-8")

    for _ in range(MAX_TURNS):
        with client.messages.stream(model=MODEL, max_tokens=32000, system=system, tools=tools, messages=messages, cache_control={"type": "ephemeral"}) as stream:
            msg = stream.get_final_message()
        usage["in"] += msg.usage.input_tokens
        usage["cache_write"] += msg.usage.cache_creation_input_tokens or 0
        usage["cache_read"] += msg.usage.cache_read_input_tokens or 0
        usage["out"] += msg.usage.output_tokens
        if msg.usage.server_tool_use:
            usage["search"] += msg.usage.server_tool_use.web_search_requests or 0
        seen.add(msg.content)
        messages.append({"role": "assistant", "content": msg.content})
        if msg.stop_reason == "pause_turn":
            continue
        if msg.stop_reason in ("max_tokens", "refusal"):
            raise RuntimeError(f"模型提前停止：{msg.stop_reason}")
        calls = [b for b in msg.content if b.type == "tool_use"]
        if not calls:
            messages.append({"role": "user", "content": "請呼叫 submit_card 提交結果；查不到的項目標 C 或填 null。"})
            continue
        results = []
        for call in calls:
            errors = validate_card(call.input, cfg, channels) or provenance(call.input, seen)
            if not errors:
                return {"schema": 1, "card_id": cfg["id"], "name": cfg["name"], "queried_at": today, **{k: call.input[k] for k in SCHEMA["properties"]}}, usage
            results.append({"type": "tool_result", "tool_use_id": call.id, "is_error": True, "content": "\n".join(errors[:30])})
        rejects += 1
        if rejects >= MAX_REJECTS:
            raise RuntimeError("多次未通過檢查：" + "；".join(errors[:5]))
        messages.append({"role": "user", "content": results})
    raise RuntimeError("超過回合上限仍未完成")


def describe(old, new):
    """列出權益增減，方便在 PR 中檢查。"""
    def rows(card):
        out = {}
        for o in (card or {}).get("offers", []):
            rates = "／".join("未能確認" if v is None else f"{v * 100:g}%" for v in o.get("rates", {}).values())
            key = f"{o['plan'] or '活動'}｜{'、'.join(sorted(o['channels']))}｜{rates or o['note']}｜{o['start']}～{o['end']}｜{o['status']}"
            out[key] = o["source_url"]
        return out
    a, b = rows(old), rows(new)
    alive = lambda k: k.split("～")[1][:10] >= new["queried_at"]
    return [f"- 新增：{k}（{b[k]}）" for k in b if k not in a] + [
        f"- **移除但尚未到期，請確認**：{k}" if alive(k) else f"- 移除（已到期）：{k}" for k in a if k not in b]


def main(argv):
    channels, config = load_catalog()
    known = {c["id"] for c in config["cards"]}
    if argv == ["all"]:
        argv = []
    if bad := set(argv) - known:
        raise SystemExit(f"未知卡片：{', '.join(sorted(bad))}")
    import anthropic
    client = make_client()
    today = datetime.now(TAIPEI).date().isoformat()
    report, ok = [f"# 權益更新 {today}", "", f"模型：{MODEL}。合併前請抽查來源連結。查證失敗的卡片保留舊資料。"], 0
    for cfg in config["cards"]:
        if argv and cfg["id"] not in argv:
            continue
        path = ROOT / "data/cards" / f"{cfg['id']}.json"
        old = json.loads(path.read_text("utf-8")) if path.exists() else None
        report += ["", f"## {cfg['name']}"]
        try:
            card, u = collect(client, cfg, channels, today, old)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.WorkloadIdentityError):
            raise
        except Exception as e:
            print(f"{cfg['id']} 失敗：{e}", file=sys.stderr)
            if "credit balance" in str(e):
                report.append("API 餘額不足，其餘卡片未查證。請到 Claude Console 確認額度後重跑。")
                break
            report.append(f"查證失敗：{str(e)[:500]}")
            continue
        path.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", "utf-8")
        ok += 1
        report += describe(old, card) or ["權益沒有變動。"]
        report += [f"- 未能確認：{x}" for x in card["unconfirmed"]]
        report.append(f"\n用量：輸入 {u['in']:,}、快取寫入 {u['cache_write']:,}、快取讀取 {u['cache_read']:,}、輸出 {u['out']:,} token，搜尋 {u['search']} 次")
        print(f"{cfg['id']} 完成 {u}")
    # 網頁文字不應在 PR 中觸發 GitHub 通知
    (ROOT / "report.md").write_text("\n".join(report).replace("@", "＠")[:60000] + "\n", "utf-8")
    if not ok:
        raise SystemExit("沒有任何卡片查證成功")


if __name__ == "__main__":
    main(sys.argv[1:])
