import { useLocation } from 'react-router-dom'
import { findDestination } from '../sidebar/navLookup'
import { NAV_ACCENTS, accentStyle, destinationAccent } from '../sidebar/navAccent'

export interface PageMeta {
  /** bootstrap-icons class, e.g. `bi-cart-check`. */
  icon: string
  accent: string
  label: string | null
}

/**
 * The sidebar icon + accent for the current route, so the title tile always
 * matches the menu item. Pages not in the nav fall back to `fallbackIcon`.
 */
export function usePageMeta(fallbackIcon = 'bi-app'): PageMeta {
  const { pathname } = useLocation()
  const destination = findDestination(pathname)
  if (!destination) return { icon: fallbackIcon, accent: NAV_ACCENTS[0], label: null }
  return { icon: destination.icon, accent: destinationAccent(destination.to), label: destination.label }
}

interface PageIconProps {
  /** Used only when the current route isn't a sidebar destination. */
  fallbackIcon?: string
  size?: 'sm' | 'md'
}

/** Tinted icon tile shown before a page title — always the sidebar's icon. */
export function PageIcon({ fallbackIcon, size = 'md' }: PageIconProps) {
  const { icon, accent } = usePageMeta(fallbackIcon)
  return (
    <span
      className={`nx-page-icon nx-page-icon--${size}`}
      style={{ ...accentStyle(accent), ['--nx-page-accent' as string]: accent }}
      aria-hidden="true"
    >
      <i className={`bi ${icon}`} />
    </span>
  )
}
