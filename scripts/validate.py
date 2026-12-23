"""卡片資料檢查。collect.py 與 build.py 共用。"""
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
STATUS = {"enum": ["A", "B", "C"]}
RATE = {"type": ["number", "null"], "minimum": 0, "maximum": 0.3}
STR = {"type": "string"}


def obj(props, required=None):
    return {"type": "object", "properties": props, "required": list(props) if required is None else required}


SCHEMA = obj({
    "levels": {"type": "array", "minItems": 1, "items": obj({"id": STR, "label": STR, "how": STR})},
    "foreign_fee": obj({"rate": {"type": "number", "minimum": 0, "maximum": 0.05}, "status": STATUS, "source_url": STR, "note": STR}),
    "points": obj({"name": STR, "ntd_per_point": {"type": ["number", "null"]}, "status": STATUS, "source_url": STR, "note": STR}),
    "base": obj({"rate": {"type": "number", "minimum": 0, "maximum": 0.1}, "excludes": {"type": "array", "items": STR}, "status": STATUS, "source_url": STR}),
    "offers": {"type": "array", "items": obj({
        "id": {"type": "string", "pattern": "^[a-z0-9-]+$"},
        "kind": {"enum": ["main", "promo"], "description": "main：可單獨計算的回饋率，已含一般消費回饋；promo：需另外登錄或達標的疊加活動"},
        "plan": {"type": "string", "description": "需切換的方案名稱；不需切換填空字串"},
        "channels": {"type": "array", "minItems": 1, "items": STR, "description": "通路 id；foreign:any 代表所有國外交易含線上；* 代表全部"},
        "exclude_channels": {"type": "array", "items": STR},
        "rates": {"type": "object", "additionalProperties": RATE, "description": "等級 id 對應總回饋率，3.3% 填 0.033；官方沒寫填 null"},
        "pay": {"type": "string", "description": "怎麼付"},
        "pay_step": {"type": "boolean", "description": "是否必須另外綁定支付工具"},
        "lock_in": {"type": "boolean", "description": "切換後是否在期間內不能換回"},
        "cap": obj({"type": {"enum": ["none", "spend", "reward", "credit_limit_plus"]}, "value": {"type": "number", "minimum": 0}, "period": STR,
                    "group": {"type": "string", "description": "多筆 offer 共用同一個上限時，填相同名稱；各自獨立則省略"}}, ["type"]),
        "requires": {"type": "string", "description": "並非所有持卡人都能用時，寫明資格（例如需子女開戶）；人人可用則省略。不含等級條件"},
        "min_spend": {"type": "number", "minimum": 0}, "max_spend": {"type": "number", "minimum": 0},
        "start": STR, "end": STR,
        "reward": {**obj({"type": {"enum": ["fixed", "rate"]}, "value": {"type": "number", "minimum": 0}, "max": {"type": "number", "minimum": 0}}, ["type", "value"]),
                   "description": "promo 專用：fixed 為固定金額，rate 為額外回饋率（0.03），max 為回饋上限"},
        "register": obj({"required": {"type": "boolean"}, "url": STR, "quota": STR}, ["required"]),
        "exclusions": STR, "note": STR, "source_url": STR, "status": STATUS,
        "evidence": {"type": "string", "maxLength": 80, "description": "從官方頁原樣複製、含回饋率數字的一小段文字，60 字以內"},
    }, ["id", "kind", "plan", "channels", "start", "end", "exclusions", "note", "source_url", "status", "evidence"])},
    "unconfirmed": {"type": "array", "items": STR},
})


def load_catalog():
    read = lambda p: json.loads((ROOT / p).read_text("utf-8"))
    return read("data/channels.json"), read("data/cards.json")


def official(url, domains):
    p = urlparse(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == d or host.endswith("." + d) for d in domains)


def homepage(url):
    p = urlparse(url)
    return p.path.strip("/") == "" and not p.query


def validate_card(card, config, channels):
    """回傳錯誤訊息清單；空清單代表通過。"""
    errors = [f"{'/'.join(map(str, e.path)) or '根層'}：{e.message[:200]}" for e in Draft202012Validator(SCHEMA).iter_errors(card)]
    if errors:
        return errors
    ids = {c["id"] for c in channels["channels"]}
    cats = {"cat:" + c["id"] for c in channels["categories"]}
    levels = {l["id"] for l in card["levels"]}
    seen, groups = set(), {}

    def source(where, item):
        url = item["source_url"]
        if item["status"] == "A" and not official(url, config["domains"]):
            errors.append(f"{where}：A 級必須附官方網址（{'、'.join(config['domains'])}）")
        elif url and (urlparse(url).scheme != "https" or homepage(url)):
            errors.append(f"{where}：來源須為 https 的直接頁面，不可是首頁")

    for key in ("foreign_fee", "points", "base"):
        source(key, card[key])
    if card["points"]["status"] == "A" and not card["points"]["ntd_per_point"]:
        errors.append("points：A 級須填每點價值")
    if card["points"]["ntd_per_point"] not in (1, None):
        errors.append("points：rates 必須先換算成新臺幣價值，再把 ntd_per_point 填 1，並在 note 說明原比率")
    for x in card["base"]["excludes"]:
        if x not in ids | cats:
            errors.append(f"base.excludes：未知通路 {x}")
    for o in card["offers"]:
        w = o["id"]
        if w in seen:
            errors.append(f"{w}：id 重複")
        seen.add(w)
        for x in o["channels"]:
            if x not in ids | {"*", "foreign:any"}:
                errors.append(f"{w}：未知通路 {x}")
        for x in o.get("exclude_channels", []):
            if x not in ids | cats:
                errors.append(f"{w}：未知排除通路 {x}")
        try:
            if date.fromisoformat(o["start"]) > date.fromisoformat(o["end"]):
                errors.append(f"{w}：起日晚於訖日")
        except ValueError:
            errors.append(f"{w}：日期須為 YYYY-MM-DD")
        source(w, o)
        if o["kind"] == "promo" and "reward" not in o:
            errors.append(f"{w}：promo 缺少 reward")
        if o["kind"] == "main":
            if set(o.get("rates", {})) != levels:
                errors.append(f"{w}：rates 必須涵蓋所有等級 {sorted(levels)}")
            if not o.get("pay"):
                errors.append(f"{w}：缺少 pay")
            cap = o.get("cap")
            if not cap:
                errors.append(f"{w}：缺少 cap")
            elif cap["type"] != "none" and "value" not in cap:
                errors.append(f"{w}：cap 缺少 value")
            elif cap.get("group"):
                same = (cap["type"], cap.get("value"))
                if groups.setdefault(cap["group"], same) != same:
                    errors.append(f"{w}：同一 cap.group 的 type 與 value 必須相同")
    return errors
