import { useEffect, useState } from 'react'
import type { RefObject } from 'react'

/** Routes laid out at a fixed design width and zoomed to fit, instead of
 *  reflowing, when the window narrows. Procurement first; add prefixes as other
 *  modules are migrated. */
const FIT_PREFIXES = ['/procurement']

/** Below this the device is a phone/tablet and the responsive layout applies. */
const MIN_FIT_VIEWPORT = 768

function readDesignWidth(): number {
  const raw = getComputedStyle(document.documentElement).getPropertyValue('--nx-fit-width')
  const n = parseFloat(raw)
  return Number.isFinite(n) && n > 0 ? n : 1240
}

/**
 * Returns the zoom factor (< 1) to apply to the routed page, or null when the
 * page should render at natural size. Measured from the main element's content
 * box so the sidebar and gutters are accounted for.
 */
export function useFitScale(mainRef: RefObject<HTMLElement | null>, pathname: string): number | null {
  const enabled = FIT_PREFIXES.some((p) => pathname === p || pathname.startsWith(`${p}/`))
  const [zoom, setZoom] = useState<number | null>(null)

  useEffect(() => {
    const el = mainRef.current
    if (!enabled || !el) {
      setZoom(null)
      return
    }
    const measure = () => {
      if (window.innerWidth < MIN_FIT_VIEWPORT) return setZoom(null)
      const cs = getComputedStyle(el)
      const inner = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)
      const design = readDesignWidth()
      const next = inner < design ? Math.max(0.6, Math.floor((inner / design) * 1000) / 1000) : null
      setZoom((prev) => (prev === next ? prev : next))
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [enabled, mainRef])

  return enabled ? zoom : null
}
