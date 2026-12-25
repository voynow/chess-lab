import { useState } from 'react'
import { Top } from '../apps'
import { navigate } from '../nav'
import { gameId, playerPath } from './api'
import { Games } from './Games'
import { Coach } from './Coach'
import { Practice } from './Practice'
import { ReviewGame, ReviewList } from './Review'
import './style.css'

/** /coach/players/<name> is a player's puzzles (Coach's main page); /coach/players/<name>/games lists their games and
 * /coach/games/<kind>/<number> is one game's review; anything else asks for a username. */
export function App({ path }: { path: string }) {
  const [view, ...rest] = path.split('/')
  const value = rest.join('/')
  const [name, sub] = value.split('/')  // /coach/players/<name>/games
  const games = view === 'players' && sub === 'games'
  const puzzles = view === 'players' && !!name && !sub
  const drill = view === 'players' && !!name && sub === 'hung'  // /coach/players/<name>/hung: the hung-piece puzzles
  const player = localStorage.getItem('username') ?? ''
  if (view === 'review') {  // the Games tab: /games/<name> ranks every game, /games/<name>/<kind>/<number> reviews one
    const who = decodeURIComponent(name || player)
    const game = rest.slice(1).join('/')
    return (
      <div className="app-coach">
        <Top current="games" />
        <main className={game ? 'full' : undefined}>
          {!who ? <Start initial="" />
            : game ? <ReviewGame key={game} gameId={gameId(game)} username={who} />
            : <ReviewList username={who} />}
        </main>
      </div>
    )
  }
  return (
    <div className="app-coach">
      <Top current={drill ? 'blunders' : puzzles || view === '' ? 'puzzles' : 'games'}>
        {player && view !== '' && <a href="/coach">Change player</a>}
      </Top>
      <main className={(view === 'games' && value) || puzzles || drill ? 'full' : undefined}>
        {puzzles ? <Practice username={decodeURIComponent(name)} />
          : drill ? <Practice key="blunders" username={decodeURIComponent(name)} only="hung" />
          : games ? <Games username={decodeURIComponent(name)} />
          : view === 'games' && value ? <Coach gameId={gameId(value)} />
          : <Start initial={player} />}
      </main>
    </div>
  )
}

function Start({ initial }: { initial: string }) {
  const [name, setName] = useState(initial)
  const go = () => {
    const clean = name.trim().toLowerCase()
    if (!clean) return
    localStorage.setItem('username', clean)
    navigate(playerPath(clean))
  }
  return (
    <form className="start panel" onSubmit={(e) => { e.preventDefault(); go() }}>
      <h1>Learn from your own games</h1>
      <p>Your coach finds the moves that cost you the most, then makes you find the better move yourself.</p>
      <label>chess.com username
        <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. magnuscarlsen" autoCapitalize="none" spellCheck={false} />
      </label>
      <button className="button" disabled={!name.trim()}>See my games</button>
      <small>Games come from chess.com’s public archive. Nothing is posted anywhere.</small>
    </form>
  )
}
