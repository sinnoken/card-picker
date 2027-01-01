import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect as C  # noqa: E402
import fetch as F  # noqa: E402
from validate import check_draft, finalize, find_dates, has_amount, has_date, has_rate, load_catalog, validate_card  # noqa: E402

CH, CFG = load_catalog()
CUBE = CFG["cards"][0]
CARDS = sorted((ROOT / "data/cards").glob("*.json"))
PAGES = {1: "玩數位 蝦皮購物 指定消費 LEVEL1 1.3% LEVEL2 3.3%\n活動期間：115/7/1~12/31\n每月上限 300 點,與集精選合併計算\n一般消費 0.3%\n需登錄\n國外交易手續費 1.5%\n1點=NT$1\n自動扣繳升級"}
META = [{"n": 1, "ok": True, "type": "benefits", "url": CUBE["pages"][0]["url"]}]


def draft():
    q = lambda i, t: {"id": i, "page": 1, "text": t}
    return {
        "quotes": [q("r", "玩數位 蝦皮購物 指定消費 LEVEL1 1.3% LEVEL2 3.3%"), q("d", "活動期間:115/7/1~12/31"), q("c", "每月上限 300 點"),
                   q("b", "一般消費 0.3%"), q("n", "需登錄"), q("f", "國外交易手續費 1.5%"), q("p", "1點=NT$1"), q("l", "自動扣繳升級")],
        "levels": [{"id": "L1", "label": "1", "how": "", "ev": ["l"]}, {"id": "L2", "label": "2", "how": "", "ev": ["l"]}],
        "conditions": [{"id": "reg", "text": "需登錄", "ev": ["n"]}],
        "caps": [{"id": "x", "type": "reward", "value": 300, "period": "每月", "ev": ["c"]}],
        "base": {"rates": [{"level": k, "rate": 0.003, "ev": ["b"]} for k in ("L1", "L2")], "excludes": [], "excludes_ev": [], "valid_until": None, "valid_ev": []},
        "foreign_fee": {"rate": 0.015, "note": "", "ev": ["f"]}, "points": {"name": "點", "ntd_per_point": 1, "note": "", "ev": ["p"]},
        "offers": [{"kind": "main", "plan": "玩數位", "channels": ["shopee"], "rates": [{"level": "L1", "rate": 0.013, "ev": ["r"]}, {"level": "L2", "rate": 0.033, "ev": ["r"]}],
                    "pay": {"ok": ["card"], "no": [], "rest": "unknown"}, "pay_text": "刷卡", "pay_ev": [], "needs": ["reg"], "periods": [{"start": "2026-07-01", "end": "2026-12-31", "cap": "x"}],
                    "channels_ev": ["r"], "periods_ev": ["d"], "limits_ev": ["c"], "exclusions": "", "note": ""}],
        "unconfirmed": [],
    }


final = lambda d: finalize(d, META, CUBE, CH, "2026-12-23")


@pytest.mark.parametrize("path", CARDS, ids=lambda p: p.stem)
def test_committed_data(path):
    cfg = next(c for c in CFG["cards"] if c["id"] == path.stem)
    assert validate_card(json.loads(path.read_text("utf-8")), cfg, CH) == []


def test_fully_evidenced_offer_is_a():
    assert check_draft(draft(), PAGES, CH) == []
    card = final(draft())
    o = card["offers"][0]
    assert o["grades"] == {"L1": "A", "L2": "A"} and o["why"] == [] and card["foreign_fee"]["grade"] == "A"
    assert validate_card(card, CUBE, CH) == []


def test_missing_rate_only_downgrades_that_level():
    d = draft()
    d["offers"][0]["rates"][0]["rate"] = 0.012
    assert final(d)["offers"][0]["grades"] == {"L1": "B", "L2": "A"}


@pytest.mark.parametrize("change", [
    lambda d: d["caps"][0].update(value=500),
    lambda d: d["conditions"][0].update(ev=[]),
    lambda d: d["offers"][0].update(min_spend=999),
])
def test_unproven_limit_downgrades_but_keeps_limit(change):
    d = draft()
    change(d)
    o = final(d)["offers"][0]
    assert set(o["grades"].values()) == {"B"} and o["why"] and o["needs"] == ["reg"] and o["periods"][0]["cap"]


def test_channel_not_named_in_quote_is_weak():
    d = draft()
    d["offers"][0]["channels"] = ["shopee", "momo"]
    assert final(d)["offers"][0]["weak_channels"] == ["momo"]


@pytest.mark.parametrize("change,word", [
    (lambda d: d["quotes"][0].update(text="蝦皮 5%"), "找不到這段文字"),
    (lambda d: d["offers"][0].update(channels=["nope"]), "未知通路"),
    (lambda d: d["offers"][0].update(needs=["zzz"]), "未知條件"),
    (lambda d: d["offers"][0]["rates"].pop(), "每個等級"),
    (lambda d: d["offers"][0]["rates"][0].update(parts=[0.01, 0.01]), "總和"),
    (lambda d: d["offers"].append(copy.deepcopy(d["offers"][0])), "重複"),
])
def test_bad_draft_rejected(change, word):
    d = draft()
    change(d)
    assert any(word in e for e in check_draft(d, PAGES, CH))


def test_matching_rules():
    assert has_rate("享3.3%回饋", 0.033) == "exact" and has_rate("最高 3.3%", 0.033) == "upto"
    assert has_rate("2.2%", 0.02) is None and has_rate("12%", 0.02) is None and has_rate("2.0 %", 0.02) == "exact"
    assert has_amount("加計新臺幣50萬元", 500000) and has_amount("上限1,500點", 1500) and not has_amount("3000", 300)
    assert has_date(find_dates("115年1月1日至115年12月31日止"), "2026-12-31")
    assert has_date(find_dates("2026.7.1～2027.3.31"), "2027-03-31")
    assert not has_date(find_dates("115/7/1~12/31"), "2027-12-31")


def test_table_spans_are_expanded():
    html = "<table><tr><th>方案</th><th>L1</th><th>L2</th></tr><tr><td>數趣刷</td><td rowspan='2'>1.3%</td><td>3.3%</td></tr><tr><td>假日刷</td><td>2%</td></tr></table>"
    assert "假日刷|1.3%|2%" in F.to_text(html, "https://x.tw/a")[1].replace("｜", "|")


def test_ids_are_stable_and_warnings_flag_lost_limits():
    a, d = final(draft()), draft()
    d["offers"][0].update(needs=[], periods=[{"start": "2026-07-01", "end": "2026-12-31", "cap": None}])
    b = final(d)
    assert a["offers"][0]["id"] == b["offers"][0]["id"]
    w = "\n".join(C.warnings(a, b, "2026-12-23"))
    assert "條件減少" in w and "上限消失" in w
    assert "尚未到期卻消失" in C.warnings(a, {**b, "offers": []}, "2026-12-23")[0]


class Block(NS):
    def model_dump_json(self):
        return "{}"


class Client:
    """依序回放預錄回應的假 API。"""
    def __init__(self, turns):
        self.turns, self.sent, self.messages = list(turns), [], self

    def stream(self, **kw):
        self.sent.append(copy.deepcopy(kw["messages"]))
        stop, name, data = self.turns.pop(0)
        msg = NS(stop_reason=stop, content=[Block(type="tool_use", id="t", name=name, input=data)] if name else [Block(type="text")],
                 usage=NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=None, cache_creation_input_tokens=None))

        class S:
            def __enter__(s): return NS(get_final_message=lambda: msg)
            def __exit__(s, *a): return False
        return S()


def run(turns):
    c = Client(turns)
    return c, C.collect(c, CUBE, CH, PAGES, META, "2026-12-23")


def test_retry_review_and_fix():
    bad = draft()
    bad["quotes"][0]["text"] = "編造的文字"
    issue = {"page": 1, "quote": "與集精選合併計算", "problem": "共用上限", "fix": ""}
    fake = {**issue, "quote": "頁面沒有的話"}
    c, (card, issues, usage) = run([("tool_use", "submit_card", bad), ("tool_use", "submit_card", draft()),
                                    ("tool_use", "report_issues", {"issues": [issue, fake]}), ("tool_use", "submit_card", draft())])
    assert issues == [issue] and usage["呼叫"] == 4 and card["card_id"] == "cube"
    assert len({json.dumps(m[0]["content"][0], sort_keys=True) for m in c.sent}) == 1  # 共用前綴相同才吃得到快取


def test_no_issue_skips_fix_and_truncation_is_reported():
    assert run([("tool_use", "submit_card", draft()), ("tool_use", "report_issues", {"issues": []})])[1][2]["呼叫"] == 2
    with pytest.raises(RuntimeError, match="max_tokens"):
        run([("max_tokens", None, None)])


def test_period_evidence_is_judged_per_period():
    d = draft()
    d["offers"][0]["periods"].append({"start": "2027-01-01", "end": "2027-06-30", "cap": "x"})
    o = final(d)["offers"][0]
    assert [p["ok"] for p in o["periods"]] == [True, False] and o["grades"]["L2"] == "A"


def test_mid_period_change_needs_only_one_boundary():
    pages = {1: PAGES[1] + "\n適用期間:2027/1/1~2027/6/30\n自2027年3月1日起調整"}
    d = draft()
    d["quotes"] += [{"id": "d2", "page": 1, "text": "適用期間:2027/1/1~2027/6/30\n自2027年3月1日起"}]
    d["offers"][0].update(periods_ev=["d2"], periods=[{"start": "2027-01-01", "end": "2027-02-28", "cap": "x"}, {"start": "2027-03-01", "end": "2027-06-30", "cap": None}])
    assert check_draft(d, pages, CH) == []
    assert all(p["ok"] for p in final(d)["offers"][0]["periods"])


def test_defaults_fill_only_gaps():
    richart = next(c for c in CFG["cards"] if c["id"] == "richart")
    card = {"conditions": [], "caps": {}, "levels": [{"id": "L1"}, {"id": "L2"}], "offers": []}
    assert len(C.add_defaults(card, richart, "2026-12-23")) == 2
    assert all(o.get("grade", "B") == "B" and set(o.get("grades", {"x": "B"}).values()) == {"B"} for o in card["offers"])
    assert C.add_defaults({**card, "offers": []}, richart, "2027-01-01") == []
    have = {"pay": {"ok": ["card"]}, "kind": "main", "plan": "Chill刷", "channels": ["netflix", "disney"], "periods": [{"start": "2026-07-01", "end": "2026-12-31"}]}
    assert len(C.add_defaults({**card, "offers": [have]}, richart, "2026-12-23")) == 1


def test_fee_in_words():
    assert has_rate("以交易金額百分之0.5計算", 0.005) and has_rate("交易金額百分之零點五", 0.005) and not has_rate("百分之0.5", 0.015)


def test_lost_offer_is_sent_back_without_old_values():
    old = final(draft())
    d = draft()
    d["offers"] = []
    c = Client([("tool_use", "submit_card", d), ("tool_use", "report_issues", {"issues": []}), ("tool_use", "submit_card", draft())])
    card, _, usage = C.collect(c, CUBE, CH, PAGES, META, "2026-12-23", old)
    ask = c.sent[2][0]["content"][1]["text"]
    assert usage["呼叫"] == 3 and card["offers"] and "玩數位" in ask.split("</draft>")[1] and "3.3" not in ask.split("</draft>")[1]


def test_regrouping_channels_is_not_a_warning():
    a, d = final(draft()), draft()
    d["offers"].append({**copy.deepcopy(d["offers"][0]), "channels": ["momo"]})
    assert C.warnings(a, final(d), "2026-12-23") == []


def test_promo_is_never_a_locked_plan():
    d = draft()
    d["offers"].append({**copy.deepcopy(d["offers"][0]), "kind": "promo", "plan": "旅遊假期", "rates": [], "lock_in": True,
                        "reward": {"type": "rate", "value": 0.013, "ev": ["r"]}})
    assert [o["lock_in"] for o in final(d)["offers"]] == [False, False]


PAY_PAGE = {1: PAGES[1] + "\n限綁定 LINE Pay、Apple Pay 付款\n免1.5%國外交易手續費"}


def paid(ok, rest="no", text="限綁定 LINE Pay、Apple Pay 付款", **kw):
    d = draft()
    d["quotes"].append({"id": "w", "page": 1, "text": text})
    d["offers"][0].update(pay={"ok": ok, "no": [], "rest": rest}, pay_text="指定支付", pay_ev=["w"], **kw)
    return d


def test_only_named_payments_are_kept():
    o = final(paid(["linepay", "applepay"]))["offers"][0]
    assert o["pay"] == {"ok": ["linepay", "applepay"], "no": [], "rest": "no"} and o["grades"]["L2"] == "A"
    assert final(paid(["linepay", "jkopay"]))["offers"][0]["pay"] == {"ok": ["linepay"], "no": [], "rest": "unknown"}
    o = final(paid(["jkopay"]))["offers"][0]
    assert o["grades"]["L2"] == "B" and any("付款方式沒有引文佐證" in w for w in o["why"])


def test_payment_named_in_text_must_be_classified():
    d = paid(["linepay"], exclusions="街口支付不適用")
    assert any("jkopay" in e for e in check_draft(d, PAY_PAGE, CH))
    d["offers"][0]["pay"]["no"] = ["class:third"]
    assert check_draft(d, PAY_PAGE, CH) == []
    d["offers"][0]["pay"]["ok"] = ["nope"]
    assert any("未知支付" in e for e in check_draft(d, PAY_PAGE, CH))


def test_longer_payment_name_wins():
    from validate import mentioned
    assert mentioned("使用台新Pay+付款", CH) == {"taishinpayplus"} and mentioned("台新Pay", CH) == {"taishinpay"}


def test_fee_override_needs_evidence():
    assert final(paid(["linepay"], text="免1.5%國外交易手續費", fee={"rate": 0, "ev": ["w"]}))["offers"][0]["fee"] == 0
    assert "fee" not in final(paid(["linepay"], fee={"rate": 0, "ev": ["w"]}))["offers"][0]


def test_payments_are_not_places():
    d = draft()
    d["offers"][0]["channels"] = ["linepay"]
    assert any("未知通路" in e for e in check_draft(d, PAGES, CH))


def test_lost_wallet_offer_is_noticed():
    a, b = paid(["linepay"], channels=["domestic"]), paid(["applepay"], channels=["domestic"])
    assert "domestic＋linepay" in C.warnings(final(a), final(b), "2026-12-23")[0]


def test_accepts_file():
    from validate import check_accepts
    data = json.loads((ROOT / "data/accepts.json").read_text("utf-8"))
    assert check_accepts(data, CH, CFG) == []
    x = {"accept": "yes", "source": "self", "checked": "2026-12-23"}
    assert check_accepts({"momo": {"linepay": x}}, CH, CFG) == []
    for change in ({"accept": True}, {"source": "media"}, {"accept": "some"}, {"checked": "今天"}, {"banks": {"ok": ["中信"], "no": ["中信"], "rest": "no"}}, {"foo": 1}):
        assert len(check_accepts({"momo": {"linepay": {**x, **change}}}, CH, CFG)) == 1, change


def test_unproven_expiry_is_kept():
    """訖日查不到引文時仍要保留，否則會變成永不過期。"""
    d = draft()
    d["base"]["valid_until"], d["base"]["valid_ev"] = "2026-12-31", []
    assert final(d)["base"]["valid_until"] == "2026-12-31"


def test_promo_without_dated_evidence_is_unconfirmed():
    d = draft()
    o = d["offers"][0]
    o.update(rates=[], kind="promo", plan="", reward={"type": "rate", "value": 0.03, "ev": o["channels_ev"]}, periods_ev=[])
    p = final(d)["offers"][0]
    assert p["periods"][0]["ok"] is False and p["grade"] == "B"


def test_new_places_start_on_their_date():
    names = lambda day: [c["id"] for c in C.active(CH["channels"], day)]
    assert "dining" not in names("2027-01-01") and "dining" in names("2027-01-20") and "seven" in names("2027-01-01")


def test_places_prompt_only_when_new_places_are_active():
    text = lambda day: C.Session(None, CFG["cards"][0], {**CH, "channels": C.active(CH["channels"], day)}, {1: "x"}, [{"n": 1, "ok": True, "type": "t", "url": "u"}], day, None).prefix[0]["text"]
    assert "大類通路" not in text("2027-01-01") and "餐飲" not in text("2027-01-01").split("<page")[0]
    assert "stores-" in text("2027-01-20")


def test_facts_mark_country_and_holiday_conditions():
    from validate import apply_facts
    card = {"conditions": [{"id": "jp", "text": "日本"}, {"id": "stores-a", "text": "限"}]}
    assert apply_facts(card, {"facts": {"jp": {"regions": ["JP"]}, "gone": {"holiday": True}}}) == ["gone"]
    assert card["conditions"][0]["regions"] == ["JP"] and card["conditions"][1]["once"]


def test_holiday_calendar():
    from datetime import date
    h = json.loads((ROOT / "data/holidays.json").read_text("utf-8"))
    days = [date.fromisoformat(d) for d in h["days"]]
    assert days == sorted(set(days)) and h["from"] <= h["days"][0] and h["days"][-1] <= h["until"]


def test_clues_point_to_the_next_page(monkeypatch):
    """活動頁換期後 404：要從上層列表頁找到新一期網址，並說明影響哪些權益。"""
    import clues as K
    site, cfg = "https://www.bank.example/card/event/overview/", {"domains": ["bank.example"]}
    index = {"ok": True, "nearby": {site + "116q1ftc": "2027 第一季優惠自由選", site + "about": "關於", "https://www.bank.example/loan": "貸款"}}
    asked = []
    monkeypatch.setattr(K, "fetch_page", lambda page, domains: (asked.append(page["url"]) or index, ""))
    meta = [{"n": 1, "type": "promo", "url": site + "115q4ftc", "ok": False, "error": "HTTP 404", "chars": 0, "links": {}}]
    old = {"offers": [{"plan": "自由選", "kind": "promo", "channels": ["momo"], "source_url": site + "115q4ftc"}]}
    text = "\n".join(K.clues(cfg, meta, old))
    assert "HTTP 404" in text and "自由選（momo）" in text and asked[0] == site.rstrip("/")
    found = [x for x in text.splitlines() if "可能的新網址" in x]
    assert "116q1ftc" in found[0] and "/loan" not in text
    assert K.clues(cfg, [{**meta[0], "ok": True}], old) == []
    gone = K.finished(old["offers"], {"offers": []}, [{**meta[0], "ok": True}])
    assert K.finished([], {"offers": []}, [{**meta[0], "ok": True}]) == []  # 權益都還在，只是改引用別頁
    assert K.finished(old["offers"], old, [{**meta[0], "ok": True}]) == []
    assert gone and "換新一期" in "\n".join(K.clues(cfg, [{**meta[0], "ok": True}], old, gone))


WALL = "請稍候... 安全驗證 Security Check 為保護您的帳戶安全,請完成下方驗證,完成後將自動繼續。" + "驗" * 300


def fake_get(monkeypatch, body):
    asked = []
    monkeypatch.setattr(F, "allowed", lambda url: True)
    monkeypatch.setattr(F, "get", lambda url: (asked.append(url), (url, "text/html; charset=utf-8", f"<p>{body}</p>".encode()))[1])
    return asked


def test_wall_page_is_named_and_not_asked_again(monkeypatch, tmp_path):
    import clues as K
    asked = fake_get(monkeypatch, WALL)
    monkeypatch.setattr(F, "ROOT", tmp_path)
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    page = lambda n: {"url": f"https://www.bank.example/card/list/{n}", "type": "benefits", "must": "不"}
    cfg = {"id": "x", "domains": ["bank.example"], "pages": [page(1), page(2)]}
    meta = F.fetch_card(cfg)
    assert len(asked) == 1 and all(m["blocked"] and not m["ok"] for m in meta) and "安全驗證擋下" in meta[0]["error"]
    text = "\n".join(K.clues(cfg, meta, None))
    assert len(asked) == 1 and "不要繞過" in text and "可能的新網址" not in text


def test_links_opened_by_script_are_found():
    html = '<a href="#" openurl="/sites/card/zh_TW/2">2027精選通路加碼3%</a><a href="#">回頂端</a>'
    assert F.to_text(html, "https://www.bank.example/sites/card/zh_TW/1")[2] == {"https://www.bank.example/sites/card/zh_TW/2": "2027精選通路加碼3%"}


def test_long_page_mentioning_verification_is_normal(monkeypatch):
    fake_get(monkeypatch, "網路刷卡安全驗證說明 不回饋 " + "內容" * 2000)
    assert F.fetch_page({"url": "https://www.bank.example/card/a", "must": "不回饋"}, ["bank.example"])[0]["ok"]


@pytest.mark.parametrize("error,retry", [(TimeoutError("timed out"), True), (F.urllib.error.HTTPError("u", 503, "", {}, None), True), (F.urllib.error.HTTPError("u", 404, "", {}, None), False)])
def test_only_temporary_errors_can_be_retried(monkeypatch, error, retry):
    monkeypatch.setattr(F, "allowed", lambda url: True)
    monkeypatch.setattr(F, "get", lambda url: (_ for _ in ()).throw(error))
    assert F.fetch_page({"url": "https://www.bank.example/card/a", "must": "x"}, ["bank.example"])[0]["retry"] is retry


def test_site_without_answer_is_tried_once_more(monkeypatch, tmp_path):
    """網站沒回應才重試；模型那端逾時不重試，避免重複花費。摘要列出每張卡。"""
    pytest.importorskip("anthropic")
    tried = []

    def run(client, cfg, channels, today):
        tried.append(cfg["id"])
        e = RuntimeError("timed out")
        if cfg["id"] == "allme" and tried.count("allme") == 1:
            e.retry, e.reason = True, "銀行網站沒有回應"
            raise e
        if cfg["id"] == "cube":
            raise e
        return ["- **請確認**：某項"]
    monkeypatch.setattr(C, "ROOT", tmp_path)
    monkeypatch.setattr(C, "make_client", lambda: None)
    monkeypatch.setattr(C, "run_card", run)
    C.main(["cube", "allme"])
    text = (tmp_path / "report.md").read_text("utf-8")
    assert sorted(tried) == ["allme", "allme", "cube"]
    assert "ALL ME 卡 | ✅ 已更新 | 看 1 項" in text and "CUBE 卡 | ❌ 查證沒有完成" in text and "已重試一次" in text
    assert text.index("<!--TEST-->") < text.index("| 卡片 |") < text.index("<!--DIFF-->")
    assert sum(x.startswith("**查證失敗") for x in text.splitlines()) == 1  # workflow 用這個開頭計算失敗張數


def test_summary_tells_when_old_data_has_run_out(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "ROOT", tmp_path)
    (tmp_path / "data/cards").mkdir(parents=True)
    (tmp_path / "data/cards/x.json").write_text(json.dumps({"offers": [{"periods": [{"start": "2026-07-01", "end": "2026-12-31"}]}]}), "utf-8")
    row = lambda day: C.summary({"id": "x", "name": "X"}, False, [], "沒回應", day)
    assert "優先處理" in row("2027-01-01") and "1 筆中 1 筆仍有效" in row("2026-12-23")


def test_every_kind_of_change_is_listed_for_review():
    """警告只報權益變少；上限變大、活動變高、排除不見、多出權益也要看得到。"""
    old = json.loads((ROOT / "data/cards/bt21.json").read_text("utf-8"))
    day, copy_ = old["last_verified"], lambda: json.loads(json.dumps(old))
    assert C.changes(old, copy_(), day) == []
    caps, promo, rules, more = copy_(), copy_(), copy_(), copy_()
    for c in caps["caps"].values():
        c["value"] *= 10
    for o in promo["offers"]:
        if o["kind"] == "promo":
            o["reward"]["value"] *= 5
    for o in rules["offers"]:
        o["exclude_channels"] = []
    more["offers"].append({**more["offers"][0], "id": "x", "channels": ["seven"], "plan": "新方案"})
    text = lambda new: "\n".join(C.changes(old, new, day))
    assert "上限 reward 200 → reward 2000" in text(caps) and "回饋 1% → 5%" in text(promo)
    assert "排除通路 cat:cvs → 無" in text(rules) and "「新方案」seven：新增" in text(more)


def test_wildcard_regrouping_is_not_a_loss():
    """* 改寫成國內＋海外（或反過來）不算消失；少一種支付、少掉整個方案仍要警告。"""
    a = final(paid(["linepay", "applepay"], channels=["domestic"]))
    move = lambda *places: {**a, "offers": [{**a["offers"][0], "channels": [p]} for p in places]}
    star, split = move("*"), move("domestic", "foreign:online", "foreign:store")
    lost = lambda old, new: [w for w in C.warnings(old, new, "2026-12-23") if "消失" in w]
    assert lost(a, star) == lost(star, split) == []
    assert lost(star, move("domestic"))  # 海外真的沒了
    fewer = json.loads(json.dumps(star))
    fewer["offers"][0]["pay"]["ok"] = ["linepay"]
    other = json.loads(json.dumps(star))
    other["offers"][0]["plan"] = "別的方案"
    shut = json.loads(json.dumps(star))
    shut["offers"][0]["exclude_channels"] = ["cat:cvs"]
    assert "applepay" in lost(a, fewer)[0] and lost(a, other) and lost(move("seven"), shut)


def test_failed_card_keeps_its_clues(monkeypatch):
    cfg = {"id": "cube", "domains": [], "pages": []}
    monkeypatch.setattr(C, "fetch_card", lambda c: [{"n": 1, "type": "promo", "url": "https://a.example/x", "ok": False, "error": "HTTP 404", "links": {}}])
    monkeypatch.setattr(C, "clues", lambda *a: ["線索在此"])
    try:
        C.run_card(None, cfg, CH, "2027-01-01")
        raise AssertionError("應該失敗")
    except RuntimeError as e:
        assert e.clues == ["線索在此"] and "HTTP 404" in str(e)


def test_lost_offers_are_noticed_on_the_day_the_period_turns():
    """1/1 當天舊權益剛到期：整筆不見要警告，正常換到下一期不要。"""
    old = json.loads((ROOT / "data/cards/bt21.json").read_text("utf-8"))
    old["last_verified"] = "2026-12-23"
    for o in old["offers"]:
        o["periods"] = [{**o["periods"][0], "start": "2026-10-01", "end": "2026-12-31"}]
    gone, rolled = json.loads(json.dumps(old)), json.loads(json.dumps(old))
    gone["offers"] = []
    for o in rolled["offers"]:
        o["periods"][0].update(start="2027-01-01", end="2027-03-31")
    assert any("到期後整筆消失" in w for w in C.warnings(old, gone, "2027-01-01"))
    assert C.warnings(old, rolled, "2027-01-01") == []


def test_shrunken_or_redirected_pages_are_reported():
    page = {"url": "https://a.example/x", "final_url": "https://a.example/x/", "ok": True, "chars": 400}
    before = {page["url"]: {"chars": 1000}}
    assert "1,000 → 400" in C.page_changes([page], before)[0]
    assert C.page_changes([{**page, "chars": 600}], before) == C.page_changes([page], {}) == []
    assert "導到別處" in C.page_changes([{**page, "final_url": "https://a.example/list"}], {})[0]


def test_facts_keep_their_page_and_quote():
    """條件、上限、等級、手續費與權益都要能對回官方網址與原文。"""
    c = final(draft())
    url = c["offers"][0]["source_url"]
    assert c["conditions"][0]["ref"] == [{"url": url, "quote": "需登錄"}]
    assert next(iter(c["caps"].values()))["ref"][0] == {"url": url, "quote": "每月上限 300 點"}
    assert c["levels"][0]["ref"][0]["quote"] == "自動扣繳升級" and c["foreign_fee"]["ref"][0]["url"] == url
    o = c["offers"][0]
    assert len(o["refs"]) == len(o["evidence"]) and o["refs"][0] == {"url": url, "for": ["通路", "回饋率"]}
    assert o["refs"][o["evidence"].index("活動期間:115/7/1~12/31")]["for"] == ["期間"]


def test_register_link_follows_its_condition():
    pick = F.register_link
    join, query = "https://a.example/join", "https://a.example/q"
    assert pick({join: "立即登錄", query: "登錄查詢", "https://a.example/": "首頁"}) == join
    assert pick({join: "登錄(門檻1)", query: "登錄(門檻2)"}) == pick({}) == ""  # 分不出是哪個活動就不寫
    meta = [{**META[0], "register": join}]
    assert finalize(draft(), meta, CUBE, CH, "2026-12-23")["conditions"][0]["register"] == join
    assert "register" not in final(draft())["conditions"][0]


def test_committed_refs_are_official():
    from validate import official
    for cfg in CFG["cards"]:
        card = json.loads((ROOT / f"data/cards/{cfg['id']}.json").read_text("utf-8"))
        facts = [*card["levels"], *card["conditions"], *card["caps"].values(), card["foreign_fee"]]
        for url in [r["url"] for f in facts for r in f.get("ref", [])] + [r["url"] for o in card["offers"] for r in o.get("refs", [])]:
            assert official(url, cfg["domains"]), (cfg["id"], url)
