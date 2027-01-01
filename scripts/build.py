"""把資料與計算程式併入單一 HTML：_site/index.html"""
import json
from pathlib import Path

from validate import ROOT, apply_facts, check_accepts, load_catalog, validate_card


def main():
    channels, config = load_catalog()
    accepts = json.loads((ROOT / "data/accepts.json").read_text("utf-8"))
    if errors := check_accepts(accepts, channels, config):
        raise SystemExit("accepts.json 未通過檢查：\n" + "\n".join(errors))
    cards = []
    for c in config["cards"]:
        path = ROOT / "data/cards" / f"{c['id']}.json"
        if not path.exists():
            continue
        card = json.loads(path.read_text("utf-8"))
        errors = validate_card(card, c, channels)
        if errors:
            raise SystemExit(f"{path.name} 未通過檢查：\n" + "\n".join(errors))
        for o in card["offers"]:
            o.pop("evidence", None)  # 證據留在 repo，不放進網頁
        card["base"].pop("evidence", None)
        if lost := apply_facts(card, c):
            print(f"{c['name']}：條件 {'、'.join(lost)} 不在資料中，網站改由使用者勾選")
        card["bank"] = c["bank"]
        for x in [*card["levels"], *card["conditions"], *card["caps"].values(), card["foreign_fee"]]:
            x["ref"] = [{"url": r["url"]} for r in x.get("ref", [])]  # 網頁只放網址，引文留在資料檔
        card["default_plan"] = c.get("default_plan", "")
        cards.append(card)
    # 新通路要過半的卡查證過才顯示，避免只有一兩張卡時看起來像首選
    shown = [c for c in channels["channels"] if sum(c["id"] in k.get("checked_channels", []) for k in cards) * 2 > len(cards)]
    count = lambda cat: sum(c["cat"] == cat for c in shown)
    cats = [{"id": k["id"], "name": k["name"], "short": k.get("short_many", k["short"]) if count(k["id"]) > 1 else k["short"]} for k in channels["categories"]]
    data = {"categories": cats, "holidays": json.loads((ROOT / "data/holidays.json").read_text("utf-8")), "channels": [{**{k: v for k, v in c.items() if k not in ("aliases", "since")}, "accepts": accepts.get(c["id"], {})} for c in shown], "payments": [{k: p[k] for k in ("id", "class", "name", "quick") if k in p} for p in channels["payments"]], "cards": cards, "tracked": [{"id": c["id"], "name": c["name"]} for c in config["cards"]]}
    # 避免資料中的 </script> 提早結束標籤
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    html = (ROOT / "site/index.html").read_text("utf-8")
    html = html.replace("/*__CALC__*/", (ROOT / "site/calc.js").read_text("utf-8"))
    html = html.replace("/*__DATA__*/null", blob)
    out = ROOT / "_site"
    out.mkdir(exist_ok=True)
    banks = list(dict.fromkeys([c["bank"] for c in config["cards"]] + channels["banks"]))  # 自己的卡排前面
    edit = json.dumps({"categories": data["categories"], "channels": [{k: c[k] for k in ("id", "name", "cat")} for c in channels["channels"]],
                       "payments": data["payments"], "accepts": accepts, "banks": banks, "mine": len({c["bank"] for c in config["cards"]})}, ensure_ascii=False).replace("<", "\\u003c")
    page = (ROOT / "site/edit.html").read_text("utf-8")
    (out / "edit.html").write_text(page.replace("/*__DATA__*/null", edit), "utf-8")
    (out / "index.html").write_text(html, "utf-8")
    print(f"完成：{len(cards)}/{len(config['cards'])} 張卡")


if __name__ == "__main__":
    main()
