// Sister-store stock control (owner 2026-12-20): assigning a line to a
// supplier while another store holds the product unsold comes back 409
// (detail.code SISTER_STOCK). The PM then either moves the qty to a transfer
// request from that store, or orders from the supplier with a reason (kept for
// the super admin report). Backend: legacy_order/sister_stock_guard.py.
import { useCallback, useState } from 'react';
import { legacySisterTransfer } from '../../services/legacyOrderService.js';

const days = (d) => (d == null ? 'never sold' : `${d} days no sale`);
const money = (v) => `₹${Math.round(Number(v) || 0).toLocaleString('en-IN')}`;

function SisterStockDialog({ ask, onClose }) {
  const { info, message } = ask;
  const [reason, setReason] = useState('');
  const [note, setNote] = useState('');
  const packs = info.stores.reduce((s, x) => s + (x.free_packs || 0), 0);
  const needNote = reason === 'OTHER' && note.trim().length < 4;
  return (
    <div className="modal-overlay" onClick={() => onClose(null)}>
      <div className="swa-dialog swa-dialog-wide" role="dialog" aria-modal="true" aria-labelledby="ss-title" onClick={(e) => e.stopPropagation()}>
        <h3 id="ss-title">Unsold at another store — transfer first</h3>
        <p className="muted-copy" style={{ margin: 0 }}>{message}</p>
        <table className="ss-table">
          <thead><tr><th>Store</th><th>Status</th><th className="r">Spare packs</th><th className="r">Value</th><th>Nearest expiry</th></tr></thead>
          <tbody>
            {info.stores.map((s) => (
              <tr key={s.store_id}>
                <td>{s.store_code}</td>
                <td>{s.class_label} · {days(s.days_since_sale)}</td>
                <td className="r">{s.free_packs}</td>
                <td className="r">{money(s.value)}</td>
                <td>{s.earliest_expiry ? String(s.earliest_expiry).slice(0, 10) : '–'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="action-row">
          <button type="button" className="primary-button" autoFocus onClick={() => onClose({ kind: 'transfer' })}>
            Transfer {Math.min(packs, info.order_packs)} pack{Math.min(packs, info.order_packs) === 1 ? '' : 's'} from {info.stores.map((s) => s.store_code).join(' / ')}
          </button>
        </div>
        <fieldset className="ss-override">
          <legend>Or order from the supplier — reason needed</legend>
          <select value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Reason">
            <option value="">Pick a reason…</option>
            {info.reasons.map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
          </select>
          <input type="text" value={note} maxLength={300} placeholder={reason === 'OTHER' ? 'Write the reason' : 'Note (optional)'} onChange={(e) => setNote(e.target.value)} />
          <div className="action-row">
            <button type="button" className="secondary-button" onClick={() => onClose(null)}>Cancel</button>
            <button type="button" className="secondary-button" disabled={!reason || needNote}
              onClick={() => onClose({ kind: 'override', reason, note: note.trim() })}>
              Order from supplier
            </button>
          </div>
        </fieldset>
      </div>
    </div>
  );
}

// run(assign, { store, productCode }): assign(override) does the supplier
// assign (override = {} the first time). Returns the assign result, or
// { transferred: [...] } / { cancelled: true } when the PM chose otherwise.
export function useSisterStockGuard() {
  const [ask, setAsk] = useState(null);
  const run = useCallback(async (assign, { store, productCode }) => {
    try {
      return await assign({});
    } catch (e) {
      const d = e?.data?.detail;
      if (e?.status !== 409 || d?.code !== 'SISTER_STOCK') throw e;
      const choice = await new Promise((resolve) => setAsk({ info: d.info, message: d.message, resolve }));
      if (!choice) return { cancelled: true };
      if (choice.kind === 'transfer') {
        const r = await legacySisterTransfer(store, productCode);
        return { transferred: r?.transfers || [] };
      }
      return assign({ override_reason: choice.reason, override_note: choice.note });
    }
  }, []);
  const dialog = ask ? (
    <SisterStockDialog ask={ask} onClose={(choice) => { ask.resolve(choice); setAsk(null); }} />
  ) : null;
  return { run, dialog };
}

// Banner text for a transfer made from the dialog.
export function transferBanner(name, transfers) {
  if (!transfers.length) return `${name}: the sister store has nothing left to give — assign again.`;
  const packs = transfers.reduce((s, t) => s + t.packs, 0);
  const left = transfers[transfers.length - 1].order_qty_left;
  return `${name}: transfer requested — ${packs} pack${packs === 1 ? '' : 's'} from ${transfers.map((t) => t.from_store_code).join(', ')}`
    + (left > 0 ? `; ${left} left on the order for a supplier.` : '; nothing left to order.');
}
