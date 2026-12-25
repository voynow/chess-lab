import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Analysis } from './Analysis'
import { api, type Highlight, type Lesson } from './api'
import { say } from './moves'

const GOOD = 'rgb(129 182 76 / .95)'   // the student's move
const THEIRS = 'rgb(235 97 80 / .85)'  // the plan it took away
const KINDS = { prevented: 'Took away their plan', key: 'The move that mattered' }

/** The student's best quiet moves in one game, each with the coach's why. */
export function GoodMoves({ lesson, head }: { lesson: Lesson; head: (tabs: ReactNode) => ReactNode }) {
  const [list, setList] = useState<Highlight[]>()
  const [error, setError] = useState('')
  const [index, setIndex] = useState(0)
  useEffect(() => {
    setList(undefined); setError('')
    api.highlights(lesson.id).then(setList, (e) => setError(e.message))
  }, [lesson.id])

  const page = (body: ReactNode) => (
    <section className="lesson"><div className="stage"><div className="stage-inner">{head(null)}{body}</div></div><aside className="chat-pane" /></section>
  )
  if (error) return page(<div className="empty"><h1>{error}</h1></div>)
  if (!list) return page(<div className="empty"><span className="spinner" />Looking through your game for your best quiet moves…</div>)
  if (!list.length) return page(
    <div className="empty">
      <h1>No standout quiet moves</h1>
      <p>Nothing here took away your opponent’s plan or beat the alternatives by much. Every game won’t have one.</p>
    </div>,
  )
  const current = Math.min(index, list.length - 1)
  const h = list[current]
  const you = lesson.color === 'white' ? 'White' : 'Black'
  const tabs = (
    <ol className="steps" aria-label="Good moves">
      {list.map((g, i) => <li key={g.id}><button aria-current={i === current} onClick={() => setIndex(i)}>Move {Math.floor(g.ply / 2) + 1}</button></li>)}
    </ol>
  )
  const arrows = [{ uci: h.played_uci, color: GOOD }, ...(h.threat_uci ? [{ uci: h.threat_uci, color: THEIRS }] : [])]
  const caption = h.kind === 'prevented' && h.threat
    ? <>You played <b>{h.played}</b> ({say(h.played)}). It took away <b className="theirs">{h.threat}</b> ({say(h.threat)}), the move your opponent wanted.</>
    : <>You played <b>{h.played}</b> ({say(h.played)}). The natural-looking <b>{h.alternative}</b> ({say(h.alternative)}) was much worse.</>
  return (
    <section className="lesson">
      <Analysis key={h.id} top={head(tabs)} orientation={lesson.color} history={h.history} played={h.played} fen={h.fen}
        lastMove={h.last_move} arrows={arrows} caption={caption} playedColor={GOOD} playedLabel="your move" playedGood
        playedCaption={<>You played <b>{h.played}</b> ({say(h.played)}) here.</>} />
      <aside className="chat-pane" aria-label="Your coach">
        <header className="chat-head">
          <b>Good move {current + 1} of {list.length}</b>
          <span>Move {Math.floor(h.ply / 2) + 1} · you’re {you}</span>
        </header>
        <div className="thread" aria-live="polite">
          <div className="thread-inner">
            <span className={`kind ${h.kind}`}>{KINDS[h.kind]}</span>
            <Why key={h.id} highlight={h} onDone={(done) => setList(list.map((x) => (x.id === done.id ? done : x)))} />
          </div>
        </div>
        <footer className="chat-foot">
          {current < list.length - 1 && <button className="button next" onClick={() => setIndex(current + 1)}>Next good move</button>}
          <small className="foot-note">Move pieces on the board to explore your own lines.</small>
        </footer>
      </aside>
    </section>
  )
}

/** The coach's explanation: written the first time it's opened, then kept. */
function Why({ highlight, onDone }: { highlight: Highlight; onDone: (h: Highlight) => void }) {
  const [text, setText] = useState(highlight.explanation ?? '')
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const started = useRef(false)
  useEffect(() => {
    if (highlight.explanation || started.current) return
    started.current = true
    api.explain(highlight.id, (t) => { setText(t); setStatus('') }, setStatus).then(onDone, (e) => setError(e.message))
  }, [highlight.id])
  if (error) return <p className="error">{error}</p>
  if (!text) return <div className="msg coach waiting"><span className="dots"><span /><span /><span /></span><small>{status || 'Your coach is looking at this move…'}</small></div>
  const [body, takeaway] = text.split(/\n?\s*Takeaway:\s*/)
  return (
    <>
      <div className={`msg coach ${highlight.explanation ? '' : 'streaming'}`}>{body.trim()}</div>
      {takeaway && <p className="takeaway"><b>Takeaway</b>{takeaway.trim()}</p>}
    </>
  )
}
