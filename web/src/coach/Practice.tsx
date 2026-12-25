import { useEffect, useRef, useState } from 'react'
import { api, gamePath, gamesPath, type Lesson, type Practice as Data } from './api'
import { MomentView } from './Coach'

/** The puzzle the student was last on, kept in this browser (by its id: the list's order changes as puzzles get done). */
const place = (username: string) => `chesslab.puzzle.${username}`
function remembered(username: string): { at?: number; id?: number } {
  const at = parseInt(new URLSearchParams(window.location.search).get('at') ?? '')  // ?at=N opens puzzle N
  if (at > 0) return { at: at - 1 }
  try {
    const kept = localStorage.getItem(place(username)) ?? ''
    return kept.startsWith('id:') ? { id: parseInt(kept.slice(3)) } : {}
  } catch { return {} }
}
function remember(username: string, id: number) {
  try { localStorage.setItem(place(username), `id:${id}`) } catch { /* not kept */ }
}
const isDone = (p: Data['puzzles'][number]) => !!p.done  // from the lasting record: starting one over doesn't undo it
/** The feed: every puzzle but the hung-piece ones, which have a page of their own (the drill, `only="hung"`). */
type Only = 'all' | 'hung'

/** Puzzles from the student's own games: wins let slip, subtle mistakes, and their own good moves to find again. */
export function Practice({ username, only = 'all' }: { username: string; only?: Only }) {
  const [data, setData] = useState<Data>()
  const [error, setError] = useState('')
  const [index, setIndex] = useState(0)
  const [done, setDone] = useState<Set<number>>(new Set())  // puzzles finished before this visit: kept out of the count
  const [pile, setPile] = useState(false)                    // looking through the finished ones instead
  const opened = useRef<number | undefined>(undefined)  // the puzzle whose chat was last started fresh
  const start = useRef(remembered(only === 'all' ? username : `${username}.${only}`))             // where the student left off (or ?at=N), read once
  useEffect(() => {
    // ?at=N is used once: a refresh goes back to the saved place
    if (new URLSearchParams(window.location.search).has('at')) window.history.replaceState(null, '', window.location.pathname)
  }, [])
  useEffect(() => {
    let current = true  // a list that arrives late (after a newer request, or a fresh start) is ignored
    setData(undefined); setError('')
    api.practice(username).then((d) => {
      if (!current) return
      // Back to the puzzle they were on (unless it's done), moved to the front: new puzzles shuffled in while they were away
      // would otherwise push it deep into the list. Otherwise the first one not done (the list starts with those).
      const { at, id } = start.current
      d = { ...d, puzzles: d.puzzles.filter((p) => (only === 'all' ? p.kind !== 'hung' : p.kind === only)) }
      const kept = d.puzzles.findIndex((p) => p.moment.id === id)
      if (at === undefined && kept > 0 && !isDone(d.puzzles[kept])) {
        d = { ...d, puzzles: [d.puzzles[kept], ...d.puzzles.slice(0, kept), ...d.puzzles.slice(kept + 1)] }
      }
      setData(d)
      setDone(new Set(d.puzzles.filter(isDone).map((p) => p.moment.id)))
      setPile(false)
      setIndex(at !== undefined ? Math.max(0, Math.min(at, d.puzzles.filter((p) => !isDone(p)).length - 1)) : 0)
    }, (e) => { if (current) setError(e.message) })
    return () => { current = false }
  }, [username, only])

  const list = data ? data.puzzles.filter((p) => done.has(p.moment.id) === pile) : []
  const shown = list[Math.min(index, list.length - 1)]
  useEffect(() => { if (shown) remember(only === 'all' ? username : `${username}.${only}`, shown.moment.id) }, [shown?.moment.id])
  useEffect(() => {
    if (!shown || opened.current === shown.moment.id) return
    opened.current = shown.moment.id
    const id = shown.moment.id
    setData((d) => d && { ...d, puzzles: d.puzzles.map((p) => (p.moment.id === id ? { ...p, moment: { ...p.moment, messages: [], status: 'open' } } : p)) })
    api.fresh(id).then((moment) => setData((d) => d && { ...d, puzzles: d.puzzles.map((p) => (p.moment.id === id ? { ...p, moment } : p)) }), () => {})
  }, [shown?.moment.id])

  if (error) return <div className="empty"><h1>{error}</h1><a className="button" href={gamesPath(username)}>Review your games</a></div>
  if (!data) return <div className="empty"><span className="spinner" />Gathering your puzzles…</div>
  if (!data.puzzles.length) return (
    <div className="empty">
      <h1>No puzzles yet</h1>
      <p>{data.scanned ? `None of the ${data.scanned} games looked at so far had a win that slipped away.` : 'Your games haven’t been looked through yet.'}
        {' '}They’re found by running <code>uv run python -m coach.puzzles {username}</code> in the chess folder.</p>
      <a className="button" href={gamesPath(username)}>Review your games</a>
    </div>
  )

  // Puzzles finished on this visit count at once, and move to the pile when it's opened (not while still on screen).
  const finished = data.puzzles.filter(isDone)
  const open = (toPile: boolean) => { setDone(new Set(finished.map((p) => p.moment.id))); setPile(toPile); setIndex(0) }
  const doneLink = finished.length > 0 && <button className="pile" onClick={() => open(true)}>Done ({finished.length})</button>
  if (!list.length) return (
    <div className="empty">
      <h1>{only === 'hung' ? 'You’ve done every blunder' : 'You’ve done every puzzle'}</h1>
      <p>New ones come from your next games.</p>
      {doneLink}
    </div>
  )

  const puzzles = list
  const current = Math.min(index, puzzles.length - 1)
  const stored = puzzles[current]
  // Until its fresh start is under way, a puzzle is shown as new: no answer, no old chat, not even for one frame.
  const puzzle = opened.current === stored.moment.id ? stored
    : { ...stored, moment: { ...stored.moment, status: 'open' as const, messages: [] } }
  const lesson = { ...puzzle.game, id: puzzle.game.game_id, username, rating: null, summary: null, moments: [puzzle.moment] } as unknown as Lesson
  // The coach's answer comes back as the whole game; keep just this puzzle's moment.
  const update = (game: Lesson) => {
    const moment = game.moments.find((m) => m.id === puzzle.moment.id)
    if (!moment) return
    const done = moment.status === 'open' ? puzzle.done
      : { at: new Date().toISOString(), result: moment.status, times: (puzzle.done?.times ?? 0) + 1 }
    setData({ ...data, puzzles: data.puzzles.map((p) => (p.id === puzzle.id ? { ...p, moment, done } : p)) })
  }
  const kind = (puzzle.kind as 'closing' | 'subtle' | 'good' | 'hung') ?? 'closing'  // from the puzzle itself: a position can also be a game-review moment
  const top = (
    <header className="lesson-head practice-head">
      {pile ? <button className="pile" onClick={() => open(false)}>‹ Back to puzzles</button> : doneLink}
      <div className="pager">
        <button onClick={() => setIndex(current - 1)} disabled={current === 0} aria-label="Previous puzzle">‹</button>
        <span>{current + 1} / {puzzles.length}</span>
        <button onClick={() => setIndex(current + 1)} disabled={current === puzzles.length - 1} aria-label="Next puzzle">›</button>
      </div>
    </header>
  )
  const game = <a href={gamePath(puzzle.game.game_id)}>See the game</a>
  const intro = kind === 'hung'
    ? <>You hung material here in the game. Before you move, check their reply: what can they take, what can they check? {game}</>
    : kind === 'good'
    ? <>You found a strong move here. Find it again. {game}</>
    : kind === 'subtle'
      ? <>Your move here cost more than it looked. Find a better one. {game}</>
      : <>You were winning here and let it slip. Find the move that keeps it. {game}</>
  return (
    <MomentView key={puzzle.moment.id} lesson={lesson} moment={puzzle.moment} number={current + 1} setLesson={update} top={top} end={null}
      label={<>{pile ? 'Done ' : ''}{only === 'hung' ? (pile ? 'blunder' : 'Blunder') : (pile ? 'puzzle' : 'Puzzle')} {current + 1} of {puzzles.length}</>}
      nextLabel={only === 'hung' ? 'Next blunder' : 'Next puzzle'}
      next={current < puzzles.length - 1 ? () => setIndex(current + 1) : undefined}
      intro={intro} />
  )
}
