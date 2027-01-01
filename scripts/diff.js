/* 比較新舊資料對「該刷哪張」的影響，輸出 Markdown。用法：node scripts/diff.js <舊資料夾> <新資料夾> */
const fs = require("fs"), path = require("path");
const Calc = require("../site/calc.js");
const accepts = JSON.parse(fs.readFileSync(path.join(__dirname, "../data/accepts.json"), "utf8"));
const channels = JSON.parse(fs.readFileSync(path.join(__dirname, "../data/channels.json"), "utf8")).channels.map((c) => ({ ...c, accepts: accepts[c.id] }));
const { payments } = JSON.parse(fs.readFileSync(path.join(__dirname, "../data/payments.json"), "utf8"));
const extra = Object.fromEntries(JSON.parse(fs.readFileSync(path.join(__dirname, "../data/cards.json"), "utf8")).cards.map((c) => [c.id, { bank: c.bank, default_plan: c.default_plan }]));
const load = (dir) => (fs.existsSync(dir) ? fs.readdirSync(dir) : []).filter((f) => f.endsWith(".json")).sort()
  .map((f) => JSON.parse(fs.readFileSync(path.join(dir, f), "utf8"))).filter((c) => c.schema === 3).map((c) => ({ ...c, ...extra[c.card_id] }));
const pct = (x) => (x * 100).toFixed(2).replace(/\.?0+$/, "") + "%";

function table(cards, date, amount, high) {
  const settings = Object.fromEntries(cards.map((c) => [c.card_id, { level: high ? c.levels[c.levels.length - 1].id : Calc.defaultLevel(c) }]));
  return Object.fromEntries(channels.map((c) => {
    const r = Calc.pick(cards, c, { amount, date, foreign: !!c.foreign, settings }, payments);
    const t = r.ranked[0];
    return [c.name, t && t.reward > 0 ? `${t.card.name}${t.offer && t.offer.plan ? "「" + t.offer.plan + "」" : ""} ${pct(t.netRate)}${t.grade === "A" ? "" : "（待確認）"}` : "無已知回饋"];
  }));
}
function report(oldCards, newCards, today) {
  // 各以查證當時為準，不推算未來。舊資料用上次查證日：換期當天舊權益剛到期，用今天算會讓每個通路都像有改變，真正的改變反而看不到
  const before = [today, oldCards.map((c) => c.last_verified).sort().pop() || today].sort()[0];
  const out = ["## 首選的改變", "", `「原本」是上次查證（${before}）當時的首選，「現在」是這次查證當時的首選。「預設等級」指已設定自動扣繳與電子帳單；「最高等級」另含貴賓戶。兩者都未勾選任何條件，CUBE 與 Richart 停在預設方案。`, ""], seen = new Map();
  for (const amount of [1000, 10000])
    for (const high of [false, true]) {
      const a = table(oldCards, before, amount, high), b = table(newCards, today, amount, high);
      for (const k in b) if (a[k] !== b[k]) {
        const key = JSON.stringify([k, a[k], b[k]]);
        if (!seen.has(key)) seen.set(key, { k, a: a[k], b: b[k], when: [] });
        seen.get(key).when.push(`${high ? "最高" : "預設"}等級、${amount.toLocaleString()} 元`);
      }
    }
  const rows = new Map(); // 改變與情境都相同的通路合成一列
  for (const { k, a, b, when } of seen.values()) {
    const key = `| ${a} | ${b} | ${when.length === 4 ? "全部" : when.join("；")} |`;
    rows.set(key, [...(rows.get(key) || []), k]);
  }
  const list = [...rows].map(([rest, names]) => `| ${names.join("、")} ${rest}`).slice(0, 150);
  const main = list.length ? out.concat("| 消費 | 原本 | 現在 | 情境 |", "|---|---|---|---|", list) : out.concat("沒有改變。");
  return main.concat(newPlaces(newCards, today)).join("\n");
}
// 新通路的驗收：首選和一般店家都一樣，就不值得多一顆按鈕
function newPlaces(cards, today) {
  const list = channels.filter((c) => c.since && c.since <= today && cards.some((k) => (k.checked_channels || []).includes(c.id)));
  if (!list.length) return [];
  const first = table(cards, today, 1000, false);
  // 首選和「符合條件可以更高」的提示都一樣，才算沒有差別
  const shows = (c, amount) => {
    const r = Calc.pick(cards, c, { amount, date: today, foreign: !!c.foreign, settings: {} }, payments);
    return JSON.stringify([r.ranked.slice(0, 1), r.gated, r.switches, r.tools, r.pending, r.promos].map((l) => l.map((x) => [x.card.card_id, x.offer && x.offer.plan, Math.round(x.net ?? x.total)])));
  };
  const same = (c) => [1000, 10000].every((a) => shows(c, a) === shows(channels.find((x) => x.id === "general"), a));
  return ["", "## 新通路", "", "| 通路 | 查證過 | 首選（1,000 元、預設等級） | 判斷 |", "|---|---|---|---|", ...list.map((c) =>
    `| ${c.name} | ${cards.filter((k) => (k.checked_channels || []).includes(c.id)).length}/${cards.length} 張 | ${first[c.name]} | ${same(c) ? "**與一般店家相同，可移除**" : "有差別，保留"} |`)];
}
if (require.main === module) {
  const today = new Date(Date.now() + 8 * 36e5).toISOString().slice(0, 10);
  console.log(report(load(process.argv[2]), load(process.argv[3]), today));
}
module.exports = { report };
