import { useEffect, useState } from 'react'

/** Moving between pages without reloading. Links to this site go through `navigate`, and so do Back and Forward. */
const listeners = new Set<() => void>()

export function navigate(to: string) {
  if (to !== window.location.pathname + window.location.search) {
    window.history.pushState(null, '', to)
    window.scrollTo(0, 0)
  }
  listeners.forEach((update) => update())
}

export function usePath() {
  const [path, setPath] = useState(window.location.pathname)
  useEffect(() => {
    const update = () => setPath(window.location.pathname)
    listeners.add(update)
    window.addEventListener('popstate', update)
    return () => { listeners.delete(update); window.removeEventListener('popstate', update) }
  }, [])
  return path
}

// One listener for every link: same-site links change the page in place; new-tab clicks, downloads and other sites don't.
document.addEventListener('click', (e) => {
  if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
  const link = (e.target as Element | null)?.closest?.('a')
  if (!link || link.target || link.hasAttribute('download') || link.origin !== window.location.origin) return
  e.preventDefault()
  navigate(link.pathname + link.search)
})
