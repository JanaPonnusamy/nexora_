// The order qty engine's verdict for one product (backend
// supplier_purchase_analysis/qty_engine.py): label, order qty, the analysis
// in words and each store's class, sales rate, stock, days left and need.
import React from 'react';

const CLASS_INK = {
  FAST: 'var(--sa-good)', REGULAR: 'var(--sa-rate)', SLOW: 'var(--sa-total)',
  NON_MOVING: 'var(--sa-bad)', NO_SALE: 'var(--sa-muted)',
};
const fmt = (v, d = 1) => (v === null || v === undefined ? '-' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: d }));

export function EngineChip({ plan, small = false }) {
  if (!plan) return <span style={{ color: 'var(--sa-muted)' }}>…</span>;
  const nil = plan.flags?.includes('NIL_RISK');
  const ink = nil ? 'var(--sa-bad)' : CLASS_INK[plan.class] || 'var(--sa-muted)';
  return (
    <span title={plan.analysis}
      style={{ display: 'inline-block', padding: small ? '0 6px' : '2px 8px', borderRadius: 999, fontSize: small ? 10.5 : 11.5,
        fontWeight: 700, color: ink, border: `1px solid ${ink}`, lineHeight: small ? '16px' : '18px', whiteSpace: 'nowrap',
        maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}>
      {nil ? '⚠ ' : ''}{plan.label}
    </span>
  );
}

export function EngineCard({ plan, loading, error }) {
  const box = { background: 'var(--sa-panel)', color: 'var(--sa-text)', border: '1px solid var(--sa-rule)', borderRadius: 8,
    padding: '8px 12px', marginBottom: 6, fontSize: 12 };
  if (error) return <div style={box} role="alert">AI qty: {error}</div>;
  if (!plan) return <div style={box}>{loading ? 'AI qty is working…' : 'No AI qty for this product.'}</div>;
  // One line: the per-store figures are already in the store panel below
  // (owner 2026-12-22: "the engine store details no need here").
  return (
    <div style={{ ...box, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
      <b style={{ fontSize: 12, letterSpacing: 0.3 }}>AI QTY</b>
      <EngineChip plan={plan} />
      <span>Order <b style={{ fontSize: 16, color: 'var(--sa-qty)' }}>{fmt(plan.order_qty, 0)}</b>
        {plan.pack > 1 && plan.order_qty ? <span style={{ color: 'var(--sa-muted)' }}> ({fmt(plan.order_packs, 0)} × {fmt(plan.pack, 0)})</span> : null}</span>
      <span style={{ flex: 1, minWidth: 260, lineHeight: 1.5 }}>{plan.analysis}</span>
    </div>
  );
}
