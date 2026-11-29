import React from 'react';
import { Icon } from './icons.jsx';
import dashboard from '../assets/ai/icon-dashboard.webp';
import inventory from '../assets/ai/icon-inventory.webp';
import procurement from '../assets/ai/icon-procurement.webp';
import reports from '../assets/ai/icon-reports.webp';
import ai from '../assets/ai/icon-ai.webp';
import admin from '../assets/ai/icon-admin.webp';
import supplier from '../assets/ai/icon-supplier.webp';
import search from '../assets/ai/icon-search.webp';
import boxes from '../assets/ai/icon-boxes.webp';
import chart from '../assets/ai/icon-chart.webp';
import edit from '../assets/ai/icon-edit.webp';
import settings from '../assets/ai/icon-settings.webp';
import network from '../assets/ai/icon-network.webp';
import tags from '../assets/ai/icon-tags.webp';
import workspace from '../assets/ai/icon-workspace.webp';
import archive from '../assets/ai/icon-archive.webp';
import bolt from '../assets/ai/icon-bolt.webp';
import pause from '../assets/ai/icon-pause.webp';
import monitor from '../assets/ai/icon-monitor.webp';
import chat from '../assets/ai/icon-chat.webp';
import scan from '../assets/ai/icon-scan.webp';
import key from '../assets/ai/icon-key.webp';
import inbox from '../assets/ai/icon-inbox.webp';
import identity from '../assets/ai/icon-identity.webp';

// 3D glass icons generated for the nav groups (OpenAI gpt-image-1.5, 2026-11; second batch 2026-11-28;
// recolored to per-icon multicolor palettes via OpenAI image edits 2026-11-29).
// Keyed by the same names the line-icon set uses, so callers can pass a
// nav group's `icon` straight through; anything without a 3D version
// falls back to the line icon.
const ICONS_3D = Object.freeze({
  dashboard, inventory, procurement, reports, spark: ai, admin,
  supplier, search, boxes, chart, edit, settings, network, tags, workspace, archive,
  bolt, pause, monitor, chat, scan, key, inbox, identity,
});

export function has3DIcon(name) {
  return Boolean(ICONS_3D[name]);
}

export function Icon3D({ name, size = 20, className = '' }) {
  const src = ICONS_3D[name];
  if (!src) return <Icon name={name} size={size} className={className} />;
  return (
    <img
      className={`ntm-icon3d ${className}`.trim()}
      src={src}
      width={size}
      height={size}
      alt=""
      draggable="false"
    />
  );
}
