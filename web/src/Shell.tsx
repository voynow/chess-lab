import { useEffect } from 'react'
import { APPS, Home } from './apps'
import { App as Coach } from './coach/App'
import { usePath } from './nav'

/** /<app>/<path> opens an app at its own path, e.g. /games/name or /coach/players/name. Anything else is the home page. */
export function Shell() {
  const [app, ...rest] = usePath().split('/').filter(Boolean)
  const path = rest.join('/')
  useEffect(() => {
    const open = app === 'games' ? APPS[2] : app === 'coach' ? APPS[0] : undefined
    document.title = open ? `${open.title} · Chess Lab` : 'Chess Lab'
  }, [app])
  return app === 'coach' ? <Coach path={path} />
    : app === 'games' ? <Coach path={`review/${path}`} /> : <Home />
}
