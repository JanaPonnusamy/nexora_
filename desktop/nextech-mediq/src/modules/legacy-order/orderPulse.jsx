// Order Process progress in the Status column: the shared bedside monitor
// (ui/pulse/PulseMonitor.jsx) driven by the job's steps. A new step, log line
// or message keeps the beat steady; a job that stops moving turns amber.
import React from 'react';
import { PulseMonitor } from '../../ui/pulse/PulseMonitor.jsx';

export function OrderPulse({ job }) {
  const total = job?.total_steps || 0;
  const step = job?.step || 0;
  return (
    <PulseMonitor
      pct={total ? (step / total) * 100 : null}
      main={total ? undefined : '…'}
      sub={total ? `${step}/${total}` : 'starting'}
      moveKey={`${step}:${job?.log?.length || 0}:${job?.message || ''}`}
      label="Order Process"
    />
  );
}
