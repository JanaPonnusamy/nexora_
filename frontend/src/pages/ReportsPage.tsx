import { useCallback, useEffect, useMemo, useState } from 'react'
import { EmptyState } from '../components/common/EmptyState'
import { ErrorState } from '../components/common/ErrorState'
import { WhatsAppSendCard } from '../components/common/WhatsAppSendCard'
import { EyrusStoresPanel, eyrusCaption, eyrusFileName, saveBlob } from '../components/reports/EyrusStoresPanel'
import { RgSalesMdSend } from '../components/reports/RgSalesMdSend'
import { tenantService } from '../services/tenantService'
import { storeService } from '../services/storeService'
import { reportsService } from '../services/reportsService'
import type { Tenant } from '../types/tenant'
import type { Store } from '../types/store'
import type { ReportColumn, ReportDef, ReportResult, RgSalesMeasure, RgSalesView, SupplierOption } from '../types/reports'
import { money, num, date } from '../components/stock/format'
import { FilterBar } from '../design-system/components/FilterBar'
import './reports.css'

const iso = (d: Date) => d.toISOString().slice(0, 10)

function cell(value: unknown, col: ReportColumn): string {
  if (value === null || value === undefined || value === '') return col.format === 'money' ? '—' : ''
  if (col.format === 'money') return money(Number(value))
  if (col.format === 'int') return num(Number(value))
  if (col.format === 'date') return date(String(value))
  return String(value)
}

const DAY_KEY = /^\d{4}-\d{2}-\d{2}$/

// EYRUS 7-day sheet: column group (own header colour, body tint, thick rule
// between groups) and the cell colour -- the same rules the server PNG uses
// (backend/modules/reports/rg_sales.py cell_style).
function eyrusColClass(key: string): string {
  if (key === 'ProductCode' || key === 'ProductName') return 'eyr-c-name'
  if (DAY_KEY.test(key)) return 'eyr-c-day'
  if (key === 'SaleQty') return 'eyr-c-total'
  return key === 'Stock' ? 'eyr-c-stock' : 'eyr-c-remarks'
}

function eyrusCellClass(row: Record<string, unknown>, key: string): string {
  const dead = row.Dead === true
  const col = eyrusColClass(key)
  if (col === 'eyr-c-remarks') return row.Expiry ? 'eyr-expiry' : dead ? 'eyr-dead-soft' : ''
  if (dead) return col === 'eyr-c-total' || col === 'eyr-c-stock' ? 'eyr-dead' : 'eyr-dead-soft'
  const q = Number(row[key] ?? 0)
  if (col === 'eyr-c-stock') {
    if (q <= 0) return 'eyr-nil'
    return q < Number(row.SaleQty ?? 0) ? 'eyr-low' : ''
  }
  if (q < 0) return 'eyr-return'
  return col === 'eyr-c-day' && q > 0 ? 'eyr-sold' : ''
}

function toCsv(result: ReportResult): string {
  const esc = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v)
  const header = result.columns.map((c) => esc(c.label)).join(',')
  const line = (row: Record<string, unknown>) =>
    result.columns.map((c) => esc(cell(row[c.key], c))).join(',')
  const body = result.rows.map(line)
  if (result.summary) body.push(line(result.summary))
  return [header, ...body].join('\n')
}

export default function ReportsPage() {
  const [tenants, setTenants] = useState<Tenant[]>([])
  const [tenantId, setTenantId] = useState('')
  const [stores, setStores] = useState<Store[]>([])
  const [storeId, setStoreId] = useState('')
  const [defs, setDefs] = useState<ReportDef[]>([])
  const [reportKey, setReportKey] = useState('')
  const [reportSearch, setReportSearch] = useState('')

  const today = useMemo(() => new Date(), [])
  const [from, setFrom] = useState(iso(new Date(today.getTime() - 30 * 864e5)))
  const [to, setTo] = useState(iso(today))
  const [dwellDays, setDwellDays] = useState('30')
  const [division, setDivision] = useState('2025')

  const [supplierQuery, setSupplierQuery] = useState('')
  const [supplierOptions, setSupplierOptions] = useState<SupplierOption[]>([])
  const [supplierCode, setSupplierCode] = useState('')

  const [result, setResult] = useState<ReportResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showAllStores, setShowAllStores] = useState(false)
  // RG Life Sales: '' = every retail store, view = summary / daily / product-wise.
  const [rgStoreId, setRgStoreId] = useState('')
  const [rgView, setRgView] = useState<RgSalesView>('summary')
  const [rgMeasure, setRgMeasure] = useState<RgSalesMeasure>('value')
  const [imageBusy, setImageBusy] = useState(false)

  useEffect(() => {
    tenantService.list().then((rows) => {
      const active = rows.filter((t) => t.is_active)
      setTenants(active)
      if (active.length) setTenantId((current) => current || active[0].tenant_id)
    }).catch(() => setTenants([]))
    storeService.listActive().then(setStores).catch(() => setStores([]))
    reportsService.catalog().then((rows) => {
      setDefs(rows)
      if (rows.length) setReportKey((current) => current || rows[0].key)
    }).catch(() => setDefs([]))
  }, [])

  const tenantStores = useMemo(
    () => stores.filter((s) => s.tenant_id === tenantId && s.is_active),
    [stores, tenantId],
  )

  useEffect(() => {
    setStoreId((current) => (tenantStores.some((s) => s.store_id === current) ? current : tenantStores[0]?.store_id ?? ''))
  }, [tenantStores])

  const def = useMemo(() => defs.find((d) => d.key === reportKey) ?? null, [defs, reportKey])

  // Group reports by their `group` for a labelled <optgroup> dropdown, keeping
  // first-seen group order from the catalog.
  const groupedDefs = useMemo(() => {
    const groups: { group: string; items: ReportDef[] }[] = []
    const q = reportSearch.trim().toLowerCase()
    for (const d of defs) {
      if (q && !`${d.label} ${d.group ?? ''}`.toLowerCase().includes(q)) continue
      const name = d.group || 'Reports'
      let g = groups.find((x) => x.group === name)
      if (!g) {
        g = { group: name, items: [] }
        groups.push(g)
      }
      g.items.push(d)
    }
    return groups
  }, [defs, reportSearch])

  useEffect(() => {
    if (!def?.needs_supplier || !tenantId || !storeId) {
      setSupplierOptions([])
      return
    }
    let live = true
    const timer = window.setTimeout(() => {
      reportsService.suppliers(tenantId, storeId, supplierQuery, 50)
        .then((rows) => live && setSupplierOptions(rows))
        .catch(() => live && setSupplierOptions([]))
    }, 250)
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [def, tenantId, storeId, supplierQuery])

  const isRgSales = def?.key === 'rg-sales'

  const run = useCallback(() => {
    if (!def || !tenantId || (!storeId && !def.all_stores)) return
    setLoading(true)
    setError(null)
    const request = def.key === 'rg-sales'
      ? reportsService.rgSales(tenantId, rgStoreId, from, to, rgView, rgMeasure)
      : reportsService.run(def.key, tenantId, storeId, {
      from: def.needs_date_range ? from : undefined,
      to: def.needs_date_range ? to : undefined,
      dwell_days: def.needs_dwell_days ? Number(dwellDays) : undefined,
      supplier_code: def.needs_supplier ? supplierCode || undefined : undefined,
      division_code: def.needs_division ? division || undefined : undefined,
    })
    request
      .then(setResult)
      .catch((err) => {
        setResult(null)
        setError(err instanceof Error ? err.message : 'Failed to run report')
      })
      .finally(() => setLoading(false))
  }, [def, tenantId, storeId, rgStoreId, rgView, rgMeasure, from, to, dwellDays, supplierCode, division])

  const activeStoreId = isRgSales ? rgStoreId : storeId
  const storeCode = isRgSales && !rgStoreId ? 'ALL'
    : tenantStores.find((s) => s.store_id === activeStoreId)?.store_code ?? 'store'
  const storeName = isRgSales && !rgStoreId ? 'All stores'
    : tenantStores.find((s) => s.store_id === activeStoreId)?.store_name ?? storeCode
  const isEyrus = result?.report === 'eyrus-7day'
  const meta = (result?.meta ?? {}) as Record<string, unknown>

  const exportCsv = () => {
    if (!result) return
    const blob = new Blob([toCsv(result)], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${storeCode}_${result.report}${isRgSales ? `_${rgView}_${from}_${to}` : `_${iso(today)}`}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  // RG Life Sales image = the view that was run (from the result, not the
  // pickers, so a changed date before Run doesn't change the picture).
  const rgArgs = () => {
    const m = meta as { from?: string; to?: string; view?: RgSalesView; measure?: RgSalesMeasure }
    return [tenantId, rgStoreId, m.from ?? from, m.to ?? to, m.view ?? rgView, m.measure ?? rgMeasure] as const
  }
  const rgFileName = () => `RG_Sales_${String(meta.view ?? rgView)}_${storeCode}_${String(meta.from ?? from)}_${String(meta.to ?? to)}.png`
  const isRgResult = result?.report === 'rg-sales'

  const downloadImage = async () => {
    setImageBusy(true)
    try {
      if (isRgResult) {
        saveBlob(await reportsService.rgSalesImage(...rgArgs()), rgFileName())
        return
      }
      saveBlob(await reportsService.eyrusImage(tenantId, storeId), eyrusFileName(storeCode))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Image failed')
    } finally {
      setImageBusy(false)
    }
  }

  const buildImageFile = async () => {
    if (isRgResult) {
      return new File([await reportsService.rgSalesImage(...rgArgs())], rgFileName(), { type: 'image/png' })
    }
    const blob = await reportsService.eyrusImage(tenantId, storeId)
    return new File([blob], eyrusFileName(storeCode), { type: 'image/png' })
  }

  const buildCsvFile = async () => {
    if (!result) {
      throw new Error('Run a report before sending it to WhatsApp.')
    }
    const fileName = `${storeCode}_${result.report}_${iso(today)}.csv`
    return new File([toCsv(result)], fileName, { type: 'text/csv;charset=utf-8;' })
  }

  const canRun = Boolean(def && tenantId && (storeId || def.all_stores))

  return (
    <div className="rpt rpt-split">
      <aside className="rpt-list" aria-label="Reports">
        <input className="form-control form-control-sm rpt-list__search" placeholder="Search reports…" value={reportSearch} onChange={(e) => setReportSearch(e.target.value)} />
        <div className="rpt-list__scroll">
          {groupedDefs.map((g) => (
            <div key={g.group} className="rpt-list__group">
              <div className="rpt-list__label">{g.group}</div>
              {g.items.map((d) => (
                <button key={d.key} type="button" className={`rpt-list__item${d.key === reportKey ? ' is-active' : ''}`} onClick={() => { setReportKey(d.key); setResult(null); setError(null) }}>
                  {d.label}
                </button>
              ))}
            </div>
          ))}
          {groupedDefs.length === 0 && <div className="rpt-list__empty">No matching report</div>}
        </div>
      </aside>

      <section className="rpt-main">
      <div className="rpt-title">{def?.label ?? 'Reports'}</div>
      <FilterBar compact className="rpt-bar" ariaLabel="Report filters">
        <select className="form-select form-select-sm" aria-label="Tenant" value={tenantId} onChange={(e) => setTenantId(e.target.value)}>
          {tenants.length === 0 && <option value="">Loading…</option>}
          {tenants.map((t) => <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name}</option>)}
        </select>
        {isRgSales ? (
          <select className="form-select form-select-sm" aria-label="Store" value={rgStoreId} onChange={(e) => setRgStoreId(e.target.value)}>
            <option value="">All stores</option>
            {tenantStores.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_name}</option>)}
          </select>
        ) : (
          <select className="form-select form-select-sm" aria-label="Store" value={storeId} onChange={(e) => setStoreId(e.target.value)}>
            {tenantStores.length === 0 && <option value="">No stores</option>}
            {tenantStores.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_name}</option>)}
          </select>
        )}

        {def?.needs_date_range && (
          <>
            <label className="rpt-field"><span>From</span><input type="date" className="form-control form-control-sm" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
            <label className="rpt-field"><span>To</span><input type="date" className="form-control form-control-sm" value={to} onChange={(e) => setTo(e.target.value)} /></label>
          </>
        )}
        {isRgSales && (
          <>
            <label className="rpt-field"><span>View</span>
              <select className="form-select form-select-sm" value={rgView} onChange={(e) => setRgView(e.target.value as RgSalesView)}>
                <option value="summary">Store Summary</option>
                <option value="daily">Daily</option>
                <option value="products">Product-wise</option>
              </select>
            </label>
            {!rgStoreId && rgView !== 'summary' && (
              <label className="rpt-field"><span>Store columns</span>
                <select className="form-select form-select-sm" value={rgMeasure} onChange={(e) => setRgMeasure(e.target.value as RgSalesMeasure)}>
                  <option value="value">Sale Value</option>
                  <option value="qty">Qty</option>
                  <option value="margin">Margin</option>
                </select>
              </label>
            )}
          </>
        )}
        {def?.needs_dwell_days && (
          <label className="rpt-field"><span>Dwell days</span><input type="number" min={0} className="form-control form-control-sm rpt-num" value={dwellDays} onChange={(e) => setDwellDays(e.target.value)} /></label>
        )}
        {def?.needs_supplier && (
          <>
            <input className="form-control form-control-sm" placeholder="Search supplier…" value={supplierQuery} onChange={(e) => setSupplierQuery(e.target.value)} />
            <select className="form-select form-select-sm" aria-label="Supplier" value={supplierCode} onChange={(e) => setSupplierCode(e.target.value)}>
              <option value="">All suppliers</option>
              {supplierOptions.map((s) => <option key={s.supplier_code} value={s.supplier_code}>{s.supplier_name ?? s.supplier_code}</option>)}
            </select>
          </>
        )}
        {def?.needs_division && (
          <label className="rpt-field"><span>Division</span><input className="form-control form-control-sm rpt-num" value={division} onChange={(e) => setDivision(e.target.value)} /></label>
        )}

        <button className="btn btn-primary btn-sm" disabled={!canRun || loading} onClick={run}>
          <i className="bi bi-play-fill" /> {loading ? 'Running…' : 'Run'}
        </button>
        <button className="btn btn-outline-secondary btn-sm" disabled={!result || result.rows.length === 0} onClick={exportCsv}>
          <i className="bi bi-download" /> Export CSV
        </button>
        {def?.has_image && (
          <button className="btn btn-outline-secondary btn-sm" disabled={!(isEyrus || isRgResult) || result.rows.length === 0 || imageBusy} onClick={downloadImage}>
            <i className="bi bi-image" /> {imageBusy ? 'Building…' : 'Download image'}
          </button>
        )}
        <WhatsAppSendCard
          disabled={!result || result.rows.length === 0}
          title={def?.has_image ? 'Send sheet image to WhatsApp' : 'Send report to WhatsApp'}
          defaultCaption={isRgSales
            ? `RG LIFESCIENCES Sales | ${result?.title?.split(' · ').slice(1).join(' · ') ?? ''} | ${from} to ${to}`
            : def?.has_image
            ? eyrusCaption(storeName)
            : `Nexora ${isRgSales ? result?.title ?? def?.label : def?.label ?? 'Report'} | ${from}${to ? ` to ${to}` : ''}`}
          buildFile={def?.has_image ? buildImageFile : buildCsvFile}
          preferredTargetName={def?.has_image ? (meta.group_name as string | undefined) : undefined}
        />
        {isRgSales && (
          <RgSalesMdSend disabled={!isRgResult || !result?.rows.length} send={() => reportsService.rgSalesSendMd(...rgArgs())} />
        )}
        {def?.has_image && !isRgSales && (
          <button className="btn btn-outline-primary btn-sm" disabled={!tenantId} onClick={() => setShowAllStores((v) => !v)}>
            <i className="bi bi-shop" /> All stores
          </button>
        )}
      </FilterBar>

      {def?.has_image && !isRgSales && showAllStores && tenantId && (
        <EyrusStoresPanel tenantId={tenantId} onClose={() => setShowAllStores(false)} />
      )}
      {isEyrus && (
        <div className="rpt-eyrus-meta">
          <span>Product list: <b>{String(meta.warehouse ?? 'NMW')} · {String(meta.supplier ?? '')}</b> ({result.rows.length} listed)</span>
          {Number(meta.no_sale ?? 0) > 0 && <span className="eyr-chip eyr-dead">{String(meta.no_sale)} with stock, no sale in 7 days</span>}
          {Number(meta.skipped ?? 0) > 0 && <span>{String(meta.skipped)} left out (nil stock / not carried)</span>}
          <span>Group: <b>{meta.group_name ? String(meta.group_name) : 'not linked'}</b></span>
          <span className="eyr-legend">
            <i className="eyr-sold" /> Sold <i className="eyr-dead-soft" /> No sale, stock on hand
            <i className="eyr-nil" /> Nil stock <i className="eyr-low" /> Stock &lt; 7-day sale <i className="eyr-return" /> Return
            <i className="eyr-expiry" /> Short expiry / expired
          </span>
        </div>
      )}

      {error ? (
        <ErrorState description={error} onRetry={run} />
      ) : !result ? (
        <EmptyState icon="bi-bar-chart" title="Run a report" description="Choose a store, a report and its options, then press Run." />
      ) : result.rows.length === 0 ? (
        <EmptyState icon="bi-inbox" title="No data" description="This report returned no rows for the selected options." />
      ) : (
        <div className="rpt-tablewrap">
          <table className={`rpt-table${isEyrus ? ' rpt-eyrus' : ''}`}>
            <thead>
              <tr>{result.columns.map((c) => <th key={c.key} className={`rpt-${c.align}${isEyrus ? ` ${eyrusColClass(c.key)}` : ''}`}>{c.label}</th>)}</tr>
            </thead>
            <tbody>
              {result.rows.map((row, i) => (
                <tr key={i} className={isEyrus ? 'eyr-row' : undefined}>
                  {result.columns.map((c) => (
                    <td key={c.key} className={`rpt-${c.align}${isEyrus ? ` ${eyrusColClass(c.key)} ${eyrusCellClass(row, c.key)}` : ''}`}>
                      {cell(row[c.key], c)}
                    </td>
                  ))}
                </tr>
              ))}
              {result.summary && (
                <tr className="rpt-total">
                  {result.columns.map((c) => <td key={c.key} className={`rpt-${c.align}${isEyrus ? ` ${eyrusColClass(c.key)}` : ''}`}>{cell(result.summary![c.key], c)}</td>)}
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
      </section>
    </div>
  )
}
