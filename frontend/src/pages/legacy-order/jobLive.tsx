import { useEffect, useRef } from 'react'
import type { LegacyJob } from '../../types/legacyOrder'

/* Shared bits for showing a legacy-order job that may have been started
   somewhere else (MediQ, another browser, the evening/morning scheduler). */

export function jobOrigin(job: Pick<LegacyJob, 'source' | 'started_by'>): { label: string; icon: string; tone: string } {
  const who = job.started_by ? ` · ${job.started_by}` : ''
  const source = (job.source ?? '').toLowerCase()
  if (source === 'mediq') return { label: `MediQ${who}`, icon: 'bi-pc-display', tone: 'mediq' }
  if (source === 'web') return { label: `Web${who}`, icon: 'bi-globe2', tone: 'web' }
  if (job.started_by) return { label: job.started_by, icon: 'bi-person', tone: 'web' }
  return { label: 'Scheduled', icon: 'bi-clock', tone: 'auto' }
}

export function JobOriginTag({ job }: { job: Pick<LegacyJob, 'source' | 'started_by'> }) {
  const o = jobOrigin(job)
  return (
    <span className={`lo-origin lo-origin--${o.tone}`} title={`Started from ${o.label}`}>
      <i className={`bi ${o.icon}`} aria-hidden="true" />{o.label}
    </span>
  )
}

/** Job log that follows the newest line while the job is running. */
export function LiveJobLog({ job, className = 'lo-log', openWhileRunning = true }: {
  job: LegacyJob; className?: string; openWhileRunning?: boolean
}) {
  const listRef = useRef<HTMLOListElement | null>(null)
  const running = job.status === 'running'
  const count = job.log.length

  useEffect(() => {
    const el = listRef.current
    if (el && running) el.scrollTop = el.scrollHeight
  }, [count, running])

  return (
    <details className={className} open={openWhileRunning && running ? true : undefined}>
      <summary>
        {running && <span className="lo-live-dot" aria-hidden="true" />}
        {count} log entries{running ? ' · live' : ''}
      </summary>
      <ol ref={listRef}>
        {job.log.map((entry, index) => (
          <li key={`${entry.at}-${index}`}><time>{entry.at.split('T')[1] ?? entry.at}</time>{entry.message}</li>
        ))}
      </ol>
    </details>
  )
}
