const test = require("node:test"), assert = require("node:assert/strict");
const { pick } = require("../site/calc.js");
const { report } = require("../scripts/diff.js");
const ch = (id, cat, foreign) => ({ id, cat, foreign });
const P = (cap = null, start = "2026-01-01", end = "2026-12-31") => ({ start, end, cap });
const offer = (x) => ({ id: "o", kind: "main", plan: "P", channels: ["shop1"], rates: { L1: 0.1 }, grades: { L1: "A" }, periods: [P()], needs: [], weak_channels: [], why: [], ...x });
const card = (id, offers, x = {}) => ({ schema: 2, card_id: id, name: id, last_verified: "2026-12-20", levels: [{ id: "L1" }], conditions: [], caps: {}, foreign_fee: { rate: 0.015 },
  base: { rates: { L1: 0.003 }, grades: { L1: "A" }, excludes: ["cat:cvs"], min_spend: 0, valid_until: null }, offers, ...x });
const q = (x) => ({ amount: 5000, date: "2026-12-23", foreign: false, settings: {}, ...x });
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} != ${b}`);
const shop = ch("shop1", "shop");
const reward = (value) => ({ g: { type: "reward", value, period: "每月" } });

test("高回饋低上限的卡，實拿輸給無上限的卡", () => {
  const r = pick([card("capped", [offer({ periods: [P("g")] })], { caps: reward(97) }), card("flat", [offer({ rates: { L1: 0.03 } })])], shop, q());
  assert.equal(r.ranked[0].card.card_id, "flat");
  near(r.ranked[1].net, 112);
});
test("共用上限：已拿金額同時壓低兩個通路", () => {
  const c = card("c", [offer({ rates: { L1: 0.023 }, periods: [P("g")] }), offer({ id: "o2", channels: ["shop2"], rates: { L1: 0.033 }, periods: [P("g")] })], { caps: reward(300) });
  for (const id of ["shop1", "shop2"]) near(pick([c], ch(id, "shop"), q({ amount: 50000, settings: { c: { used: { g: 200 } } } })).ranked[0].net, 250);
});
test("國外線上與國外實體分開，並扣手續費", () => {
  const c = card("c", [offer({ channels: ["foreign:store"], rates: { L1: 0.033 } })]);
  near(pick([c], ch("x", "cross", "store"), q({ foreign: true })).ranked[0].netRate, 0.018);
  near(pick([c], ch("y", "cross", "online"), q({ foreign: true })).ranked[0].netRate, -0.012);
});
test("* 方案自動套用不回饋清單；明確點名的通路不受影響", () => {
  const star = card("c", [offer({ channels: ["*"], rates: { L1: 0.03 } })]);
  assert.equal(pick([star], ch("seven", "cvs"), q()).ranked[0].net, 0);
  near(pick([star], ch("easywallet", "pay"), q()).ranked[0].netRate, 0.003);
  near(pick([card("c", [offer({ channels: ["seven"] })])], ch("seven", "cvs"), q()).ranked[0].netRate, 0.1);
});
test("期間：過期不計，多期間各用各的上限", () => {
  const c = card("c", [offer({ periods: [P(null, "2026-01-01", "2026-06-30"), P("g", "2026-12-01", "2026-12-31")] })], { caps: reward(97) });
  near(pick([c], shop, q()).ranked[0].net, 112);
  near(pick([c], shop, q({ date: "2026-09-01" })).ranked[0].netRate, 0.003);
});
test("同卡有更高的待確認方案時，仍以已確認方案參加排名", () => {
  const a = card("a", [offer({ rates: { L1: 0.03 } }), offer({ id: "b", plan: "Q", rates: { L1: 0.035 }, grades: { L1: "B" } })]);
  const r = pick([a, card("z", [offer({ rates: { L1: 0.01 } })])], shop, q());
  assert.equal(r.ranked[0].card.card_id, "a");
  near(r.ranked[0].netRate, 0.03);
  near(r.pending[0].netRate, 0.035);
});
test("通路沒有引文時降為待確認；未知回饋率不列入", () => {
  assert.equal(pick([card("a", [offer({ weak_channels: ["shop1"] })])], shop, q()).pending.length, 1);
  assert.equal(pick([card("n", [offer({ rates: { L1: null }, grades: { L1: "C" } })])], shop, q()).unknown.length, 1);
});
test("需條件的方案勾選後才列入", () => {
  const c = card("c", [offer({ needs: ["kids"] })], { conditions: [{ id: "kids", text: "親子" }] });
  const r = pick([c], shop, q());
  near(r.ranked[0].netRate, 0.003);
  assert.deepEqual(r.gated[0].missing, ["親子"]);
  near(pick([c], shop, q({ settings: { c: { met: { kids: true } } } })).ranked[0].netRate, 0.1);
});
test("只用目前方案參加排名，其他方案列為切換建議", () => {
  const offers = [offer({ plan: "常用", rates: { L1: 0.03 } }), offer({ id: "o2", plan: "別的", rates: { L1: 0.05 } }), offer({ id: "o3", plan: "", channels: ["shop2"], rates: { L1: 0.02 } })];
  const c = card("c", offers, { default_plan: "常用" });
  let r = pick([c], shop, q());
  near(r.ranked[0].netRate, 0.03);
  near(r.switches[0].netRate, 0.05);
  near(pick([c], ch("shop2", "shop"), q()).ranked[0].netRate, 0.02); // 不需切換的權益照算
  r = pick([c], shop, q({ settings: { c: { plan: "別的" } } }));
  near(r.ranked[0].netRate, 0.05);
  assert.equal(r.switches.length, 0);
});
test("目前方案在該日期不存在時，不套用方案限制", () => {
  const c = card("c", [offer({ plan: "別的", rates: { L1: 0.05 } })], { default_plan: "已取消" });
  near(pick([c], shop, q()).ranked[0].netRate, 0.05);
});
test("固定方案：平時只提示；已切換後只用該方案，也不建議切換", () => {
  const c = card("c", [offer({ plan: "常用" }), offer({ id: "x", plan: "固定", lock_in: true, channels: ["*"], rates: { L1: 0.012 } })], { default_plan: "常用" });
  near(pick([c], ch("other", "shop"), q()).locks[0].netRate, 0.012);
  const r = pick([c], shop, q({ settings: { c: { plan: "固定" } } }));
  near(r.ranked[0].netRate, 0.012);
  assert.equal(r.switches.length, 0);
});
test("預設方案在目前資料中存在", () => {
  const fs = require("fs"), { plansOn } = require("../site/calc.js");
  for (const c of JSON.parse(fs.readFileSync(__dirname + "/../data/cards.json", "utf8")).cards.filter((x) => x.default_plan)) {
    const d = JSON.parse(fs.readFileSync(`${__dirname}/../data/cards/${c.id}.json`, "utf8"));
    assert.ok(plansOn(d, d.last_verified).includes(c.default_plan), `${c.name} 找不到「${c.default_plan}」`);
  }
});
test("單筆低消未達沒有回饋", () => {
  const c = card("c", [], { base: { rates: { L1: 0.01 }, grades: { L1: "A" }, excludes: [], min_spend: 500 } });
  assert.equal(pick([c], shop, q({ amount: 499 })).ranked[0].net, 0);
  near(pick([c], shop, q({ amount: 500 })).ranked[0].net, 5);
});
test("逾期未查證或條款到期，整張卡降為待確認", () => {
  const old = card("old", [offer({})], { last_verified: "2026-10-01" });
  const r = pick([old, card("ok", [offer({ rates: { L1: 0.01 } })])], shop, q());
  assert.equal(r.ranked[0].card.card_id, "ok");
  assert.equal(r.ranked[1].grade, "B");
  const exp = card("e", [], { base: { rates: { L1: 0.01 }, grades: { L1: "A" }, excludes: [], valid_until: "2026-12-31" } });
  assert.equal(pick([exp], shop, q({ date: "2027-01-01" })).ranked[0].grade, "B");
});
test("沒查過的通路不當成只有一般回饋", () => {
  const r = pick([card("c", [], { checked_channels: ["other"] })], shop, q());
  assert.equal(r.ranked.length, 0);
  assert.equal(r.unchecked.length, 1);
});
test("登錄活動另計，不改變首選", () => {
  const promo = { ...offer({ id: "p", kind: "promo", plan: "", min_spend: 5000 }), reward: { type: "fixed", value: 150 }, grade: "A" };
  const cards = [card("a", [offer({ rates: { L1: 0.033 } })]), card("b", [offer({ rates: { L1: 0.02 } }), promo])];
  const r = pick(cards, shop, q());
  assert.equal(r.ranked[0].card.card_id, "a");
  near(r.promos[0].total, 250);
  assert.equal(pick(cards, shop, q({ amount: 4999 })).promos.length, 0);
});
test("差異報告列出首選改變", () => {
  const c = (rate) => [card("c", [offer({ channels: ["shopee"], rates: { L1: rate } })])];
  assert.match(report(c(0.02), c(0.05), "2026-12-23"), /蝦皮.*2%.*5%/);
  assert.match(report(c(0.02), c(0.02), "2026-12-23"), /沒有改變/);
});
test("活動回饋受上限限制；未佐證的期間降為待確認", () => {
  const promo = { ...offer({ id: "p", kind: "promo", plan: "", periods: [P("g")] }), reward: { type: "rate", value: 0.1 }, grade: "A" };
  near(pick([card("c", [promo], { caps: reward(500) })], shop, q({ amount: 30000 })).promos[0].total, 90 + 500);
  const c = card("c", [offer({ periods: [{ ...P(), ok: false }] })]);
  assert.equal(pick([c], shop, q()).pending.length, 1);
});
test("預設等級為已設定自動扣繳與電子帳單，不含貴賓戶", () => {
  const fs = require("fs"), dir = __dirname + "/../data/cards/";
  const { defaultLevel } = require("../site/calc.js");
  const got = Object.fromEntries(fs.readdirSync(dir).map((f) => JSON.parse(fs.readFileSync(dir + f, "utf8"))).map((c) => {
    const l = c.levels.find((x) => x.id === defaultLevel(c));
    return [c.card_id, l.label + l.how];
  }));
  for (const id of ["cube", "richart", "openpossible", "bt21", "wonderful", "ipasstitanium"]) assert.match(got[id], /扣繳/, id);
  assert.match(got.bt21, /電子帳單/);
  assert.doesNotMatch(got.cube, /貴賓/);
});
test("線上通路：限指定支付的回饋不直接排名，確認可用後才列入", () => {
  const c = card("c", [offer({ plan: "", channels: ["*"], pay_step: true, rates: { L1: 0.03 } }), offer({ id: "o2", plan: "", rates: { L1: 0.01 } })]);
  const r = pick([c], shop, q());
  near(r.ranked[0].netRate, 0.01);
  near(r.tools[0].netRate, 0.03);
  near(pick([c], shop, q({ tool: true })).ranked[0].netRate, 0.03);
  near(pick([c], ch("general", "general"), q()).ranked[0].netRate, 0.03); // 實體店可感應付款
});
