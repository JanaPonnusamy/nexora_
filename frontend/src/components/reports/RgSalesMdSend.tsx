import { useEffect, useState } from 'react'
import { ApiError } from '../../services/apiClient'
import { reportsService } from '../../services/reportsService'
import type { RgSalesSettings } from '../../types/reports'

const message = (err: unknown, fallback: string) =>
  err instanceof ApiError || err instanceof Error ? err.message : fallback

const shown = (phone: string) => (phone.length === 12 && phone.startsWith('91') ? `+91 ${phone.slice(2, 7)} ${phone.slice(7)}` : `+${phone}`)

/** RG Life Sales: send the on-screen view's image to the saved MD mobile,
 *  straight from HO's WhatsApp, and edit that number. */
export function RgSalesMdSend({ disabled, send }: { disabled: boolean; send: () => Promise<{ sent_to: string }> }) {
  const [md, setMd] = useState<RgSalesSettings>({ md_name: 'MD', md_phone: '' })
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<RgSalesSettings>(md)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null)

  useEffect(() => {
    reportsService.rgSalesSettings().then(setMd).catch(() => undefined)
  }, [])

  const save = async () => {
    setBusy(true)
    try {
      const saved = await reportsService.saveRgSalesSettings(draft)
      setMd(saved)
      setEditing(false)
      setStatus({ ok: true, text: saved.md_phone ? `Saved ${saved.md_name} ${shown(saved.md_phone)}` : 'MD number cleared' })
    } catch (err) {
      setStatus({ ok: false, text: message(err, 'Save failed') })
    } finally {
      setBusy(false)
    }
  }

  const sendNow = async () => {
    setBusy(true)
    setStatus({ ok: true, text: `Sending to ${md.md_name}… (about 40 s)` })
    try {
      const r = await send()
      setStatus({ ok: true, text: `Sent to ${r.sent_to} on WhatsApp` })
    } catch (err) {
      setStatus({ ok: false, text: message(err, 'Send failed') })
    } finally {
      setBusy(false)
    }
  }

  if (editing) {
    return (
      <span className="rpt-md">
        <input className="form-control form-control-sm rpt-md__name" placeholder="Name" value={draft.md_name}
          onChange={(e) => setDraft({ ...draft, md_name: e.target.value })} />
        <input className="form-control form-control-sm rpt-md__phone" placeholder="MD mobile (10 digits)" inputMode="tel"
          value={draft.md_phone} onChange={(e) => setDraft({ ...draft, md_phone: e.target.value })} />
        <button className="btn btn-primary btn-sm" disabled={busy} onClick={save}>Save</button>
        <button className="btn btn-outline-secondary btn-sm" disabled={busy} onClick={() => setEditing(false)}>Cancel</button>
      </span>
    )
  }

  return (
    <span className="rpt-md">
      <button className="btn btn-success btn-sm" disabled={disabled || busy || !md.md_phone} onClick={sendNow}
        title={md.md_phone ? `Send the image to ${md.md_name} ${shown(md.md_phone)} from HO's WhatsApp` : 'Save the MD mobile number first'}>
        <i className="bi bi-whatsapp" /> {busy ? 'Sending…' : `Send to ${md.md_name}`}
      </button>
      <button className="btn btn-outline-secondary btn-sm" disabled={busy} title="MD mobile number"
        onClick={() => { setDraft({ ...md, md_phone: md.md_phone.replace(/^91(?=\d{10}$)/, '') }); setEditing(true) }}>
        <i className="bi bi-telephone" /> {md.md_phone ? shown(md.md_phone) : 'Add MD number'}
      </button>
      {status && <span className={`rpt-md__status${status.ok ? '' : ' is-error'}`}>{status.text}</span>}
    </span>
  )
}
