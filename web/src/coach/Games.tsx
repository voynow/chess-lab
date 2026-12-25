import { useEffect, useState } from 'react'
import { api, date, gamePath, playerPath, type GameRow } from './api'

/** Saved games show at once; chess.com is asked in the background, since it can be slow or down. */
const PAGE = 50

export function Games({ username }: { username: string }) {
  const [games, setGames] = useState<GameRow[]>()
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(true)
  const [slow, setSlow] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [losses, setLosses] = useState(false)
  const [count, setCount] = useState(PAGE)
  useEffect(() => {
    let live = true
    setError(''); setChecking(true); setSlow(false)
    const timer = setTimeout(() => live && setSlow(true), 5000)
    api.savedGames(username).then((rows) => { if (live && rows.length) setGames((now) => now ?? rows) }, () => {})
    api.games(username)
      .then((rows) => { if (live) setGames(rows) }, (e) => { if (live) setError(e.message) })
      .finally(() => { if (live) { setChecking(false); clearTimeout(timer) } })
    return () => { live = false; clearTimeout(timer) }
  }, [username, attempt])
  useEffect(() => setGames(undefined), [username])
  const retry = () => setAttempt((n) => n + 1)

  if (!games && error) return (
    <div className="empty">
      <h1>{error}</h1>
      <div className="row"><button className="button" onClick={retry}>Try again</button><a className="button quiet" href="/coach">Try another username</a></div>
    </div>
  )
  if (!games) return (
    <div className="empty">
      <span className="spinner" />Loading {username}’s games from chess.com…
      {slow && <small>chess.com is slow to answer right now. Still waiting.</small>}
    </div>
  )
  const shown = losses ? games.filter((g) => g.result === 'loss') : games
  return (
    <section className="games">
      <header>
        <div>
          <a className="back-to" href={playerPath(username)}>← Back to puzzles</a>
          <h1>{username}’s games</h1>
          <p>Pick a game. Your coach will find the moments that mattered.</p>
          {checking && <p className="note">Checking chess.com for new games…</p>}
          {error && <p className="note">Couldn’t reach chess.com, so these are your saved games. <button className="retry" onClick={retry}>Try again</button></p>}
        </div>
        <label className="check"><input type="checkbox" checked={losses} onChange={(e) => { setLosses(e.target.checked); setCount(PAGE) }} />Losses only</label>
      </header>
      {shown.length ? (
        <>
          <ol className="panel list">
            {shown.slice(0, count).map((g) => (
              <li key={g.id}>
                <a href={gamePath(g.id)}>
                  <b className={`result ${g.result}`}>{g.result === 'win' ? 'Won' : g.result === 'loss' ? 'Lost' : 'Draw'}</b>
                  <span className="who">
                    <span className="opponent">
                      <i className={`piece ${g.color}`} aria-label={`You played ${g.color}`} />
                      vs {g.opponent}{g.opponent_rating && <small>{g.opponent_rating}</small>}
                    </span>
                    <span className="opening">{g.opening || 'Opening not named'}</span>
                  </span>
                  <span className="meta">
                    <span>{g.time_control || g.time_class} <small>{g.time_class}</small></span>
                    <small>{g.moves} {g.moves === 1 ? 'move' : 'moves'}</small>
                  </span>
                  <span className="state">
                    <span>{date(g.played)}</span>
                    <small>{!g.analysed ? 'Not reviewed' : g.moments === 0 ? 'Clean game' : (g.done ?? 0) >= g.moments ? 'Reviewed' : `${g.done ?? 0} of ${g.moments} done`}</small>
                  </span>
                </a>
              </li>
            ))}
          </ol>
          {shown.length > count && (
            <div className="more">
              <button onClick={() => setCount(count + PAGE)}>Show {Math.min(PAGE, shown.length - count)} more</button>
              <small>{count} of {shown.length} games</small>
            </div>
          )}
        </>
      ) : <p className="empty">No {losses ? 'losses' : 'games'} in the last two months.</p>}
    </section>
  )
}
