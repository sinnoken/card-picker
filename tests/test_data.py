import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect as C  # noqa: E402
from validate import load_catalog, validate_card  # noqa: E402

CH, CFG = load_catalog()
CUBE_CFG = CFG["cards"][0]
CARDS = sorted((ROOT / "data/cards").glob("*.json"))


@pytest.mark.parametrize("path", CARDS, ids=lambda p: p.stem)
def test_committed_data(path):
    cfg = next(c for c in CFG["cards"] if c["id"] == path.stem)
    assert validate_card(json.loads(path.read_text("utf-8")), cfg, CH) == []


URL = "https://www.cathay-cube.com.tw/cards/x"


def sample():
    src = {"status": "A", "source_url": URL, "note": ""}
    return {
        "levels": [{"id": "L1", "label": "一般", "how": "持卡"}],
        "foreign_fee": {"rate": 0.015, **src}, "points": {"name": "點", "ntd_per_point": 1, **src},
        "base": {"rate": 0.003, "excludes": [], "status": "A", "source_url": URL},
        "offers": [{"id": "a", "kind": "main", "plan": "玩數位", "channels": ["shopee"], "rates": {"L1": 0.02}, "pay": "刷卡",
                    "cap": {"type": "none"}, "start": "2026-01-01", "end": "2026-12-31", "exclusions": "", "evidence": "指定消費享 2% 回饋", **src}],
        "unconfirmed": [],
    }


@pytest.mark.parametrize("change,word", [
    ({"source_url": "https://evil.example/cathay-cube.com.tw"}, "官方"),
    ({"source_url": "https://www.cathay-cube.com.tw/"}, "首頁"),
    ({"channels": ["nope"]}, "未知通路"),
    ({"end": "2025-01-01"}, "起日"),
    ({"rates": {}}, "所有等級"),
    ({"rates": {"L1": 2}}, "maximum"),
])
def test_rejects(change, word):
    card = sample()
    card["offers"][0].update(change)
    assert any(word in e for e in validate_card(card, CUBE_CFG, CH))


class Block(NS):
    def model_dump(self):
        return self.__dict__


class Client:
    """依序回放預錄回應的假 API。"""
    def __init__(self, turns):
        self.turns, self.sent, self.messages = list(turns), [], self

    def stream(self, **kw):
        self.kw = kw
        self.sent.append(copy.copy(kw["messages"]))
        stop, blocks = self.turns.pop(0)
        usage = NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=None, cache_creation_input_tokens=None, server_tool_use=None)
        msg = NS(stop_reason=stop, content=blocks, usage=usage)

        class S:
            def __enter__(s): return NS(get_final_message=lambda: msg)
            def __exit__(s, *a): return False
        return S()


FETCH = Block(type="web_fetch_tool_result", content={"type": "web_fetch_result", "url": URL, "content": {"source": {"type": "text", "data": "玩數位\n指定消費享 **2%** 回饋"}}})


def submit(card):
    return Block(type="tool_use", id="t", name="submit_card", input=card)


def test_pause_then_fix_bad_evidence():
    bad = sample()
    bad["offers"][0]["evidence"] = "指定消費享 9% 回饋"
    client = Client([("pause_turn", [FETCH]), ("tool_use", [submit(bad)]), ("tool_use", [submit(sample())])])
    card, usage = C.collect(client, CUBE_CFG, CH, "2026-12-23")
    assert card["card_id"] == "cube" and usage["in"] == 30 and client.kw["cache_control"]
    reply = client.sent[2][-1]["content"][0]
    assert reply["is_error"] and "evidence" in reply["content"]


def test_unfetched_source_never_accepted():
    client = Client([("tool_use", [submit(sample())])] * 3)
    with pytest.raises(RuntimeError, match="沒有實際讀取"):
        C.collect(client, CUBE_CFG, CH, "2026-12-23")


def test_report_flags_unexpired_removal():
    new = {**sample(), "queried_at": "2026-12-23", "offers": []}
    assert "尚未到期" in C.describe(sample(), new)[0]


def test_previous_offers_are_rechecked():
    client = Client([("tool_use", [FETCH, submit(sample())])])
    C.collect(client, CUBE_CFG, CH, "2026-12-23", sample())
    assert "上次資料" in client.sent[0][0]["content"] and URL in client.sent[0][0]["content"]
