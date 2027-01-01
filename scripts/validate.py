"""資料結構、證據核對與評級。collect.py 與 build.py 共用，不使用 AI。"""
import hashlib
import json
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
STR = {"type": "string"}
NUM = {"type": "number", "minimum": 0}
EV = {"type": "array", "items": STR, "description": "佐證的 quote id"}


def obj(props, required=None, **kw):
    return {"type": "object", "properties": props, "required": list(props) if required is None else required, "additionalProperties": False, **kw}


RATE = obj({
    "level": STR,
    "rate": {"type": ["number", "null"], "minimum": 0, "maximum": 0.3, "description": "總回饋率，3.3% 填 0.033；官方沒寫填 null"},
    "parts": {"type": "array", "items": NUM, "description": "官方分項寫時填各項，例如基本 0.01 加碼 0.02；總和須等於 rate。官方直接寫總數則省略"},
    "ev": EV,
}, ["level", "rate", "ev"])

# 模型輸出的格式。評級、id 與有效性一律由程式決定，不由模型填。
DRAFT = obj({
    "quotes": {"type": "array", "items": obj({"id": STR, "page": {"type": "integer"}, "text": {"type": "string", "maxLength": 400}}),
               "description": "從頁面原樣複製的片段，可供多處引用"},
    "levels": {"type": "array", "minItems": 1, "items": obj({"id": STR, "label": STR, "how": STR, "ev": EV}), "description": "卡友等級，由低到高；沒有分級就只放一個 L1"},
    "conditions": {"type": "array", "items": obj({"id": {"type": "string", "pattern": "^[a-z0-9-]+$"}, "text": STR, "ev": EV}),
                   "description": "並非人人符合的條件，例如需登錄、當期滿額、親子資格"},
    "caps": {"type": "array", "items": obj({"id": STR, "type": {"enum": ["spend", "reward", "credit_limit_plus"]}, "value": NUM, "period": STR, "ev": EV}),
             "description": "回饋上限；共用同一上限的項目引用同一個 id"},
    "base": obj({"rates": {"type": "array", "items": RATE}, "excludes": {"type": "array", "items": STR}, "excludes_ev": EV, "pay_no": {"type": "array", "items": STR, "description": "連一般回饋都沒有的支付工具"},
                 "min_spend": NUM, "valid_until": {"type": ["string", "null"]}, "valid_ev": EV}, ["rates", "excludes", "excludes_ev", "valid_until", "valid_ev"]),
    "foreign_fee": obj({"rate": {"type": ["number", "null"], "minimum": 0, "maximum": 0.05}, "parts": {"type": "array", "items": NUM}, "note": STR, "ev": EV}, ["rate", "note", "ev"]),
    "points": obj({"name": STR, "ntd_per_point": {"type": ["number", "null"]}, "note": STR, "ev": EV}),
    "offers": {"type": "array", "items": obj({
        "kind": {"enum": ["main", "promo"]},
        "plan": STR,
        "channels": {"type": "array", "minItems": 1, "items": STR},
        "exclude_channels": {"type": "array", "items": STR},
        "rates": {"type": "array", "items": RATE},
        "reward": obj({"type": {"enum": ["fixed", "rate"]}, "value": NUM, "max": NUM, "ev": EV}, ["type", "value", "ev"]),
        "pay": obj({"ok": {"type": "array", "minItems": 1, "items": STR}, "no": {"type": "array", "items": STR}, "rest": {"enum": ["no", "yes", "unknown"]}}),
        "pay_text": STR, "pay_ev": EV, "fee": obj({"rate": NUM, "ev": EV}), "lock_in": {"type": "boolean"},
        "needs": {"type": "array", "items": STR}, "min_spend": NUM, "max_spend": NUM,
        "periods": {"type": "array", "minItems": 1, "items": obj({"start": STR, "end": STR, "cap": {"type": ["string", "null"]}}), "description": "只有期間或上限不同時，合併成一筆多個期間"},
        "channels_ev": EV, "periods_ev": EV, "limits_ev": EV,
        "exclusions": STR, "note": STR,
    }, ["kind", "plan", "channels", "rates", "pay", "pay_text", "pay_ev", "needs", "periods", "channels_ev", "periods_ev", "limits_ev", "exclusions", "note"])},
    "unconfirmed": {"type": "array", "items": STR},
})


def load_catalog():
    read = lambda p: json.loads((ROOT / p).read_text("utf-8"))
    return read("data/channels.json") | read("data/payments.json"), read("data/cards.json")


def official(url, domains):
    p = urlparse(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == d or host.endswith("." + d) for d in domains)


def homepage(url):
    p = urlparse(url)
    return p.path.strip("/") == "" and not p.query


# ---------- 原文比對 ----------

def squash(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def has_rate(text, rate):
    """回傳 'exact'、'upto'（僅寫「最高」）或 None。2% 不會誤中 2.2%。"""
    n = f"{rate * 100:.4f}".rstrip("0").rstrip(".")
    word = {"0.5": "零點五|0點5|○[.．]五", "1": "一", "1.5": "一點五", "2": "二"}.get(n, "$^")
    if re.search(rf"百分之\s*(?:{re.escape(n)}(?![\d.])|{word})", text):
        return "exact"
    pat = re.compile(rf"(?<![\d.]){re.escape(n)}(?:\.0+|(?<=\.\d)0+)?(?=\s*%)")
    found = None
    for m in pat.finditer(text):
        if not re.search(r"(最高|最優|高達|上看)[^\d%]{0,6}$", text[:m.start()]):
            return "exact"
        found = "upto"
    return found


def has_amount(text, value):
    t = squash(text).replace(",", "")
    v = int(value) if float(value).is_integer() else value
    forms = [str(v)]
    if value >= 10000 and value % 1000 == 0:
        forms.append(f"{value / 10000:g}萬")
    if value >= 1000 and value % 1000 == 0:
        forms += [f"{value / 1000:g}千", f"{value / 1000:g}仟"]
    return any(re.search(rf"(?<![\d.]){re.escape(f)}(?!\d)", t) for f in forms)


def find_dates(text):
    """抽出 (年或 None, 月, 日)，民國年轉西元；區間訖日沒寫年時沿用起日的年。"""
    t = squash(text)
    out, last, pos = set(), None, 0
    pat = r"(?:(20\d\d|1[01]\d)(?:年|[/.\-]))?(\d{1,2})(?:月|[/.\-])(\d{1,2})(?![\d%.])"
    for m in re.finditer(pat, t):
        y, mo, d = m.groups()
        if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31):
            continue
        year = int(y) + (1911 if y and int(y) < 200 else 0) if y else None
        between = t[pos:m.start()]
        if year is None and last and len(between) <= 12 and re.search(r"[~～\-–—至到]", between):
            year = last
        out.add((year, int(mo), int(d)))
        last, pos = year, m.end()
    return out


def has_date(dates, iso):
    y, m, d = map(int, iso.split("-"))
    return (y, m, d) in dates or (None, m, d) in dates


# ---------- 結構檢查：不通過就退回重寫 ----------

def check_draft(d, pages, channels):
    errors = [f"{'/'.join(map(str, e.path)) or '根層'}：{e.message[:200]}" for e in Draft202012Validator(DRAFT).iter_errors(d)]
    if errors:
        return errors
    ids, pays = {c["id"] for c in channels["channels"]}, pay_ids(channels)
    cats = {"cat:" + c["id"] for c in channels["categories"]}
    wild = set(channels["wildcards"])
    texts = {n: squash(t) for n, t in pages.items()}
    quotes, levels = {}, {l["id"] for l in d["levels"]}
    conds, caps = {c["id"] for c in d["conditions"]}, {c["id"] for c in d["caps"]}
    for q in d["quotes"]:
        if q["id"] in quotes:
            errors.append(f"quote {q['id']} 重複")
        quotes[q["id"]] = q
        s = squash(q["text"])
        if len(s) < 3 or s not in texts.get(q["page"], ""):
            errors.append(f"quote {q['id']}：第 {q['page']} 頁找不到這段文字，必須原樣連續複製，不可省略或拼接")

    def refs(where, evs):
        errors.extend(f"{where}：引用了不存在的 quote {e}" for e in evs if e not in quotes)

    def rates(where, items):
        if [r["level"] for r in items if r["level"] in levels].__len__() != len(levels) or len(items) != len(levels):
            errors.append(f"{where}：rates 須剛好涵蓋每個等級 {sorted(levels)}")
        for r in items:
            refs(where, r["ev"])
            if r.get("parts") and r["rate"] is not None and abs(sum(r["parts"]) - r["rate"]) > 1e-6:
                errors.append(f"{where}：parts 總和不等於 rate")

    for k in ("levels", "conditions", "caps"):
        for x in d[k]:
            refs(f"{k} {x['id']}", x["ev"])
    b = d["base"]
    rates("base", b["rates"])
    refs("base", b["excludes_ev"] + b["valid_ev"])
    refs("foreign_fee", d["foreign_fee"]["ev"])
    refs("points", d["points"]["ev"])
    if d["points"]["ntd_per_point"] not in (1, None):
        errors.append("points：rates 須先換算成新臺幣價值，ntd_per_point 再填 1，並在 note 說明原比率")
    errors += [f"base.excludes：未知通路 {x}" for x in b["excludes"] if x not in ids | cats]
    errors += [f"base.pay_no：未知支付 {x}" for x in b.get("pay_no", []) if x not in pays]
    seen = {}
    for i, o in enumerate(d["offers"], 1):
        w = f"offers[{i}] {o['plan'] or o['kind']} {','.join(o['channels'])}"
        errors += [f"{w}：未知通路 {x}" for x in o["channels"] if x not in ids | wild]
        errors += [f"{w}：未知排除通路 {x}" for x in o.get("exclude_channels", []) if x not in ids | cats]
        errors += [f"{w}：未知條件 {x}" for x in o["needs"] if x not in conds]
        errors += [f"{w}：未知支付 {x}" for x in o["pay"]["ok"] + o["pay"]["no"] if x not in pays]
        errors += [f"{w}：文字提到支付 {x}，請放進 pay.ok 或 pay.no" for x in unlisted(o, channels)]
        refs(w, o["channels_ev"] + o["periods_ev"] + o["limits_ev"] + o["pay_ev"] + (o["fee"]["ev"] if "fee" in o else []))
        for p in o["periods"]:
            if p["cap"] is not None and p["cap"] not in caps:
                errors.append(f"{w}：未知上限 {p['cap']}")
            try:
                if date.fromisoformat(p["start"]) > date.fromisoformat(p["end"]):
                    errors.append(f"{w}：起日晚於訖日")
            except ValueError:
                errors.append(f"{w}：日期須為 YYYY-MM-DD")
        if o["kind"] == "main":
            rates(w, o["rates"])
        elif "reward" not in o:
            errors.append(f"{w}：promo 缺少 reward")
        else:
            refs(w, o["reward"]["ev"])
        key = json.dumps([o["kind"], o["plan"], sorted(o["channels"]), sorted(o["pay"]["ok"]), sorted(o["needs"]), o.get("min_spend")], ensure_ascii=False)
        if key in seen and o["kind"] == "main":
            errors.append(f"{w}：與 offers[{seen[key]}] 重複；若只有期間或上限不同，請合併到 periods")
        seen[key] = i
    return errors


# ---------- 支付方式 ----------

def pay_ids(channels):
    return {p["id"] for p in channels["payments"]} | {"class:" + k for k in channels["classes"]}


def mentioned(text, channels):
    """文字裡提到的支付工具 id。先比對長的別名，避免「台新Pay+」誤中「台新Pay」。"""
    t, found = squash(text).lower(), set()
    names = [(squash(a).lower(), p["id"]) for p in channels["payments"] if p["id"] != "card" for a in p["aliases"]]
    for a, pid in sorted(names, key=lambda x: -len(x[0])):
        if a in t:
            found.add(pid)
            t = t.replace(a, "|")
    return found


def unlisted(o, channels):
    """付款說明或排除事項提到、卻沒有歸入 ok 或 no 的支付工具。"""
    cls = {p["id"]: "class:" + p["class"] for p in channels["payments"]}
    known = set(o["pay"]["ok"]) | set(o["pay"]["no"])
    return sorted(p for p in mentioned(o["pay_text"] + "｜" + o["exclusions"], channels) if p not in known and cls[p] not in known)


def prove_pay(pay, text, channels):
    """只採用引文裡有寫的支付工具。回傳 (pay, 沒有佐證的 id)。"""
    cls = {p["id"]: "class:" + p["class"] for p in channels["payments"]}
    said = mentioned(text, channels) | {"card"}
    ok = [x for x in pay["ok"] if x in said or any(cls[p] == x for p in said) or (x == "class:nfc" and "行動支付" in text)]
    if len(ok) == len(pay["ok"]):
        return {"ok": pay["ok"], "no": pay["no"], "rest": "unknown" if pay["rest"] == "yes" and not text else pay["rest"]}, []
    if not ok:  # 整筆都靠這些工具，留著但降為待確認
        return dict(pay), pay["ok"]
    return {"ok": ok, "no": pay["no"], "rest": "unknown"}, []


# ---------- 評級與定稿 ----------

def finalize(d, meta, cfg, channels, today):
    """由程式核對每個數字與日期是否真的寫在引文裡，決定 A／B／C。"""
    quotes = {q["id"]: unicodedata.normalize("NFKC", q["text"]) for q in d["quotes"]}
    urls = {m["n"]: m["url"] for m in meta}
    page_of = {q["id"]: q["page"] for q in d["quotes"]}
    join = lambda evs: "\n".join(quotes[e] for e in evs)
    link = lambda evs: urls[page_of[evs[0]]] if evs else ""
    # ref：這個事實出自哪一頁的哪句話。只供人工對照，不影響評級與排名
    ref = lambda evs: [{"url": urls[page_of[e]], "quote": quotes[e]} for e in dict.fromkeys(evs)]
    alias = {c["id"]: c["aliases"] for c in channels["channels"]} | channels["wildcards"]
    signup = {m["n"]: m.get("register") for m in meta}

    def register(c):
        """需要登錄的條件，附上出處那一頁的登錄網址。"""
        url = next((signup[page_of[e]] for e in c["ev"] if signup.get(page_of[e])), "") if "登錄" in c["text"] else ""
        return {"register": url} if url else {}
    level_ok = {l["id"] for l in d["levels"] if l["ev"]}

    def grade_rate(r, more=()):
        if r["rate"] is None:
            return "C", "官方未寫明回饋率"
        text = join(dict.fromkeys(r["ev"] + list(more)))  # 同一筆權益引用的其他原文也算
        hits = [has_rate(text, x) for x in (r.get("parts") or [r["rate"]])]
        if r["rate"] == 0 and r["ev"]:
            return "A", ""
        if None in hits:
            return "B", "引文沒有這個回饋率"
        if "upto" in hits and not (len(d["levels"]) > 1 and r["level"] in level_ok):
            return "B", "官方只寫「最高」"
        return "A", ""

    cap_ids, caps = {}, {}
    for c in d["caps"]:
        cid = base = f"{c['type']}-{c['value']:g}-{c['period']}"
        n = 2
        while cid in caps:
            cid, n = f"{base}-{n}", n + 1
        cap_ids[c["id"]] = cid
        caps[cid] = {"type": c["type"], "value": c["value"], "period": c["period"], "ok": has_amount(join(c["ev"]), c["value"]), "ref": ref(c["ev"])}
    cond_ok = {c["id"]: bool(c["ev"]) for c in d["conditions"]}

    offers, used = [], {}
    for o in d["offers"]:
        why, weak = [], []
        dates = find_dates(join(o["periods_ev"]))
        # 期間中途改上限時，官方只寫「3/1 起」，前一段的訖日由此推得，兩者有其一即可
        day = lambda iso, n: (date.fromisoformat(iso) + timedelta(n)).isoformat()
        starts, ends = {p["start"] for p in o["periods"]}, {p["end"] for p in o["periods"]}
        proven, undated = [], []
        for p in o["periods"]:
            s_ok = has_date(dates, p["start"]) or (day(p["start"], -1) in ends and has_date(dates, day(p["start"], -1)))
            e_ok = has_date(dates, p["end"]) or (day(p["end"], 1) in starts and has_date(dates, day(p["end"], 1)))
            proven.append(s_ok and e_ok)
            if not proven[-1]:
                undated.append(f"引文沒有完整期間 {p['start']}～{p['end']}")
        own = o["channels_ev"] + [e for r in o["rates"] for e in r["ev"]] + (o["reward"]["ev"] if "reward" in o else [])
        text = squash(join(own)).lower()
        for ch in o["channels"]:
            if not any(squash(a).lower() in text for a in alias[ch]):
                weak.append(ch)
        for p in o["periods"]:
            if p["cap"] and not caps[cap_ids[p["cap"]]]["ok"]:
                why.append("上限金額沒有引文佐證")
        why += [f"條件沒有引文佐證：{n}" for n in o["needs"] if not cond_ok[n]]
        lim = join(o["limits_ev"])
        pay, unproven = prove_pay(o["pay"], join(o["pay_ev"]), channels)
        why += [f"付款方式沒有引文佐證：{x}" for x in unproven]
        why += [f"{n} 沒有引文佐證" for k, n in (("min_spend", "單筆低消"), ("max_spend", "單筆上限")) if o.get(k) and not has_amount(lim, o[k])]
        out = {
            "id": "", "kind": o["kind"], "plan": o["plan"], "channels": o["channels"], "exclude_channels": o.get("exclude_channels", []),
            "pay": pay, "pay_text": o["pay_text"] or "直接刷卡", "lock_in": o["kind"] == "main" and o.get("lock_in", False), "needs": o["needs"],
            "periods": [{**p, "cap": cap_ids.get(p["cap"]), "ok": ok} for p, ok in zip(o["periods"], proven)],
            "exclusions": o["exclusions"], "note": o["note"], "source_url": link(own),
        }
        for k in ("min_spend", "max_spend"):
            if o.get(k):
                out[k] = o[k]
        if "fee" in o and "手續費" in squash(join(o["fee"]["ev"])) and (has_rate(join(o["fee"]["ev"]), o["fee"]["rate"]) or (o["fee"]["rate"] == 0 and "免" in join(o["fee"]["ev"]))):
            out["fee"] = o["fee"]["rate"]  # 這筆權益另有手續費規定；沒有引文就照一般手續費算
        if o["kind"] == "main":
            out["rates"], out["grades"], shared = {}, {}, bool(why)
            for r in o["rates"]:  # 某等級的回饋率缺證據，不影響其他等級
                g, reason = grade_rate(r, own + o["limits_ev"])
                out["rates"][r["level"]] = r["rate"]
                out["grades"][r["level"]] = "B" if g == "A" and shared else g
                if reason:
                    why.append(f"{r['level']}：{reason}")
        else:
            rw = o["reward"]
            ok = has_rate(join(rw["ev"]), rw["value"]) if rw["type"] == "rate" else has_amount(join(rw["ev"]), rw["value"])
            out["reward"] = {k: v for k, v in rw.items() if k != "ev"}
            if not ok:
                why.append("回饋金額沒有引文佐證")
            out["grade"] = "B" if why or weak or undated else "A"
        out["weak_channels"], out["why"] = weak, list(dict.fromkeys(why + undated))
        parts = {"通路": o["channels_ev"], "回饋率": [e for r in o["rates"] for e in r["ev"]] + (o["reward"]["ev"] if "reward" in o else []),
                 "期間": o["periods_ev"], "上限與門檻": o["limits_ev"], "付款方式": o["pay_ev"], "手續費": o["fee"]["ev"] if "fee" in o else []}
        out["evidence"], out["refs"] = [], []  # 兩者逐項對應：第 n 句引文出自哪一頁、證明什麼
        for e in dict.fromkeys(x for evs in parts.values() for x in evs):
            if quotes[e] not in out["evidence"]:
                out["evidence"].append(quotes[e])
                out["refs"].append({"url": urls[page_of[e]], "for": [k for k, evs in parts.items() if e in evs]})
        key = hashlib.sha1(json.dumps([o["kind"], o["plan"], sorted(o["channels"])] + ([] if "card" in pay["ok"] else [sorted(pay["ok"])]), ensure_ascii=False).encode()).hexdigest()[:6]
        used[key] = used.get(key, 0) + 1
        out["id"] = f"{o['plan'] or o['kind']}-{key}" + (f"-{used[key]}" if used[key] > 1 else "")
        offers.append(out)

    b = d["base"]
    base_grades = {r["level"]: grade_rate(r)[0] for r in b["rates"]}
    if b["excludes"] and not b["excludes_ev"]:
        base_grades = {k: "B" if v == "A" else v for k, v in base_grades.items()}
    fee = d["foreign_fee"]
    fee_ok = fee["rate"] is not None and all(has_rate(join(fee["ev"]), x) for x in (fee.get("parts") or [fee["rate"]])) and abs(sum(fee.get("parts") or [fee["rate"]]) - fee["rate"]) < 1e-9
    pts = d["points"]
    return {
        "schema": 3, "card_id": cfg["id"], "name": cfg["name"], "last_verified": today, "last_changed": today,
        "checked_channels": [c["id"] for c in channels["channels"]],
        "levels": [{**{k: l[k] for k in ("id", "label", "how")}, "ref": ref(l["ev"])} for l in d["levels"]],
        "conditions": [{"id": c["id"], "text": c["text"], "ref": ref(c["ev"]), **register(c)} for c in d["conditions"]],
        "caps": {k: {x: v[x] for x in ("type", "value", "period", "ref")} for k, v in caps.items()},
        "base": {"rates": {r["level"]: r["rate"] or 0 for r in b["rates"]}, "grades": base_grades, "excludes": b["excludes"],
                 "pay": {"ok": ["card"], "no": b.get("pay_no", []), "rest": "unknown"},
                 "min_spend": b.get("min_spend", 0), "valid_until": b["valid_until"], "source_url": link([e for r in b["rates"] for e in r["ev"]]),
                 "evidence": [quotes[e] for e in dict.fromkeys([e for r in b["rates"] for e in r["ev"]] + b["excludes_ev"])]},
        "foreign_fee": {"rate": fee["rate"] if fee_ok else max(fee["rate"] or 0, 0.015), "grade": "A" if fee_ok else "C",
                        "note": fee["note"] if fee_ok else "假設值", "source_url": link(fee["ev"]) or cfg["pages"][0]["url"], "ref": ref(fee["ev"])},
        "points": {"name": pts["name"], "grade": "A" if pts["ntd_per_point"] == 1 and pts["ev"] else "B", "note": pts["note"], "source_url": link(pts["ev"])},
        "offers": offers, "unconfirmed": d["unconfirmed"],
    }


# ---------- 已存檔資料的檢查：build 時使用 ----------

def validate_card(card, cfg, channels):
    errors = []
    if card.get("schema") != 3:
        return ["schema 不是 3"]
    ids, pays = {c["id"] for c in channels["channels"]}, pay_ids(channels)
    cats = {"cat:" + c["id"] for c in channels["categories"]}
    levels = {l["id"] for l in card["levels"]}
    conds = {c["id"] for c in card["conditions"]}
    errors += [f"條件 {c['id']}：登錄網址須為 https" for c in card["conditions"] if not c.get("register", "https://").startswith("https://")]
    seen = set()

    def source(where, x):
        u = x.get("source_url", "")
        graded = "A" in [x.get("grade")] + list(x.get("grades", {}).values())
        if (graded or u) and (not official(u, cfg["domains"]) or homepage(u)):
            errors.append(f"{where}：來源須為官方網域的直接頁面")

    for k in ("base", "foreign_fee", "points"):
        source(k, card[k])
    if set(card["base"]["rates"]) != levels:
        errors.append("base：rates 未涵蓋所有等級")
    errors += [f"base.excludes：未知通路 {x}" for x in card["base"]["excludes"] if x not in ids | cats]
    for o in card["offers"]:
        w = o["id"]
        if w in seen:
            errors.append(f"{w}：id 重複")
        seen.add(w)
        source(w, o)
        errors += [f"{w}：未知通路 {x}" for x in o["channels"] if x not in ids | set(channels["wildcards"])]
        errors += [f"{w}：未知條件 {x}" for x in o["needs"] if x not in conds]
        errors += [f"{w}：未知支付 {x}" for x in o["pay"]["ok"] + o["pay"]["no"] if x not in pays]
        if not o["pay"]["ok"] or o["pay"]["rest"] not in ("no", "yes", "unknown"):
            errors.append(f"{w}：付款方式不完整")
        if gap := unlisted(o, channels):
            errors.append(f"{w}：文字提到但沒有歸類的支付 {'、'.join(gap)}")
        for p in o["periods"]:
            if date.fromisoformat(p["start"]) > date.fromisoformat(p["end"]):
                errors.append(f"{w}：起日晚於訖日")
            if p["cap"] and p["cap"] not in card["caps"]:
                errors.append(f"{w}：未知上限 {p['cap']}")
        if o["kind"] == "main" and (set(o["rates"]) != levels or set(o["grades"]) != levels):
            errors.append(f"{w}：rates 或 grades 未涵蓋所有等級")
    return errors


def check_accepts(accepts, channels, config):
    """通路收哪些支付。每筆是「通路 × 支付」的一個事實，發卡銀行限制用 ok／no／rest 表示。"""
    ids, pays, banks = {c["id"] for c in channels["channels"]}, {p["id"] for p in channels["payments"]}, set(channels["banks"])
    errors = [f"cards.json {c['id']}：bank 不在 payments.json 的銀行清單" for c in config["cards"] if c.get("bank") not in banks]
    for cid, v in accepts.items():
        if cid not in ids:
            errors.append(f"未知通路 {cid}")
        for pid, x in v.items():
            w, b = f"{cid}.{pid}", x.get("banks")
            if pid not in pays:
                errors.append(f"{w}：未知支付")
            if extra := set(x) - {"accept", "banks", "note", "source", "source_url", "checked"}:
                errors.append(f"{w}：不認得的欄位 {'、'.join(sorted(extra))}")
            if x.get("accept") not in ("yes", "no", "some"):
                errors.append(f"{w}：accept 須為 yes、no 或 some")
            if x.get("accept") == "some" and not x.get("note") and not b:
                errors.append(f"{w}：部分可用要在 note 寫明限制")
            if b is not None:
                if set(b) != {"ok", "no", "rest"} or b["rest"] not in ("yes", "no", "unknown"):
                    errors.append(f"{w}：banks 須有 ok、no、rest")
                elif (bad := (set(b["ok"]) | set(b["no"])) - banks) or set(b["ok"]) & set(b["no"]):
                    errors.append(f"{w}：銀行不認得或同時列在 ok 與 no {'、'.join(sorted(bad))}")
            if x.get("source") not in ("official", "media", "self", "rule"):
                errors.append(f"{w}：source 不正確")
            elif x["source"] == "rule" and x.get("accept") != "no":
                errors.append(f"{w}：source 為 rule 時只能用來排除")
            elif x["source"] in ("official", "media") and not x.get("source_url", "").startswith("https://"):
                errors.append(f"{w}：缺少 https 來源網址")
            try:
                date.fromisoformat(x.get("checked", ""))
            except ValueError:
                errors.append(f"{w}：checked 須為 YYYY-MM-DD")
    return errors


def apply_facts(card, cfg):
    """把 cards.json 的 facts 套到同代號的條件，讓網站自動判斷國家與假日。回傳找不到的代號。"""
    facts = cfg.get("facts", {})
    for c in card["conditions"]:
        c.update(facts.get(c["id"], {}))
        if c["id"].startswith("stores-"):
            c["once"] = True  # 限指定店家：每筆消費都不同，不記住
    return sorted(set(facts) - {c["id"] for c in card["conditions"]})
