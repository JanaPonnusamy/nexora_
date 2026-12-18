import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { legacyOrderService } from '../../services/legacyOrderService'
import type {
  AssignedOrderRow,
  LegacyStore,
  OrderHistoryRow,
  OrderMode,
  OrderWorkflowSummary,
  PendingOrderRow,
  QtyCheckRow,
  SupplierListItem,
  SupplierOrderMode,
  WorkspaceOrderRow,
} from '../../types/legacyOrder'
import './legacy-order.css'
import { FilterBar, FilterSearch, FilterSelect, FilterTabs } from '../../design-system/components/FilterBar'
import { ProductDetailPanel } from './ProductDetailPanel'
import { SupplierSearchSelect } from './SupplierSearchSelect'
import { fmtDate, fmtMoney, fmtQty, PM_ORDER_STORE_KEY } from './format'

// Small UI preferences remembered across reloads, mirroring the desktop
// nextech-mediq workspace's pwLoad/pwSave pattern -- best-effort, a
// private/cleared profile must not crash the page.
const WS_KEY = 'nexora.web.lo.workspace'
type WorkspacePrefs = {
  view?: View
  supplierMode?: SupplierOrderMode
  detailMode?: OrderMode
  productType?: string
  wantedType?: string
  showColumnFilters?: boolean
  historyOpen?: boolean
  supplierCode?: string
}
function loadWsPrefs(): WorkspacePrefs {
  try {
    const raw = window.localStorage.getItem(WS_KEY)
    return raw ? JSON.parse(raw) as WorkspacePrefs : {}
  } catch {
    return {}
  }
}
function saveWsPrefs(partial: WorkspacePrefs) {
  try {
    const next = { ...loadWsPrefs(), ...partial }
    window.localStorage.setItem(WS_KEY, JSON.stringify(next))
  } catch {
    // best-effort only
  }
}

// The single VB.NET-style ordering screen: quantity review AND supplier
// assignment on one page. "Qty Review" walks pending lines one at a time
// (Enter accepts, Esc = no need); the supplier views pick a supplier and
// assign lines. The shared right-hand panel shows product intelligence and the
// slim strip below shows previous-order history for the selected product.
type View = 'qty' | 'pending' | 'review' | 'supplier' | 'assigned'

const num = (value: unknown): number => {
  const n = Number(value)
  return Number.isFinite(n) ? n : 0
}
const money = (value: number): string => value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export default function OrderWorkspacePage() {
  const wsPrefsRef = useRef(loadWsPrefs())
  const [stores, setStores] = useState<LegacyStore[]>([])
  const [store, setStore] = useState('')
  const [detailMode, setDetailMode] = useState<OrderMode>(() => wsPrefsRef.current.detailMode ?? 'local')
  const [view, setView] = useState<View>(() => wsPrefsRef.current.view ?? 'qty')
  const [supplierMode, setSupplierMode] = useState<SupplierOrderMode>(() => wsPrefsRef.current.supplierMode ?? 'history')

  // Supplier picker (dgvSupplierList → VB-style combo dropdown).
  const [suppliers, setSuppliers] = useState<SupplierListItem[]>([])
  const [supplier, setSupplier] = useState<SupplierListItem | null>(null)

  // Grid rows per view. Qty Review uses its own pending-lines source; the
  // Review/By-Supplier views share the workspace order rows; Assigned is
  // separate.
  const [qtyRows, setQtyRows] = useState<QtyCheckRow[]>([])
  const [pendingRows, setPendingRows] = useState<PendingOrderRow[]>([])
  const [rows, setRows] = useState<WorkspaceOrderRow[]>([])
  const [assigned, setAssigned] = useState<AssignedOrderRow[]>([])
  const [edits, setEdits] = useState<Record<number, number>>({})
  // Session status overrides so a row turns green/normal on assign toggle
  // without a full reload (orders_by_supplier only returns status=0 rows).
  const [savingQty, setSavingQty] = useState<number | null>(null)
  const [resettingPending, setResettingPending] = useState(false)
  const [selectedCode, setSelectedCode] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [banner, setBanner] = useState<string | null>(null)
  const [exporting, setExporting] = useState(false)
  // Stock-mode exportable count for the current store/supplier -- what
  // Export actually acts on. Fetched independent of the History/Live Stock
  // tab so the button never shows a History-tab count when Export always
  // means stock-mode rows (see runExport below).
  const [exportCount, setExportCount] = useState<number | null>(null)

  // Filters (from the old Qty-Check screen), applied to whichever grid is live.
  const [search, setSearch] = useState('')
  const [productType, setProductType] = useState(() => wsPrefsRef.current.productType ?? 'All')
  const [wantedType, setWantedType] = useState(() => wsPrefsRef.current.wantedType ?? 'All')

  // Per-column filter row on the Qty Check grid (VB dgvMain column filters).
  // Text columns match substring, 'wanted' is an exact-match dropdown sharing
  // the wantedTypes list already computed for the toolbar filter.
  const [showColumnFilters, setShowColumnFilters] = useState(() => wsPrefsRef.current.showColumnFilters ?? false)
  const [qtyColFilters, setQtyColFilters] = useState({
    productname: '', orqty: '', stock: '', pack: '', desc: '', slsqty: '', mrp: '', lrd: '', lsd: '', maxqty: '', wanted: 'All',
  })
  const setQtyColFilter = (key: keyof typeof qtyColFilters, value: string) =>
    setQtyColFilters((cur) => ({ ...cur, [key]: value }))

  // Workflow summary drives the compact Finalize control + the FINALIZED lock;
  // the bulky step-header panel is gone by design.
  const [workflow, setWorkflow] = useState<OrderWorkflowSummary | null>(null)
  const [workflowBusy, setWorkflowBusy] = useState(false)

  const [orderHistory, setOrderHistory] = useState<OrderHistoryRow[]>([])
  // Previous-decisions strip is a compact, collapsible footer so the product
  // grid + intelligence keep the vertical priority.
  const [historyOpen, setHistoryOpen] = useState(() => wsPrefsRef.current.historyOpen ?? true)

  const gridRef = useRef<HTMLDivElement | null>(null)
  const qtyInputRefs = useRef<Array<HTMLInputElement | null>>([])
  // Qty inputs for the Review-All / By-Supplier grid, indexed by row position,
  // so the VB dgvMain Enter/Esc/↑↓ flow can move focus row-to-row.
  const workspaceInputRefs = useRef<Array<HTMLInputElement | null>>([])

  useEffect(() => {
    legacyOrderService.listStores()
      .then((list) => {
        setStores(list)
        if (!list.length) {
          setError('No stores are available for Legacy Order right now.')
          return
        }
        // Reopen on the store last used here or on Order Entry/Gap Review
        // (shared key, owner ask: "load saved previous details like mediQ").
        let remembered = ''
        try { remembered = window.localStorage.getItem(PM_ORDER_STORE_KEY) || '' } catch { /* best-effort */ }
        const match = remembered && list.some((s) => s.store_name === remembered)
        const picked = match ? remembered : list[0].store_name
        setStore(picked)
        try { window.localStorage.setItem(PM_ORDER_STORE_KEY, picked) } catch { /* best-effort */ }
      })
      .catch((e: Error) => setError(e.message))
  }, [])

  // Persist the small UI prefs this page remembers across reloads (mirrors
  // the desktop nextech-mediq workspace's pwLoad/pwSave pattern).
  useEffect(() => {
    saveWsPrefs({ view, supplierMode, detailMode, productType, wantedType, showColumnFilters, historyOpen })
  }, [view, supplierMode, detailMode, productType, wantedType, showColumnFilters, historyOpen])

  const loadWorkflow = useCallback(() => {
    if (!store) return
    legacyOrderService.orderWorkflow(store)
      .then(setWorkflow)
      .catch((e: Error) => setError(e.message))
  }, [store])

  useEffect(() => { loadWorkflow() }, [loadWorkflow])

  // Stock-mode exportable count -- deliberately independent of `supplierMode`
  // (the History/Live Stock tab) so it always reflects what Export will
  // actually do, never whatever the grid happens to be showing. Only fetched
  // on the By-Supplier view, where the Export button lives.
  const loadExportCount = useCallback(() => {
    if (!store || !supplier || view !== 'supplier') { setExportCount(null); return }
    legacyOrderService.ordersBySupplierExportCount(store, supplier.supplier_code)
      .then(({ count }) => setExportCount(count))
      .catch((e: Error) => setError(e.message))
  }, [store, supplier, view])

  useEffect(() => { loadExportCount() }, [loadExportCount])

  // Reset selection/edits whenever the store or view context changes.
  const resetGrid = useCallback(() => {
    setEdits({})
    setSelectedCode(null)
  }, [])

  // Load the full supplier list for the store combo (empty search = all).
  // Restores the last-used supplier (by code) once, so reopening this view
  // doesn't force a re-pick every time.
  const supplierRestoredRef = useRef(false)
  useEffect(() => {
    if (view !== 'supplier' && view !== 'assigned') return
    if (!store) return
    legacyOrderService.suppliers(store, '')
      .then((list) => {
        setSuppliers(list)
        if (!supplierRestoredRef.current) {
          supplierRestoredRef.current = true
          const code = wsPrefsRef.current.supplierCode
          const match = code ? list.find((s) => s.supplier_code === code) : null
          if (match) setSupplier(match)
        }
      })
      .catch((e: Error) => setError(e.message))
  }, [store, view])

  // Load the grid for the active context. Clears whichever row array the
  // active view renders *before* firing the fetch, so a store/view switch
  // shows the loading state instead of the previous store's rows until the
  // new response lands (grid must never show stale data mid-fetch).
  const loadGrid = useCallback(() => {
    if (!store) return
    resetGrid()
    setLoading(true)
    const done = () => setLoading(false)
    if (view === 'qty') {
      setQtyRows([])
      legacyOrderService.qtyCheckRows(store)
        .then(setQtyRows)
        .catch((e: Error) => setError(e.message))
        .finally(done)
    } else if (view === 'pending') {
      setPendingRows([])
      legacyOrderService.pendingOrderRows(store, productType)
        .then(setPendingRows)
        .catch((e: Error) => setError(e.message))
        .finally(done)
    } else if (view === 'review') {
      setRows([])
      legacyOrderService.orders(store)
        .then((data) => setRows(data))
        .catch((e: Error) => setError(e.message))
        .finally(done)
    } else if (view === 'supplier') {
      setRows([])
      if (!supplier) { done(); return }
      legacyOrderService.ordersBySupplier(store, supplier.supplier_code, supplierMode)
        .then(setRows)
        .catch((e: Error) => setError(e.message))
        .finally(done)
    } else {
      setAssigned([])
      if (!supplier) { done(); return }
      legacyOrderService.assignedOrders(store, supplier.supplier_code)
        .then(setAssigned)
        .catch((e: Error) => setError(e.message))
        .finally(done)
    }
  }, [store, view, supplier, supplierMode, productType, resetGrid])

  useEffect(() => {
    const handle = window.setTimeout(loadGrid, 0)
    return () => window.clearTimeout(handle)
  }, [loadGrid])

  // Switching store must never leave any panel showing the previous store's
  // data while the new one loads -- clear every store-scoped piece of state
  // synchronously here instead of waiting for each dependent effect
  // (workflow, grid rows, export count, history) to notice `store` changed
  // and race its own fetch in.
  const changeStore = (nextStore: string) => {
    setSupplier(null)
    setSuppliers([])
    setWorkflow(null)
    setExportCount(null)
    setOrderHistory([])
    setEdits({})
    setSelectedCode(null)
    setQtyRows([])
    setPendingRows([])
    setRows([])
    setAssigned([])
    setSearch('')
    setProductType('All')
    setWantedType('All')
    setQtyColFilters({ productname: '', orqty: '', stock: '', pack: '', desc: '', slsqty: '', mrp: '', lrd: '', lsd: '', maxqty: '', wanted: 'All' })
    setStore(nextStore)
    try { window.localStorage.setItem(PM_ORDER_STORE_KEY, nextStore) } catch { /* best-effort */ }
  }

  const finalized = workflow?.status === 'FINALIZED'

  const qtyOf = (row: WorkspaceOrderRow) => edits[row.ProductCode] ?? row.OrderQty

  const term = search.trim().toLowerCase()
  const matchText = useCallback((name: string, code: number) =>
    !term || name.toLowerCase().includes(term) || String(code).includes(term), [term])

  const wantedTypes = useMemo(() => {
    const set = new Set<string>()
    qtyRows.forEach((r) => { if (r.wantedtype) set.add(r.wantedtype) })
    pendingRows.forEach((r) => { if (r.wantedtype) set.add(r.wantedtype) })
    rows.forEach((r) => { if (r.WantedType) set.add(r.WantedType) })
    assigned.forEach((r) => { if (r.WantedType) set.add(r.WantedType) })
    return Array.from(set).sort()
  }, [qtyRows, pendingRows, rows, assigned])

  const filteredQty = useMemo(() => {
    const c = qtyColFilters
    const numHas = (value: number, term: string) => !term.trim() || String(value).includes(term.trim())
    const textHas = (value: string | null | undefined, term: string) =>
      !term.trim() || (value ?? '').toLowerCase().includes(term.trim().toLowerCase())
    const dateHas = (value: string | null, term: string) => !term.trim() || fmtDate(value).toLowerCase().includes(term.trim().toLowerCase())
    return qtyRows.filter((r) => (
      matchText(r.productname, r.productcode)
      && (productType === 'All' || r.producttypename === productType)
      && (wantedType === 'All' || r.wantedtype === wantedType)
      && textHas(r.productname, c.productname)
      && numHas(r.orderqty, c.orqty)
      && numHas(r.totalstock, c.stock)
      && numHas(r.saleunit, c.pack)
      && textHas(r.unitdescription, c.desc)
      && numHas(r.slsqty, c.slsqty)
      && numHas(r.mrp, c.mrp)
      && dateHas(r.lastreceiveddate, c.lrd)
      && dateHas(r.lastsaledate, c.lsd)
      && numHas(r.maxsaleqty, c.maxqty)
      && (c.wanted === 'All' || r.wantedtype === c.wanted)
    ))
  }, [qtyRows, matchText, productType, wantedType, qtyColFilters])

  // Pending Order rows are already product-type filtered server-side (VB.NET
  // combo semantics -- see pendingOrderRows); only text/wanted-reason apply here.
  const filteredPending = useMemo(() => pendingRows.filter((r) => (
    matchText(r.productname, r.productcode)
    && (wantedType === 'All' || r.wantedtype === wantedType)
  )), [pendingRows, matchText, wantedType])

  const filteredRows = useMemo(() => rows.filter((r) => (
    matchText(r.ProductName, r.ProductCode)
    && (productType === 'All' || r.ProductTypeName === productType)
    && (wantedType === 'All' || r.WantedType === wantedType)
  )), [rows, matchText, productType, wantedType])

  const filteredAssigned = useMemo(() => assigned.filter((r) => (
    matchText(r.ProductName, r.ProductCode)
    && (productType === 'All' || r.ProductTypeName === productType)
    && (wantedType === 'All' || r.WantedType === wantedType)
  )), [assigned, matchText, productType, wantedType])

  // ----- Qty Review commit (accept / no-need), removes the pending line -----
  const commitQty = useCallback((productCode: number, value: number, nextCode: number | null, focusIndex: number) => {
    if (!store) return
    setSavingQty(productCode)
    legacyOrderService.updateQtyCheck(store, productCode, value)
      .then(() => {
        setQtyRows((cur) => cur.filter((r) => r.productcode !== productCode))
        setEdits((cur) => { const n = { ...cur }; delete n[productCode]; return n })
        setSelectedCode(nextCode)
        requestAnimationFrame(() => {
          const input = qtyInputRefs.current[focusIndex]
          input?.focus()
          input?.closest('tr')?.scrollIntoView({ block: 'nearest' })
        })
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => { setSavingQty(null); loadWorkflow() })
  }, [store, loadWorkflow])

  const focusQty = (index: number) => {
    const clamped = Math.max(0, Math.min(filteredQty.length - 1, index))
    const row = filteredQty[clamped]
    if (row) setSelectedCode(row.productcode)
    requestAnimationFrame(() => {
      const input = qtyInputRefs.current[clamped]
      input?.focus()
      input?.closest('tr')?.scrollIntoView({ block: 'nearest' })
    })
  }

  const onQtyKeyDown = (e: React.KeyboardEvent<HTMLInputElement>, index: number) => {
    const row = filteredQty[index]
    if (!row) return
    if (e.key === 'Enter' || e.key === 'Escape') {
      e.preventDefault()
      const value = e.key === 'Enter' ? (edits[row.productcode] ?? row.orderqty) : 0
      // After removal the list shifts up, so the same index lands on the next row.
      const next = filteredQty[index + 1] ?? filteredQty[index - 1] ?? null
      commitQty(row.productcode, value, next ? next.productcode : null, index)
    } else if (e.key === 'ArrowDown') {
      e.preventDefault(); focusQty(index + 1)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault(); focusQty(index - 1)
    }
  }

  // ----- Workspace qty save (in place) + supplier assign -----
  const saveQty = useCallback((row: WorkspaceOrderRow, value: number) => {
    if (!store) return
    setSavingQty(row.ProductCode)
    legacyOrderService.updateOrderQty(store, row.ProductCode, value)
      .then(() => setRows((cur) => cur.map((r) => (r.ProductCode === row.ProductCode ? { ...r, OrderQty: value } : r))))
      .catch((e: Error) => setError(e.message))
      .finally(() => { setSavingQty(null); loadWorkflow() })
  }, [store, loadWorkflow])

  const isStock = view === 'supplier' && supplierMode === 'stock'
  const hasSupplier = view === 'supplier' && Boolean(supplier)

  // Move focus to a row's qty box (VB SelectOnlyRow + MoveToNextRow).
  const focusWorkspaceRow = useCallback((index: number, dir: 1 | -1 = 1) => {
    const list = filteredRows
    if (!list.length) return
    let i = Math.max(0, Math.min(list.length - 1, index))
    while (i >= 0 && i < list.length) {
      const el = workspaceInputRefs.current[i]
      const row = list[i]
      if (row) setSelectedCode(row.ProductCode)
      if (el && !el.disabled) {
        const at = i
        requestAnimationFrame(() => {
          const input = workspaceInputRefs.current[at]
          input?.focus()
          input?.closest('tr')?.scrollIntoView({ block: 'nearest' })
        })
        return
      }
      i += dir
    }
  }, [filteredRows])

  // Enter on the Review-All / By-Supplier grid saves the qty and advances to
  // the next row (VB MoveToNextRow). The grid is review-only — no per-row
  // supplier assignment; that now happens in bulk from the Export button.
  const commitWorkspaceRow = useCallback((row: WorkspaceOrderRow, value: number, index: number) => {
    if (!store) return
    if (value !== row.OrderQty) saveQty(row, value)
    focusWorkspaceRow(index + 1, 1)
  }, [store, saveQty, focusWorkspaceRow])

  // Export = the bulk operation: assign every OrderQty>0 row for the current
  // supplier server-side, then download the generated Excel. Disabled while
  // in flight so a double click can't trigger it twice.
  //
  // Always exports mode "stock" (live SupplierStock -- Discount/Rack, real
  // supplier availability), regardless of which History/Live Stock tab the
  // grid happens to be showing. History mode is browse-only (no Discount/
  // Rack data, a looser purchase-history eligibility match) and must never
  // be what gets bulk-assigned/exported by this button.
  const runExport = useCallback(() => {
    if (!store || !supplier || exporting) return
    setExporting(true)
    setBanner(null)
    setError(null)
    legacyOrderService.exportOrder(store, supplier.supplier_code, supplier.supplier_name, 'stock')
      .then(({ blob, filename, exportedCount }) => {
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = filename
        a.click()
        URL.revokeObjectURL(url)
        setBanner(`Export completed successfully. Supplier: ${supplier.supplier_name} · Products: ${exportedCount} · File: ${filename}`)
        loadGrid()
        loadWorkflow()
        loadExportCount()
      })
      .catch((e: Error) => {
        // A 500 here (order_export.ExportGenerationFailed) means the bulk
        // assignment already committed and only the Excel build failed --
        // the server's error message says so explicitly. Reload the grid so
        // it never keeps showing those now-assigned rows as if still open.
        setError(e.message)
        loadGrid()
        loadWorkflow()
        loadExportCount()
      })
      .finally(() => setExporting(false))
  }, [store, supplier, exporting, loadGrid, loadWorkflow, loadExportCount])

  // Escape = VB dgvMain Escape: set the qty to 0 ("Don't want to Order") and
  // advance to the next row.
  const skipWorkspaceRow = useCallback((row: WorkspaceOrderRow, index: number) => {
    if (!store) return
    setEdits((cur) => ({ ...cur, [row.ProductCode]: 0 }))
    if (row.OrderQty !== 0) saveQty(row, 0)
    focusWorkspaceRow(index + 1, 1)
  }, [store, saveQty, focusWorkspaceRow])

  const onWorkspaceQtyKeyDown = (e: React.KeyboardEvent<HTMLInputElement>, row: WorkspaceOrderRow, index: number, value: number) => {
    if (!['Enter', 'Escape', 'ArrowDown', 'ArrowUp'].includes(e.key)) return
    // Own these keys here so the grid div's onGridKey (which also moves the
    // selection on ↑/↓) and the number input's native ↑/↓ increment don't fire.
    e.preventDefault()
    e.stopPropagation()
    if (e.key === 'Enter') commitWorkspaceRow(row, value, index)
    else if (e.key === 'Escape') skipWorkspaceRow(row, index)
    else if (e.key === 'ArrowDown') focusWorkspaceRow(index + 1, 1)
    else if (e.key === 'ArrowUp') focusWorkspaceRow(index - 1, -1)
  }

  const finalize = (reopen: boolean) => {
    if (!store) return
    const note = reopen
      ? window.prompt('Why is this order being reopened?')
      : window.prompt('Optional finalization note:')
    if (note === null) return
    setWorkflowBusy(true)
    const call = reopen
      ? legacyOrderService.reopenOrder(store, note)
      : legacyOrderService.finalizeOrder(store, note)
    call.then(setWorkflow)
      .catch((e: Error) => setError(e.message))
      .finally(() => setWorkflowBusy(false))
  }

  const footer = useMemo(() => {
    let qty = 0
    let value = 0
    for (const row of filteredRows) {
      const q = num(qtyOf(row))
      qty += q
      value += q * num(row.PurchasePrice)
    }
    return { count: filteredRows.length, qty, value }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filteredRows, edits])

  const activeCount = view === 'qty' ? filteredQty.length
    : view === 'pending' ? filteredPending.length
      : view === 'assigned' ? filteredAssigned.length
        : filteredRows.length

  // Product name for the detail panel + which list the selection belongs to.
  const selectedName = useMemo(() => {
    if (selectedCode == null) return undefined
    return qtyRows.find((r) => r.productcode === selectedCode)?.productname
      ?? pendingRows.find((r) => r.productcode === selectedCode)?.productname
      ?? rows.find((r) => r.ProductCode === selectedCode)?.ProductName
      ?? assigned.find((r) => r.ProductCode === selectedCode)?.ProductName
  }, [selectedCode, qtyRows, pendingRows, rows, assigned])

  // Previous-order history for the selected product (bottom strip).
  useEffect(() => {
    if (!store || selectedCode == null) { setOrderHistory([]); return }
    legacyOrderService.qtyCheckOrderHistory(store, selectedCode)
      .then(setOrderHistory)
      .catch((e: Error) => setError(e.message))
  }, [store, selectedCode])

  const onGridKey = (e: React.KeyboardEvent) => {
    const list: { ProductCode: number }[] = view === 'assigned' ? filteredAssigned : filteredRows
    if (!list.length) return
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
    e.preventDefault()
    const idx = list.findIndex((r) => r.ProductCode === selectedCode)
    const next = e.key === 'ArrowDown' ? Math.min(list.length - 1, idx + 1) : Math.max(0, idx - 1)
    setSelectedCode(list[next < 0 ? 0 : next].ProductCode)
  }

  const resetPending = () => {
    if (!store) return
    setResettingPending(true)
    legacyOrderService.resetPendingQtyCheck(store)
      .then(({ assigned_marked, remaining_reset }) => {
        setBanner(`Reset pending: ${assigned_marked} assigned line(s) marked reviewed, ${remaining_reset} remaining line(s) reset to original qty.`)
        if (view === 'qty') loadGrid()
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setResettingPending(false))
  }

  const gridTitle = view === 'qty' ? 'Quantity check'
    : view === 'pending' ? 'Pending order'
      : view === 'assigned' ? 'Assigned order'
        : view === 'supplier' ? (supplier ? `${supplier.supplier_name} · orderable` : 'Select a supplier')
        : 'Order grid'

  return (
    <div className="legacy-order lo-merged">
      <header className="lo-merged-head">
        <div className="lo-merged-title">
          <h1 className="lo-merged-app">Order Management</h1>
          {store ? <span className="lo-merged-store">{store}</span> : <span className="lo-merged-store lo-dim">Select a store</span>}
          {workflow?.order_id != null && <span className="lo-merged-order">#{workflow.order_id}</span>}
          {workflow && <span className={`lo-chip lo-chip-${finalized || workflow.ready ? 'success' : 'running'}`}>{workflow.status.replace(/_/g, ' ')}</span>}
          {workflow && (
            <span className="lo-merged-metrics">
              <strong>{workflow.qty_pending}</strong> pending · <strong>{workflow.assigned_lines}</strong> assigned · <strong>{workflow.unassigned_lines}</strong> open
            </span>
          )}
        </div>
        <div className="lo-actions">
          {hasSupplier && (
            <button
              type="button"
              className="lo-btn lo-btn-sm lo-btn-primary"
              disabled={exporting || finalized || !exportCount}
              title={
                exportCount
                  ? 'Assign every stock-eligible product to this supplier and download the Excel export'
                  : exportCount === 0
                    ? 'No stock-eligible products for this supplier'
                    : 'Checking exportable products…'
              }
              onClick={runExport}
            >
              <i className={`bi ${exporting ? 'bi-hourglass-split' : 'bi-file-earmark-excel'}`} />{' '}
              {exporting ? 'Exporting…' : `Export Stock${exportCount != null ? ` (${exportCount})` : ''}`}
            </button>
          )}
          {finalized ? (
            <button type="button" className="lo-btn lo-btn-sm" disabled={workflowBusy} onClick={() => finalize(true)}><i className="bi bi-unlock" /> Reopen</button>
          ) : (
            <button type="button" className="lo-btn lo-btn-sm lo-btn-primary" disabled={workflowBusy || !workflow?.ready} title={workflow?.ready ? 'Lock this order for downstream processing' : 'Complete quantity review and supplier assignment first'} onClick={() => finalize(false)}><i className="bi bi-lock" /> Finalize</button>
          )}
          <Link to="/legacy-order" className="lo-btn lo-btn-sm"><i className="bi bi-arrow-left" /> Console</Link>
        </div>
      </header>

      {error && <div className="lo-error" role="alert">{error}<button type="button" onClick={() => setError(null)} aria-label="Dismiss">×</button></div>}
      {banner && <div className="lo-success"><i className="bi bi-check-circle" /> {banner}<button type="button" onClick={() => setBanner(null)} aria-label="Dismiss" style={{ marginLeft: 'auto', background: 'none', border: 0, cursor: 'pointer' }}>×</button></div>}

      <section className="lo-card lo-merged-filter">
        <div className="lo-section-title">
          <FilterBar compact className="lo-row" ariaLabel="Order workspace filters">
            <FilterSelect label="Store" ariaLabel="Store" value={store} onChange={changeStore}>
              {stores.map((s) => <option key={s.store_name} value={s.store_name}>{s.store_name}</option>)}
            </FilterSelect>
            <FilterTabs
              value={view}
              ariaLabel="Workspace view"
              options={[
                { value: 'qty', label: 'Qty Review' },
                { value: 'pending', label: 'Pending Order' },
                { value: 'review', label: 'Review All' },
                { value: 'supplier', label: 'By Supplier' },
                { value: 'assigned', label: 'Assigned' },
              ]}
              onChange={(v) => setView(v as View)}
            />
            {(view === 'supplier' || view === 'assigned') && (
              <label className="ds-filter-field lo-suppick-field">
                <span>Supplier</span>
                <SupplierSearchSelect
                  suppliers={suppliers}
                  value={supplier}
                  onChange={(s) => { setSupplier(s); saveWsPrefs({ supplierCode: s?.supplier_code ?? undefined }) }}
                />
              </label>
            )}
            {view === 'supplier' && (
              <FilterTabs
                value={supplierMode}
                ariaLabel="Supplier filter mode"
                options={[{ value: 'history', label: 'History' }, { value: 'stock', label: 'Live Stock' }]}
                onChange={(v) => setSupplierMode(v as SupplierOrderMode)}
              />
            )}
            <FilterSearch className="qc-product-search" value={search} placeholder="Search product or code…" ariaLabel="Search products" onChange={setSearch} />
            <FilterSelect label="Product type" ariaLabel="Product type" value={productType} onChange={setProductType}>
              <option value="All">All products</option>
              <option value="Pharma">Pharma</option>
              <option value="Non Pharma">Non Pharma</option>
            </FilterSelect>
            <FilterSelect label="Wanted reason" ariaLabel="Wanted reason" value={wantedType} onChange={setWantedType}>
              <option value="All">All reasons</option>
              {wantedTypes.map((value) => <option key={value} value={value}>{value}</option>)}
            </FilterSelect>
            <FilterTabs
              value={detailMode}
              ariaLabel="Detail source"
              options={[{ value: 'local', label: 'Local DB' }, { value: 'remote', label: 'Remote DB' }]}
              onChange={(v) => setDetailMode(v as OrderMode)}
            />
          </FilterBar>
          <span className="lo-count">{activeCount} products</span>
        </div>
      </section>

      <div className="qc-workspace">
        <section className="lo-card qc-queue-card">
          <div className="qc-card-heading">
            <div><span className="lo-eyebrow">{view === 'qty' ? 'Review queue' : 'Order grid'}</span><h2>{gridTitle}</h2></div>
            {view === 'qty' ? (
              <div className="qc-keyboard-help">
                <span className="qc-keyboard-hints">
                  <kbd>Enter</kbd> Accept <kbd>Esc</kbd> No need <kbd>↑↓</kbd> Navigate
                </span>
                <button
                  type="button"
                  className={`lo-btn lo-btn-sm${showColumnFilters ? ' lo-btn-primary' : ''}`}
                  title="Show or hide the per-column filter row"
                  aria-pressed={showColumnFilters}
                  onClick={() => setShowColumnFilters((v) => !v)}
                  style={{ marginLeft: '0.75rem' }}
                >
                  <i className={`bi ${showColumnFilters ? 'bi-check-square' : 'bi-funnel'}`} /> Filters
                </button>
                <button
                  type="button"
                  className="lo-btn lo-btn-sm"
                  disabled={resettingPending || finalized}
                  title="Mark all supplier-assigned lines reviewed and reset every still-unassigned line back to its original order quantity"
                  onClick={resetPending}
                  style={{ marginLeft: '0.75rem' }}
                >
                  <i className={`bi ${resettingPending ? 'bi-hourglass-split' : 'bi-arrow-counterclockwise'}`} /> Reset Pending
                </button>
              </div>
            ) : (
              <span className="lo-count">{activeCount} products</span>
            )}
          </div>

          {view === 'qty' ? (
            <div className="lo-scroll qc-grid-scroll">
              <table id="qty-review-table" className="lo-table lo-dense">
                <colgroup>
                  <col style={{ width: '5%' }} /><col style={{ width: '25%' }} /><col style={{ width: '6%' }} /><col style={{ width: '6%' }} /><col style={{ width: '6%' }} /><col style={{ width: '7%' }} /><col style={{ width: '6%' }} /><col style={{ width: '6%' }} /><col style={{ width: '7%' }} /><col style={{ width: '7%' }} /><col style={{ width: '6%' }} /><col style={{ width: '5%' }} /><col style={{ width: '8%' }} />
                </colgroup>
                <thead>
                  <tr><th className="lo-col-idx">#</th><th className="lo-col-grow">Product Name</th><th className="lo-num">Or Qty</th><th className="lo-num">Stock</th><th className="lo-num">Pack</th><th>Desc</th><th className="lo-num">Sls Qty</th><th className="lo-num">MRP</th><th>LR Date</th><th>LS Date</th><th className="lo-num">Max Qty</th><th>Txn Date</th><th>Wanted</th></tr>
                  {showColumnFilters && (
                    <tr className="qc-filter-row">
                      <th className="lo-col-idx" />
                      <th><input className="qc-col-filter" type="text" placeholder="Filter…" aria-label="Filter product name" value={qtyColFilters.productname} onChange={(e) => setQtyColFilter('productname', e.target.value)} /></th>
                      <th><input className="qc-col-filter qc-col-filter--num" type="text" placeholder="Filter…" aria-label="Filter order qty" value={qtyColFilters.orqty} onChange={(e) => setQtyColFilter('orqty', e.target.value)} /></th>
                      <th><input className="qc-col-filter qc-col-filter--num" type="text" placeholder="Filter…" aria-label="Filter stock" value={qtyColFilters.stock} onChange={(e) => setQtyColFilter('stock', e.target.value)} /></th>
                      <th><input className="qc-col-filter qc-col-filter--num" type="text" placeholder="Filter…" aria-label="Filter pack" value={qtyColFilters.pack} onChange={(e) => setQtyColFilter('pack', e.target.value)} /></th>
                      <th><input className="qc-col-filter" type="text" placeholder="Filter…" aria-label="Filter description" value={qtyColFilters.desc} onChange={(e) => setQtyColFilter('desc', e.target.value)} /></th>
                      <th><input className="qc-col-filter qc-col-filter--num" type="text" placeholder="Filter…" aria-label="Filter sales qty" value={qtyColFilters.slsqty} onChange={(e) => setQtyColFilter('slsqty', e.target.value)} /></th>
                      <th><input className="qc-col-filter qc-col-filter--num" type="text" placeholder="Filter…" aria-label="Filter MRP" value={qtyColFilters.mrp} onChange={(e) => setQtyColFilter('mrp', e.target.value)} /></th>
                      <th><input className="qc-col-filter" type="text" placeholder="Filter…" aria-label="Filter last received date" value={qtyColFilters.lrd} onChange={(e) => setQtyColFilter('lrd', e.target.value)} /></th>
                      <th><input className="qc-col-filter" type="text" placeholder="Filter…" aria-label="Filter last sale date" value={qtyColFilters.lsd} onChange={(e) => setQtyColFilter('lsd', e.target.value)} /></th>
                      <th><input className="qc-col-filter qc-col-filter--num" type="text" placeholder="Filter…" aria-label="Filter max qty" value={qtyColFilters.maxqty} onChange={(e) => setQtyColFilter('maxqty', e.target.value)} /></th>
                      <th />
                      <th>
                        <select className="qc-col-filter qc-col-filter--select" aria-label="Filter wanted reason" value={qtyColFilters.wanted} onChange={(e) => setQtyColFilter('wanted', e.target.value)}>
                          <option value="All">All</option>
                          {wantedTypes.map((value) => <option key={value} value={value}>{value}</option>)}
                        </select>
                      </th>
                    </tr>
                  )}
                </thead>
                <tbody>
                  {filteredQty.map((row, index) => {
                    const value = edits[row.productcode] ?? row.orderqty
                    return (
                      <tr key={row.productcode} className={selectedCode === row.productcode ? 'is-row-selected' : undefined} onClick={() => setSelectedCode(row.productcode)}>
                        <td className="lo-col-idx">{index + 1}</td>
                        <td className="lo-col-grow"><span className="qc-product-name" title={row.productname}>{row.productname}</span></td>
                        <td className="lo-num">
                          <input
                            ref={(el) => { qtyInputRefs.current[index] = el }}
                            className="qc-qty-input"
                            type="number"
                            min={0}
                            aria-label={`${row.productname} order quantity`}
                            value={value}
                            disabled={savingQty === row.productcode || finalized}
                            onClick={(e) => e.stopPropagation()}
                            onFocus={() => setSelectedCode(row.productcode)}
                            onChange={(e) => setEdits((cur) => ({ ...cur, [row.productcode]: Number(e.target.value) }))}
                            onKeyDown={(e) => onQtyKeyDown(e, index)}
                          />
                        </td>
                        <td className="lo-num">{fmtQty(row.totalstock)}</td>
                        <td className="lo-num">{fmtQty(row.saleunit)}</td>
                        <td>{row.unitdescription}</td>
                        <td className="lo-num">{fmtQty(row.slsqty)}</td>
                        <td className="lo-num">{fmtMoney(row.mrp)}</td>
                        <td>{fmtDate(row.lastreceiveddate)}</td>
                        <td>{fmtDate(row.lastsaledate)}</td>
                        <td className="lo-num">{fmtQty(row.maxsaleqty)}</td>
                        <td>{fmtDate(row.Transactiondate)}</td>
                        <td>{row.wantedtype ?? '—'}</td>
                      </tr>
                    )
                  })}
                  {!filteredQty.length && <tr><td colSpan={13} className="lo-empty">{loading ? 'Loading…' : qtyRows.length ? 'No products match these filters.' : `Every pending product for ${store || 'this store'} has been reviewed.`}</td></tr>}
                </tbody>
              </table>
            </div>
          ) : view === 'pending' ? (
            <div className="lo-scroll qc-grid-scroll" tabIndex={0} onKeyDown={onGridKey}>
              <table id="pending-table" className="lo-table lo-dense">
                <colgroup>
                  <col style={{ width: '5%' }} /><col style={{ width: '29%' }} /><col style={{ width: '7%' }} /><col style={{ width: '7%' }} /><col style={{ width: '7%' }} /><col style={{ width: '8%' }} /><col style={{ width: '7%' }} /><col style={{ width: '9%' }} /><col style={{ width: '9%' }} /><col style={{ width: '7%' }} /><col style={{ width: '5%' }} />
                </colgroup>
                <thead>
                  <tr><th className="lo-col-idx">#</th><th className="lo-col-grow">Product Name</th><th className="lo-num">Or Qty</th><th className="lo-num">Stock</th><th className="lo-num">Sls Qty</th><th>Desc</th><th className="lo-num">MRP</th><th>LR Date</th><th>LS Date</th><th className="lo-num">Max Qty</th><th>Wanted</th></tr>
                </thead>
                <tbody>
                  {filteredPending.map((row, i) => (
                    <tr key={row.productcode} className={selectedCode === row.productcode ? 'is-row-selected' : undefined} onClick={() => setSelectedCode(row.productcode)}>
                      <td className="lo-col-idx">{i + 1}</td>
                      <td className="lo-col-grow"><span className="qc-product-name" title={row.productname}>{row.productname}</span></td>
                      <td className="lo-num">{fmtQty(row.orderqty)}</td>
                      <td className="lo-num">{fmtQty(row.totalstock)}</td>
                      <td className="lo-num">{fmtQty(row.slsqty)}</td>
                      <td>{row.unitdescription}</td>
                      <td className="lo-num">{fmtMoney(row.mrp)}</td>
                      <td>{fmtDate(row.lastreceiveddate)}</td>
                      <td>{fmtDate(row.lastsaledate)}</td>
                      <td className="lo-num">{fmtQty(row.maxsaleqty)}</td>
                      <td>{row.wantedtype ?? '—'}</td>
                    </tr>
                  ))}
                  {!filteredPending.length && <tr><td colSpan={11} className="lo-empty">{loading ? 'Loading…' : 'No reviewed products are waiting on a supplier assignment.'}</td></tr>}
                </tbody>
              </table>
            </div>
          ) : view === 'assigned' ? (
            <div className="lo-scroll qc-grid-scroll" tabIndex={0} onKeyDown={onGridKey}>
              <table id="assigned-table" className="lo-table lo-dense">
                <colgroup>
                  <col style={{ width: '5%' }} /><col style={{ width: '33%' }} /><col style={{ width: '8%' }} /><col style={{ width: '8%' }} /><col style={{ width: '8%' }} /><col style={{ width: '20%' }} /><col style={{ width: '18%' }} />
                </colgroup>
                <thead><tr><th className="lo-col-idx">#</th><th className="lo-col-grow">Product Name</th><th className="lo-num">Or Qty</th><th className="lo-num">Stock</th><th className="lo-num">MRP</th><th>Supplier</th><th>Remarks</th></tr></thead>
                <tbody>
                  {filteredAssigned.map((row, i) => (
                    <tr key={row.ProductCode} className={selectedCode === row.ProductCode ? 'is-row-selected' : undefined} onClick={() => setSelectedCode(row.ProductCode)}>
                      <td className="lo-col-idx">{i + 1}</td>
                      <td className="lo-col-grow"><span className="qc-product-name" title={row.ProductName}>{row.ProductName}</span></td>
                      <td className="lo-num">{fmtQty(row.OrderQty)}</td>
                      <td className="lo-num">{fmtQty(row.TotalStock)}</td>
                      <td className="lo-num">{fmtMoney(row.MRP)}</td>
                      <td>{row.OrSupplier ?? '—'}</td>
                      <td>{row.Remarks ?? '—'}</td>
                    </tr>
                  ))}
                  {!filteredAssigned.length && <tr><td colSpan={7} className="lo-empty">{loading ? 'Loading…' : supplier ? 'No products assigned to this supplier yet.' : 'Select a supplier to see its assigned order.'}</td></tr>}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="lo-scroll qc-grid-scroll" ref={gridRef} tabIndex={0} onKeyDown={onGridKey}>
              <table id="workspace-table" className={`lo-table lo-dense${isStock ? ' is-stock' : ''}`}>
                <colgroup>
                  {isStock ? (
                    <>
                      <col style={{ width: '5%' }} /><col style={{ width: '23%' }} /><col style={{ width: '6%' }} /><col style={{ width: '6%' }} />
                      <col style={{ width: '6%' }} /><col style={{ width: '6%' }} /><col style={{ width: '6%' }} /><col style={{ width: '7%' }} />
                      <col style={{ width: '6%' }} /><col style={{ width: '7%' }} /><col style={{ width: '6%' }} /><col style={{ width: '6%' }} /><col style={{ width: '10%' }} />
                    </>
                  ) : (
                    <>
                      <col style={{ width: '5%' }} /><col style={{ width: '30%' }} /><col style={{ width: '8%' }} /><col style={{ width: '8%' }} />
                      <col style={{ width: '8%' }} /><col style={{ width: '9%' }} /><col style={{ width: '8%' }} /><col style={{ width: '9%' }} /><col style={{ width: '15%' }} />
                    </>
                  )}
                </colgroup>
                <thead>
                  <tr>
                    <th className="lo-col-idx">#</th><th className="lo-col-grow">Product Name</th><th className="lo-num">Or Qty</th><th className="lo-num">Stock</th>
                    {isStock && <><th className="lo-num">S.Stock</th><th className="lo-num">Disc</th><th className="lo-num">MinQty</th><th>Rack</th></>}
                    <th className="lo-num">Pack</th><th>Desc</th><th className="lo-num">Sls</th><th className="lo-num">MRP</th><th>Wanted</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredRows.map((row, i) => {
                    const value = qtyOf(row)
                    const colCount = 9 + (isStock ? 4 : 0)
                    return (
                      <tr
                        key={row.ProductCode}
                        className={[
                          selectedCode === row.ProductCode ? 'is-row-selected' : '',
                          row.is_warehouse_stock ? 'lo-row-warehouse-stock' : '',
                        ].filter(Boolean).join(' ') || undefined}
                        onClick={() => setSelectedCode(row.ProductCode)}
                        data-col-count={colCount}
                        title={row.is_warehouse_stock ? 'Stock available at warehouse (NMW)' : undefined}
                      >
                        <td className="lo-col-idx">{i + 1}</td>
                        <td className="lo-col-grow"><span className="qc-product-name" title={row.ProductName}>{row.ProductName}</span></td>
                        <td className="lo-num">
                          <input
                            ref={(el) => { workspaceInputRefs.current[i] = el }}
                            className="qc-qty-input"
                            type="number"
                            min={0}
                            aria-label={`${row.ProductName} order quantity`}
                            value={value}
                            disabled={savingQty === row.ProductCode || finalized}
                            onClick={(e) => e.stopPropagation()}
                            onFocus={() => setSelectedCode(row.ProductCode)}
                            onChange={(e) => setEdits((cur) => ({ ...cur, [row.ProductCode]: Number(e.target.value) }))}
                            onBlur={(e) => { const v = Number(e.target.value); if (v !== row.OrderQty) saveQty(row, v) }}
                            onKeyDown={(e) => onWorkspaceQtyKeyDown(e, row, i, value)}
                          />
                        </td>
                        <td className="lo-num">{fmtQty(row.TotalStock)}</td>
                        {isStock && <>
                          <td className="lo-num">{fmtQty(row.S_Stock)}</td>
                          <td className="lo-num">{fmtQty(row.Discount)}</td>
                          <td className="lo-num">{fmtQty(row.MinQty)}</td>
                          <td>{row.Rack || '—'}</td>
                        </>}
                        <td className="lo-num">{fmtQty(row.SaleUnit)}</td>
                        <td>{row.UnitDescription}</td>
                        <td className="lo-num">{fmtQty(row.SLSQty)}</td>
                        <td className="lo-num">{fmtMoney(row.MRP)}</td>
                        <td>{row.WantedType ?? '—'}</td>
                      </tr>
                    )
                  })}
                  {!filteredRows.length && <tr><td colSpan={9 + (isStock ? 4 : 0)} className="lo-empty">{loading ? 'Loading…' : view === 'supplier' ? (supplier ? 'No orderable products for this supplier.' : 'Search and select a supplier.') : 'No open order rows for this store.'}</td></tr>}
                </tbody>
              </table>
            </div>
          )}

          {(view === 'review' || view === 'supplier') && (
            <div className="lo-footer-totals">
              <span>{footer.count} products</span>
              <span>Σ Qty <strong>{footer.qty}</strong></span>
              <span>Σ Value <strong>{money(footer.value)}</strong></span>
            </div>
          )}
        </section>

        <section className="lo-card lo-activity qc-detail-card">
          <div className="qc-card-heading qc-detail-heading">
            <span className="lo-eyebrow">Product intelligence</span>
            {selectedName && <span className="qc-pi-name" title={selectedName}>{selectedName}</span>}
            {selectedCode != null && <span className="qc-product-code">#{selectedCode}</span>}
          </div>
          <ProductDetailPanel
            store={store}
            productCode={selectedCode}
            mode={detailMode}
            onError={setError}
          />
        </section>
      </div>

      <section className={`lo-card qc-history lo-merged-history${historyOpen ? '' : ' is-collapsed'}`}>
        <div className="qc-card-heading">
          <button type="button" className="lo-history-toggle" aria-expanded={historyOpen} onClick={() => setHistoryOpen((v) => !v)}>
            <i className={`bi ${historyOpen ? 'bi-chevron-down' : 'bi-chevron-right'}`} />
            <span className="lo-eyebrow">Previous decisions</span>
          </button>
          <span className="qc-history-count">{selectedCode == null ? 'Select a product' : `Last ${Math.min(orderHistory.length, 25)} entries`}</span>
        </div>
        {historyOpen && (
        <div className="lo-scroll qc-history-scroll">
          <table className="lo-table lo-dense">
            <colgroup>
              <col style={{ width: '30%' }} /><col style={{ width: '8%' }} /><col style={{ width: '8%' }} /><col style={{ width: '8%' }} /><col style={{ width: '9%' }} /><col style={{ width: '16%' }} /><col style={{ width: '10%' }} /><col style={{ width: '6%' }} /><col style={{ width: '5%' }} />
            </colgroup>
            <thead><tr><th className="lo-col-grow">Product Name</th><th className="lo-num">Or Qty</th><th className="lo-num">Org Order</th><th className="lo-num">Pack</th><th className="lo-num">MRP</th><th>Remarks</th><th>Wanted Date</th><th>Wanted</th><th>Or Supplier</th></tr></thead>
            <tbody>
              {orderHistory.map((row, i) => (
                <tr key={i}><td className="lo-col-grow"><span className="qc-product-name" title={row.ProductName}>{row.ProductName}</span></td><td className="lo-num">{fmtQty(row.Orqty)}</td><td className="lo-num">{fmtQty(row.OrgOrderQty)}</td><td className="lo-num">{fmtQty(row.saleunit)}</td><td className="lo-num">{fmtMoney(row.MRP)}</td><td>{row.remarks ?? '—'}</td><td>{fmtDate(row.Wanteddate)}</td><td>{row.WantedType ?? '—'}</td><td>{row.Orsupplier ?? '—'}</td></tr>
              ))}
              {!orderHistory.length && <tr><td colSpan={9} className="lo-empty">{selectedCode == null ? 'Select a product to see its previous-order history.' : 'No previous-order history for this product.'}</td></tr>}
            </tbody>
          </table>
        </div>
        )}
      </section>
    </div>
  )
}
