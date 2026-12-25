import type { ReactNode } from 'react'

/** The tabs of Chess Lab: Puzzles (the coach's puzzle feed), Blunders (the hung-piece drill) and Games (every game
 * reviewed). All three are the coach app (src/coach): Games is its review pages. */
export const APPS = [
  {
    id: 'puzzles', tab: 'Puzzles', title: 'Puzzles',
    about: 'Go back to the moves that cost you in your chess.com games, and find the better one yourself.',
    icon: 'M12 4.5a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 0 0 0-5.2zM9.7 10.6h4.6l1.4 6H8.3zM6.5 17.5h11V20h-11z', box: '5 4 14 17',
  },
  {
    id: 'blunders', tab: 'Blunders', title: 'Blunders',
    about: 'The positions where you hung a piece: look at their reply first, then make your move.',
    icon: 'M12 3 2.5 20h19zM11 9h2v6h-2zM11 16.5h2v2h-2z', box: '2 3 20 18',
  },
  {
    id: 'games', tab: 'Games', title: 'Games',
    about: 'Every one of your games reviewed: accuracy, a grade for each move, and how you are trending.',
    icon: 'M4 19h16v1.6H4zM5.5 12h3v6h-3zM10.5 7h3v11h-3zM15.5 10h3v8h-3z', box: '4 6 16 15',
  },
] as const

export type AppId = (typeof APPS)[number]['id']

/** Where a tab goes: the last player's puzzles, blunders or games (or, with no player yet, asking who they are). */
export function home(id: AppId) {
  const player = localStorage.getItem('username')
  if (!player) return id === 'games' ? '/games' : '/coach'
  const name = encodeURIComponent(player)
  return id === 'puzzles' ? `/coach/players/${name}` : id === 'blunders' ? `/coach/players/${name}/hung` : `/games/${name}`
}

const Icon = ({ app }: { app: (typeof APPS)[number] }) => <svg viewBox={app.box} aria-hidden><path d={app.icon} /></svg>

/** The bar on every page. `children` are the open app's own controls, on the right. */
export function Top({ current, children }: { current?: AppId; children?: ReactNode }) {
  return (
    <header className="top"><div>
      <a className="brand" href="/"><Icon app={APPS[0]} /><span>Chess Lab</span></a>
      <nav>{APPS.map((a) => <a key={a.id} href={home(a.id)} aria-current={current === a.id ? 'page' : undefined}>{a.tab}</a>)}</nav>
      <div className="end">{children}</div>
    </div></header>
  )
}

/** The landing page: no bar, just the name and a way into each app. */
export function Home() {
  return (
    <main className="landing">
      <div className="landing-inner">
        <h1>Chess Lab</h1>
        <p className="lede">Where Stockfish meets language models.</p>
        <ul>
          {APPS.map((a) => (
            <li key={a.id}>
              <a href={home(a.id)}>
                <span className="mark"><Icon app={a} /></span>
                <span className="text"><b>{a.title}</b><span>{a.about}</span></span>
                <span className="open">Open<svg viewBox="0 0 24 24" aria-hidden><path d="M5 12h14M13 6l6 6-6 6" /></svg></span>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </main>
  )
}
