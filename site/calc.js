/* 選卡計算。瀏覽器、Node 測試與差異報告共用，不含任何畫面邏輯。 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Calc = factory();
})(typeof self !== "undefined" ? self : this, function () {
  const STALE_DAYS = 45;
  const hits = (list, ch) => (list || []).some((x) => x === ch.id || x === "cat:" + ch.cat);
  const period = (o, date) => o.periods.find((p) => p.start <= date && date <= p.end);

  // 預設等級：假設已設定自動扣繳與電子帳單，但不假設是貴賓戶
  function defaultLevel(card) {
    const ok = card.levels.filter((l) => /扣繳|自扣|電子帳單/.test(l.label + l.how) && !/未|貴賓/.test(l.label + l.how));
    return (ok[ok.length - 1] || card.levels[0]).id;
  }

  // 線上通路不一定支援指定支付；電子支付、超商與實體店則是使用者當場就能用
  const online = (ch) => !["cvs", "pay", "general"].includes(ch.cat) && ch.foreign !== "store";

  // 這張卡在指定日期可選的方案
  function plansOn(card, date) {
    return [...new Set(card.offers.filter((o) => o.kind === "main" && o.plan && period(o, date)).map((o) => o.plan))];
  }
  // 目前切在哪個方案：使用者設定優先，其次預設；該日期沒有這個方案時回傳空字串
  function currentPlan(card, s, date) {
    const plans = plansOn(card, date);
    return [s.plan, card.default_plan].find((p) => p && plans.includes(p)) || "";
  }

  // 逾期未查證，或一般條款已過期：整張卡降為待確認
  function staleReason(card, date) {
    const days = (Date.parse(date) - Date.parse(card.last_verified)) / 864e5;
    if (days > STALE_DAYS) return `已 ${Math.floor(days)} 天未查證`;
    if (card.base.valid_until && card.base.valid_until < date) return "沿用上期條款，新一期尚未確認";
    return "";
  }

  // 回傳命中的通路代號，沒命中回傳 null
  function matched(card, offer, channel, foreign) {
    if (hits(offer.exclude_channels, channel)) return null;
    if (offer.channels.includes(channel.id)) return channel.id;
    if (foreign) {
      const key = "foreign:" + (channel.foreign === "store" ? "store" : "online");
      if (offer.channels.includes(key)) return key;
    }
    // 電子支付本身就是付款方式，「不限通路」的方案不能直接套用，須由官方點名
    if (offer.channels.includes("*") && channel.cat !== "pay" && !hits(card.base.excludes, channel)) return "*";
    return null;
  }

  // 還能享加碼的消費額。spend 累計已刷金額，reward 累計已拿到的加碼回饋
  function roomFor(cap, capId, rate, base, s) {
    if (!cap) return Infinity;
    const used = (s.used || {})[capId] || 0;
    let total = Infinity;
    if (cap.type === "spend") total = cap.value - used;
    else if (cap.type === "reward") total = rate > base ? (cap.value - used) / (rate - base) : Infinity;
    else if (cap.type === "credit_limit_plus" && s.limit) total = s.limit + cap.value;
    return Math.max(0, total);
  }

  // 回饋相差不到 1 元時，選步驟較少的
  function byNet(a, b) {
    if (Math.abs(a.net - b.net) >= 1) return b.net - a.net;
    return a.steps - b.steps || b.net - a.net;
  }

  function evaluateCard(card, channel, q) {
    const s = (q.settings || {})[card.card_id] || {};
    const level = card.levels.some((l) => l.id === s.level) ? s.level : defaultLevel(card);
    const met = s.met || {};
    const plan = currentPlan(card, s, q.date);
    const fixed = card.offers.some((o) => o.lock_in && o.plan === plan && plan);
    const stale = staleReason(card, q.date);
    const excluded = hits(card.base.excludes, channel) || q.amount < (card.base.min_spend || 0);
    const base = excluded ? 0 : card.base.rates[level] || 0;
    const feeRate = q.foreign ? card.foreign_fee.rate : 0;
    const out = { card, options: [], unknown: [], promos: [], locks: [], gated: [], switches: [], tools: [], plan, stale };
    if (card.checked_channels && !card.checked_channels.includes(channel.id)) return { ...out, unchecked: true };

    const option = (offer, rate, room, grade, extra) => {
      const boosted = Math.min(q.amount, room);
      const reward = boosted * rate + (q.amount - boosted) * base;
      const fee = q.amount * feeRate;
      return { card, offer, rate, room, reward, fee, grade: stale && grade === "A" ? "B" : grade, stale,
        net: reward - fee, netRate: q.amount ? (reward - fee) / q.amount : rate - feeRate, ...extra };
    };

    const promos = [];
    for (const o of card.offers) {
      const p = period(o, q.date);
      const via = p && matched(card, o, channel, q.foreign);
      if (!via) continue;
      if ((o.min_spend && q.amount < o.min_spend) || (o.max_spend && q.amount > o.max_spend)) continue;
      const missing = (o.needs || []).filter((n) => !met[n]).map((n) => (card.conditions.find((c) => c.id === n) || {}).text || n);
      if (o.kind === "promo") { promos.push({ offer: o, period: p, missing }); continue; }
      const rate = o.rates[level];
      let grade = o.grades[level] === "A" && o.weak_channels.includes(via) ? "B" : o.grades[level];
      if (grade === "A" && p.ok === false) grade = "B";
      if (fixed && o.plan !== plan) continue; // 目前方案期間內不能換
      if (rate == null || grade === "C") { out.unknown.push(o); continue; }
      const x = option(o, rate, roomFor(p.cap && card.caps[p.cap], p.cap, rate, base, s), grade,
        { period: p, cap: p.cap && card.caps[p.cap], steps: (o.pay_step ? 1 : 0), current: o.plan === plan });
      if (o.lock_in && !fixed) out.locks.push(x);
      else if (missing.length) out.gated.push({ ...x, missing });
      else if (o.pay_step && online(channel) && !q.tool) out.tools.push(x);
      else if (o.plan && plan && o.plan !== plan) out.switches.push(x);
      else out.options.push(x);
    }
    if (!(fixed && out.options.length)) out.options.push(option(null, base, Infinity, card.base.grades[level], { steps: 0 }));
    out.options.sort(byNet);

    // 已確認的最佳方案代表這張卡；更高但待確認的另外提示，不讓整張卡被排到後面
    const sure = out.options.filter((x) => x.grade === "A");
    out.best = sure[0] || out.options[0];
    out.pending = out.options.find((x) => x.grade !== "A" && x !== out.best && x.net - out.best.net >= 1);
    const usual = (x) => (x.offer.plan === card.default_plan ? 0 : 1);
    out.switches = out.switches.sort((a, b) => (Math.abs(a.net - b.net) < 1 && usual(a) - usual(b)) || byNet(a, b)).slice(0, 1);
    out.gated = out.gated.filter((x) => x.net - out.best.net >= 1);
    const value = ({ offer: { reward: r }, period: p }) => {
      const cap = p.cap && card.caps[p.cap];
      const left = cap && cap.type === "reward" ? Math.max(0, cap.value - ((s.used || {})[p.cap] || 0)) : Infinity;
      return Math.min(r.type === "fixed" ? r.value : q.amount * r.value, r.max || Infinity, left);
    };
    out.promos = promos.map((p) => ({ card, ...p, total: out.best.net + value(p) }));
    return out;
  }

  function pick(cards, channel, q) {
    const results = cards.map((c) => evaluateCard(c, channel, q));
    const grade = (x) => (x.grade === "A" ? 0 : 1);
    const ranked = results.filter((r) => r.best).map((r) => r.best).sort((a, b) => grade(a) - grade(b) || byNet(a, b));
    const top = ranked.length ? ranked[0].net : -Infinity;
    const all = (k) => results.flatMap((r) => r[k] || []);
    return {
      ranked, results,
      pending: results.map((r) => r.pending).filter((x) => x && x.net - top >= 1).sort(byNet),
      gated: all("gated").filter((x) => x.net - top >= 1).sort(byNet),
      tools: all("tools").filter((x) => x.net - top >= 1 && x.grade === "A").sort(byNet),
      switches: all("switches").filter((x) => x.net - top >= 1 && x.grade === "A").sort(byNet),
      locks: all("locks").filter((x) => x.net - top >= 1).sort(byNet),
      promos: all("promos").sort((a, b) => b.total - a.total),
      unknown: results.flatMap((r) => r.unknown.map((offer) => ({ card: r.card, offer }))),
      unchecked: results.filter((r) => r.unchecked).map((r) => r.card),
    };
  }

  return { pick, evaluateCard, staleReason, defaultLevel, plansOn, currentPlan };
});
