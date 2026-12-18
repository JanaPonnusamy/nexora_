// "Why this AI qty?" -- Procurement, super admin only (owner 2026-12-10).
// Built from what the AI model saw for the line (backend modules/ai_order_qty
// stores it per row as `detail`): the forecast arithmetic, then the main
// reasons the AI qty differs from the engine's Org Qty. The reasons are read
// off the sales signals, not the model's internals, so they say what in the
// data points that way.

const fmt = (v, digits = 1) => {
  const n = Number(v) + 0; // no "-0"
  if (v == null || Number.isNaN(n)) return '—';
  return Number.isInteger(n) ? n.toLocaleString('en-IN') : n.toLocaleString('en-IN', { maximumFractionDigits: digits });
};
const perDay = (units, days) => (days > 0 ? Number(units || 0) / days : 0);
// Slow movers need the second decimal (0.14/day vs 0.06/day).
const fmtRate = (v) => `${fmt(v, Math.abs(v) < 1 ? 2 : 1)}/day`;

// An order is whole packs (owner 2026-12-18: the Qty column showed 1.5): every
// AI qty, the default and each supplier's (detail.by_sup), rounded up.
const whole = (v) => Math.max(0, Math.ceil((Number(v) || 0) - 1e-9));
export function wholeAiItems(items) {
  const out = {};
  for (const [k, s] of Object.entries(items || {})) {
    const by = s?.detail?.by_sup;
    out[k] = !s ? s : {
      ...s,
      qty: whole(s.qty),
      ...(by ? { detail: { ...s.detail, by_sup: Object.fromEntries(Object.entries(by).map(([c, v]) => [c, [whole(v[0]), ...v.slice(1)]])) } } : {}),
    };
  }
  return out;
}

// AI qty minus Org Qty in packs (null when either is missing).
export function aiGap(s, org) {
  if (!s || org == null || Number.isNaN(Number(org))) return null;
  return Number(s.qty || 0) - Number(org);
}

/**
 * s: the AI row ({qty, demand, cover_days, stock, pending, detail}),
 * org: the engine's Org Qty (packs).
 * Returns { short, tone, steps: [[label, formula, value]], reasons: [] }.
 */
// The picked supplier's own qty (owner 2026-12-14: "qty must follow the same
// supplier -- NMW buys loose 5, 3 from SMMAM but 10, 20, 72 from Thanthai"):
// the backend runs the order rules once per supplier the product was bought
// from (detail.by_sup: code -> [qty, case, free, billing unit, box, bills,
// settle]); the default qty follows the newest bill's supplier (detail.sup).
// `alt` keeps the default qty for the AI WHY working.
export function aiForSupplier(s, codes) {
  const by = s?.detail?.by_sup;
  if (!by || !codes?.length) return s;
  const code = codes.find((c) => by[c]);
  if (!code || code === s.detail.sup) return s;
  const [q, cs, fr, mult, box, bills, settle] = by[code].map(Number);
  return { ...s, qty: q, alt: { code, from: Number(s.qty) || 0, q, case: cs, free: fr, mult, box, bills, settle } };
}

// The picked supplier's live offer (sch + free), the backend settle rule
// (owner 2026-12-14: "offer products must take the offer, else we lose"): a
// need of half an offer or more takes the nearest whole offers, at least one
// (9+1 with AI 5 -> 9); under half with stock in hand waits for sales (0).
// `offer` keeps the qty before it for the AI WHY working.
export function aiWithOffer(s, sch, free) {
  const base = Math.trunc(Number(sch) || 0);
  const extra = Math.trunc(Number(free) || 0);
  if (!s || base <= 1 || extra <= 0) return s;
  const d = s.detail || {};
  const q = Number(s.qty) || 0;
  // Backend settle 2 = 0 for being under half its (past) offer: the live offer decides again.
  const waited = Number(s.alt ? s.alt.settle : d.settle) === 2;
  if (q <= 0 && !waited) return s;
  const per = base + extra;
  const need = d.raw != null ? Number(d.raw) : q;
  let next;
  if (need >= per * 0.5) next = Math.max(1, Math.floor((q > 0 ? q : need) / per + 0.5)) * base;
  else next = Number(s.stock) > 0 && !Number(d.mc) ? 0 : q;
  return next === q ? s : { ...s, qty: next, offer: { sch: base, free: extra, from: q, need } };
}

const buyText = (cs, fr, mult, box) => (fr > 0 ? `offer ${fmt(cs)}+${fmt(fr)}`
  : mult > 1 ? `billed in ${fmt(mult)}s` : box > 1 ? `box of ${fmt(box)}` : 'loose');

export function aiWhy(s0, org) {
  if (!s0) return null;
  // Worked out on the default AI qty; the picked supplier's own qty and its
  // live offer come last.
  const off = s0.offer || null;
  const alt = s0.alt || null;
  const s = alt ? { ...s0, qty: alt.from } : off ? { ...s0, qty: off.from } : s0;
  const d = s.detail || {};
  const su = Math.max(1, Number(d.su || 1));
  const h = Number(s.cover_days || 0);
  const demand = Number(s.demand || 0);
  const stock = Number(s.stock || 0);
  const pending = Number(s.pending || 0);
  const need = Math.max(0, demand - stock - pending);
  const rate = perDay(demand, h);
  const r7 = perDay(d.s7, 7);
  const r28 = perDay(d.s28, 28);
  const r91 = perDay(d.s91, 91);
  const orgUnits = org != null ? Number(org) * su : null;
  const gap = aiGap(s0, org);

  // Month-wise sales with the big (bulk) bills split out (backend bulk_cap,
  // owner 2026-12-14): `bulk` 1 = the rate was held to the normal sales.
  const bulkCut = Number(d.bulk || 0) === 1;
  const months = Array.isArray(d.mon) ? d.mon : [];
  const monName = (ym) => new Date(Math.floor(ym / 100), (ym % 100) - 1, 1).toLocaleString('en-IN', { month: 'short' });
  const monText = months.map(([ym, q, n, bq, bn]) => `${monName(ym)} ${fmt(q)}${bn > 0 ? ` (${fmt(bn)} big bill${bn === 1 ? '' : 's'} ${fmt(bq)})` : ''}`).join(' · ');
  const steps = [
    ['Sales seen', `7 d ${fmt(d.s7)} · 28 d ${fmt(d.s28)} · 91 d ${fmt(d.s91)} units`, `${fmtRate(r28)} (28 d)`],
  ];
  if (months.length) steps.push(['Month-wise', monText, `big bill = ${fmt(d.bulk_min)}+ units`]);
  if (bulkCut) {
    steps.push(['Big bills left out', `${fmt(d.bulk_bills91)} big bill${Number(d.bulk_bills91) === 1 ? '' : 's'} (${fmt(d.bulk91)} units) in 91 days; normal sales 28 d ${fmt(d.reg28)} · 91 d ${fmt(d.reg91)}`, `${fmtRate(Number(d.rate0))} → ${fmtRate(rate)}`]);
  }
  steps.push(
    ['AI forecast', `${fmtRate(rate)} × ${fmt(h)} cover days`, `${fmt(demand)} units`],
    ['Minus stock', `− ${fmt(stock)} in stock${pending > 0 ? ` − ${fmt(pending)} pending (sent, not received)` : ''}`, `${fmt(need)} units`],
  );
  // Rounded to the last received case (base + free packs per GRN), when bought in cases.
  const raw = d.raw != null ? Number(d.raw) : Number(s.qty);
  const caseBase = Number(d.case || 0);
  const caseFree = Number(d.case_free || 0);
  const caseLabel = `${fmt(caseBase)}${caseFree > 0 ? `+${fmt(caseFree)}` : ''}`;
  // Stock top-up / purchase cap (backend stock_topup, owner 2026-12-11):
  // `pre` is the qty before that rule, `rule` 1 = top-up, 2 = cap.
  const rule = Number(d.rule || 0);
  const pre = d.pre != null ? Number(d.pre) : Number(s.qty);
  // The qty before the last rules (settle): what the top-up / fast-mover steps left.
  const preSet = d.pre_set != null ? Number(d.pre_set) : Number(s.qty);
  const packs = (v) => `${fmt(v)} pack${Number(v) === 1 ? '' : 's'}`;
  // Billing unit / usual box learned from a year of GRNs (backend buy_unit_round,
  // owner 2026-12-11): `bu` 1 = box rule, 2 = billing unit, `bu_q` = qty after it.
  const bu = Number(d.bu || 0);
  const mult = Number(d.mult || 1);
  const box = Number(d.box || 0);
  const buQ = d.bu_q != null ? Number(d.bu_q) : raw;
  const cased = caseBase > 1 && (d.bu != null ? caseFree > 0 && buQ !== pre : raw !== pre);
  const qtyLabel = rule ? 'Forecast qty' : 'AI qty';
  if (bu) {
    steps.push(['Packs needed', `${fmt(need)} ÷ pack ${fmt(su)}, rounded up`, packs(raw)]);
    if (bu & 1) steps.push(['Usual box', `usually bought as a box of ${fmt(box)}: ${fmt(Math.round(buQ / box) || 1)} box${Math.round(buQ / box) > 1 ? 'es' : ''}, not the whole cover (ordered every day)`, packs(bu & 2 ? Math.round(buQ / box) * box : buQ)]);
    if (bu & 2) steps.push(['Billing unit', `billed in ${fmt(mult)}s: nearest whole ${fmt(mult)}`, packs(buQ)]);
  }
  if (cased) {
    if (!bu) steps.push(['Packs needed', `${fmt(need)} ÷ pack ${fmt(su)}, rounded up`, packs(raw)]);
    steps.push([qtyLabel, `nearest case of the last purchase (${caseLabel}): ${fmt(pre / caseBase)} × ${fmt(caseBase)}`, packs(pre)]);
  } else if (bu) {
    if (rule) steps.push([qtyLabel, 'after box / billing unit', packs(pre)]);
  } else {
    steps.push([qtyLabel, `${fmt(need)} ÷ pack ${fmt(su)}, rounded up${caseBase > 1 && raw > 0 ? ` (under half a ${caseLabel} case: loose)` : ''}`, packs(pre)]);
  }
  const daysLeft = Number(d.days_left);
  if (rule === 1) {
    steps.push(['Stock top-up', `stock lasts ~${fmt(daysLeft, 0)} days (a week or more): top up ${rate < 1 ? '5 (under 1 sale a day)' : '10 (1+ sales a day)'}${Number(d.buy_med) > 0 ? `, at most the usual purchase of ${fmt(d.buy_med)}` : ''}${mult > 1 ? `, in whole ${fmt(mult)}s (under half: not yet)` : ''}`, packs(preSet)]);
  } else if (rule === 2) {
    steps.push(['Purchase cap', `no more than the biggest of the last 5 purchases (${fmt(d.buy_max)}), or a week's need if more`, packs(preSet)]);
  }
  // Fast movers keep low stock (backend fast_cover, owner 2026-12-14): `fast_cut`
  // 1 = stock + pending lasts the fast min days, 2 = capped at the fast max days.
  const fastCut = Number(d.fast_cut || 0);
  const [fastMin, fastMax] = Array.isArray(d.fast_days) ? d.fast_days.map(Number) : [4, 6];
  const haveDays = rate > 0 ? (stock + pending) / rate : null;
  // `maxday` = the biggest sales day of 28 without big (bulk) bills.
  const maxDay = Number(d.maxday || 0);
  const dayText = maxDay > 0 ? ` + the biggest normal day (${fmt(maxDay)} units)` : '';
  if (fastCut === 1) {
    steps.push(['Fast mover', `stock${pending > 0 ? ' + pending' : ''} ${fmt(stock + pending)} covers ${fmt(fastMin)} days${dayText}: nothing now (low stock, ordered every day)`, packs(preSet)]);
  } else if (fastCut === 2) {
    steps.push(['Fast mover', `stock topped up to ${fmt(fastMax)} days${dayText} (low stock, ordered every day)`, packs(preSet)]);
  } else if (fastCut === 3) {
    steps.push(['Fast mover', `whole boxes of ${fmt(box)} for ${fmt(fastMax)} days${dayText} (low stock, ordered every day)`, packs(preSet)]);
  }
  // Monthly customers (named bills, ~monthly buys) and the stock kept for them (backend monthly_need).
  const mcCust = Number(d.mc_cust || 0);
  const mcDue = Number(d.mc_due || 0);
  const mcUp = Number(d.mc || 0) === 1;
  if (mcCust > 0) {
    steps.push(['Monthly customers', `${fmt(mcCust)} regular customer${mcCust === 1 ? '' : 's'} buy ~${fmt(d.mc_units)} units a month; ${fmt(mcDue)} due in the next ${fmt(h)} days`, mcUp ? packs(s.qty) : `${fmt(mcDue)} units`]);
  }
  // Last rules (backend settle, owner 2026-12-14): offers bought whole, small
  // loose orders wait while stock covers a day, 9 -> 10.
  const settle = Number(d.settle || 0);
  // [earlier orders this week, how many the PM ordered, days since] (backend
  // _previous_decisions): the small-order skip only follows a PM who also waited.
  const [prevN, prevOrd, prevDays] = Array.isArray(d.prev7) ? d.prev7.map(Number) : [0, 0, -1];
  const smallKept = Array.isArray(d.prev7) && settle === 0 && !mcUp && !(Number(d.case_free || 0) > 0) && Number(s.qty) > 0 && Number(s.qty) <= 3 && Number(stock) >= Math.max(1, maxDay)
    && !(prevN > 0 && prevOrd === 0);
  if (settle === 1) {
    steps.push(['Offer', `buy ${caseLabel}: need ${fmt(raw)} is half an offer or more → ${fmt(s.qty / caseBase)} × ${fmt(caseBase)} (no loose buy, no lost free goods)`, packs(s.qty)]);
  } else if (settle === 2) {
    steps.push(['Offer: wait', `need ${fmt(raw)} is under half a ${caseLabel} offer and ${fmt(stock)} in stock: order after some sales`, packs(0)]);
  } else if (settle === 3) {
    steps.push(['Small order skipped', `only ${packs(preSet)}, stock ${fmt(stock)} covers the biggest normal day (${fmt(Math.max(1, maxDay))}) and the PM left it unordered in ${fmt(prevN)} order${prevN === 1 ? '' : 's'} this week: skip until it sells`, packs(0)]);
  } else if (settle === 4) {
    steps.push(['Rounded', `${fmt(preSet)} → ${fmt(s.qty)} (one short of a 5)`, packs(s.qty)]);
  } else if (smallKept) {
    steps.push(['Small order kept', prevOrd > 0
      ? `the PM ordered it in ${fmt(prevOrd)} of ${fmt(prevN)} order${prevN === 1 ? '' : 's'} this week (last ${fmt(prevDays)} day${prevDays === 1 ? '' : 's'} ago): not skipped`
      : 'no earlier order this week to go by: not skipped', packs(s.qty)]);
  }
  const altLabel = alt ? buyText(alt.case, alt.free, alt.mult, alt.box) : '';
  if (alt) {
    steps.push(['This supplier', `${fmt(alt.bills)} bill${alt.bills === 1 ? '' : 's'} from it in a year, bought ${altLabel}${alt.settle === 2 ? ' (under half an offer, stock in hand: wait)' : alt.settle === 3 ? ' (small, stock in hand: skip)' : ''}`, packs(alt.q)]);
  }
  const offLabel = off ? `${fmt(off.sch)}+${fmt(off.free)}` : '';
  if (off) {
    steps.push(['Supplier offer', Number(s0.qty) === 0
      ? `buy ${offLabel} now: need ${fmt(off.need)} is under half an offer and stock is in hand: order after some sales`
      : `buy ${offLabel} now: need ${fmt(off.need)} is half an offer or more → ${fmt(s0.qty / off.sch)} × ${fmt(off.sch)}`, packs(s0.qty)]);
  }
  if (orgUnits != null) {
    const orgDays = rate > 0 ? (orgUnits + stock + pending) / rate : null;
    steps.push(['Org Qty (engine)', `${fmt(org)} × ${fmt(su)} = ${fmt(orgUnits)} units${orgDays != null ? ` · stock lasts ~${fmt(orgDays, 0)} days at the AI rate` : ''}`, `${fmt(org)} pack${Number(org) === 1 ? '' : 's'}`]);
  }

  const reasons = [];
  if (off) {
    reasons.push(Number(s0.qty) === 0
      ? `Supplier offer ${offLabel}: a need of ${fmt(off.need)} is under half an offer and there is stock, so wait for sales instead of buying loose.`
      : `Supplier offer ${offLabel}: ${fmt(off.from)} → ${fmt(s0.qty)} packs to get the free ${fmt(off.free * (s0.qty / off.sch))}.`);
  }
  if (alt) reasons.push(`This supplier is bought ${altLabel} (${fmt(alt.bills)} bill${alt.bills === 1 ? '' : 's'} in a year): ${fmt(alt.from)} → ${fmt(alt.q)}.`);
  if (settle === 1) reasons.push(`Offer ${caseLabel}: ${fmt(preSet)} → ${fmt(s.qty)} so the free goods are not lost.`);
  if (settle === 2) reasons.push(`Need ${fmt(raw)} is under half a ${caseLabel} offer and stock ${fmt(stock)} is in hand: nothing now, ordered as an offer after some sales.`);
  if (settle === 3) reasons.push(`Only ${packs(preSet)} needed, stock ${fmt(stock)} covers the biggest normal day and the PM did not order it this week either: skipped until it sells.`);
  if (smallKept) reasons.push(prevOrd > 0
    ? `Only ${packs(s.qty)}, but the PM ordered it ${fmt(prevOrd)}× this week, so it is not skipped.`
    : `Only ${packs(s.qty)}, but there is no earlier decision this week, so it is not skipped.`);
  if (settle === 4) reasons.push(`${fmt(preSet)} rounded to ${fmt(s.qty)}.`);
  if (rule === 1) reasons.push(`Stock ${fmt(stock)} already lasts ~${fmt(daysLeft, 0)} days, and orders go out every day: only a top-up of ${packs(s.qty)} instead of ${fmt(pre)}.`);
  if (rule === 2) reasons.push(`Capped ${fmt(pre)} → ${fmt(s.qty)}: the biggest of the last 5 purchases was ${fmt(d.buy_max)}.`);
  if (fastCut === 1) reasons.push(`Fast mover: stock${pending > 0 ? ' and pending' : ''} already covers ${fmt(fastMin)} days and the biggest normal day, and orders go out every day, so nothing now (keeps ${fmt(fastMin)}–${fmt(fastMax)} days, not the ${fmt(h)}-day cover).`);
  if (fastCut === 2) reasons.push(`Fast mover: ${fmt(fastMax)} days of stock plus the biggest normal day, not the ${fmt(h)}-day cover.`);
  if (fastCut === 3) reasons.push(`Fast mover: whole boxes of ${fmt(box)} for ${fmt(fastMax)} days plus the biggest normal day -- not the ${fmt(h)}-day cover.`);
  if (bulkCut) reasons.push(`High sales came from ${fmt(d.bulk_bills91)} big bill${Number(d.bulk_bills91) === 1 ? '' : 's'} (${fmt(d.bulk91)} units in 91 days) that don't repeat, so AI orders for the normal sales (${fmtRate(rate)}, was ${fmtRate(Number(d.rate0))}).`);
  else if (months.some((m) => m[4] > 0) && gap != null && gap < 0) reasons.push(`Org Qty follows months lifted by big bills (${monText}).`);
  // Backend min-1 rule: no stock and nothing pending keeps 1 pack.
  const minOne = stock + pending <= 0 && Number(s.qty) >= 1 && need <= 0;
  if (minOne) reasons.push('No stock and nothing on the way: keeps the minimum of 1 pack.');
  if (mcUp) reasons.push(`Raised to keep stock for monthly customers: ${fmt(mcCust)} due to buy ${fmt(mcDue)} units in the next ${fmt(h)} days.`);
  else if (mcDue > 0 && gap != null && gap > 0) reasons.push(`${fmt(mcCust)} monthly customer${mcCust === 1 ? '' : 's'} due to buy ${fmt(mcDue)} units in the cover window.`);
  if (cased) reasons.push(`Rounded ${fmt(raw)} → ${fmt(s.qty)} packs: the last purchase came in cases of ${caseLabel}.`);
  if (bu & 1) reasons.push(`Usually bought as a box of ${fmt(box)} and ordered every day: ${fmt(raw)} → ${fmt(buQ)} (whole boxes, not the whole cover).`);
  if (bu & 2) reasons.push(`Billed in ${fmt(mult)}s (a year of purchases): ${fmt(bu & 1 ? Math.round(buQ / box) * box : raw)} → ${fmt(buQ)}.`);
  // A trend counts as a reason only when the forecast follows it.
  const slower = r28 > 0 && r7 < r28 * 0.75 && rate < r28;
  const faster = r28 > 0 && r7 > r28 * 1.3 && rate > r28;
  const stockEnough = stock > 0 && rate > 0 && stock / rate >= h;
  const orgDays = orgUnits != null && rate > 0 ? (orgUnits + stock + pending) / rate : null;
  if (gap != null && gap < 0) {
    if (stockEnough) reasons.push(`Stock ${fmt(stock)} already lasts ~${fmt(stock / rate, 0)} days at the AI rate (cover is ${fmt(h)} days).`);
    if (Number(d.s28) === 0) reasons.push('No sales in the last 28 days.');
    if (pending > 0 && pending >= su) reasons.push(`AI takes off ${fmt(pending)} units still pending (biggest order of the last 5 days sent to the supplier, not received yet).`);
    if (Number(d.mx91) > 0 && orgUnits != null && orgUnits + stock >= Number(d.mx91) && Number(d.mx91) > demand) {
      reasons.push(`Org covers the biggest single day (${fmt(d.mx91)} units in 91 days). AI plans for ordinary days (${fmtRate(rate)}).`);
    }
    if (slower) reasons.push(`Sales are slowing: last 7 days ${fmtRate(r7)} against ${fmtRate(r28)} over 28 days.`);
    else if (r91 > 0 && r28 < r91 * 0.75 && rate < r91) reasons.push(`Sales are lower lately: ${fmtRate(r28)} over 28 days against ${fmtRate(r91)} over 91 days.`);
    if (Number(d.lsd_days) >= 14 && Number(d.lsd_days) < 999) reasons.push(`No sale for ${fmt(d.lsd_days)} days.`);
    if (Number(d.b28) > 0 && Number(d.b28) <= 2) reasons.push(`Only ${fmt(d.b28)} bill${Number(d.b28) === 1 ? '' : 's'} in 28 days, so a few customers drive the sales.`);
    if (!stockEnough && orgDays != null && orgDays > h) reasons.push(`Org Qty with stock${pending > 0 ? ' and pending' : ''} lasts ~${fmt(orgDays, 0)} days at the AI rate; AI orders for the ${fmt(h)}-day cover only.`);
  } else if (gap != null && gap > 0) {
    if (Number(d.oos28) > 0) reasons.push(`Out of stock ${fmt(d.oos28)} of the last 28 days, so real demand is higher than the sales show.`);
    if (faster) reasons.push(`Sales are rising: last 7 days ${fmtRate(r7)} against ${fmtRate(r28)} over 28 days.`);
    else if (r91 > 0 && r28 > r91 * 1.3 && rate > r91) reasons.push(`Sales are higher lately: ${fmtRate(r28)} over 28 days against ${fmtRate(r91)} over 91 days.`);
    if (Number(d.ly_h) > 0 && Number(d.ly_h) > r28 * h * 1.2) reasons.push(`Last year these ${fmt(h)} days sold ${fmt(d.ly_h)} units (season).`);
    if (orgDays != null && orgDays < h) reasons.push(`Org Qty with stock lasts only ~${fmt(orgDays, 0)} of the ${fmt(h)} cover days at the AI rate (${fmtRate(rate)}).`);
    if (Number(s.qty) * su - need >= su * 0.5 && Number(s.qty) - Number(org) === 1) reasons.push(`AI rounds ${fmt(need)} units up to a full pack of ${fmt(su)}.`);
  }
  if (gap != null && gap !== 0 && reasons.length === (off ? 1 : 0) + (alt ? 1 : 0) + (settle ? 1 : 0) + (smallKept ? 1 : 0) + (cased ? 1 : 0) + (minOne ? 1 : 0) + (rule ? 1 : 0) + (fastCut ? 1 : 0) + (bulkCut ? 1 : 0) + (bu & 1 ? 1 : 0) + (bu & 2 ? 1 : 0) + (mcUp ? 1 : 0)) {
    reasons.push(gap < 0
      ? `AI expects ${fmtRate(rate)}; Org Qty plans for more stock than that needs over ${fmt(h)} days.`
      : `AI expects ${fmtRate(rate)}, more than Org Qty plans for over ${fmt(h)} days.`);
  }

  let short;
  if (off) short = Number(s0.qty) === 0 ? 'Offer: wait for sales' : `Offer ${offLabel}`;
  else if (alt) short = alt.settle === 2 ? 'Offer: wait for sales' : alt.settle === 3 ? 'Skip till sales' : `Supplier: ${altLabel}`;
  else if (settle === 1) short = `Offer ${caseLabel}`;
  else if (settle === 2) short = 'Offer: wait for sales';
  else if (settle === 3) short = 'Skip till sales';
  else if (settle === 4) short = `Rounded to ${fmt(s.qty)}`;
  else if (mcUp) short = 'Monthly customers due';
  else if (fastCut === 1) short = 'Fast mover: stock lasts';
  else if (fastCut === 2) short = `Fast mover ${fmt(fastMax)} d`;
  else if (fastCut === 3) short = `Fast mover: boxes of ${fmt(box)}`;
  else if (bulkCut) short = 'Big bills left out';
  else if (rule === 1) short = 'Stock top-up';
  else if (rule === 2) short = 'Capped at past buy';
  else if (gap == null) short = `${fmtRate(rate)} × ${fmt(h)} d`;
  else if (minOne) short = 'Min 1 (stock 0)';
  else if (gap === 0 && cased) short = `Case of ${caseLabel}`;
  else if (bu & 1 && Number(s.qty) === buQ) short = `Box of ${fmt(box)}`;
  else if (bu & 2 && Number(s.qty) === buQ) short = `Billed in ${fmt(mult)}s`;
  else if (gap === 0) short = 'Same as Org';
  else if (gap < 0) {
    short = stockEnough ? 'Stock is enough'
      : Number(d.s28) === 0 ? 'No sales in 28 days'
        : pending > 0 && pending >= su ? 'Pending order taken off'
          : Number(d.mx91) > demand && orgUnits != null && orgUnits + stock >= Number(d.mx91) ? 'Org covers a big day'
            : slower ? 'Sales slowing' : 'Org covers more days';
  } else {
    short = Number(d.oos28) > 0 ? 'Was out of stock'
      : faster ? 'Sales rising'
        : Number(d.ly_h) > 0 && Number(d.ly_h) > r28 * h * 1.2 ? 'Season (last year)' : 'Org too low for cover';
  }
  return { short, tone: gap == null || gap === 0 ? 'same' : gap < 0 ? 'lower' : 'higher', steps, reasons, gap };
}

// Row panel card: the AI qty worked out step by step, and why it differs.
export function AiWhyCard({ s, org }) {
  const w = aiWhy(s, org);
  if (!w) return null;
  if (!s.detail) return <div className="pw-why pw-why--muted">AI Qty {fmt(s.qty)}: reload the order to see the explanation.</div>;
  return (
    <div className="pw-why pw-aiwhy">
      <div className="pw-why-head">
        <span className="pw-why-label">Why AI Qty {fmt(s.qty)}</span>
        {w.gap != null && (
          <span className={`pw-aiwhy-gap pw-aiwhy-gap--${w.tone}`}>
            {w.gap === 0 ? 'same as Org' : `${w.gap > 0 ? '+' : ''}${fmt(w.gap)} vs Org ${fmt(org)}`}
          </span>
        )}
      </div>
      {/* Stacked, not a table: the row panel is narrow and the grid's table
          rules (nowrap, ellipsis) clipped the working. */}
      <ol className="pw-aiwhy-steps">
        {w.steps.map(([label, formula, value]) => (
          <li key={label}>
            <span className="pw-aiwhy-step">{label}</span>
            <span className="pw-aiwhy-val">{value}</span>
            <span className="pw-aiwhy-formula">{formula}</span>
          </li>
        ))}
      </ol>
      {w.reasons.length > 0 && (
        <ul className="pw-aiwhy-reasons">
          {w.reasons.map((r) => <li key={r}>{r}</li>)}
        </ul>
      )}
    </div>
  );
}
