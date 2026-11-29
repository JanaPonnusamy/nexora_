import { useRef, useState } from 'react'
import { useAsyncData } from '../../hooks/useAsyncData'
import { legacyOrderService, type OrderCacheMonitorRow } from '../../services/legacyOrderService'
import { EmptyState } from '../common/EmptyState'
import { ErrorState } from '../common/ErrorState'
import { TableSkeleton } from '../common/TableSkeleton'
import { formatDateTime } from '../../utils/format'
import { SxChip, SxStat, type Tone } from './ui'

const writebackTone = (status?: string | null): Tone =>
  status === 'ok' ? 'success' : status === 'failed' ? 'danger' : 'muted'

function ageLabel(seconds?: number) {
  if (seconds === undefined || seconds === null) return '—'
  if (seconds < 60) return `${seconds}s ago`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}

type CardState = 'empty' | 'bad' | 'warn' | 'good'

// Columns that leave no half-empty last row for small fleets (6 → 3×2).
function gridColumns(count: number): number {
  if (count <= 3) return Math.max(1, count)
  if (count === 4) return 2
  if (count <= 6) return 3
  return 4
}

// Order cache monitor (Sync > Order Cache Monitor): one card per store's local
// SQLite order cache -- file age, last write-back status/time, how many
// order_lines rows have a local edit not yet synced (updated_at > synced_at),
// and connection status. Force actions (pull/push/export/send/import) all
// reuse the same backend endpoints the automatic Order Process path uses, so
// there is one behavior whether a drain happens automatically or by hand.
export function OrderCacheMonitor() {
  const monitorQuery = useAsyncData(() => legacyOrderService.orderCacheMonitorAll())
  const [busy, setBusy] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [importTarget, setImportTarget] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const rows: OrderCacheMonitorRow[] = monitorQuery.data?.stores ?? []

  async function withBusy(key: string, fn: () => Promise<string>) {
    setBusy(key)
    setMessage(null)
    setError(null)
    try {
      setMessage(await fn())
      await monitorQuery.reload()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Action failed')
    } finally {
      setBusy(null)
    }
  }

  const forcePull = (storeName: string) =>
    withBusy(`pull:${storeName}`, async () => {
      await legacyOrderService.orderCacheForcePull(storeName)
      return `${storeName}: cache rebuilt from central.`
    })

  const forcePush = (storeName: string) =>
    withBusy(`push:${storeName}`, async () => {
      const result = await legacyOrderService.orderCacheForcePush(storeName)
      if (!result.ok) throw new Error(result.error || 'Write-back did not drain.')
      return `${storeName}: ${result.applied} edit(s) pushed to HO.`
    })

  const exportFile = (storeName: string) =>
    withBusy(`export:${storeName}`, async () => {
      const blob = await legacyOrderService.orderCacheExport(storeName)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `order_cache_${storeName}.sqlite`
      link.click()
      URL.revokeObjectURL(url)
      return `${storeName}: cache file downloaded.`
    })

  const sendFile = (storeName: string, channel: 'whatsapp' | 'email') =>
    withBusy(`send:${storeName}`, async () => {
      const result = await legacyOrderService.orderCacheSend(storeName, channel)
      if (!result.ok) throw new Error(result.error || `Send via ${channel} failed.`)
      return `${storeName}: cache file sent via ${channel}.`
    })

  function openImportPicker(storeName: string) {
    setImportTarget(storeName)
    fileInputRef.current?.click()
  }

  async function onImportFileChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file || !importTarget) return
    const storeName = importTarget
    setImportTarget(null)
    await withBusy(`import:${storeName}`, async () => {
      const result = await legacyOrderService.orderCacheImport(storeName, file)
      if (!result.writeback.ok) throw new Error(result.writeback.error || 'Imported, but write-back did not drain.')
      return `${storeName}: imported and ${result.writeback.applied} edit(s) pushed to HO.`
    })
  }

  if (monitorQuery.isLoading) return <TableSkeleton rows={6} columns={7} />
  if (monitorQuery.error) {
    return (
      <ErrorState
        title="Could not load order cache status"
        description={monitorQuery.error}
        onRetry={() => { void monitorQuery.reload() }}
      />
    )
  }
  if (!rows.length) {
    return (
      <EmptyState
        icon="bi-sd-card"
        title="No active stores"
        description="No active stores were found, or the local order cache feature is disabled (LEGACY_ORDER_CACHE_ENABLED)."
      />
    )
  }

  const present = rows.filter((r) => r.exists)
  const unsyncedTotal = present.reduce((sum, r) => sum + (r.unsynced_row_count ?? 0), 0)
  const issues = present.filter((r) => r.connection_status === 'broken' || r.last_writeback_status === 'failed').length

  return (
    <div className="ocm">
      <div className="ocm-stats">
        <SxStat icon="bi-shop" tone="indigo" value={rows.length} label="Active Stores" sub="Monitored by the cache" />
        <SxStat icon="bi-sd-card" tone="teal" value={present.length} label="Cache Files" sub={`${rows.length - present.length} not created yet`} />
        <SxStat icon="bi-hourglass-split" tone={unsyncedTotal ? 'warning' : 'success'} value={unsyncedTotal} label="Unsynced Rows" sub={unsyncedTotal ? 'Local edits waiting for HO' : 'Everything pushed'} />
        <SxStat icon="bi-exclamation-triangle" tone={issues ? 'danger' : 'success'} value={issues} label="Issues" sub={issues ? 'Broken link or failed write-back' : 'All healthy'} />
      </div>

      <section className="ocm-panel">
        <header className="ocm-panel__head">
          <h3><i className="bi bi-hdd-stack" aria-hidden="true" />Store Caches</h3>
          <span className="ocm-dim">Pull rebuilds from central · Push drains local edits to HO · file actions are the offline fallback</span>
          <button type="button" className="ocm-act ocm-act--refresh" onClick={() => { void monitorQuery.reload() }} title="Refresh">
            <i className="bi bi-arrow-clockwise" aria-hidden="true" />Refresh
          </button>
        </header>
        <input ref={fileInputRef} type="file" accept=".sqlite,.db" hidden onChange={(e) => { void onImportFileChosen(e) }} />
        {(message || error) && (
          <div className={`ocm-notice ocm-notice--${error ? 'danger' : 'success'}`} role="status">
            <i className={`bi ${error ? 'bi-exclamation-octagon-fill' : 'bi-check-circle-fill'}`} aria-hidden="true" />
            <span>{error ?? message}</span>
            <button type="button" onClick={() => { setMessage(null); setError(null) }} aria-label="Dismiss">
              <i className="bi bi-x-lg" aria-hidden="true" />
            </button>
          </div>
        )}

        <div className="ocm-grid" style={{ '--ocm-cols': gridColumns(rows.length) } as React.CSSProperties}>
          {rows.map((row) => {
            const pending = row.unsynced_row_count ?? 0
            const broken = row.connection_status === 'broken'
            const failed = row.last_writeback_status === 'failed'
            const state: CardState = !row.exists ? 'empty' : broken || failed ? 'bad' : pending > 0 ? 'warn' : 'good'
            const stateLabel: Record<CardState, string> = {
              empty: 'No cache file',
              bad: broken ? 'Connection broken' : 'Write-back failed',
              warn: `${pending} pending`,
              good: 'In sync',
            }
            const isBusy = (key: string) => busy === `${key}:${row.store_name}`
            return (
              <article key={row.store_name} className={`ocm-store ocm-store--${state}`}>
                <header className="ocm-store__head">
                  <span className="ocm-store__avatar"><i className="bi bi-shop" aria-hidden="true" /></span>
                  <div className="ocm-store__title">
                    <strong>{row.store_name}</strong>
                    <span title={row.file_created_at}>
                      {row.exists ? `Cache created ${ageLabel(row.file_age_seconds)}` : 'Cache not built yet'}
                    </span>
                  </div>
                  <span className="ocm-store__state"><span className="ocm-store__dot" />{stateLabel[state]}</span>
                </header>

                {row.exists ? (
                  <div className="ocm-store__stats">
                    <div className="ocm-kv ocm-kv--blue"><span>Rows</span><strong>{(row.row_count ?? 0).toLocaleString()}</strong></div>
                    <div className={`ocm-kv ${pending ? 'ocm-kv--amber' : 'ocm-kv--green'}`}><span>Unsynced</span><strong>{pending}</strong></div>
                    <div className={`ocm-kv ${broken ? 'ocm-kv--red' : 'ocm-kv--green'}`}><span>Link</span><strong>{broken ? 'Broken' : 'OK'}</strong></div>
                  </div>
                ) : (
                  <div className="ocm-store__empty">
                    <i className="bi bi-database-add" aria-hidden="true" />
                    <span>No local cache on this store yet. <b>Pull</b> to build it from central.</span>
                  </div>
                )}

                <div className="ocm-flow" aria-label="Central to cache to HO">
                  <span className="ocm-flow__node ocm-flow__node--ok"><i className="bi bi-database" aria-hidden="true" />Central</span>
                  <span className={`ocm-flow__link ocm-flow__link--pull${row.exists ? ' is-on' : ''}`}><em>Pull</em></span>
                  <span className={`ocm-flow__node${row.exists ? ' ocm-flow__node--ok' : ' ocm-flow__node--off'}`}><i className="bi bi-sd-card" aria-hidden="true" />Cache</span>
                  <span className={`ocm-flow__link ocm-flow__link--push${row.exists ? (broken || failed ? ' is-bad' : pending ? ' is-warn' : ' is-on') : ''}`}><em>{pending ? `${pending} to push` : 'Push'}</em></span>
                  <span className={`ocm-flow__node${!row.exists ? ' ocm-flow__node--off' : broken ? ' ocm-flow__node--bad' : ' ocm-flow__node--ok'}`}><i className="bi bi-building" aria-hidden="true" />HO</span>
                </div>

                <div className="ocm-store__wb">
                  <span className="ocm-dim">Last write-back</span>
                  {row.exists ? (
                    <>
                      <SxChip tone={writebackTone(row.last_writeback_status)}>{row.last_writeback_status ?? 'never'}</SxChip>
                      {row.last_writeback_at && <span className="ocm-dim">{formatDateTime(row.last_writeback_at)}</span>}
                    </>
                  ) : <span className="ocm-dim">—</span>}
                  {row.last_writeback_error && <div className="ocm-err" title={row.last_writeback_error}>{row.last_writeback_error}</div>}
                </div>

                <footer className="ocm-store__actions">
                  <ActBtn kind="pull" icon="bi-cloud-download" label="Pull" title="Force pull: rebuild cache from central now"
                    busy={isBusy('pull')} onClick={() => { void forcePull(row.store_name) }} />
                  <ActBtn kind="push" icon="bi-cloud-upload" label="Push" title="Force push: drain pending write-back to HO now"
                    busy={isBusy('push')} onClick={() => { void forcePush(row.store_name) }} />
                  <span className="ocm-store__sep" />
                  <ActBtn kind="file" icon="bi-download" title="Download the raw .sqlite cache file"
                    busy={isBusy('export')} disabled={!row.exists} onClick={() => { void exportFile(row.store_name) }} />
                  <ActBtn kind="wa" icon="bi-whatsapp" title="Send cache file via WhatsApp (offline fallback)"
                    busy={isBusy('send')} disabled={!row.exists} onClick={() => { void sendFile(row.store_name, 'whatsapp') }} />
                  <ActBtn kind="import" icon="bi-upload" title="Import a cache file received by mail/WhatsApp"
                    busy={isBusy('import')} onClick={() => openImportPicker(row.store_name)} />
                </footer>
              </article>
            )
          })}
        </div>
      </section>
    </div>
  )
}

function ActBtn({ kind, icon, label, title, busy, disabled, onClick }: {
  kind: 'pull' | 'push' | 'file' | 'wa' | 'import'; icon: string; label?: string; title: string
  busy?: boolean; disabled?: boolean; onClick: () => void
}) {
  return (
    <button
      type="button"
      className={`ocm-act ocm-act--${kind}${label ? '' : ' ocm-act--icon'}`}
      title={title}
      aria-label={title}
      disabled={busy || disabled}
      onClick={onClick}
    >
      {busy ? <span className="spinner-border spinner-border-sm" aria-hidden="true" /> : <i className={`bi ${icon}`} aria-hidden="true" />}
      {label}
    </button>
  )
}
