// One centred "working" card for the whole app (exports). A page calls
// useBusyCard(exporting, 'Exporting …') and BusyCardHost (mounted once in
// AppShell) shows the card above the grid while any registered task runs.
import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { PulseMonitor } from './PulseMonitor.jsx';

const SHOW_AFTER_MS = 250; // an instant export never flashes the card

const tasks = new Map(); // id -> { label, since }
const listeners = new Set();
let snapshot = [];
let nextId = 1;

function emit() {
  snapshot = [...tasks.values()];
  listeners.forEach((fn) => fn());
}

function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Show the centred card while `active` is true. */
export function useBusyCard(active, label = 'Working…') {
  const idRef = useRef(0);
  if (!idRef.current) { idRef.current = nextId; nextId += 1; }
  useEffect(() => {
    if (!active) return undefined;
    const id = idRef.current;
    tasks.set(id, { label, since: Date.now() });
    emit();
    return () => { tasks.delete(id); emit(); };
  }, [active, label]);
}

function Elapsed({ since }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const s = Math.max(0, Math.floor((now - since) / 1000));
  return `${s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`} elapsed`;
}

export function BusyCardHost() {
  const list = useSyncExternalStore(subscribe, () => snapshot);
  const [shown, setShown] = useState(false);
  useEffect(() => {
    if (!list.length) { setShown(false); return undefined; }
    const t = setTimeout(() => setShown(true), SHOW_AFTER_MS);
    return () => clearTimeout(t);
  }, [list.length]);
  if (!shown || !list.length) return null;
  const first = list[0];
  return (
    <div className="ntm-busy-layer" role="status" aria-live="polite">
      <div className="ntm-busy-card">
        <h3 className="ntm-busy-card__title">{first.label}</h3>
        <PulseMonitor size="lg" label={first.label} main="Please wait" sub={<Elapsed since={first.since} />} />
        {list.length > 1 && <span className="ntm-busy-card__more">+{list.length - 1} more running</span>}
      </div>
    </div>
  );
}
