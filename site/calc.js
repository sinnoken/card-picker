/* 選卡計算。瀏覽器與 Node 測試共用，不含任何畫面邏輯。 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Calc = factory();
})(typeof self !== "undefined" ? self : this, function () {
  const active = (o, date) => (!o.start || o.start <= date) && (!o.end || date <= o.end);

  const hits = (list, ch) => (list || []).some((x) => x === ch.id || x === "cat:" + ch.cat);

  function matches(offer, channel, foreign) {
    const list = offer.channels || [];
    if (hits(offer.exclude_channels, channel)) return false;
    if (list.includes("*")) return true;
    if (list.includes(channel.id)) return true;
    // "foreign:any"：所有國外交易（外幣，或商家國別非臺灣）
    return foreign && list.includes("foreign:any");
  }

  function baseRate(card, channel) {
    return hits(card.base.excludes, channel) ? 0 : card.base.rate;
  }

  // 共用上限的方案用同一個 key；spend 累計已刷金額，reward 累計已拿到的加碼回饋
  const capKey = (o) => (o.cap && o.cap.group) || o.id;

  // 還能享加碼的消費額；Infinity 代表沒有上限，或未填額度而無法計算
  function roomFor(offer, rate, base, s) {
    const cap = offer.cap || { type: "none" };
    const used = (s.used || {})[capKey(offer)] || 0;
    let total = Infinity;
    if (cap.type === "spend") total = cap.value - used;
    else if (cap.type === "reward") total = rate > base ? (cap.value - used) / (rate - base) : Infinity;
    else if (cap.type === "credit_limit_plus" && s.limit) total = s.limit + cap.value;
    return Math.max(0, total);
  }

  function evaluateCard(card, channel, q) {
    const s = (q.settings || {})[card.card_id] || {};
    const level = s.level || card.levels[0].id;
    const base = baseRate(card, channel);
    const feeRate = q.foreign ? card.foreign_fee.rate : 0;
    const unknown = [], promos = [], locks = [], gated = [], options = [];
    const add = (offer, rate, room, status, steps) => {
      const boosted = Math.min(q.amount, room);
      const reward = boosted * rate + (q.amount - boosted) * base;
      const fee = q.amount * feeRate;
      options.push({
        card, offer, status, steps, rate, room, reward, fee,
        net: reward - fee,
        netRate: q.amount ? (reward - fee) / q.amount : rate - feeRate,
      });
    };

    for (const o of card.offers) {
      if (!active(o, q.date) || !matches(o, channel, q.foreign)) continue;
      if (o.requires && !(s.eligible || {})[o.requires]) { gated.push(o); continue; }
      if (o.kind === "promo") { promos.push(o); continue; }
      if (s.locked && o.id !== s.locked) continue;
      if (o.lock_in && !s.locked) { locks.push(o); continue; }
      if (o.min_spend && q.amount < o.min_spend) continue;
      if (o.max_spend && q.amount > o.max_spend) continue;
      const rate = (o.rates || {})[level];
      if (rate == null || o.status === "C") { unknown.push(o); continue; }
      add(o, rate, roomFor(o, rate, base, s), o.status, (o.plan ? 1 : 0) + (o.pay_step ? 1 : 0));
    }
    const locked = s.locked && options.length;
    if (!locked) add(null, base, Infinity, card.base.status, 0);

    options.sort((a, b) => byNet(a, b));
    const best = options[0];
    const value = (o) => {
      const r = o.reward || {};
      if (r.type === "fixed") return r.value;
      if (r.type === "rate") return Math.min(q.amount * r.value, r.max == null ? Infinity : r.max);
      return null; // 金額不明，只列出不計算
    };
    return {
      best, options, unknown,
      promos: promos.filter((o) => !(q.amount < (o.min_spend || 0))).map((o) => ({ card, offer: o, total: value(o) == null ? null : best.net + value(o) })),
      locks: locks.map((o) => ({ card, offer: o, net: q.amount * (((o.rates || {})[level] || 0) - feeRate) })),
      gated: gated.map((o) => ({ card, offer: o })),
    };
  }

  // 跨卡排序：B 級不得列首選。回饋相差不到 1 元時選步驟較少的。
  function compare(a, b) {
    const grade = (x) => (x.status === "A" ? 0 : 1);
    if (grade(a) !== grade(b)) return grade(a) - grade(b);
    return byNet(a, b);
  }

  function byNet(a, b) {
    if (Math.abs(a.net - b.net) >= 1) return b.net - a.net;
    return a.steps - b.steps || b.net - a.net;
  }

  function pick(cards, channel, q) {
    const results = cards.map((c) => evaluateCard(c, channel, q));
    const ranked = results.map((r) => r.best).sort(compare);
    return {
      ranked,
      unknown: results.flatMap((r, i) => r.unknown.map((offer) => ({ card: cards[i], offer }))),
      promos: results.flatMap((r) => r.promos),
      gated: results.flatMap((r) => r.gated),
      // 切換後不能換回的方案不參與排名，只在明顯更高時提醒
      locks: results.flatMap((r) => r.locks).filter((x) => ranked.length && x.net - ranked[0].net >= 1),
    };
  }

  return { pick, evaluateCard, baseRate, capKey };
});
