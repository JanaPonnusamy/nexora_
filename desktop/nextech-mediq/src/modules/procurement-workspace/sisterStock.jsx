// Sister-store stock control (owner 2026-12-20): assigning a line to a
// supplier while another store holds the product unsold comes back 409
// (detail.code SISTER_STOCK). The PM then either moves the qty to a transfer
// request from that store, or orders from the supplier with a reason (kept for
// the super admin report). Backend: legacy_order/sister_stock_guard.py.
import { useCallback, useEffect, useRef, useState } from 'react';
import { legacySisterStockApply, legacySisterStockRun, legacySisterTransfer } from '../../services/legacyOrderService.js';

// created_by of the transfers the control makes by itself.
export const AUTO_TRANSFER_BY = 'sister-stock-control';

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

// The automatic pass on the store's current order. Opening an order starts it
// once (orders made on another HO or before the control existed); the HO
// that generated the order may already have run it. Polls while it runs and
// calls onDone(run) when a pass this screen watched finishes.
export function useSisterStockRun(store, onDone) {
  const [run, setRun] = useState(null);
  const [tick, setTick] = useState(0);
  const forceRef = useRef(false);
  const doneRef = useRef(onDone);
  doneRef.current = onDone;
  useEffect(() => {
    if (!store) { setRun(null); return undefined; }
    let live = true;
    let timer = null;
    const watch = (r, watched) => {
      if (!live) return;
      setRun(r);
      if (r?.status === 'RUNNING') timer = setTimeout(() => legacySisterStockRun(store).then((x) => watch(x, true)).catch(() => {}), 5000);
      else if (watched && r?.status === 'DONE') doneRef.current?.(r);
    };
    const force = forceRef.current;
    forceRef.current = false;
    legacySisterStockApply(store, !force)
      .then((r) => watch(r, r?.status === 'RUNNING'))
      // Not a PM of this store: only show what the last pass did.
      .catch(() => legacySisterStockRun(store).then((r) => watch(r, false)).catch(() => {}));
    return () => { live = false; clearTimeout(timer); };
  }, [store, tick]);
  const rerun = useCallback(() => { forceRef.current = true; setTick((t) => t + 1); }, []);
  return { run, rerun };
}

const hhmm = (v) => {
  if (!v) return '';
  const d = new Date(String(v).endsWith('Z') ? v : `${v}Z`);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
};

// Toolbar chip: what the automatic pass did on this order; click = check again.
export function SisterStockChip({ run, onRerun, onOpen }) {
  if (!run || run.enabled === false) return null;
  const rule = `no sale ${run.guard_days ?? 60}+ days at another store, spare stock worth Rs ${run.min_value ?? 200}+`;
  let text = '🤖 Sister stock: not checked';
  let title = `Lines another store holds unsold (${rule}) move to store transfers automatically. Click to check this order now.`;
  let cls = '';
  if (run.status === 'RUNNING') {
    text = '🤖 Sister stock: checking…';
    title = `Checking every open line against the other stores (${rule}) — about a minute.`;
    cls = ' is-busy';
  } else if (run.status === 'DONE' && run.lines) {
    text = `🤖 ${run.lines} line${run.lines === 1 ? '' : 's'} → transfer`;
    title = `Automatic at ${hhmm(run.finished_at)}${run.auto ? ' (order run)' : ` (${run.started_by || 'screen'})`}: ${run.lines} line${run.lines === 1 ? '' : 's'} `
      + `(${run.packs} packs) moved to store transfers — ${rule}. Open ⇄ Transfers for the list. Click to check again.`;
    cls = ' is-moved';
  } else if (run.status === 'DONE') {
    text = '🤖 Sister stock ✓';
    title = `Checked at ${hhmm(run.finished_at)}: no open line is lying unsold at another store (${rule}). Click to check again.`;
  } else if (run.status === 'FAILED') {
    text = '🤖 Sister stock: failed';
    title = `${run.error || 'The check failed.'} Click to try again.`;
    cls = ' is-bad';
  }
  return (
    <button type="button" className={`ow-btn ow-btn-sm pw-ss-chip${cls}`} title={title} disabled={run.status === 'RUNNING'}
      onClick={() => (run.status === 'DONE' && run.lines && onOpen ? onOpen() : onRerun())}
      onContextMenu={(e) => { e.preventDefault(); onRerun(); }}>
      {text}
    </button>
  );
}
