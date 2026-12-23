const test = require("node:test"), assert = require("node:assert/strict");
const { pick } = require("../site/calc.js");
const ch = (id, cat) => ({ id, cat });
const offer = (x) => ({ id: "o", kind: "main", plan: "P", channels: ["shop1"], rates: { L1: 0.1 }, cap: { type: "none" }, start: "2026-01-01", end: "2026-12-31", status: "A", ...x });
const card = (id, offers, extra = {}) => ({ card_id: id, name: id, levels: [{ id: "L1" }], foreign_fee: { rate: 0.015 }, base: { rate: 0.003, excludes: ["cat:cvs"], status: "A" }, offers, ...extra });
const q = (x) => ({ amount: 5000, date: "2026-12-23", foreign: false, settings: {}, ...x });
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} != ${b}`);

test("高回饋低上限的卡，實拿輸給無上限的卡", () => {
  const a = card("capped", [offer({ cap: { type: "reward", value: 97 } })]);
  const b = card("flat", [offer({ rates: { L1: 0.03 } })]);
  const r = pick([a, b], ch("shop1", "shop"), q());
  assert.equal(r.ranked[0].card.card_id, "flat");
  near(r.ranked[1].net, 1000 * 0.1 + 4000 * 0.003);
});
test("已刷金額會佔用上限", () => {
  const c = card("c", [offer({ cap: { type: "spend", value: 3000 } })]);
  near(pick([c], ch("shop1", "shop"), q({ settings: { c: { used: { o: 2000 } } } })).ranked[0].net, 1000 * 0.1 + 4000 * 0.003);
});
test("海外手續費會扣除，foreign:any 只在國外交易適用", () => {
  const c = card("c", [offer({ channels: ["foreign:any"], rates: { L1: 0.033 } })]);
  near(pick([c], ch("x", "cross"), q({ foreign: true })).ranked[0].netRate, 0.018);
  near(pick([c], ch("x", "cross"), q()).ranked[0].netRate, 0.003);
});
test("過期活動不計，排除通路沒有一般回饋", () => {
  const c = card("c", [offer({ channels: ["seven"], end: "2026-11-30" })]);
  assert.equal(pick([c], ch("seven", "cvs"), q()).ranked[0].net, 0);
});
test("B 級不得列首選，null 列為未能確認", () => {
  const r = pick([card("b", [offer({ status: "B" })]), card("a", [offer({ rates: { L1: 0.02 } })]), card("n", [offer({ rates: { L1: null } })])], ch("shop1", "shop"), q());
  assert.equal(r.ranked[0].card.card_id, "a");
  assert.equal(r.unknown[0].card.card_id, "n");
});
test("鎖定方案平時不推薦；鎖定後只能用該方案", () => {
  const c = card("c", [offer({}), offer({ id: "fix", lock_in: true, channels: ["*"], rates: { L1: 0.012 } })]);
  near(pick([c], ch("other", "shop"), q()).ranked[0].netRate, 0.003);
  near(pick([c], ch("shop1", "shop"), q({ settings: { c: { locked: "fix" } } })).ranked[0].netRate, 0.012);
});
test("登錄活動另計合計，不直接改變首選", () => {
  const promo = { id: "p", kind: "promo", plan: "", channels: ["shop1"], reward: { type: "fixed", value: 150 }, min_spend: 5000, start: "2026-12-01", end: "2026-12-31", status: "A" };
  const cards = [card("a", [offer({ rates: { L1: 0.033 } })]), card("b", [offer({ rates: { L1: 0.02 } }), promo])];
  const r = pick(cards, ch("shop1", "shop"), q());
  assert.equal(r.ranked[0].card.card_id, "a");
  near(r.promos[0].total, 250);
  assert.equal(pick(cards, ch("shop1", "shop"), q({ amount: 4999 })).promos.length, 0);
});
test("共用上限：已拿點數會同時壓低兩個通路", () => {
  const cap = { type: "reward", value: 300, group: "g" };
  const c = card("c", [offer({ rates: { L1: 0.023 }, cap }), offer({ id: "o2", channels: ["shop2"], rates: { L1: 0.033 }, cap })]);
  for (const id of ["shop1", "shop2"]) near(pick([c], ch(id, "shop"), q({ amount: 50000, settings: { c: { used: { g: 200 } } } })).ranked[0].net, 100 + 150);
});
test("需資格的方案，勾選後才列入", () => {
  const c = card("c", [offer({ requires: "親子" })]);
  const r = pick([c], ch("shop1", "shop"), q());
  near(r.ranked[0].netRate, 0.003);
  assert.equal(r.gated.length, 1);
  near(pick([c], ch("shop1", "shop"), q({ settings: { c: { eligible: { 親子: true } } } })).ranked[0].netRate, 0.1);
});
