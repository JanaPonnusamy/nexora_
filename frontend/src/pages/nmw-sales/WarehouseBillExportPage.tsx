import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { PageHeader } from '../../components/common/PageHeader'
import { EmptyState } from '../../components/common/EmptyState'
import { ErrorState } from '../../components/common/ErrorState'
import { tenantService } from '../../services/tenantService'
import { storeService } from '../../services/storeService'
import { nmwSalesReportService } from '../../services/nmwSalesReportService'
import type { Tenant } from '../../types/tenant'
import type { TenantStore } from '../../types/store'
import type {
  NmwPurchaseEntry,
  NmwSalesBill,
  NmwSalesBillItem,
  NmwSalesBillSummary,
  PurchaseStatusFilter,
} from '../../types/nmwSalesReport'
import { FilterBar } from '../../design-system/components/FilterBar'
import { exportNmwBillCsv, exportNmwBillExcel, purchaseStatusLabel } from './exportNmwBill'
import { useAuth } from '../../hooks/useAuth'
import { isSuperAdmin } from '../label-export/labelExportAccess'
import '../reports.css'

type StatusFilter = 'all' | 'to_check' | 'pending' | 'mistake' | 'approved'

// Godown marks per bill: { mistake, note, lines: { [lineIndex]: true } }
type CheckMark = { mistake?: boolean; note?: string; lines?: Record<number, boolean> }

function stamp(value: string | null | undefined): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return String(value)
  return d.toLocaleString('en-GB', { day: '2-digit', month: '2-digit', hour: 'numeric', minute: '2-digit', hourCycle: 'h12' })
}

// Dispatched column: the godown's check.
function DispatchCell({ bill }: { bill: NmwSalesBill }) {
  if (bill.is_cancelled) return <span className="text-muted small">Cancelled</span>
  if (bill.status === 'approved') {
    const who = bill.checked_by || bill.approved_by
    return <span className="badge text-bg-success">✓ {stamp(bill.checked_at || bill.approved_at)}{who ? ` · ${who}` : ''}</span>
  }
  if (bill.status === 'mistake') {
    return <span className="badge text-bg-danger" title={bill.mistake_note ?? ''}>⚠ Mistake{bill.mistake_note ? `: ${bill.mistake_note}` : ''}</span>
  }
  return <span className="badge text-bg-warning">Waiting godown check</span>
}

// Received column: the store's answer to the dispatch notice.
function ReceivedCell({ bill }: { bill: NmwSalesBill }) {
  if (bill.status !== 'approved') return <span className="text-muted small">—</span>
  if (bill.store_reply === 'ok') {
    return <span className="badge text-bg-success" title={bill.store_reply_note ?? ''}>✓ OK {stamp(bill.store_reply_at)}{bill.store_reply_by ? ` · ${bill.store_reply_by}` : ''}</span>
  }
  if (bill.store_reply === 'shortage') {
    return bill.corrected_at
      ? <span className="badge text-bg-success" title={bill.store_reply_note ?? ''}>✓ Short, bill corrected {stamp(bill.corrected_at)}</span>
      : <span className="badge text-bg-danger" title={bill.store_reply_note ?? ''}>Short: {bill.store_reply_note || 'reported'} · waiting bill change</span>
  }
  if (!bill.notice_id) return <span className="text-muted small">—</span>
  if (bill.notice_status === 'FAILED') return <span className="badge text-bg-danger" title={bill.notice_error ?? ''}>WhatsApp not sent ({bill.notice_ref})</span>
  if (bill.notice_status === 'SENT') return <span className="badge text-bg-warning" title={`Sent to ${bill.notice_sent_to ?? ''}`}>Waiting store reply ({bill.notice_ref})</span>
  return <span className="badge text-bg-secondary">Sending {bill.notice_ref}…</span>
}

function downloadBlockedReason(bill: NmwSalesBill): string {
  if (bill.can_download) return ''
  if (bill.status !== 'approved') return 'Download opens after the godown dispatches this bill and the store replies.'
  if (bill.store_reply === 'shortage') return 'Store reported a shortage: download opens once NMW modifies the bill.'
  return 'Download opens after the store replies OK on WhatsApp.'
}

type PurchaseEntryState =
  | { kind: 'loading' }
  | { kind: 'loaded'; data: NmwPurchaseEntry }
  | { kind: 'error' }

const PURCHASE_BADGE_CLASS: Record<string, string> = {
  completed: 'text-bg-success',
  pending: 'text-bg-warning',
  not_found: 'text-bg-danger',
  error: 'text-bg-secondary',
}

function purchaseBadge(status: string) {
  return (
    <span className={`badge ${PURCHASE_BADGE_CLASS[status] ?? 'text-bg-secondary'}`}>
      {purchaseStatusLabel(status as never) || 'Unknown'}
    </span>
  )
}

function billKey(bill: NmwSalesBill): string {
  return `${bill.bill_date ?? ''}|${bill.bill_no ?? ''}`
}

function money(value: number | null | undefined): string {
  const n = Number(value)
  return Number.isFinite(n) ? n.toFixed(2) : '-'
}

function defaultDateRange() {
  const fmt = (offsetDays: number) => {
    const d = new Date()
    d.setDate(d.getDate() - offsetDays)
    return d.toISOString().slice(0, 10)
  }
  return { dateFrom: fmt(2), dateTo: fmt(1) }
}

// Local calendar date (toISOString is UTC: before 05:30 IST it is still yesterday).
function tomorrowLocal() {
  const d = new Date()
  d.setDate(d.getDate() + 1)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

export default function WarehouseBillExportPage() {
  const { user } = useAuth()
  const [tenants, setTenants] = useState<Tenant[]>([])
  const [tenantId, setTenantId] = useState('')
  const [stores, setStores] = useState<TenantStore[]>([])
  const [storeId, setStoreId] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  const [purchaseStatusFilter, setPurchaseStatusFilter] = useState<PurchaseStatusFilter>('all')
  const [dateFrom, setDateFrom] = useState(() => defaultDateRange().dateFrom)
  const [dateTo, setDateTo] = useState(() => defaultDateRange().dateTo)

  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [purchaseStatusError, setPurchaseStatusError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [bills, setBills] = useState<NmwSalesBill[]>([])
  const [canApprove, setCanApprove] = useState(false)
  const [canCheck, setCanCheck] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [scope, setScope] = useState<'store' | 'all'>('store')
  const [checks, setChecks] = useState<Record<string, CheckMark>>({})
  const [syncing, setSyncing] = useState<Record<string, boolean>>({})

  const [selected, setSelected] = useState<Set<string>>(new Set())
  // Bulk "Received OK": bills the store has been told about but not yet answered.
  const [recvSel, setRecvSel] = useState<Set<string>>(new Set())
  const [recvConfirm, setRecvConfirm] = useState(false)
  const [recvTyped, setRecvTyped] = useState('')
  const [expanded, setExpanded] = useState<string | null>(null)
  const [items, setItems] = useState<Record<string, NmwSalesBillItem[]>>({})
  const [summaries, setSummaries] = useState<Record<string, NmwSalesBillSummary | null>>({})
  const [purchaseEntries, setPurchaseEntries] = useState<Record<string, PurchaseEntryState>>({})
  const [showCustCodes, setShowCustCodes] = useState(false)
  // "Update checked – with issue": ticked bills held back with one note.
  const [issueOpen, setIssueOpen] = useState(false)
  const [issueNote, setIssueNote] = useState('')
  const [downloading, setDownloading] = useState<string | null>(null)

  useEffect(() => {
    tenantService
      .list()
      .then((list) => {
        const active = list.filter((t) => t.is_active)
        setTenants(active)
        if (active.length) setTenantId((cur) => cur || active[0].tenant_id)
      })
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load tenants'))
  }, [])

  useEffect(() => {
    if (!tenantId) return
    storeService
      .getActiveByTenant(tenantId)
      .then((list) => setStores(list))
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load stores'))
  }, [tenantId])

  // The destination-store filter must be settable before the first Load: until
  // the server answers with its scope, offer it to super admin and NMW
  // (godown checker) logins; after a Load the server's scope decides.
  const canPickStore = loaded
    ? scope === 'all'
    : isSuperAdmin(user) || user?.storeCode?.trim().toUpperCase() === 'NMW'

  const load = useCallback(async () => {
    if (!tenantId) return
    setLoading(true)
    setError(null)
    setPurchaseStatusError(null)
    setNotice(null)
    setSelected(new Set())
    setRecvSel(new Set())
    setRecvConfirm(false)
    setRecvTyped('')
    setExpanded(null)
    try {
      const result = await nmwSalesReportService.listBills(tenantId, {
        storeId: storeId || undefined,
        status,
        dateFrom: dateFrom || undefined,
        dateTo: dateTo || undefined,
        purchaseStatus: purchaseStatusFilter,
      })
      setBills(result.bills)
      setCanApprove(result.can_approve)
      setCanCheck(Boolean(result.can_check))
      setChecks({})
      setLoaded(true)
      setScope(result.scope)
      setPurchaseStatusError(result.purchase_status_error ?? null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bills')
      setBills([])
    } finally {
      setLoading(false)
    }
  }, [tenantId, storeId, status, purchaseStatusFilter, dateFrom, dateTo])

  async function toggleExpand(bill: NmwSalesBill) {
    const key = billKey(bill)
    if (expanded === key) {
      setExpanded(null)
      return
    }
    setExpanded(key)
    if (!items[key] && bill.bill_no && bill.bill_date) {
      try {
        const result = await nmwSalesReportService.billItems(tenantId, bill.bill_no, bill.bill_date)
        setItems((prev) => ({ ...prev, [key]: result.items }))
        setSummaries((prev) => ({ ...prev, [key]: result.summary }))
        setSyncing((prev) => ({ ...prev, [key]: Boolean(result.syncing) }))
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load bill items')
      }
    }
    if (!purchaseEntries[key] && bill.bill_no && bill.bill_date) {
      setPurchaseEntries((prev) => ({ ...prev, [key]: { kind: 'loading' } }))
      try {
        const data = await nmwSalesReportService.purchaseEntry(tenantId, bill.bill_no, bill.bill_date)
        setPurchaseEntries((prev) => ({ ...prev, [key]: { kind: 'loaded', data } }))
        // The list's status was read when it loaded; a GRN entered (or synced)
        // since then shows here first -- carry it onto the row.
        if (data.purchase_status) {
          setBills((prev) => prev.map((b) => (billKey(b) === key && b.purchase_status !== data.purchase_status
            ? { ...b, purchase_status: data.purchase_status, purchase_entry_no: data.purchase_status === 'completed' ? data.entry_no ?? null : null }
            : b)))
        }
      } catch {
        // A failed lookup is a distinct state from "not found" -- the bill row
        // itself still shows whatever purchase_status the batched list query
        // returned (never overwritten here), this only affects the detail panel.
        setPurchaseEntries((prev) => ({ ...prev, [key]: { kind: 'error' } }))
      }
    }
  }

  function toggleSelect(bill: NmwSalesBill) {
    const key = billKey(bill)
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const pendingBills = useMemo(() => bills.filter((b) => b.status !== 'approved' && !b.is_cancelled), [bills])
  const allPendingSelected = pendingBills.length > 0 && pendingBills.every((b) => selected.has(billKey(b)))

  function toggleSelectAll() {
    if (allPendingSelected) {
      setSelected(new Set())
    } else {
      setSelected(new Set(pendingBills.map(billKey)))
    }
  }

  const awaitingBills = useMemo(
    () => bills.filter((b) => b.status === 'approved' && !b.is_cancelled && b.notice_id && !b.store_reply && b.bill_no && b.bill_date),
    [bills],
  )
  const recvBills = useMemo(() => awaitingBills.filter((b) => recvSel.has(billKey(b))), [awaitingBills, recvSel])
  const recvTotal = recvBills.reduce((sum, b) => sum + (Number(b.bill_amount) || 0), 0)
  const allAwaitingSelected = awaitingBills.length > 0 && recvBills.length === awaitingBills.length

  function toggleRecv(bill: NmwSalesBill) {
    const key = billKey(bill)
    setRecvConfirm(false)
    setRecvTyped('')
    setRecvSel((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  function toggleRecvAll() {
    setRecvConfirm(false)
    setRecvTyped('')
    setRecvSel(allAwaitingSelected ? new Set() : new Set(awaitingBills.map(billKey)))
  }

  // One reply per dispatch notice; the typed total must match so a wrong
  // selection cannot be confirmed by habit.
  async function receiveSelected() {
    if (recvBills.length === 0 || Number(recvTyped) !== Number(recvTotal.toFixed(2))) return
    setLoading(true)
    setError(null)
    try {
      const byNotice = new Map<number, NmwSalesBill[]>()
      for (const b of recvBills) byNotice.set(b.notice_id as number, [...(byNotice.get(b.notice_id as number) ?? []), b])
      for (const [noticeId, group] of byNotice) {
        await nmwSalesReportService.storeReply(
          tenantId,
          noticeId,
          group.map((b) => ({ bill_date: b.bill_date as string, bill_no: b.bill_no as string, kind: 'ok' as const, note: '' })),
        )
      }
      const count = recvBills.length
      const total = recvTotal
      await load()
      setNotice(`${count} bill(s) received OK, total ${money(total)}.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Bulk receive failed')
      await load()
    } finally {
      setLoading(false)
    }
  }

  // Opens on tomorrow, so "Approve all before" covers every bill up to today.
  const [bulkCutoff, setBulkCutoff] = useState(tomorrowLocal)

  async function approveBefore() {
    if (!bulkCutoff) return
    setLoading(true)
    setError(null)
    try {
      const result = await nmwSalesReportService.approveBefore(tenantId, bulkCutoff)
      setNotice(`Approved ${result.approved} bill(s) dated before ${result.cutoff}.`)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Bulk approval failed')
    } finally {
      setLoading(false)
    }
  }

  function patchCheck(bill: NmwSalesBill, patch: CheckMark) {
    const key = billKey(bill)
    setChecks((prev) => ({ ...prev, [key]: { ...(prev[key] ?? {}), ...patch } }))
    // Marking a bill counts as checking it.
    setSelected((prev) => new Set(prev).add(key))
  }

  // Distribute: every selected bill without a mistake is dispatched (approved +
  // the store's WhatsApp group told); marked bills stay back. With withIssue,
  // every selected bill is held back with that note ("Update checked – with issue").
  async function updateChecked(withIssue?: string) {
    const chosen = pendingBills.filter((b) => selected.has(billKey(b)) && b.bill_no && b.bill_date)
    if (!chosen.length) return
    const payload = chosen.map((b) => {
      const key = billKey(b)
      const c = checks[key] ?? {}
      const rows = items[key] ?? []
      const lines = Object.keys(c.lines ?? {})
        .filter((i) => c.lines?.[Number(i)])
        .map((i) => {
          const r = rows[Number(i)]
          return { product_code: r?.product_code ?? null, product_name: r?.product_name ?? null, batch_no: r?.batch_no ?? null, qty: r?.qty ?? 0 }
        })
      const held = withIssue !== undefined
      return {
        bill_date: b.bill_date as string,
        bill_no: b.bill_no as string,
        mistake: held || Boolean(c.mistake) || lines.length > 0,
        note: held ? [c.note, withIssue].filter(Boolean).join(' · ') : c.note ?? '',
        lines,
      }
    })
    setLoading(true)
    setError(null)
    try {
      const res = await nmwSalesReportService.checkBills(tenantId, payload)
      setIssueOpen(false)
      setIssueNote('')
      const sent = res.notices.map((n) => `${n.store_code} ${n.ref_code}${n.status === 'FAILED' ? ' (no WhatsApp group linked)' : ''}`).join(', ')
      await load()
      setNotice(
        `${res.approved} bill(s) dispatched${sent ? ` · WhatsApp to ${sent} (sent from the godown's Stock Client)` : ''}` +
          `${res.mistakes ? ` · ${res.mistakes} held back with a mistake` : ''}.`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Update failed')
    } finally {
      setLoading(false)
    }
  }

  // Lines + purchase entry of one bill (fetched once, then cached) -- the same
  // data the Items panel's XLSX export uses.
  async function billExportData(bill: NmwSalesBill) {
    const key = billKey(bill)
    let rows = items[key]
    if (!rows) {
      const result = await nmwSalesReportService.billItems(tenantId, bill.bill_no as string, bill.bill_date as string)
      rows = result.items
      setItems((prev) => ({ ...prev, [key]: result.items }))
      setSummaries((prev) => ({ ...prev, [key]: result.summary }))
    }
    const known = purchaseEntries[key]
    let purchaseEntry = known?.kind === 'loaded' ? known.data : null
    let purchaseEntryFailed = known?.kind === 'error'
    if (!known || known.kind === 'loading') {
      try {
        const data = await nmwSalesReportService.purchaseEntry(tenantId, bill.bill_no as string, bill.bill_date as string)
        purchaseEntry = data
        setPurchaseEntries((prev) => ({ ...prev, [key]: { kind: 'loaded', data } }))
      } catch {
        purchaseEntryFailed = true
        setPurchaseEntries((prev) => ({ ...prev, [key]: { kind: 'error' } }))
      }
    }
    return { bill, items: rows, purchaseEntry, purchaseEntryFailed }
  }

  const downloadableBills = useMemo(
    () => bills.filter((b) => !b.is_cancelled && b.bill_no && b.bill_date && !downloadBlockedReason(b)),
    [bills],
  )

  // Each unlocked bill as its own Excel file (same file as the Items panel's XLSX).
  async function downloadBills(target: NmwSalesBill[]) {
    const ok = target.filter((b) => !b.is_cancelled && b.bill_no && b.bill_date && !downloadBlockedReason(b))
    if (!ok.length) return
    setError(null)
    try {
      for (const [i, b] of ok.entries()) {
        setDownloading(`${i + 1}/${ok.length}`)
        await exportNmwBillExcel(await billExportData(b), `NMW_${b.bill_no}`)
        // A pause between files so the browser doesn't drop rapid downloads.
        if (i < ok.length - 1) await new Promise((r) => setTimeout(r, 400))
      }
      if (ok.length > 1) setNotice(`${ok.length} bill(s) downloaded as Excel.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Download failed')
    } finally {
      setDownloading(null)
    }
  }

  async function storeReply(bill: NmwSalesBill, kind: 'ok' | 'shortage', note: string) {
    if (!bill.notice_id || !bill.bill_no || !bill.bill_date) return
    setLoading(true)
    setError(null)
    try {
      await nmwSalesReportService.storeReply(tenantId, bill.notice_id, [{ bill_date: bill.bill_date, bill_no: bill.bill_no, kind, note }])
      await load()
      setNotice(`${bill.bill_no}: ${kind === 'ok' ? 'received OK' : 'shortage reported'}.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reply failed')
    } finally {
      setLoading(false)
    }
  }

  async function markCorrected(bill: NmwSalesBill) {
    if (!bill.bill_no || !bill.bill_date) return
    try {
      await nmwSalesReportService.markCorrected(tenantId, bill.bill_no, bill.bill_date)
      await load()
      setNotice(`${bill.bill_no}: shortage settled, download opened.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Update failed')
    }
  }

  async function resendNotice(bill: NmwSalesBill) {
    if (!bill.notice_id) return
    try {
      const row = await nmwSalesReportService.resendNotice(bill.notice_id)
      await load()
      setNotice(row.status === 'FAILED' ? `${bill.notice_ref}: ${row.last_error}` : `${bill.notice_ref} queued again.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Resend failed')
    }
  }

  async function approve(target: NmwSalesBill[]) {
    const keys = target.filter((b) => b.bill_no && b.bill_date)
    if (!keys.length) return
    setLoading(true)
    setError(null)
    try {
      const result = await nmwSalesReportService.approve(
        tenantId,
        keys.map((b) => ({ bill_date: b.bill_date as string, bill_no: b.bill_no as string })),
      )
      setNotice(`Approved ${result.approved} bill(s).`)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="container-fluid px-0 rpt">
      <PageHeader
        title="Warehouse Bill Export (Bill-wise)"
        breadcrumb={['Operations', 'Inventory', 'Warehouse Bill Export']}
        description="NMW bills routed to each store. The godown checks each bill and dispatches it (bills with a mistake stay back); the store is told on WhatsApp and replies OK or shortage. The Excel download opens after an OK, or once a short bill is modified."
      />

      <FilterBar compact className="rpt-bar" ariaLabel="Warehouse bill filters">
        <label className="rpt-field"><span>Tenant</span>
          <select className="form-select form-select-sm" value={tenantId} onChange={(e) => setTenantId(e.target.value)}>
            {tenants.length === 0 && <option value="">Loading...</option>}
            {tenants.map((t) => (
              <option key={t.tenant_id} value={t.tenant_id}>
                {t.tenant_name}
              </option>
            ))}
          </select>
        </label>

        {canPickStore && (
          <label className="rpt-field"><span>Destination store</span>
            <select className="form-select form-select-sm" value={storeId} onChange={(e) => setStoreId(e.target.value)}>
              <option value="">All stores</option>
              {stores.map((s) => (
                <option key={s.store_id} value={s.store_id}>
                  {s.store_code} — {s.store_name}
                </option>
              ))}
            </select>
          </label>
        )}

        <label className="rpt-field"><span>Status</span>
          <select className="form-select form-select-sm" value={status} onChange={(e) => setStatus(e.target.value as StatusFilter)}>
            <option value="all">All</option>
            <option value="to_check">To check (godown)</option>
            <option value="pending">Waiting check</option>
            <option value="mistake">Mistake</option>
            <option value="approved">Dispatched</option>
          </select>
        </label>

        <label className="rpt-field"><span>Purchase entry</span>
          <select
            className="form-select form-select-sm"
            value={purchaseStatusFilter}
            onChange={(e) => setPurchaseStatusFilter(e.target.value as PurchaseStatusFilter)}
          >
            <option value="all">All</option>
            <option value="completed">Completed</option>
            <option value="pending">Pending</option>
            <option value="not_found">Not Found</option>
          </select>
        </label>

        <label className="rpt-field"><span>From</span>
          <input type="date" className="form-control form-control-sm" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </label>

        <label className="rpt-field"><span>To</span>
          <input type="date" className="form-control form-control-sm" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
        </label>

        <button className="btn btn-primary btn-sm rpt-load" disabled={!tenantId || loading} onClick={() => void load()}>
          <i className="bi bi-eye me-1" />
          {loading ? 'Loading…' : 'Load'}
        </button>

        {canCheck && (
          <>
            <button
              className="btn btn-success btn-sm"
              disabled={loading || selected.size === 0}
              title="Dispatch the ticked bills and tell each store's WhatsApp group; bills marked with a mistake in Items stay back"
              onClick={() => void updateChecked()}
            >
              <i className="bi bi-truck me-1" />
              Distribute ({selected.size})
            </button>
            <button
              className="btn btn-outline-danger btn-sm"
              disabled={loading || selected.size === 0}
              title="Hold the ticked bills back with an issue note; they are not dispatched"
              onClick={() => setIssueOpen((v) => !v)}
            >
              <i className="bi bi-exclamation-triangle me-1" />
              Update checked – with issue ({selected.size})
            </button>
          </>
        )}
        <button
          className="btn btn-outline-success btn-sm"
          disabled={loading || recvBills.length === 0}
          title={awaitingBills.length > 0
            ? 'Tick bills in the Received column, then confirm their bill numbers and amounts'
            : 'No dispatched bill is waiting for the store to confirm'}
          onClick={() => { setRecvConfirm(true); setRecvTyped('') }}
        >
          <i className="bi bi-check2-all me-1" />
          Received ({recvBills.length})
        </button>
        <button
          className="btn btn-outline-secondary btn-sm"
          disabled={Boolean(downloading) || downloadableBills.length === 0}
          title={downloadableBills.length > 0
            ? 'Download every unlocked bill, each as its own Excel file'
            : 'No bill is unlocked yet: a download opens after the store replies OK'}
          onClick={() => void downloadBills(downloadableBills)}
        >
          <i className="bi bi-file-earmark-excel me-1" />
          {downloading ? `Downloading ${downloading}…` : `Download all (${downloadableBills.length})`}
        </button>
        {canApprove && (
          <>
            <button className="btn btn-outline-secondary btn-sm" onClick={() => setShowCustCodes((v) => !v)}>
              <i className="bi bi-upc-scan me-1" />
              Store customer codes
            </button>
            <div className="input-group input-group-sm" style={{ width: 'auto' }}>
              <span className="input-group-text">Approve all before</span>
              <input type="date" className="form-control" style={{ maxWidth: '10rem' }} value={bulkCutoff} onChange={(e) => setBulkCutoff(e.target.value)} />
              <button className="btn btn-warning" disabled={loading || !bulkCutoff} onClick={() => void approveBefore()}>
                Approve
              </button>
            </div>
          </>
        )}
      </FilterBar>

      {loaded && scope === 'store' && (
        <div className="rpt-dirty mb-2">
          <i className="bi bi-info-circle" />
          You are viewing only your own store's approved bills.
        </div>
      )}
      {issueOpen && canCheck && (
        <div className="alert alert-warning py-2 small mb-2 d-flex flex-wrap gap-2 align-items-center">
          <span><strong>{selected.size}</strong> ticked bill(s) will be held back with this issue (not dispatched):</span>
          <input
            className="form-control form-control-sm"
            style={{ maxWidth: '28rem' }}
            placeholder="What is wrong? e.g. short 2 strips, wrong batch"
            value={issueNote}
            onChange={(e) => setIssueNote(e.target.value)}
            autoFocus
          />
          <button className="btn btn-danger btn-sm" disabled={loading || !issueNote.trim() || selected.size === 0} onClick={() => void updateChecked(issueNote.trim())}>
            Hold back with issue
          </button>
          <button className="btn btn-outline-secondary btn-sm" onClick={() => setIssueOpen(false)}>Cancel</button>
        </div>
      )}
      {notice && <div className="alert alert-success py-2 small mb-2">{notice}</div>}
      {purchaseStatusError && (
        <div className="alert alert-warning py-2 small mb-2">
          {purchaseStatusError} Sales bill data below is unaffected; the Purchase Entry column may be unavailable until this is retried.
        </div>
      )}

      {showCustCodes && canApprove && <StoreCustCodePanel tenantId={tenantId} onDone={() => void load()} />}

      {error ? (
        <ErrorState description={error} onRetry={() => void load()} />
      ) : loading && bills.length === 0 ? (
        <EmptyState icon="bi-hourglass-split" title="Loading…" description="Fetching warehouse despatch bills." />
      ) : bills.length === 0 ? (
        <EmptyState icon="bi-inbox" title="No bills to show" description="Adjust the filters above and press Load." />
      ) : (
        <>
        {recvConfirm && recvBills.length > 0 && (
          <div className="border rounded p-2 mb-2">
            <strong className="small">Confirm stock received — check every bill number and amount</strong>
            <table className="rpt-table mt-2">
              <thead><tr><th className="rpt-left">Bill No</th><th className="rpt-left">Store</th><th className="rpt-right">Amount</th></tr></thead>
              <tbody>
                {recvBills.map((b) => (
                  <tr key={billKey(b)}>
                    <td className="rpt-left">{b.bill_no}</td>
                    <td className="rpt-left">{b.dest_store_code} — {b.dest_store_name}</td>
                    <td className="rpt-right">{money(b.bill_amount)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot><tr><th className="rpt-left" colSpan={2}>Total ({recvBills.length} bills)</th><th className="rpt-right">{money(recvTotal)}</th></tr></tfoot>
            </table>
            <div className="d-flex align-items-center gap-2 mt-2">
              <input
                className="form-control form-control-sm"
                style={{ width: '12rem' }}
                inputMode="decimal"
                placeholder="Type the total to confirm"
                value={recvTyped}
                onChange={(e) => setRecvTyped(e.target.value)}
              />
              <button
                className="btn btn-success btn-sm"
                disabled={loading || Number(recvTyped) !== Number(recvTotal.toFixed(2)) || recvTyped.trim() === ''}
                onClick={() => void receiveSelected()}
              >
                ✓ Received OK — no mistake
              </button>
              <button className="btn btn-outline-secondary btn-sm" onClick={() => setRecvConfirm(false)}>Cancel</button>
            </div>
          </div>
        )}
        <div className="rpt-tablewrap">
          <table className="rpt-table">
            <thead>
              <tr>
                {(canApprove || canCheck) && (
                  <th style={{ width: '2rem' }}>
                    <input
                      type="checkbox"
                      className="form-check-input"
                      checked={allPendingSelected}
                      onChange={toggleSelectAll}
                      disabled={pendingBills.length === 0}
                      aria-label="Select all pending bills"
                    />
                  </th>
                )}
                <th className="rpt-left">Bill No</th>
                <th className="rpt-left">Type</th>
                <th className="rpt-left">Destination Store</th>
                <th className="rpt-right">Amount</th>
                <th className="rpt-left" title="NMW bill date">Billed</th>
                <th className="rpt-left" title="Godown checked and dispatched">Dispatched</th>
                <th className="rpt-left" title="Store's reply to the dispatch notice">
                  {awaitingBills.length > 0 && (
                    <input
                      type="checkbox"
                      className="form-check-input me-1"
                      checked={allAwaitingSelected}
                      onChange={toggleRecvAll}
                      aria-label="Select all bills awaiting store reply"
                    />
                  )}
                  Received
                </th>
                <th className="rpt-left">Purchase Entry</th>
                <th className="rpt-left" />
              </tr>
            </thead>
            <tbody>
              {bills.map((bill) => {
                const key = billKey(bill)
                const isApproved = bill.status === 'approved'
                return (
                  <Fragment key={key}>
                    <tr className={bill.is_cancelled ? 'expiry-cut-row' : undefined}>
                      {(canApprove || canCheck) && (
                        <td>
                          {!isApproved && !bill.is_cancelled && (
                            <input
                              type="checkbox"
                              className="form-check-input"
                              checked={selected.has(key)}
                              onChange={() => toggleSelect(bill)}
                              aria-label={`Select bill ${bill.bill_no}`}
                            />
                          )}
                        </td>
                      )}
                      <td className="rpt-left">
                        {bill.bill_no}
                        {(checks[key]?.mistake || Object.keys(checks[key]?.lines ?? {}).length > 0) && (
                          <span className="text-danger ms-1" title="Marked with a mistake">⚠</span>
                        )}
                      </td>
                      <td className="rpt-left">
                        <span className={`badge ${bill.is_transfer ? 'text-bg-info' : 'text-bg-secondary'}`}>
                          {bill.bill_type}
                        </span>
                      </td>
                      <td className="rpt-left">
                        {bill.dest_store_code} — {bill.dest_store_name}
                      </td>
                      <td className="rpt-right">{money(bill.bill_amount)}</td>
                      <td className="rpt-left">{bill.bill_date}</td>
                      <td className="rpt-left"><DispatchCell bill={bill} /></td>
                      <td className="rpt-left">
                        {awaitingBills.includes(bill) && (
                          <input
                            type="checkbox"
                            className="form-check-input me-1"
                            checked={recvSel.has(key)}
                            onChange={() => toggleRecv(bill)}
                            aria-label={`Mark bill ${bill.bill_no} received`}
                          />
                        )}
                        <ReceivedCell bill={bill} />
                      </td>
                      <td className="rpt-left">
                        {purchaseBadge(bill.purchase_status)}
                        {bill.purchase_status === 'completed' && bill.purchase_entry_no && (
                          <span className="text-muted ms-1 small" title="Store GRN number">
                            GRN {bill.purchase_entry_no}
                          </span>
                        )}
                      </td>
                      <td className="rpt-left text-nowrap">
                        <button className="btn btn-sm btn-outline-secondary me-1" onClick={() => void toggleExpand(bill)}>
                          {expanded === key ? 'Hide' : 'Items'}
                        </button>
                        {!bill.is_cancelled && (
                          <button
                            className="btn btn-sm btn-outline-success me-1"
                            disabled={Boolean(downloadBlockedReason(bill)) || Boolean(downloading)}
                            title={downloadBlockedReason(bill) || 'Download this bill as Excel'}
                            aria-label={`Download bill ${bill.bill_no} as Excel`}
                            onClick={() => void downloadBills([bill])}
                          >
                            <i className={`bi ${downloadBlockedReason(bill) ? 'bi-lock' : 'bi-file-earmark-excel'}`} />
                          </button>
                        )}
                        {canApprove && !canCheck && !isApproved && !bill.is_cancelled && (
                          <button className="btn btn-sm btn-success" onClick={() => void approve([bill])}>
                            Approve
                          </button>
                        )}
                      </td>
                    </tr>
                    {expanded === key && (
                      <tr>
                        <td colSpan={canApprove || canCheck ? 11 : 10} className="p-0">
                          <BillDetailPanel
                            bill={bill}
                            items={items[key]}
                            summary={summaries[key]}
                            purchaseEntry={purchaseEntries[key]}
                            syncing={Boolean(syncing[key])}
                            canCheck={canCheck}
                            canApprove={canApprove}
                            mark={checks[key]}
                            onMark={(patch) => patchCheck(bill, patch)}
                            onReply={(kind, note) => void storeReply(bill, kind, note)}
                            onCorrected={() => void markCorrected(bill)}
                            onResend={() => void resendNotice(bill)}
                          />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        </div>
        </>
      )}
    </div>
  )
}

function BillDetailPanel({
  bill,
  items: rows,
  summary,
  purchaseEntry,
  syncing,
  canCheck,
  canApprove,
  mark,
  onMark,
  onReply,
  onCorrected,
  onResend,
}: {
  bill: NmwSalesBill
  items: NmwSalesBillItem[] | undefined
  summary?: NmwSalesBillSummary | null
  purchaseEntry: PurchaseEntryState | undefined
  syncing: boolean
  canCheck: boolean
  canApprove: boolean
  mark: CheckMark | undefined
  onMark: (patch: CheckMark) => void
  onReply: (kind: 'ok' | 'shortage', note: string) => void
  onCorrected: () => void
  onResend: () => void
}) {
  const purchaseEntryFailed = purchaseEntry?.kind === 'error'
  const purchaseEntryData = purchaseEntry?.kind === 'loaded' ? purchaseEntry.data : null
  const [replyNote, setReplyNote] = useState('')
  const blocked = downloadBlockedReason(bill)
  const checking = canCheck && bill.status !== 'approved' && !bill.is_cancelled
  const answering = bill.status === 'approved' && Boolean(bill.notice_id) && !bill.store_reply && (!canCheck || canApprove)

  function doExport(kind: 'csv' | 'xlsx') {
    if (blocked) return
    const exportData = { bill, items: rows ?? [], purchaseEntry: purchaseEntryData, purchaseEntryFailed }
    const fileName = `NMW_${bill.bill_no ?? 'bill'}`
    if (kind === 'csv') exportNmwBillCsv(exportData, fileName)
    else void exportNmwBillExcel(exportData, fileName)
  }

  return (
    <div className="p-2">
      <div className="d-flex justify-content-between align-items-start flex-wrap gap-3 mb-2">
        <div className="d-flex flex-wrap gap-4">
          <div>
            <div className="small text-muted text-uppercase fw-semibold">Sales Bill</div>
            <div className="small">
              Bill No: <strong>{bill.bill_no}</strong>
            </div>
            <div className="small">Date: {bill.bill_date}</div>
            <div className="small">Store: {bill.dest_store_code}</div>
            <div className="small">Amount: {money(bill.bill_amount)}</div>
            <div className="small">
              Dispatched: <DispatchCell bill={bill} />
            </div>
            <div className="small">
              Received: <ReceivedCell bill={bill} />
            </div>
            {syncing && (
              <div className="small text-warning">This bill was modified at NMW; its new lines are still syncing — reload in a minute.</div>
            )}
          </div>
          <div>
            <div className="small text-muted text-uppercase fw-semibold">Purchase Entry</div>
            {!purchaseEntry || purchaseEntry.kind === 'loading' ? (
              <div className="small text-muted">Checking…</div>
            ) : purchaseEntry.kind === 'error' ? (
              <div className="small text-danger">Unable to check purchase entry right now.</div>
            ) : (
              <>
                <div className="small">
                  Status: {purchaseBadge(purchaseEntry.data.purchase_status)}
                  {purchaseEntry.data.total_products > 0 && (
                    <span className="text-muted ms-2">
                      Received {purchaseEntry.data.matched_products} of {purchaseEntry.data.total_products} item(s)
                    </span>
                  )}
                </div>
                <div className="small">GRN No: {purchaseEntry.data.entry_no ?? '—'}</div>
                <div className="small">Entry Date: {purchaseEntry.data.entry_date ?? '—'}</div>
                {purchaseEntry.data.match_basis === 'bill_number' && (
                  <div className="small text-muted">
                    Matched by bill number{purchaseEntry.data.grn_amount != null && (
                      <> · Bill {money(bill.bill_amount)} vs GRN {money(purchaseEntry.data.grn_amount)}</>
                    )}
                  </div>
                )}
                {purchaseEntry.data.pending_products.length > 0 && (
                  <div className="small mt-1">
                    <span className="text-danger fw-semibold">Not yet entered:</span>
                    <ul className="mb-0 ps-3">
                      {purchaseEntry.data.pending_products.map((p) => (
                        <li key={p.product_code}>
                          {p.product_name} <span className="text-muted">(need {p.required_qty}, got {p.received_qty})</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
        <div className="d-flex gap-2 align-items-start flex-wrap" title={blocked}>
          {blocked && <i className="bi bi-lock text-warning" />}
          <button className="btn btn-sm btn-outline-secondary" disabled={Boolean(blocked)} onClick={() => doExport('csv')} title={blocked || 'Export this bill as CSV'}>
            <i className="bi bi-filetype-csv me-1" />
            CSV
          </button>
          <button className="btn btn-sm btn-outline-secondary" disabled={Boolean(blocked)} onClick={() => doExport('xlsx')} title={blocked || 'Export this bill as XLSX'}>
            <i className="bi bi-file-earmark-excel me-1" />
            XLSX
          </button>
          {canCheck && bill.store_reply === 'shortage' && !bill.corrected_at && (
            <button className="btn btn-sm btn-outline-success" onClick={onCorrected} title="The shortage was settled without changing the bill: open the store's download">
              Shortage settled
            </button>
          )}
          {canApprove && bill.notice_id && bill.notice_status === 'FAILED' && (
            <button className="btn btn-sm btn-outline-warning" onClick={onResend}>Resend WhatsApp</button>
          )}
        </div>
      </div>
      {checking && (
        <div className="d-flex flex-wrap align-items-center gap-2 mb-2 p-2 border rounded bg-warning-subtle">
          <label className="form-check-label fw-semibold d-flex align-items-center gap-1">
            <input type="checkbox" className="form-check-input m-0" checked={Boolean(mark?.mistake)} onChange={(e) => onMark({ mistake: e.target.checked })} />
            Mistake in this bill
          </label>
          <input
            className="form-control form-control-sm"
            style={{ maxWidth: '24rem' }}
            placeholder="What is wrong (optional; tick the wrong lines below)"
            value={mark?.note ?? ''}
            onChange={(e) => onMark({ note: e.target.value })}
          />
          <span className="small text-muted">Tick the checked bills, then Update checked: bills without a mistake are dispatched.</span>
        </div>
      )}
      {answering && (
        <div className="d-flex flex-wrap align-items-center gap-2 mb-2 p-2 border rounded">
          <strong className="small">Stock received?</strong>
          <button className="btn btn-sm btn-success" onClick={() => onReply('ok', '')}>✓ Received OK — no mistake</button>
          <input
            className="form-control form-control-sm"
            style={{ maxWidth: '20rem' }}
            placeholder="Shortage: item and qty short"
            value={replyNote}
            onChange={(e) => setReplyNote(e.target.value)}
          />
          <button className="btn btn-sm btn-outline-danger" disabled={!replyNote.trim()} onClick={() => onReply('shortage', replyNote.trim())}>
            Report shortage
          </button>
        </div>
      )}
      <BillItemsTable
        rows={rows}
        summary={summary}
        marks={checking ? mark?.lines ?? {} : undefined}
        onToggleLine={(i) => {
          const lines = { ...(mark?.lines ?? {}) }
          if (lines[i]) delete lines[i]
          else lines[i] = true
          onMark({ lines })
        }}
      />
    </div>
  )
}

function BillItemsTable({
  rows,
  summary,
  marks,
  onToggleLine,
}: {
  rows: NmwSalesBillItem[] | undefined
  summary?: NmwSalesBillSummary | null
  // Godown checking: the lines ticked as wrong (undefined = not checking).
  marks?: Record<number, boolean>
  onToggleLine?: (index: number) => void
}) {
  if (!rows) return <div className="p-2 small text-muted">Loading items…</div>
  if (rows.length === 0) return <div className="p-2 small text-muted">No line items.</div>
  // Amount column is the 9th (index 8): Product, Batch, Expiry, Qty, Free, MRP,
  // Rate, Dis%, Amount. The footer labels span the first 8, value sits under it.
  const labelSpan = marks ? 9 : 8
  const footerRow = (label: string, value: number, opts: { bold?: boolean } = {}) => (
    <tr className={opts.bold ? 'fw-semibold border-top' : undefined}>
      <td colSpan={labelSpan} className="text-end text-muted">
        {label}
      </td>
      <td className="text-end" style={{ whiteSpace: 'nowrap' }}>
        {money(value)}
      </td>
    </tr>
  )
  return (
    <table className="rpt-table mb-0">
      <thead>
        <tr>
          {marks && <th title="Tick a line that is wrong">✗</th>}
          <th className="rpt-left">Product</th>
          <th className="rpt-left">Batch</th>
          <th className="rpt-left">Expiry</th>
          <th className="rpt-right">Qty</th>
          <th className="rpt-right">Free</th>
          <th className="rpt-right">MRP</th>
          <th className="rpt-right">Rate</th>
          <th className="rpt-right">Dis%</th>
          <th className="rpt-right">Amount</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={`${r.product_code}-${r.batch_no}-${i}`} className={marks?.[i] ? 'table-danger' : undefined}>
            {marks && (
              <td>
                <input type="checkbox" className="form-check-input" checked={Boolean(marks[i])} onChange={() => onToggleLine?.(i)} />
              </td>
            )}
            <td className="rpt-left">{r.product_name}</td>
            <td className="rpt-left">{r.batch_no}</td>
            <td className="rpt-left">{r.expiry_date}</td>
            <td className="rpt-right">{r.qty}</td>
            <td className="rpt-right">{r.free_qty}</td>
            <td className="rpt-right">{money(r.mrp)}</td>
            <td className="rpt-right">{money(r.rate)}</td>
            <td className="rpt-right">{r.discount_percentage}</td>
            <td className="rpt-right">{money(r.amount)}</td>
          </tr>
        ))}
      </tbody>
      {summary && (
        <tfoot>
          {footerRow('Sub-total', summary.subtotal)}
          {summary.cgst > 0 && footerRow('CGST', summary.cgst)}
          {summary.sgst > 0 && footerRow('SGST', summary.sgst)}
          {Math.abs(summary.roundoff) >= 0.005 && footerRow('Round-off', summary.roundoff)}
          {footerRow('Bill Amount', summary.bill_amount, { bold: true })}
        </tfoot>
      )}
    </table>
  )
}

function StoreCustCodePanel({ tenantId, onDone }: { tenantId: string; onDone: () => void }) {
  const [rows, setRows] = useState<{ store_id: string; store_code: string | null; store_name: string | null; ho_cust_code: string | null; ho_transfer_code: string | null }[]>([])
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [transferDraft, setTransferDraft] = useState<Record<string, string>>({})
  const [msg, setMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const reload = useCallback(async () => {
    if (!tenantId) return
    try {
      const result = await nmwSalesReportService.listStoreCustCodes(tenantId)
      setRows(result.stores)
      setDraft(Object.fromEntries(result.stores.map((s) => [s.store_id, s.ho_cust_code ?? ''])))
      setTransferDraft(Object.fromEntries(result.stores.map((s) => [s.store_id, s.ho_transfer_code ?? ''])))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load store codes')
    }
  }, [tenantId])

  useEffect(() => {
    void reload()
  }, [reload])

  async function save(storeId: string) {
    try {
      await nmwSalesReportService.setStoreCustCode(tenantId, storeId, draft[storeId] ?? '', 'cust')
      await nmwSalesReportService.setStoreCustCode(tenantId, storeId, transferDraft[storeId] ?? '', 'transfer')
      setMsg('Saved.')
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    }
  }

  async function importLegacy() {
    try {
      const result = await nmwSalesReportService.importLegacyCustCodes(tenantId)
      setMsg(result.reason ? result.reason : `Imported ${result.imported} store code(s).`)
      await reload()
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Import failed')
    }
  }

  async function autoMatch() {
    try {
      const result = await nmwSalesReportService.autoMatchCustCodes(tenantId, true)
      const unmatched = result.unmatched?.length ? ` Unmatched: ${result.unmatched.join(', ')} (set manually).` : ''
      setMsg(result.reason ? result.reason : `Matched ${result.matched} store(s) by customer name.${unmatched}`)
      await reload()
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Auto-match failed')
    }
  }

  return (
    <div className="card">
      <div className="card-header d-flex justify-content-between align-items-center">
        <span>Store customer codes (NMW ↔ store routing)</span>
        <div className="d-flex gap-2">
          <button className="btn btn-sm btn-primary" onClick={() => void autoMatch()}>
            Auto-match by name
          </button>
          <button className="btn btn-sm btn-outline-primary" onClick={() => void importLegacy()}>
            Import from legacy Stores
          </button>
        </div>
      </div>
      <div className="card-body">
        {msg && <div className="alert alert-success py-2 small">{msg}</div>}
        {error && <div className="alert alert-danger py-2 small">{error}</div>}
        <table className="table table-sm align-middle mb-0">
          <thead>
            <tr className="table-light">
              <th>Store</th>
              <th style={{ width: '11rem' }}>Customer code (sales)</th>
              <th style={{ width: '11rem' }}>Transfer code (TO)</th>
              <th style={{ width: '6rem' }} />
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.store_id}>
                <td>
                  {s.store_code} — {s.store_name}
                </td>
                <td>
                  <input
                    className="form-control form-control-sm"
                    value={draft[s.store_id] ?? ''}
                    onChange={(e) => setDraft((prev) => ({ ...prev, [s.store_id]: e.target.value }))}
                  />
                </td>
                <td>
                  <input
                    className="form-control form-control-sm"
                    value={transferDraft[s.store_id] ?? ''}
                    onChange={(e) => setTransferDraft((prev) => ({ ...prev, [s.store_id]: e.target.value }))}
                  />
                </td>
                <td>
                  <button className="btn btn-sm btn-primary" onClick={() => void save(s.store_id)}>
                    Save
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
