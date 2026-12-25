import { Chess } from 'chess.js'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, gamesPath, type Arrows, type BoardContext, type Check, type Lesson, type Live, type Message, type Moment, type Walk } from './api'
import { setVoice, speak, voiceOn } from './voice'
import { Analysis, Icon } from './Analysis'
import { GoodMoves } from './GoodMoves'
import { say } from './moves'

/** One game's lesson: each costly moment in turn, with the coach pushing the student to find the better move. */
export function Coach({ gameId }: { gameId: string }) {
  const [lesson, setLessonAll] = useState<Lesson>()
  const setLesson = (l: Lesson) => setLessonAll(ownMoments(l))
  const [error, setError] = useState('')
  const [index, setIndex] = useState<number>()
  const [mode, setMode] = useState<'mistakes' | 'good'>('mistakes')
  useEffect(() => {
    setLessonAll(undefined); setError('')
    api.lesson(gameId).then((all) => {
      const l = ownMoments(all)
      setLesson(l)
      const open = l.moments.findIndex((m) => m.status === 'open')
      setIndex(open === -1 ? 0 : open) // start at the first unfinished moment, then stay put until the student moves on
      setMode(l.moments.length ? 'mistakes' : 'good')
    }, (e) => setError(e.message))
  }, [gameId])

  if (error) return <div className="empty"><h1>{error}</h1><a className="button" href="/coach">Back</a></div>
  if (!lesson) return <div className="empty"><span className="spinner" />Going through your game to find the moments that mattered… (about 10 seconds the first time)</div>
  const back = <a href={gamesPath(lesson.username)}>← All games</a>
  const head = (tabs: ReactNode) => (
    <header className="lesson-head">
      {back}
      <h1>vs {lesson.opponent} <small>{lesson.result === 'win' ? 'You won' : lesson.result === 'loss' ? 'You lost' : 'Draw'} · {lesson.time_class}</small></h1>
      <div className="modes" role="tablist" aria-label="What to look at">
        <button role="tab" aria-selected={mode === 'mistakes'} onClick={() => setMode('mistakes')}>Mistakes</button>
        <button role="tab" aria-selected={mode === 'good'} onClick={() => setMode('good')}>Good moves</button>
      </div>
      {tabs}
    </header>
  )
  if (mode === 'good') return <GoodMoves lesson={lesson} head={head} />
  if (!lesson.moments.length) {
    return (
      <section className="lesson"><div className="stage"><div className="stage-inner">{head(null)}
        <div className="empty"><h1>A clean game</h1><p>No move here lost you real chances.</p>
          <button className="button" onClick={() => setMode('good')}>See your good moves</button></div>
      </div></div><aside className="chat-pane" /></section>
    )
  }
  const current = Math.min(index ?? 0, lesson.moments.length - 1)
  const moment = lesson.moments[current]
  const top = head(
    <ol className="steps" aria-label="Moments">
      {lesson.moments.map((m, i) => (
        <li key={m.id}><button aria-current={i === current} className={m.status} onClick={() => setIndex(i)}>
          Move {Math.floor(m.ply / 2) + 1} {m.status === 'solved' ? '✓' : m.status === 'revealed' ? '· shown' : ''}</button></li>
      ))}
    </ol>,
  )
  return (
    <MomentView key={moment.id} lesson={lesson} moment={moment} number={current + 1} setLesson={setLesson} top={top}
      next={current < lesson.moments.length - 1 ? () => setIndex(current + 1) : undefined}
      end={lesson.moments.every((m) => m.status !== 'open') && <Summary lesson={lesson} setLesson={setLesson} />} />
  )
}

const PLAYED = 'rgb(235 97 80 / .9)' // the move from the game
const BEST = 'var(--arrow)'            // the answer, when the student asked to see it
const FOUND = 'rgb(129 182 76 / .95)'  // the answer the student found

const VERDICTS: Record<string, string> = { best: '✓ Found it', better: 'Better, but not best', no: 'Not quite' }

/** A game's lesson moments only: puzzles taken from the game live in the Puzzles section. */
const ownMoments = (l: Lesson): Lesson => ({ ...l, moments: l.moments.filter((m) => m.in_lesson !== 0) })

/** One position to find a better move in, with the coach: a lesson moment, or a practice puzzle (`label`, `intro`). */
export function MomentView({ lesson, moment, number, setLesson, next, top, end: after, label, intro, nextLabel = 'Next moment' }: {
  lesson: Lesson; moment: Moment; number: number; setLesson: (l: Lesson) => void; next?: () => void
  top: ReactNode; end: ReactNode; label?: ReactNode; intro?: ReactNode; nextLabel?: string
}) {
  const [tried, setTried] = useState<{ uci: string; san: string }>()
  const [draft, setDraft] = useState('')
  const [talking, setTalking] = useState<Live>() // the exchange in progress
  const board = useRef<BoardContext | undefined>(undefined)  // what the student's board shows, sent with each question
  const [arrows, setArrows] = useState<Arrows>() // the coach's latest arrows
  useEffect(() => { if (talking?.arrows) setArrows(talking.arrows) }, [talking?.arrows])
  const [walk, setWalk] = useState<Walk>()  // a line the coach is playing on the board (once its reply has been said)
  const [error, setError] = useState('')
  const end = useRef<HTMLDivElement>(null)
  const done = moment.status !== 'open'
  const busy = !!talking
  const tries = moment.messages.filter((m) => m.role === 'student' && m.move).length
  const you = lesson.color === 'white' ? 'White' : 'Black'
  // keep the newest message in view, scrolling the chat only (scrollIntoView would drag the whole page on a phone)
  useEffect(() => { const t = end.current?.closest('.thread'); if (t) t.scrollTo({ top: t.scrollHeight, behavior: 'smooth' }) },
    [moment.messages.length, talking?.coach.length, talking?.status])
  // A move is just checked by Stockfish (quick, no coach reply); a message goes to the coach.
  const [checking, setChecking] = useState(false)
  const [voice, setVoiceState] = useState(voiceOn())  // the coach speaks out loud (on unless muted)
  const talk = async (path: string, body: unknown, said: string, move: string | null = null) => {
    setChecking(!!move)
    const start: Live = { student: { text: said, move, verdict: null }, coach: '', status: '' }
    setTalking(start); setError('')
    if (!move) {  // a move leaves the message box alone; a message empties it, back to one line
      setDraft('')
      if (composer.current) { composer.current.style.height = 'auto'; composer.current.style.overflowY = 'hidden' }
    }
    let walked: Walk | undefined
    try {
      const next = await api.stream(path, body, start, (live) => { walked = live.walk ?? walked; setTalking(live) })
      setLesson(next)
      // the coach's reply, read out loud (a move alone gets no reply, so nothing new to say); a line it walks comes
      // after, its notes said in turn
      const said = next.moments.find((m) => m.id === moment.id)?.messages ?? []
      if (!move && said.length > moment.messages.length && said[said.length - 1].role === 'coach') speak(said[said.length - 1].text)
      if (walked) setWalk(walked)
    } catch (e) { setError((e as Error).message) }
    setTalking(undefined); setTried(undefined)
  }
  const tryMove = (uci: string, san: string) => {
    setTried({ uci, san })
    talk(`moments/${moment.id}/attempt`, { move: uci, reason: '' }, `I'd play ${san}.`, san)
  }
  const composer = useRef<HTMLTextAreaElement>(null)
  const send = () => { if (draft.trim() && !busy) talk(`moments/${moment.id}/ask`, { text: draft.trim(), context: board.current }, draft.trim()) }

  // The move that solved it, if the student found one: it may differ from the engine's top choice and be just as good.
  const found = done ? [...moment.messages].reverse().find((m) => m.verdict === 'best')?.move ?? undefined : undefined
  const foundUci = useMemo(() => {
    try { const m = found && new Chess(moment.fen).move(found); return m ? m.from + m.to : undefined } catch { return undefined }
  }, [found, moment.fen])
  const answer = found ?? moment.best

  const arrow = done ? foundUci ?? moment.best_uci : undefined
  const good = moment.puzzle_kind === 'good'  // find their own strong move again
  // In a good-move puzzle the game move is the answer, so showing it means giving up on the puzzle (no coach needed).
  const whatPlayed = () => {
    if (!good) return setShown(true)
    api.show(moment.id).then((m) => { setLesson({ ...lesson, moments: [m] }); setShown(true) }, (e) => setError((e as Error).message))
  }
  // the game move: in a puzzle (which brings its own intro) it's hidden until asked for; in a game review it's shown
  const [linesSlot, setLinesSlot] = useState<HTMLDivElement | null>(null)  // Stockfish's lines sit atop the chat
  const [shown, setShown] = useState(!intro)
  const showPlayed = shown || done
  const caption = done && answer ? <>{found ? 'You found it:' : 'The answer:'} <b>{answer}</b> ({say(answer)})</>
    : tried ? <>Checking <b>{tried.san}</b> ({say(tried.san)})…</>
    : intro ? null  // a puzzle's intro in the chat already says what to find
    : good ? <>{you} to move. Find the strong move you played in the game.</>
    : showPlayed ? <>{you} to move. Find something better than <b>{moment.played}</b>, then play it on the board.</>
    : <>{you} to move. Find the best move, then play it on the board.</>

  return (
    <section className="lesson">
      <Analysis top={!showPlayed && (moment.played || good)
          ? <div className="top-row"><button className="what-played" onClick={whatPlayed}>What did I play?</button>{top}</div>
          : top} orientation={lesson.color} history={moment.history} played={showPlayed ? moment.played ?? '' : ''} next={showPlayed && done ? moment.next : undefined} moreHidden={showPlayed && done && !!moment.more} fen={moment.fen}
        lastMove={moment.last_move} arrows={arrow ? [{ uci: arrow, color: found ? FOUND : BEST }] : []} caption={caption}
        tried={tried?.uci} onTry={done ? undefined : tryMove} locked={busy} playedColor={PLAYED} playedLabel="your move"
        onContext={(c) => { board.current = c }} coachArrows={arrows} coachWalk={walk}
        showLines={done} linesTarget={linesSlot} lastVerdict={[...moment.messages].reverse().find((m) => m.verdict)?.verdict ?? null}
        playedGood={good}
        playedCaption={good ? <>You played <b>{moment.played}</b> ({say(moment.played ?? '')}) here.</>
          : <>In the game you played <b>{moment.played}</b> ({say(moment.played ?? '')}). This is the move that cost you.</>} />
      <aside className="chat-pane" aria-label="Your coach">
        <header className="chat-head">
          <b>{label ?? `Moment ${number} of ${lesson.moments.length}`}</b>
          <span>Move {Math.floor(moment.ply / 2) + 1} · you’re {you}</span>
          <button className="voice" onClick={() => { setVoice(!voice); setVoiceState(!voice) }} aria-pressed={voice}
            title={voice ? 'Your coach speaks out loud. Click to mute.' : 'Your coach is muted. Click to hear it.'}>
            <Icon d={voice ? 'M4 9v6h4l5 4V5L8 9H4zM16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12' : 'M4 9v6h4l5 4V5L8 9H4zM17 9l5 6M22 9l-5 6'} />
          </button>
        </header>
        <div className="lines-slot" ref={setLinesSlot} />
        <div className="thread" aria-live="polite">
          <div className="thread-inner">
            <div className="msg coach">
              {intro ?? <>In the game you played <b>{moment.played}</b> ({say(moment.played ?? '')}), and it cost you. Find a better move: play
              it on the board and the engine checks it right away. Ask me about anything on the board.</>}
            </div>
            {moment.messages.map((m, i) => <Bubble key={i} message={m} fen={moment.fen} />)}
            {talking && <>
              <Bubble message={{ role: 'student', ...talking.student }} fen={moment.fen} checking={checking && !talking.student.verdict} />
              {!checking && <div className={`msg coach ${talking.coach ? 'streaming' : 'waiting'}`}>
                {talking.coach ? bold(talking.coach)
                  : <><span className="dots"><span /><span /><span /></span>{talking.status && <small>{talking.status}</small>}</>}
              </div>}
            </>}
            {after}
            <div ref={end} />
          </div>
        </div>
        <footer className="chat-foot">
          {error && <p className="error" role="alert">{error}</p>}
          {/* still open once it's solved: ask why it worked, or about anything on the board */}
          <form className="composer" onSubmit={(e) => { e.preventDefault(); send() }}>
            <textarea ref={composer} rows={1} value={draft} disabled={busy}
              placeholder={done ? 'Ask why it works, or about any position…' : tries >= 2 ? 'Ask anything, or say “show me”' : 'Message your coach…'}
              onChange={(e) => {
                // grows with what's typed; a scrollbar only once it's taller than the box allows
                const box = e.target
                setDraft(box.value); box.style.height = 'auto'; box.style.height = `${box.scrollHeight}px`
                box.style.overflowY = box.scrollHeight > 180 ? 'auto' : 'hidden'
              }}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }} />
            <button className="send" disabled={busy || !draft.trim()} aria-label="Send"><Icon d="M12 19V5M6 11l6-6 6 6" /></button>
          </form>
          {done ? (next ? <button className="button next" onClick={next}>{nextLabel}</button> : <p className="note">That was the last one.</p>)
            : <small className="foot-note">Moves are checked instantly. Your coach answers questions, and never gives the answer away.</small>}
        </footer>
      </aside>
    </section>
  )
}

const MARKS: Record<string, string> = { best: '✓', better: '≈', no: '✗' }

function Bubble({ message, fen, checking }: { message: Message; fen: string; checking?: boolean }) {
  // A move tried on the board: one slim line, not a chat bubble.
  if (message.role === 'student' && message.move) return (
    <div className={`try ${checking ? 'checking' : message.verdict ?? ''}`} title={message.verdict ? VERDICTS[message.verdict] : 'Checking…'}>
      <span className="mark">{checking ? '…' : MARKS[message.verdict ?? ''] ?? ''}</span>
      <b>{message.move}</b><span className="words">{say(message.move)}</span>
      {!checking && message.verdict && <span className="label">{VERDICTS[message.verdict]}</span>}
    </div>
  )
  return (
    <div className={`msg ${message.role}`}>
      {checking && <span className="verdict checking">Checking…</span>}
      {message.role === 'student' && message.verdict && <span className={`verdict ${message.verdict}`}>{VERDICTS[message.verdict]}</span>}
      {bold(message.text)}
      {message.move && <small className="said">{say(message.move)}</small>}
      {!!message.work?.length && <Work checks={message.work} fen={fen} />}
    </div>
  )
}

/** The lines the coach checked with Stockfish before answering. Shown only once the answer is out. */
function Work({ checks, fen }: { checks: Check[]; fen: string }) {
  return (
    <details className="work">
      <summary>Lines your coach checked ({checks.length})</summary>
      {checks.map((c, i) => (
        <div key={i}>
          <p>{c.check.fen === fen ? 'From this position' : 'From another position'}{c.check.moves?.length ? `, after ${c.check.moves.join(' ')}` : ''}:</p>
          <pre>{c.stockfish || 'No answer'}</pre>
        </div>
      ))}
    </details>
  )
}


/** The coach sometimes marks a move as **Ke2**. Show that as bold text rather than asterisks. */
function bold(text: string) {
  return text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <b key={i}>{part}</b> : part))
}

function Summary({ lesson, setLesson }: { lesson: Lesson; setLesson: (l: Lesson) => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const solved = lesson.moments.filter((m) => m.status === 'solved').length
  return (
    <section className="summary">
      <h2>Takeaways</h2>
      <p className="note">You found {solved} of {lesson.moments.length} on your own.</p>
      {lesson.summary ? <div className="takeaways">{lesson.summary.split('\n').map((line) => line.replace(/^\s*[-*•]\s*/, '').replaceAll('**', '').trim()).filter(Boolean).map((line, i) => <p key={i}>{line}</p>)}</div>
        : <button className="button" disabled={busy} onClick={async () => {
            setBusy(true); setError('')
            try { setLesson(await api.summary(lesson.id)) } catch (e) { setError((e as Error).message) }
            setBusy(false)
          }}>{busy ? 'Your coach is writing…' : 'What should I work on?'}</button>}
      {error && <p className="error">{error}</p>}
      <a href={gamesPath(lesson.username)}>Review another game</a>
    </section>
  )
}
