import React from 'react';
import { PulseMonitor } from '../../ui/pulse/PulseMonitor.jsx';

// Header chip for Qty Check / Pending / Supplier Orders: shows whether the
// grid is this PC's saved copy (gridRowsCache.js) or fresh from the server,
// when each was taken, and reloads on click. By Supplier has its own chip
// (OrderCacheChip) for the HO order cache.

const hhmm = (ms) => (ms ? new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—');

function ago(ms) {
  const mins = Math.max(0, Math.round((Date.now() - ms) / 60000));
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const h = Math.floor(mins / 60);
  return `${h} h ${mins % 60} min ago`;
}

export function GridCacheChip({ info, refreshing, loading, onReload }) {
  let tone = 'muted';
  let label = 'No cache yet';
  let title = 'Rows are read from the server. After this load they are saved on this PC, so the next open is instant.';
  if (loading && !info) {
    tone = 'warn';
    label = 'Loading from server…';
    title = 'No saved copy on this PC yet for this store and tab — reading from the server. The rows are saved for next time.';
  } else if (info?.source === 'cache' && info.failed) {
    tone = 'bad';
    label = `⚡ Cache ${hhmm(info.at)} · server not reachable`;
    title = `Showing ${info.rows} rows saved on this PC at ${hhmm(info.at)} (${ago(info.at)}). The server could not be reached. Click to try again.`;
  } else if (info?.source === 'cache' || (refreshing && info)) {
    tone = 'warn';
    label = `⚡ Cache ${hhmm(info.at)} · updating…`;
    title = `Showing ${info.rows} rows saved on this PC at ${hhmm(info.at)} (${ago(info.at)}) while the latest rows load from the server.`;
  } else if (info?.source === 'live') {
    tone = 'good';
    label = `✓ Live ${hhmm(info.at)}${info.hadCache ? ' · cache used' : ' · cached'}`;
    title = `${info.rows} rows read from the server at ${hhmm(info.at)}${info.hadCache ? ' — the saved copy was shown instantly while they loaded' : ''}. Saved on this PC so the next open is instant. Click to reload from the server.`;
  }
  return (
    <button type="button" className={`pw-cache-chip is-${tone}`} title={title} onClick={onReload}
      aria-label={`Data source: ${label}. Reload`}>
      {(refreshing || (loading && !info)) && <PulseMonitor size="xs" label="Updating the saved copy" />}
      {label}
    </button>
  );
}
