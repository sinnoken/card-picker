/* 選卡計算。瀏覽器、Node 測試與差異報告共用，不含任何畫面邏輯。
   通路、支付、卡片權益各自獨立存放，查詢時才組合；答案的可信度取用到的事實中最弱的一個。 */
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
  function matched(card, offer, place, foreign) {
    if (hits(offer.exclude_channels, place)) return null;
    if (offer.channels.includes(place.id)) return place.id;
    if (foreign) {
      const key = "foreign:" + (place.foreign === "store" ? "store" : "online");
      if (offer.channels.includes(key)) return key;
    }
    const wild = offer.channels.includes("*") ? "*" : !foreign && offer.channels.includes("domestic") ? "domestic" : null;
    return wild && !hits(card.base.excludes, place) ? wild : null;
  }

  // 條件是否成立：yes／no／ask。國家、日期屬於這筆消費，當場判斷；其餘看使用者在「我的卡片」的勾選
  function holds(c, met, place, q) {
    if (c.regions) {
      const at = place.region ? q.region : "other"; // 只有海外商店需要問在哪一國
      return !at ? "ask" : c.regions.includes(at) ? "yes" : "no";
    }
    if (c.holiday) {
      const h = q.holidays;
      if (!h || q.date < h.from || q.date > h.until) return "ask";
      if (h.days.includes(q.date)) return "yes";
      const weekend = [0, 6].includes(new Date(q.date + "T00:00:00Z").getUTCDay());
      return !weekend ? "no" : met ? "yes" : "ask"; // 一般週末算不算，官方沒寫明，由使用者確認
    }
    return met && !c.once ? "yes" : "ask";
  }

  /* ---- 支付 ---- */
  const within = (list, p) => (list || []).some((x) => x === p.id || x === "class:" + p.class);
  // 是否一定要用指定的支付工具
  const needsTool = (o) => o.pay.rest !== "yes" && !o.pay.ok.includes("card");

  // 使用者確認結果的代號。會看發卡銀行的組合，要分銀行記
  const byBank = (place, p) => place.cat === "cvs" || !!((place.accepts || {})[p.id] || {}).banks;
  const payKey = (place, p, card) => (byBank(place, p) ? `${p.id}@${card.bank}` : p.id);

  // 通路資料怎麼說：yes／no／ask；沒有資料回傳 undefined
  function recorded(entry, bank) {
    if (!entry) return undefined;
    const { ok, no, rest } = entry.banks || { ok: [], no: [], rest: "yes" };
    const issuer = ok.includes(bank) ? "yes" : no.includes(bank) ? "no" : rest;
    if (entry.accept === "no" || issuer === "no") return "no";
    return entry.accept === "yes" && issuer === "yes" ? "yes" : "ask";
  }

  // 這個地點能不能用這種支付刷這張卡：yes／no／ask（未確認，由使用者確認）
  // named：銀行條款直接點名這個通路，可視為能用
  function accepts(place, p, q, card, named) {
    const mine = ((q.accepts || {})[place.id] || {})[payKey(place, p, card)];
    if (mine != null) return mine ? "yes" : "no";
    const known = recorded((place.accepts || {})[p.id], card.bank);
    if (known === "yes" || known === "no" || (known && !named)) return known;
    if (place.cat === "cvs") return named ? "yes" : "ask";
    if (p.class === "card") return "yes";
    if (place.foreign === "store") return p.class === "nfc" || p.id === "taishinpayplus" ? "yes" : "no";
    if (place.cat !== "general" && p.class === "qr") return "no"; // 線上沒有條碼可掃
    return place.cat === "general" && p.class === "nfc" ? "yes" : "ask";
  }

  // 權益 × 支付 × 地點。不適用回傳 null；use：可用的支付，ask：要先確認這裡能不能用，silent：官方沒寫這種付款方式
  function payable(rule, place, q, payments, card, named) {
    const can = (p) => accepts(place, p, q, card, named);
    if (q.pay) { // 已指定付款方式，視為店家有收；超商仍要看發卡銀行
      const p = payments.find((x) => x.id === q.pay), listed = within(rule.ok, p), ok = can(p);
      if (ok === "no" || (!listed && (within(rule.no, p) || rule.rest === "no"))) return null;
      return { use: [p], ask: ok === "ask" && byBank(place, p) ? [p] : [], silent: !listed && rule.rest === "unknown" };
    }
    const list = payments.filter((p) => within(rule.ok, p) || (rule.rest === "yes" && !within(rule.no, p)));
    const use = list.filter((p) => can(p) === "yes");
    if (use.length) return { use, ask: [], silent: false };
    const ask = list.filter((p) => can(p) === "ask");
    return ask.length ? { use: ask, ask, silent: false } : null;
  }

  // 這個通路可選的付款方式。ask：沒有任何一張卡確定能用；只有特定權益提到的 App 才列出
  function payOptions(cards, place, q, payments) {
    const offers = cards.flatMap((card) => card.offers.filter((o) => period(o, q.date) && matched(card, o, place, q.foreign)).map((o) => ({ card, o })));
    return payments.map((p) => {
      const entry = (place.accepts || {})[p.id], niche = p.class === "app" || p.id === "pi" || (p.class === "qr" && p.id !== "taiwanpay");
      if (niche && !(entry && entry.accept !== "no") && !offers.some(({ o }) => o.pay.ok.includes(p.id))) return null;
      const state = cards.map((card) => accepts(place, p, q, card, offers.some((x) => x.card === card && x.o.channels.includes(place.id) && within(x.o.pay.ok, p))));
      return state.includes("yes") ? { ...p, ask: false } : state.includes("ask") ? { ...p, ask: true } : null;
    }).filter(Boolean);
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

  function evaluateCard(card, place, q, payments) {
    const s = (q.settings || {})[card.card_id] || {};
    const level = card.levels.some((l) => l.id === s.level) ? s.level : defaultLevel(card);
    const met = s.met || {};
    const plan = currentPlan(card, s, q.date);
    const fixed = card.offers.some((o) => o.lock_in && o.plan === plan && plan);
    const stale = staleReason(card, q.date);
    const basePay = payable(card.base.pay, place, q, payments, card, false);
    const excluded = hits(card.base.excludes, place) || q.amount < (card.base.min_spend || 0) || !basePay;
    const base = excluded ? 0 : card.base.rates[level] || 0;
    const out = { card, options: [], unknown: [], promos: [], locks: [], gated: [], switches: [], tools: [], plan, stale };
    if (card.checked_channels && !card.checked_channels.includes(place.id)) return { ...out, unchecked: true };

    const option = (offer, rate, room, grade, extra, pay) => {
      const boosted = Math.min(q.amount, room);
      const reward = boosted * rate + (q.amount - boosted) * base;
      const feeRate = !q.foreign ? 0 : offer && offer.fee != null ? offer.fee : card.foreign_fee.rate;
      const fee = q.amount * feeRate;
      const silent = pay && pay.silent && rate > 0 ? "官方沒寫用這種方式付款有沒有回饋"
        : pay && pay.ask.length && !offer && rate > 0 ? `查不到這裡能不能用${card.bank}的卡` : "";
      return { card, offer, rate, room, reward, fee, feeRate, stale, silent, use: pay ? pay.use : [], ask: pay ? pay.ask : [], grade: (stale || silent) && grade === "A" ? "B" : grade,
        net: reward - fee, netRate: q.amount ? (reward - fee) / q.amount : rate - feeRate, ...extra };
    };

    const promos = [];
    for (const o of card.offers) {
      const p = period(o, q.date);
      const via = p && matched(card, o, place, q.foreign);
      const pay = via && payable(o.pay, place, q, payments, card, o.channels.includes(place.id));
      if (!pay) continue;
      if ((o.min_spend && q.amount < o.min_spend) || (o.max_spend && q.amount > o.max_spend)) continue;
      const conds = (o.needs || []).map((n) => card.conditions.find((c) => c.id === n) || { id: n, text: n }).map((c) => ({ c, is: holds(c, met[c.id], place, q) }));
      if (conds.some((x) => x.is === "no")) continue;
      const open = conds.filter((x) => x.is === "ask").map((x) => x.c), missing = open.map((c) => c.text);
      if (o.kind === "promo") {
        if (!pay.ask.length) promos.push({ offer: o, period: p, missing, pay });
        continue;
      }
      const rate = o.rates[level];
      let grade = o.grades[level] === "A" && o.weak_channels.includes(via) ? "B" : o.grades[level];
      if (grade === "A" && p.ok === false) grade = "B";
      if (fixed && o.plan !== plan) continue; // 目前方案期間內不能換
      if (rate == null || grade === "C") { out.unknown.push(o); continue; }
      const x = option(o, rate, roomFor(p.cap && card.caps[p.cap], p.cap, rate, base, s), grade,
        { period: p, cap: p.cap && card.caps[p.cap], steps: needsTool(o) ? 1 : 0, current: o.plan === plan }, pay);
      if (x.silent && (missing.length || (o.lock_in && !fixed))) continue; // 要先滿足條件、又不確定付款方式算不算，不值得提示
      if (o.lock_in && !fixed) out.locks.push(x);
      else if (missing.length) out.gated.push({ ...x, missing, open });
      else if (pay.ask.length) out.tools.push(x);
      else if (o.plan && plan && o.plan !== plan) out.switches.push(x);
      else out.options.push(x);
    }
    if (!(fixed && out.options.length)) out.options.push(option(null, base, Infinity, card.base.grades[level], { steps: 0 }, basePay));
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
    // 活動要和一般回饋用同一種付款方式才能相加，不能各取最高
    const paired = (pay) => q.pay || pay.use.some((p) => p.class === "card") && out.best.use.some((p) => p.class === "card") ? out.best
      : pay.use.map((p) => evaluateCard({ ...card, offers: card.offers.filter((o) => o.kind === "main") }, place, { ...q, pay: p.id }, payments).best).filter(Boolean).sort(byNet)[0] || out.best;
    out.promos = promos.map((p) => {
      const x = paired(p.pay);
      return { card, ...p, use: p.pay.use, feeRate: x.feeRate, total: x.net + value(p) };
    });
    return out;
  }

  function pick(cards, place, q, payments) {
    const results = cards.map((c) => evaluateCard(c, place, q, payments));
    const grade = (x) => (x.reward <= 0 ? 2 : x.grade === "A" ? 0 : 1); // 已確認、待確認、沒有回饋
    const ranked = results.filter((r) => r.best).map((r) => r.best).sort((a, b) => grade(a) - grade(b) || byNet(a, b));
    const top = ranked.length ? ranked[0].net : -Infinity;
    const all = (k) => results.flatMap((r) => r[k] || []);
    const better = (k) => all(k).filter((x) => x.net - top >= 1).sort(byNet);
    // 同一張卡、同樣划算的指定支付合成一則
    const merge = (list) => list.reduce((out, x) => {
      const same = out.find((y) => y.card === x.card && y.offer.plan === x.offer.plan && Math.abs(y.net - x.net) < 1);
      if (same) same.ask = [...new Set([...same.ask, ...x.ask])];
      else out.push({ ...x });
      return out;
    }, []);
    return {
      ranked, results,
      pending: results.map((r) => r.pending).filter((x) => x && x.net - top >= 1).sort(byNet),
      gated: better("gated"),
      tools: merge(better("tools").filter((x) => x.grade === "A")),
      switches: better("switches").filter((x) => x.grade === "A"),
      locks: better("locks"), // 切換後不能換回的方案不參與排名，只在明顯更高時提醒
      promos: all("promos").sort((a, b) => b.total - a.total),
      unknown: results.flatMap((r) => r.unknown.map((offer) => ({ card: r.card, offer }))),
      unchecked: results.filter((r) => r.unchecked).map((r) => r.card),
    };
  }

  return { pick, evaluateCard, staleReason, defaultLevel, plansOn, currentPlan, needsTool, payOptions, payKey };
});
