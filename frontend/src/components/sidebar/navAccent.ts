import type { CSSProperties } from 'react'
import { NAV_ENTRIES } from './navConfig'
import { NAV_DESTINATIONS } from './navLookup'

/** Multi-accent palette shared by sidebar icons, flyout icons and page-title
 *  tiles, so a page's title icon always matches its menu icon's colour. */
export const NAV_ACCENTS = [
  '#4c6ef5', // indigo
  '#0ea5e9', // sky
  '#16a34a', // green
  '#f59e0b', // amber
  '#8b5cf6', // violet
  '#e11d48', // rose
  '#0d9488', // teal
  '#ea580c', // orange
  '#2563eb', // blue
  '#c026d3', // fuchsia
] as const

const at = (i: number) => NAV_ACCENTS[((i % NAV_ACCENTS.length) + NAV_ACCENTS.length) % NAV_ACCENTS.length]

/** Accent for a destination route (falls back to the first accent). */
export function destinationAccent(to: string): string {
  const i = NAV_DESTINATIONS.findIndex((d) => d.to === to)
  return at(Math.max(0, i))
}

/** Accent for a top-level sidebar entry (group label or link route). */
export function entryAccent(key: string): string {
  const i = NAV_ENTRIES.findIndex((e) => (e.kind === 'link' ? e.to === key : e.label === key))
  return at(Math.max(0, i) * 3 + 1) // stride 3 so adjacent rows never share a hue family
}

/** Inline style for a two-stop gradient icon (accent → next hue). */
export function accentStyle(accent: string): CSSProperties {
  const next = at(NAV_ACCENTS.indexOf(accent as (typeof NAV_ACCENTS)[number]) + 1)
  return { '--nav-accent': accent, '--nav-accent-2': next } as CSSProperties
}
