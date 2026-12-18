import React from 'react';
import { PulseMonitor } from '../../ui/pulse/PulseMonitor.jsx';

// Mid-screen loading: the same bedside-monitor beat as every other long task.
export function LoadingState({ label = 'Loading…' }) {
  return (
    <div className="ntm-state ntm-state--loading" role="status">
      <PulseMonitor size="md" label={label} />
      <span>{label}</span>
    </div>
  );
}
