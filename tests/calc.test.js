const test = require("node:test"), assert = require("node:assert/strict");
const Calc = require("../site/calc.js"), fs = require("fs");
const PAY = JSON.parse(fs.readFileSync(__dirname + "/../data/payments.json", "utf8")).payments;
const pick = (cards, channel, query) => Calc.pick(cards, channel, query, PAY);
const { report } = require("../scripts/diff.js");
const ch = (id, cat, foreign) => ({ id, cat, foreign });
const P = (cap = null, start = "2026-01-01", end = "2026-12-31") => ({ start, end, cap });
const offer = (x) => ({ id: "o", kind: "main", plan: "P", channels: ["shop1"], rates: { L1: 0.1 }, grades: { L1: "A" }, periods: [P()], needs: [], weak_channels: [], why: [], pay: { ok: ["card"], no: [], rest: "unknown" }, ...x });
const card = (id, offers, x = {}) => ({ schema: 3, card_id: id, name: id, last_verified: "2026-12-20", levels: [{ id: "L1" }], conditions: [], caps: {}, foreign_fee: { rate: 0.015 },
  offers, ...x,
  base: { pay: { ok: ["card"], no: [], rest: "unknown" }, ...(x.base || { rates: { L1: 0.003 }, grades: { L1: "A" }, excludes: ["cat:cvs"], min_spend: 0, valid_until: null }) } });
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
const only = (...ok) => ({ ok, no: ["card"], rest: "no" });
test("線上通路：指定支付逐一確認，確認一種不會放行其他種", () => {
  const c = card("c", [offer({ plan: "", channels: ["*"], pay: only("applepay"), rates: { L1: 0.03 } }), offer({ id: "t", plan: "", channels: ["shop1"], pay: only("twmbill"), rates: { L1: 0.05 } }),
    offer({ id: "o2", plan: "", rates: { L1: 0.01 } })]);
  let r = pick([c], shop, q());
  near(r.ranked[0].netRate, 0.01);
  assert.deepEqual(r.tools.map((x) => x.ask[0].id), ["twmbill", "applepay"]);
  r = pick([c], shop, q({ accepts: { shop1: { applepay: true } } }));
  near(r.ranked[0].netRate, 0.03);
  assert.deepEqual(r.tools.map((x) => x.ask[0].id), ["twmbill"]);
  assert.equal(pick([c], shop, q({ accepts: { shop1: { applepay: false, twmbill: false } } })).tools.length, 0);
  near(pick([c], ch("general", "general"), q()).ranked[0].netRate, 0.03); // 實體店可感應付款
});
const store = ch("general", "general");
test("指定付款方式：官方明講才算確認，沒寫是待確認，明講不適用就沒有", () => {
  const base = (no) => ({ base: { rates: { L1: 0.01 }, grades: { L1: "A" }, excludes: [], pay: { ok: ["card"], no, rest: "unknown" } } });
  const named = card("named", [offer({ plan: "", channels: ["domestic"], pay: only("linepay"), rates: { L1: 0.005 } })]);
  const r = pick([card("silent", [], base([])), named, card("banned", [], base(["class:third"]))], store, q({ pay: "linepay" }));
  assert.deepEqual(r.ranked.map((x) => [x.card.card_id, x.grade, Math.round(x.net)]), [["named", "A", 25], ["silent", "B", 50], ["banned", "A", 0]]);
  assert.match(r.ranked[1].silent, /官方沒寫/);
});
test("domestic 只用在國內消費", () => {
  const c = card("c", [offer({ plan: "", channels: ["domestic"], rates: { L1: 0.02 } })]);
  near(pick([c], shop, q()).ranked[0].netRate, 0.02);
  near(pick([c], ch("x", "cross", "online"), q({ foreign: true })).ranked[0].netRate, 0.003 - 0.015);
});
test("海外實體：不列電子支付，免手續費的權益照該筆規定算", () => {
  const abroad = ch("fs", "cross", "store"), foreign = { foreign: true };
  const c = card("c", [offer({ plan: "", channels: ["foreign:store"], pay: only("applepay", "linepay"), rates: { L1: 0.04 } })]);
  assert.deepEqual(pick([c], abroad, q(foreign)).ranked[0].use.map((p) => p.id), ["applepay"]);
  const free = card("f", [offer({ plan: "", channels: ["foreign:store"], pay: only("taishinpayplus"), fee: 0, rates: { L1: 0.038 } })]);
  near(pick([free], abroad, q(foreign)).ranked[0].netRate, 0.038);
});
test("活動與一般回饋須用同一種付款方式才相加", () => {
  const promo = { ...offer({ id: "p", kind: "promo", plan: "", channels: ["*"], pay: only("linepay") }), reward: { type: "fixed", value: 50 }, grade: "A" };
  const c = card("c", [offer({ plan: "", channels: ["*"], pay: only("applepay"), rates: { L1: 0.03 } }), promo]);
  near(pick([c], ch("general", "general"), q({ accepts: { general: { linepay: true } } })).promos[0].total, 15 + 50);
});
test("超商依發卡銀行判斷；查不到的標為待確認，條款點名的可採信", () => {
  const seven = { ...ch("seven", "cvs"), accepts: { linepay: { accept: "yes", banks: { ok: ["甲"], no: [], rest: "no" } } } };
  const base = { base: { rates: { L1: 0.01 }, grades: { L1: "A" }, excludes: [] } };
  const tool = [offer({ plan: "", channels: ["seven"], pay: only("linepay"), rates: { L1: 0.03 } })];
  const r = pick([card("a", tool, { bank: "甲", ...base }), card("b", tool, { bank: "乙", ...base }), card("n", [offer({ plan: "", channels: ["seven"], rates: { L1: 0.02 } })], { bank: "乙", ...base })], seven, q());
  assert.deepEqual(r.ranked.map((x) => [x.card.card_id, x.grade]), [["a", "A"], ["n", "A"], ["b", "B"]]);
  near(r.ranked[2].netRate, 0.01);
  assert.match(r.ranked[2].silent, /查不到.*乙/);
  assert.equal(pick([card("b", [], { bank: "乙", ...base })], seven, q({ accepts: { seven: { "card@乙": true } } })).ranked[0].grade, "A");
});
test("通路資料寫明可用就直接排名；使用者可改成不能用；未確認的照舊詢問", () => {
  const c = card("c", [offer({ plan: "", channels: ["*"], pay: only("applepay"), rates: { L1: 0.03 } })]);
  const at = (accept) => ({ ...shop, accepts: { applepay: { accept } } });
  near(pick([c], at("yes"), q()).ranked[0].netRate, 0.03);
  near(pick([c], at("yes"), q({ accepts: { shop1: { applepay: false } } })).ranked[0].netRate, 0.003);
  assert.equal(pick([c], at("some"), q()).tools.length, 1);
});
test("付款方式選單：排除不能用的，標示未確認的", () => {
  const list = Calc.payOptions([card("c", [], { bank: "甲" })], { ...shop, accepts: { linepay: { accept: "yes" }, jkopay: { accept: "no" }, easywallet: { accept: "yes", banks: { ok: ["乙"], no: [], rest: "no" } } } }, q(), PAY);
  const by = Object.fromEntries(list.map((p) => [p.id, p.ask]));
  assert.deepEqual([by.card, by.linepay, by.applepay], [false, false, true]);
  for (const id of ["jkopay", "easywallet", "twmbill", "taishinpay"]) assert.ok(!(id in by), id);
});
test("發卡銀行限制：點名可用、點名不可用、其餘依 rest", () => {
  const at = { ...shop, accepts: { applepay: { accept: "yes", banks: { ok: ["甲"], no: ["乙"], rest: "unknown" } } } };
  const run = (bank, x) => pick([card("c", [offer({ plan: "", channels: ["*"], pay: only("applepay"), rates: { L1: 0.03 } })], { bank })], at, q(x));
  near(run("甲").ranked[0].netRate, 0.03);
  assert.equal(run("乙").ranked[0].netRate + run("乙").tools.length, 0.003);
  assert.equal(run("丙").tools.length, 1);
  near(run("丙", { accepts: { shop1: { "applepay@丙": true } } }).ranked[0].netRate, 0.03);
});

const HOL = { from: "2026-12-24", until: "2027-12-31", days: ["2026-12-25"] };
const need = (c, x = {}) => card("c", [offer({ plan: "", channels: ["*", "foreign:store"], needs: [c.id], rates: { L1: 0.03 } })], { conditions: [{ text: "條件", ...c }], ...x });
test("國家：只在海外商店詢問，指定後直接排名或排除，舊的勾選不再有效", () => {
  const c = need({ id: "jp", regions: ["JP"] }), abroad = { ...ch("fs", "cross", "store"), region: true };
  const run = (x, place = abroad) => pick([c], place, q({ foreign: true, settings: { c: { met: { jp: true } } }, ...x }));
  assert.equal(run({}).gated.length, 1);
  near(run({ region: "JP" }).ranked[0].netRate, 0.03 - 0.015);
  assert.equal(run({ region: "KR" }).gated.length + run({ region: "other" }).gated.length, 0);
  assert.equal(run({}, ch("sub1", "sub", "online")).gated.length, 0);
});
test("假日：國定假日算、平日不算、一般週末要確認、超出日曆範圍要確認", () => {
  const c = need({ id: "h", holiday: true }), store = ch("general", "general");
  const run = (date, met) => { const r = pick([{ ...c, last_verified: date, offers: [{ ...c.offers[0], periods: [{ start: "2026-01-01", end: "2029-12-31", cap: null }] }] }], store, q({ date, holidays: HOL, settings: { c: { met: { h: met } } } })); return [r.ranked[0].netRate === 0.03, r.gated.length]; };
  assert.deepEqual(run("2026-12-25"), [true, 0]);
  assert.deepEqual(run("2026-12-28", true), [false, 0]);
  assert.deepEqual(run("2026-12-26"), [false, 1]);
  assert.deepEqual(run("2026-12-26", true), [true, 0]);
  assert.deepEqual(run("2028-01-03"), [false, 1]);
});
test("限指定店家：每次都只提示，不因舊勾選而排名", () => {
  const r = pick([need({ id: "stores-dept", once: true })], ch("general", "general"), q({ settings: { c: { met: { "stores-dept": true } } } }));
  assert.equal(r.gated.length, 1);
  near(r.ranked[0].netRate, 0.003);
});
test("查證報告：新通路和一般店家沒有差別時提示可移除，只有條件權益不同也算有差別", () => {
  const { report } = require("../scripts/diff.js"), extra = { checked_channels: ["general", "dining", "fuel"], last_verified: "2027-01-20" };
  const c = need({ id: "stores-x" }, extra);
  c.offers[0] = { ...c.offers[0], channels: ["dining"], periods: [{ start: "2027-01-01", end: "2027-12-31", cap: null }] };
  const text = report([c], [c], "2027-01-20");
  assert.match(text, /餐飲.*有差別/);
  assert.match(text, /加油.*可移除/);
  assert.doesNotMatch(report([c], [c], "2027-01-01"), /新通路/);
});
test("首選的改變：舊資料用上次查證日比，換期不誤報；相同的改變合成一列", () => {
  const run = (id, rate, start, end, seen) => card(id, [offer({ channels: ["seven", "family"], rates: { L1: rate }, periods: [P(null, start, end)] })], { last_verified: seen });
  const old = run("a", 0.03, "2026-07-01", "2026-12-31", "2026-12-23"), rival = run("b", 0.01, "2026-01-01", "2027-12-31", "2026-12-23");
  const renewed = run("a", 0.03, "2027-01-01", "2027-06-30", "2027-01-01");
  assert.match(report([old, rival], [renewed, rival], "2027-01-01"), /沒有改變/);
  const text = report([old, rival], [old, rival], "2027-01-01"); // a 查證失敗，舊資料已到期
  assert.match(text, /7-ELEVEN、全家 \| a「P」 3% \| b「P」 1% \| 全部/);
});
