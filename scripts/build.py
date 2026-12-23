"""把資料與計算程式併入單一 HTML：_site/index.html"""
import json
from pathlib import Path

from validate import ROOT, load_catalog, validate_card


def main():
    channels, config = load_catalog()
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
        card["default_plan"] = c.get("default_plan", "")
        cards.append(card)
    data = {"categories": channels["categories"], "channels": [{k: v for k, v in c.items() if k != "aliases"} for c in channels["channels"]], "payments": [{k: p[k] for k in ("id", "class", "name")} for p in channels["payments"]], "cards": cards, "tracked": [{"id": c["id"], "name": c["name"]} for c in config["cards"]]}
    # 避免資料中的 </script> 提早結束標籤
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    html = (ROOT / "site/index.html").read_text("utf-8")
    html = html.replace("/*__CALC__*/", (ROOT / "site/calc.js").read_text("utf-8"))
    html = html.replace("/*__DATA__*/null", blob)
    out = ROOT / "_site"
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(html, "utf-8")
    print(f"完成：{len(cards)}/{len(config['cards'])} 張卡")


if __name__ == "__main__":
    main()
