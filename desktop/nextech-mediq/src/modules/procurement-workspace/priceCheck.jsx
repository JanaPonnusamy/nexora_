// Supplier price check marks for the By Supplier grid (owner 2026-11-29).
// Data: POST /api/procurement/stores/{store_id}/price-check -- the picked
// supplier's LAST purchase (90 days) vs the cheapest other supplier's, per
// product, compared at the same MRP (cost, PTR, MRP and margin in the tooltip).
import React, { useEffect, useRef } from 'react';

const rupees = (v) => (v == null || !Number.isFinite(Number(v)) ? '—'
  : `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const day = (v) => (v ? String(v).slice(0, 10).split('-').reverse().join('/') : '');
const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();

const pct = (v) => (v == null || !Number.isFinite(Number(v)) ? "—" : `${Number(v).toFixed(1)}%`);

function priceLine(who, cost, ptr, mrp, margin, date) {
  return `${who}: cost ${rupees(cost)} · PTR ${rupees(ptr)} · MRP ${rupees(mrp)} · margin ${pct(margin)}${date ? ` (${day(date)})` : ""}`;
}

function priceTitle(info) {
  const other = clean(info.best_supplier_name) || `Supplier ${info.best_supplier_code}`;
  const lines = [
    "Last purchase in the last 90 days, compared at the same MRP",
    priceLine("This supplier", info.current_cost, info.current_ptr, info.current_mrp, info.current_margin_pct, info.current_date),
    priceLine(`${info.verdict === "loss" ? "Cheaper" : "Next best"} — ${other}`, info.best_cost, info.best_ptr, info.best_mrp, info.best_margin_pct, info.best_date),
  ];
  const mrpDiffers = info.best_mrp && info.current_mrp && Number(info.best_mrp) !== Number(info.current_mrp);
  if (mrpDiffers) lines.push(`At MRP ${rupees(info.current_mrp)} the other supplier's cost is ${rupees(info.best_cost_at_mrp)}`);
  return lines.join('\n');
}

// Inline badge after the product name: red "+x%" when another supplier was
// cheaper, green "Best" when this supplier is the cheapest (last 90 days).
// Clicking it (or its "Why") opens PriceWhyDialog with both bills explained.
export function PriceMark({ info, onWhy }) {
  if (!info || (info.verdict !== 'loss' && info.verdict !== 'best')) return null;
  const loss = info.verdict === 'loss';
  const open = (e) => { e.stopPropagation(); onWhy?.(); };
  return (
    <button
      type="button"
      className={`pw-price ${loss ? 'pw-price--loss' : 'pw-price--best'}`}
      title={`${priceTitle(info)}\n\nClick for the full comparison (Why)`}
      aria-label={`${loss ? `${Number(info.diff_pct).toFixed(1)}% dearer than another supplier` : 'Best price'} - why`}
      onClick={open}
    >
      {/* Kept short so the product name keeps the room; the tooltip / click explain. */}
      {loss ? <>▲ {Number(info.diff_pct).toFixed(1)}%</> : <>★ Best</>}
    </button>
  );
}

// Filter-row summary: how many listed products cost more with this supplier.
export function PriceSummaryChip({ check, summary }) {
  if (check.loading) return <span className="pw-price-chip pw-price-chip--muted">₹ Checking prices…</span>;
  if (check.error) return <span className="pw-price-chip pw-price-chip--muted" title={check.error}>₹ Price check unavailable</span>;
  if (!summary.loss && !summary.best) return null;
  return (
    <span
      className={`pw-price-chip${summary.loss ? ' pw-price-chip--loss' : ' pw-price-chip--ok'}`}
      title="Last purchase (last 90 days) with this supplier vs the cheapest other supplier, compared at the same MRP. Red rows: another supplier was cheaper; green: this supplier is the best price."
    >
      {summary.loss ? <>⚠ <b>{summary.loss}</b> costlier here</> : <>✓ No price loss</>}
      {summary.best ? <span className="pw-price-chip__best"> · <b>{summary.best}</b> best</span> : null}
    </span>
  );
}

// ---- "Why this price?" popup ------------------------------------------------

const num = (v) => (v == null || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));
const supName = (l) => clean(l?.supplier_name) || (l ? `Supplier ${l.supplier_code}` : '—');

/** Plain-language reasons the two last bills differ, the better side named. */
export function priceReasons(mine, other) {
  if (!mine || !other) return [];
  const out = [];
  const m = supName(mine);
  const o = supName(other);
  const ptrM = num(mine.ptr);
  const ptrO = num(other.ptr);
  if (ptrM != null && ptrO != null && Math.abs(ptrM - ptrO) >= 0.01) {
    out.push(`PTR (trade price): ${rupees(ptrM)} here vs ${rupees(ptrO)} — ${ptrM < ptrO ? m : o} billed the lower PTR.`);
  }
  const dM = num(mine.discount_pct) || 0;
  const dO = num(other.discount_pct) || 0;
  if (Math.abs(dM - dO) >= 0.01) {
    out.push(`Discount on the bill: ${pct(dM)} here vs ${pct(dO)} — ${dM > dO ? m : o} gave more discount.`);
  }
  const fM = num(mine.free_qty) || 0;
  const fO = num(other.free_qty) || 0;
  if (fM || fO) {
    out.push(`Free goods: ${fM} free on ${num(mine.qty) ?? '—'} bought here vs ${fO} free on ${num(other.qty) ?? '—'} with ${o}.`);
  }
  const mrpM = num(mine.mrp);
  const mrpO = num(other.mrp);
  if (mrpM && mrpO && Math.abs(mrpM - mrpO) >= 0.01) {
    out.push(`MRP differs (${rupees(mrpM)} here vs ${rupees(mrpO)}), so the cost from ${o} (${rupees(other.cost)}) is scaled to ${rupees(other.cost_at_mrp)} at your MRP before comparing.`);
  }
  const mgM = num(mine.margin_pct);
  const mgO = num(other.margin_pct);
  if (mgM != null && mgO != null) out.push(`Margin on MRP: ${pct(mgM)} here vs ${pct(mgO)} with ${o}.`);
  if (!out.length) out.push('Both bills have the same PTR, discount and MRP; only the final cost per unit differs.');
  return out;
}

const ROWS = [
  ['Bill (GRN) date', (l) => day(l.grn_date) || '—'],
  ['GRN number', (l) => clean(l.grn_number) || '—'],
  ['Qty bought', (l) => num(l.qty) ?? '—'],
  ['Free qty', (l) => num(l.free_qty) ?? 0],
  ['PTR', (l) => rupees(l.ptr), 'ptr', 'low'],
  ['Discount', (l) => pct(l.discount_pct), 'discount_pct', 'high'],
  ['Cost per unit', (l) => rupees(l.cost)],
  ['MRP', (l) => rupees(l.mrp)],
  ['Cost at your MRP', (l) => rupees(l.cost_at_mrp), 'cost_at_mrp', 'low'],
  ['Margin on MRP', (l) => pct(l.margin_pct), 'margin_pct', 'high'],
];

function better(a, b, dir) {
  const x = num(a);
  const y = num(b);
  if (x == null || y == null || Math.abs(x - y) < 0.005) return '';
  return (dir === 'low' ? x < y : x > y) ? 'is-better' : 'is-worse';
}

export function PriceWhyDialog({ info, productName, productCode, orderQty, onClose }) {
  const boxRef = useRef(null);
  useEffect(() => {
    boxRef.current?.focus();
    const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);
  if (!info) return null;
  const lines = Array.isArray(info.lines) ? info.lines : [];
  const mine = lines.filter((l) => l.picked).sort((x, y) => num(x.cost_at_mrp) - num(y.cost_at_mrp))[0] || null;
  const other = lines.find((l) => !l.picked && l.supplier_code === info.best_supplier_code) || lines.find((l) => !l.picked) || null;
  const loss = info.verdict === 'loss';
  const perUnit = mine && other ? Math.abs(num(mine.cost) - num(other.cost_at_mrp)) : null;
  const qty = num(orderQty) || 0;
  let headline = 'Not enough purchases in the last 90 days to compare.';
  if (mine && other) {
    headline = loss
      ? `${supName(mine)} costs ${rupees(perUnit)} more per unit (${Number(info.diff_pct).toFixed(1)}% higher) than the last bill from ${supName(other)}.`
      : `${supName(mine)} is the best price: ${rupees(perUnit)} per unit cheaper (${Math.abs(Number(info.diff_pct)).toFixed(1)}%) than the next best, ${supName(other)}.`;
  }
  return (
    <div className="pw-whyd-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`pw-whyd pw-pwhy ${loss ? 'is-loss' : 'is-best'}`} role="dialog" aria-modal="true" aria-labelledby="pw-pwhy-title" tabIndex={-1} ref={boxRef}>
        <div className="pw-whyd-head">
          <div>
            <div className="pw-whyd-eyebrow">Why this price · last 90 days · compared at the same MRP</div>
            <h2 id="pw-pwhy-title">{productName || `#${productCode}`}</h2>
            <div className="pw-whyd-sub">#{productCode} · {lines.length} supplier{lines.length === 1 ? '' : 's'} billed it in the last 90 days</div>
          </div>
          <button type="button" className="pw-whyd-close" onClick={onClose} aria-label="Close">✕</button>
        </div>

        <p className="pw-whyd-reason pw-pwhy-verdict">
          <span className={`pw-price ${loss ? 'pw-price--loss' : 'pw-price--best'}`}>{loss ? `▲ ${Number(info.diff_pct).toFixed(1)}%` : '★ Best'}</span>
          <span>{headline}</span>
        </p>

        {mine && other && (
          <>
            <table className="pw-pwhy-cmp">
              <thead>
                <tr>
                  <th aria-label="Field" />
                  <th className="is-mine">This supplier<small>{supName(mine)}</small></th>
                  <th>{loss ? 'Cheaper supplier' : 'Next best'}<small>{supName(other)}</small></th>
                </tr>
              </thead>
              <tbody>
                {ROWS.map(([label, show, key, dir]) => (
                  <tr key={label} className={key === 'cost_at_mrp' ? 'is-key' : undefined}>
                    <td>{label}</td>
                    <td className={key ? better(mine[key], other[key], dir) : ''}>{show(mine)}</td>
                    <td className={key ? better(other[key], mine[key], dir) : ''}>{show(other)}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="pw-whyd-section">Why the price differs</div>
            <ul className="pw-pwhy-reasons">
              {priceReasons(mine, other).map((r) => <li key={r}>{r}</li>)}
            </ul>

            {qty > 0 && perUnit > 0 && (
              <div className={`pw-pwhy-impact ${loss ? 'is-loss' : 'is-best'}`}>
                {loss
                  ? <>On this order: {qty} × {rupees(perUnit)} = <b>{rupees(qty * perUnit)} extra</b> if bought from {supName(mine)}.</>
                  : <>On this order: {qty} × {rupees(perUnit)} = <b>{rupees(qty * perUnit)} saved</b> against {supName(other)}.</>}
              </div>
            )}
          </>
        )}

        {lines.length > 0 && (
          <>
            <div className="pw-whyd-section">Every supplier's last bill (cheapest at your MRP first)</div>
            <div className="pw-pwhy-allwrap">
              <table className="pw-pwhy-all">
                <thead>
                  <tr><th>#</th><th>Supplier</th><th>Bill date</th><th>GRN</th><th>PTR</th><th>Disc</th><th>Cost</th><th>MRP</th><th>At your MRP</th><th>Margin</th></tr>
                </thead>
                <tbody>
                  {lines.map((l, i) => (
                    <tr key={`${l.supplier_code}-${i}`} className={l.picked ? 'is-mine' : undefined}>
                      <td>{i + 1}</td>
                      <td>{supName(l)}{l.picked && <span className="pw-pwhy-tag">this supplier</span>}</td>
                      <td>{day(l.grn_date)}</td>
                      <td>{clean(l.grn_number) || '—'}</td>
                      <td>{rupees(l.ptr)}</td>
                      <td>{pct(l.discount_pct)}</td>
                      <td>{rupees(l.cost)}</td>
                      <td>{rupees(l.mrp)}</td>
                      <td><b>{rupees(l.cost_at_mrp)}</b></td>
                      <td>{pct(l.margin_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        <div className="pw-whyd-notes">
          <span>Cost per unit is the bill's item cost (PTR after discount). Only bills from the last 90 days count; internal transfers are left out.</span>
          <span>Differences under 0.5% count as the best price, so rounding never turns a row red.</span>
        </div>
      </div>
    </div>
  );
}
