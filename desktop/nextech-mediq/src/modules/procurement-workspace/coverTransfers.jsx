// Procurement review: Fast-mover cover rule (13/18 vs 8/10 days per line) and
// store-to-store transfer requests (backend legacy_order/fast_mover.py and
// store_transfer.py, 2026-11-29).
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  legacyOrderCover, legacySetCoverRule, legacySetFastPin, legacyTransfers, legacySetTransferStatus,
} from '../../services/legacyOrderService.js';
import { pwKey } from './procurementWorkspaceView.js';

const qty = (v) => {
  const n = Number(v);
  return v == null || v === '' || !Number.isFinite(n) ? '—' : n.toLocaleString(undefined, { maximumFractionDigits: 2 });
};
const when = (v) => {
  if (!v) return '';
  const d = new Date(/Z|[+-]\d\d:?\d\d$/.test(v) ? v : `${v}Z`);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString(undefined, { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
};

/** The current order's fast-mover lines, keyed like grid rows. */
export function useOrderCover(store, reloadKey) {
  const [state, setState] = useState({ lines: [], settings: null, error: '' });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!store) { setState({ lines: [], settings: null, error: '' }); return undefined; }
    let cancelled = false;
    legacyOrderCover(store)
      .then((r) => { if (!cancelled) setState({ lines: Array.isArray(r?.lines) ? r.lines : [], settings: r?.settings || null, error: '' }); })
      .catch((e) => { if (!cancelled) setState({ lines: [], settings: null, error: e.message || 'Could not load fast movers.' }); });
    return () => { cancelled = true; };
  }, [store, reloadKey, tick]);
  const byKey = useMemo(() => new Map(state.lines.map((l) => [pwKey(l.product_code), l])), [state.lines]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  const patch = useCallback((code, change) => setState((cur) => ({
    ...cur, lines: cur.lines.map((l) => (pwKey(l.product_code) === pwKey(code) ? { ...l, ...change } : l)),
  })), []);
  return { ...state, byKey, reload, patch };
}

/** OPEN transfer requests into this store, keyed like grid rows. */
export function useOpenTransfers(store, reloadKey) {
  const [list, setList] = useState([]);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!store) { setList([]); return undefined; }
    let cancelled = false;
    legacyTransfers({ store_name: store })
      .then((r) => { if (!cancelled) setList(Array.isArray(r) ? r : []); })
      .catch(() => { if (!cancelled) setList([]); });
    return () => { cancelled = true; };
  }, [store, reloadKey, tick]);
  const byKey = useMemo(() => {
    const m = new Map();
    list.filter((t) => t.status === 'OPEN').forEach((t) => {
      const k = pwKey(t.to_product_code);
      m.set(k, [...(m.get(k) || []), t]);
    });
    return m;
  }, [list]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { list, byKey, openCount: list.filter((t) => t.status === 'OPEN').length, reload };
}

/** Grid cell: which plan the line uses; a click switches it. */
export function CoverCell({ line, disabled, busy, onToggle }) {
  if (!line) return null;
  const fast = line.rule === 'FAST';
  const normal = line.normal_days || 'Normal';
  const title = `${fast ? 'Fast-mover plan' : 'Normal plan'} · bills rank #${line.bills_rank ?? '—'}${line.pin === 'FAST' ? ' (pinned)' : ''}\n`
    + `Fast ${line.fast_days}: ${line.fast_qty} packs · Normal ${normal}: ${line.normal_qty} packs`
    + `${line.transfer_packs ? `\n${line.transfer_packs} packs come by store transfer` : ''}`
    + `${disabled ? '' : `\nClick to use ${fast ? normal : line.fast_days} days`}`;
  return (
    <button type="button" className={`pw-cover${fast ? ' pw-cover--fast' : ''}`} title={title}
      disabled={disabled || busy} onClick={(e) => { e.stopPropagation(); onToggle(line, fast ? 'NORMAL' : 'FAST'); }}>
      {busy ? '…' : fast ? `⚡ ${line.fast_days}` : normal}
    </button>
  );
}

// created_by of the transfers the sister-stock control makes by itself.
const AUTO_BY = 'sister-stock-control';

/** Grid cell: open transfers covering the line (🤖 = made automatically). */
export function TransferCell({ transfers }) {
  if (!transfers?.length) return null;
  const auto = transfers.some((t) => t.created_by === AUTO_BY);
  const text = transfers.map((t) => `${t.from_store_code} ${qty(t.packs)}`).join(' · ');
  const title = transfers.map((t) => `#${t.transfer_id} · ${t.packs} packs from ${t.from_store_name || t.from_store_code} (${t.from_class || ''}) · ${when(t.created_at)}`
    + `${t.created_by === AUTO_BY ? ' · automatic' : t.created_by ? ` · by ${t.created_by}` : ''}${t.note ? `\n${t.note}` : ''}`).join('\n');
  return <span className={`pw-xfer${auto ? ' pw-xfer--auto' : ''}`} title={title}>{auto ? '🤖' : '⇄'} {text}</span>;
}

/** Toolbar card: every fast-mover line of the order, switch and pin. */
export function FastMoversCard({ store, cover, finalized, onToggle, busyCode, onClose, onError, onPinned }) {
  const [pinBusy, setPinBusy] = useState(null);
  const [filter, setFilter] = useState('all');
  const s = cover.settings;
  const lines = cover.lines.filter((l) => filter === 'all' || (filter === 'fast' ? l.rule === 'FAST' : l.rule !== 'FAST'));
  const fastCount = cover.lines.filter((l) => l.rule === 'FAST').length;
  const saved = cover.lines.reduce((t, l) => t + (l.rule === 'FAST' ? l.normal_qty - l.fast_qty : 0), 0);
  const pin = async (line, value) => {
    setPinBusy(line.product_code);
    try {
      await legacySetFastPin(store, line.product_code, value, line.product_name);
      cover.patch(line.product_code, { pin: value });
      onPinned?.(line, value);
    } catch (e) {
      onError(e.message || 'Could not save the pin.');
    } finally {
      setPinBusy(null);
    }
  };
  return (
    <div className="pw-bulkcard pw-fastcard">
      <div className="pw-bulkcard-head">
        <b>⚡ Fast movers · {store}</b>
        <span>
          {s ? `Top ${s.top_n} products by bills (90 days) + pinned. Plan ${s.min_days}/${s.max_days} days instead of normal · `
            + `rule ${s.enabled ? 'ON' : 'OFF'} for manual orders, ${s.auto_enabled ? 'ON' : 'OFF'} for auto orders.` : ''}
          {' '}{fastCount} of {cover.lines.length} lines on the fast plan{saved > 0 ? ` · ${qty(saved)} packs less` : ''}.
        </span>
        <button type="button" className="wp-btn" aria-label="Close" onClick={onClose}>✕</button>
      </div>
      <div className="pw-fastcard-bar">
        {[['all', 'All'], ['fast', 'Fast plan'], ['normal', 'Normal plan']].map(([k, l]) => (
          <button key={k} type="button" className={`ow-btn ow-btn-sm${filter === k ? ' ow-btn-primary' : ''}`} onClick={() => setFilter(k)}>{l}</button>
        ))}
        <span className="pw-fastcard-hint">Switching a line changes only this order. 📌 Always fast / 🚫 Never fast apply from the next order.</span>
      </div>
      {cover.error && <div className="pw-fastcard-empty">{cover.error}</div>}
      {!cover.error && !cover.lines.length && (
        <div className="pw-fastcard-empty">No fast-mover lines on this order. They are worked out when the order is generated (store setting in Order Process › ⚙ Automation settings).</div>
      )}
      {lines.length > 0 && (
        <div className="pw-fastcard-scroll">
          <table className="ow-intel-table pw-fastcard-table">
            <thead>
              <tr>
                <th>#</th><th>Product</th><th className="ow-num">Bills</th><th className="ow-num">Stock</th>
                <th className="ow-num">Normal</th><th className="ow-num">Fast</th><th className="ow-num">Order now</th>
                <th>Plan</th><th>Pin</th>
              </tr>
            </thead>
            <tbody>
              {lines.map((l) => {
                const fast = l.rule === 'FAST';
                const locked = finalized || l.status !== 0;
                return (
                  <tr key={l.product_code} className={fast ? 'is-fast' : ''}>
                    <td>{l.bills_rank ?? '📌'}</td>
                    <td title={`#${l.product_code}`}>{l.product_name}</td>
                    <td className="ow-num">{qty(l.bills)}</td>
                    <td className="ow-num">{qty(l.stock)}</td>
                    <td className="ow-num" title={`${l.normal_days || 'Normal'} days`}>{qty(l.normal_qty)}</td>
                    <td className="ow-num" title={`${l.fast_days} days`}>{qty(l.fast_qty)}</td>
                    <td className="ow-num"><b>{qty(l.order_qty)}</b>{l.transfer_packs ? <small title="By store transfer"> +⇄{l.transfer_packs}</small> : null}</td>
                    <td>
                      <CoverCell line={l} disabled={locked} busy={busyCode === l.product_code} onToggle={onToggle} />
                      {l.status !== 0 && <small className="pw-fastcard-lock"> assigned</small>}
                    </td>
                    <td className="pw-fastcard-pins">
                      <button type="button" className={`pw-pin${l.pin === 'FAST' ? ' is-on' : ''}`} disabled={pinBusy === l.product_code}
                        title="Always treat as a fast mover (from the next order)" onClick={() => pin(l, l.pin === 'FAST' ? null : 'FAST')}>📌</button>
                      <button type="button" className={`pw-pin${l.pin === 'NEVER' ? ' is-on' : ''}`} disabled={pinBusy === l.product_code}
                        title="Never treat as a fast mover (from the next order)" onClick={() => pin(l, l.pin === 'NEVER' ? null : 'NEVER')}>🚫</button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** Toolbar card: transfer requests into this store. */
export function TransfersCard({ store, transfers, onChanged, onClose, onError }) {
  const [busy, setBusy] = useState(null);
  const [showAll, setShowAll] = useState(false);
  const list = transfers.list.filter((t) => showAll || t.status === 'OPEN');
  const close = async (t, status) => {
    const msg = status === 'CANCELLED'
      ? `Cancel transfer #${t.transfer_id} (${t.packs} packs of ${t.product_name} from ${t.from_store_code})?\n\nWhile the line is still open on this order the packs go back to it for suppliers.`
      : `Mark transfer #${t.transfer_id} as sent by ${t.from_store_code}?`;
    // eslint-disable-next-line no-alert
    if (!window.confirm(msg)) return;
    setBusy(t.transfer_id);
    try {
      const res = await legacySetTransferStatus(t.transfer_id, status);
      onChanged(t, res);
    } catch (e) {
      onError(e.message || 'Could not update the transfer.');
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="pw-bulkcard pw-fastcard">
      <div className="pw-bulkcard-head">
        <b>⇄ Store transfers · into {store}</b>
        <span>Order lines covered from another store&apos;s non-moving / surplus stock — 🤖 = moved automatically (sister-stock control). They are never sent to suppliers.</span>
        <button type="button" className="wp-btn" aria-label="Close" onClick={onClose}>✕</button>
      </div>
      <div className="pw-fastcard-bar">
        <label className="pw-bulk-opt"><input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> Show sent and cancelled</label>
      </div>
      {!list.length ? <div className="pw-fastcard-empty">No {showAll ? '' : 'open '}transfer requests.</div> : (
        <div className="pw-fastcard-scroll">
          <table className="ow-intel-table pw-fastcard-table">
            <thead>
              <tr><th>#</th><th>Product</th><th>From</th><th className="ow-num">Packs</th><th className="ow-num">Units</th><th>Created</th><th>Status</th><th /></tr>
            </thead>
            <tbody>
              {list.map((t) => (
                <tr key={t.transfer_id}>
                  <td>{t.transfer_id}</td>
                  <td title={`#${t.to_product_code} · their code ${t.from_product_code}`}>{t.product_name}</td>
                  <td title={t.note || t.from_class || ''}><b>{t.from_store_code}</b> <small>{t.from_class ? t.from_class.replace('_', ' ').toLowerCase() : ''}</small></td>
                  <td className="ow-num">{qty(t.packs)}</td>
                  <td className="ow-num">{qty(t.units)}</td>
                  <td title={t.created_by === AUTO_BY ? (t.note || 'Automatic') : (t.created_by || '')}>
                    {t.created_by === AUTO_BY ? <span className="pw-xfer-auto">🤖 Auto</span> : null} {when(t.created_at)}
                  </td>
                  <td>{t.status === 'OPEN' ? 'Open' : t.status === 'DONE' ? 'Sent' : 'Cancelled'}</td>
                  <td className="pw-fastcard-pins">
                    {t.status === 'OPEN' && (
                      <>
                        <button type="button" className="ow-btn ow-btn-sm" disabled={busy === t.transfer_id} onClick={() => close(t, 'DONE')}>Sent</button>
                        <button type="button" className="ow-btn ow-btn-sm" disabled={busy === t.transfer_id} onClick={() => close(t, 'CANCELLED')}>Cancel</button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** Switch one line's plan; returns the server result. */
export function setCoverRule(store, line, rule) {
  return legacySetCoverRule(store, line.product_code, rule);
}
