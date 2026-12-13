import { useEffect, useState } from 'react'
import { ApiError } from '../../services/apiClient'
import { reportsService } from '../../services/reportsService'
import { whatsappService } from '../../services/whatsappService'
import type { EyrusStore } from '../../types/reports'

type Status = { state: 'idle' | 'busy' | 'done' | 'error'; text: string }

const today = () => new Date().toISOString().slice(0, 10)

export const eyrusFileName = (storeCode: string) => `${storeCode}_RG_7day_${today()}.png`
export const eyrusCaption = (storeName: string) =>
  `RG LIFESCIENCES – last 7 days sales | ${storeName} | ${today()}`

export function saveBlob(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = fileName
  a.click()
  URL.revokeObjectURL(url)
}

const message = (err: unknown, fallback: string) =>
  err instanceof ApiError || err instanceof Error ? err.message : fallback

/** Every retail store's EYRUS (RG LIFESCIENCES) 7-day sheet: download each
 *  PNG, or send each one to that store's own WhatsApp group. */
export function EyrusStoresPanel({ tenantId, onClose }: { tenantId: string; onClose: () => void }) {
  const [stores, setStores] = useState<EyrusStore[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [status, setStatus] = useState<Record<string, Status>>({})
  const [running, setRunning] = useState(false)

  useEffect(() => {
    setLoading(true)
    reportsService.eyrusStores(tenantId)
      .then(setStores)
      .catch((err) => setError(message(err, 'Unable to load stores.')))
      .finally(() => setLoading(false))
  }, [tenantId])

  const mark = (storeId: string, s: Status) => setStatus((cur) => ({ ...cur, [storeId]: s }))

  const download = async (s: EyrusStore) => {
    mark(s.store_id, { state: 'busy', text: 'Building image…' })
    try {
      saveBlob(await reportsService.eyrusImage(tenantId, s.store_id), eyrusFileName(s.store_code))
      mark(s.store_id, { state: 'done', text: 'Downloaded' })
    } catch (err) {
      mark(s.store_id, { state: 'error', text: message(err, 'Image failed') })
    }
  }

  const send = async (s: EyrusStore, profileId: string) => {
    if (!s.group_name) {
      mark(s.store_id, { state: 'error', text: 'No WhatsApp group linked' })
      return
    }
    mark(s.store_id, { state: 'busy', text: `Sending to ${s.group_name}… (about 40 s)` })
    try {
      const blob = await reportsService.eyrusImage(tenantId, s.store_id)
      const file = new File([blob], eyrusFileName(s.store_code), { type: 'image/png' })
      const r = await whatsappService.sendChatFile(profileId, s.group_name, eyrusCaption(s.store_name), file)
      // A failed send also comes back as 200 -- only "sent" is done.
      if (r.status === 'sent') mark(s.store_id, { state: 'done', text: `Sent to ${s.group_name}` })
      else if (r.status === 'queued_desktop') mark(s.store_id, { state: 'done', text: 'Queued: your Stock Client WhatsApp sends it' })
      else mark(s.store_id, { state: 'error', text: r.message || 'Send failed' })
    } catch (err) {
      mark(s.store_id, { state: 'error', text: message(err, 'Send failed') })
    }
  }

  const defaultProfile = async () => {
    const state = await whatsappService.getState()
    const id = state.capabilities.default_profile_id || state.profiles[0]?.profile_id
    if (!id) throw new Error('No WhatsApp profile is set up on this HO.')
    return id
  }

  const runAll = async (action: 'download' | 'send') => {
    setRunning(true)
    setError('')
    try {
      const profileId = action === 'send' ? await defaultProfile() : ''
      for (const s of stores) {
        if (action === 'send') await send(s, profileId)
        else await download(s)
      }
    } catch (err) {
      setError(message(err, 'WhatsApp is not available.'))
    } finally {
      setRunning(false)
    }
  }

  // One send at a time: a send takes ~40 s, and buttons left enabled meanwhile
  // sent NMC/NMA their sheet twice (2026-12-06).
  const sendOne = async (s: EyrusStore) => {
    setRunning(true)
    setError('')
    try {
      await send(s, await defaultProfile())
    } catch (err) {
      setError(message(err, 'WhatsApp is not available.'))
    } finally {
      setRunning(false)
    }
  }

  return (
    <div className="rpt-eyrus-panel">
      <div className="rpt-eyrus-panel__head">
        <div>
          <strong>All stores – RG LIFESCIENCES 7-day sheets</strong>
          <small>Product list from NMW (RG by GSTIN), matched to each store’s own products.</small>
        </div>
        <div className="rpt-eyrus-panel__actions">
          <button type="button" className="btn btn-outline-secondary btn-sm" disabled={running || !stores.length} onClick={() => runAll('download')}>
            <i className="bi bi-images" /> Download all
          </button>
          <button type="button" className="btn btn-success btn-sm" disabled={running || !stores.length} onClick={() => runAll('send')}>
            <i className="bi bi-whatsapp" /> Send all to store groups
          </button>
          <button type="button" className="btn btn-link btn-sm" onClick={onClose} aria-label="Close">
            <i className="bi bi-x-lg" />
          </button>
        </div>
      </div>
      {error && <div className="alert alert-danger py-1 px-2 mb-2 small">{error}</div>}
      {loading ? (
        <div className="small text-muted">Loading stores…</div>
      ) : (
        <table className="rpt-table rpt-eyrus-panel__table">
          <thead>
            <tr><th>Store</th><th>WhatsApp group</th><th>Status</th><th /></tr>
          </thead>
          <tbody>
            {stores.map((s) => {
              const st = status[s.store_id]
              return (
                <tr key={s.store_id}>
                  <td><strong>{s.store_code}</strong> {s.store_name}</td>
                  <td>{s.group_name ?? <span className="text-danger">not linked</span>}</td>
                  <td className={st?.state === 'error' ? 'text-danger' : st?.state === 'done' ? 'text-success' : 'text-muted'}>
                    {st?.text ?? ''}
                  </td>
                  <td className="rpt-right">
                    <button type="button" className="btn btn-outline-secondary btn-sm me-1" disabled={running || st?.state === 'busy'} onClick={() => download(s)}>
                      <i className="bi bi-image" /> Image
                    </button>
                    <button type="button" className="btn btn-outline-success btn-sm" disabled={running || st?.state === 'busy' || !s.group_name} onClick={() => sendOne(s)}>
                      <i className="bi bi-whatsapp" /> Send
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
    </div>
  )
}
