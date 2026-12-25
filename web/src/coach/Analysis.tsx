import { Chess } from 'chess.js'
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { api, type Arrows, type BoardContext, type Eval, type Line, type Walk } from './api'
import { Board } from './Board'
import { replay, say } from './moves'
import { speak, stop, voiceOn } from './voice'

export type Arrow = { uci: string; color: string }
/** A game review's grade for one move of the game: its mark and color, and Stockfish's move when it was a mistake. */
export type MoveGrade = { name: string; mark: string; color: string; bad: boolean; best?: string | null; best_uci?: string | null; note?: string }
type Explored = { san: string; uci: string; fen: string; number: string; note?: string }  // note: the coach's, on a walk

/**
 * The board side of a lesson, like an analysis board: the game up to one position (the "puzzle"), the move actually
 * played there, a move list to click through, and free play to explore any line from any position.
 *
 * At the puzzle position, if `onTry` is given, a move goes to the coach; anywhere else moves are just exploring.
 */
export function Analysis({ top, orientation, history, played, next, moreHidden, fen, lastMove, arrows, caption, onTry, locked,
  playedColor, playedCaption, playedLabel, playedGood = false, onContext, coachArrows, coachWalk, showLines = false, lastVerdict, linesTarget, grades, startAt, goto, onPly }: {
  top: ReactNode; orientation: 'white' | 'black'; history: string; played: string; fen: string; lastMove: string | null
  next?: string[]                              // once it's done: the game's moves after the one played
  moreHidden?: boolean                         // the game goes on past those, kept hidden because it's another puzzle
  arrows: Arrow[]; caption: ReactNode; tried?: string; onTry?: (uci: string, san: string) => void; locked?: boolean
  playedColor: string; playedCaption: ReactNode; playedLabel: string; playedGood?: boolean
  onContext?: (context: BoardContext) => void  // told what the board shows, whenever it changes
  coachArrows?: Arrows                         // the coach's arrows: drawn while that position is on the board
  coachWalk?: Walk                             // a line the coach takes over the board to play, a move at a time
  showLines?: boolean                          // once solved: Stockfish's best lines from the position on the board
  linesTarget?: HTMLElement | null             // where those lines go (the top of the chat column); else under the board
  lastVerdict?: string | null                  // how the latest try was judged: no, better, or best
  grades?: MoveGrade[]                         // a whole game under review (no puzzle): every move's grade, in order
  startAt?: number                             // the position of the game the board opens on (else the lesson's)
  goto?: { ply: number; at: number }           // jump the board to this position of the game (`at` makes a repeat jump count)
  onPly?: (ply: number | null) => void         // told which position of the game is on the board (null while exploring)
}) {
  const line = useMemo(() => replay(history, played, next), [history, played, next?.join(' ')])
  const live = line?.moment ?? 0
  const last = line ? line.fens.length - 1 : 0  // the end of what's shown: the move played, or what came after it
  const playedAt = played && line ? live + 1 : -1
  const hasPlayed = playedAt > 0  // the game move is shown (hidden in a good-move puzzle until it's found)
  // Where the board is: a position of the game (`view`), or `depth` moves into a line the student is exploring from it.
  const [view, setView] = useState(startAt ?? live)
  const reviewing = !!grades
  const [ex, setEx] = useState<{ from: number; moves: Explored[]; depth: number }>()
  const branch = ex, depth = ex?.depth ?? 0
  const setBranch = (b?: { from: number; moves: Explored[] }) => setEx(b && { ...b, depth: 0 })
  const setDepth = (d: number) => setEx((now) => now && { ...now, depth: d })
  // Two switches, remembered: the evaluation bar, and Stockfish answering when the student explores a line.
  const showEval = true, replies = false
  // One step either way animates (backward plays the move in reverse); a jump switches at once.
  // A step animates (a new step mid-slide carries on from where the piece is); a jump switches at once.
  const [animate, setAnimate] = useState(true)
  const [answered, setAnswered] = useState<string>()  // the move the student answered with: only it gets the ✓ or ✗
  const [peek, setPeek] = useState<{ fen: string; uci: string }>()  // a Stockfish move being hovered, shown as a ghost
  const list = useRef<HTMLDivElement>(null)

  const exploring = !!branch && depth > 0
  // the board shows the student's answer itself (not some other move explored from the puzzle afterwards)
  const onAnswer = exploring && depth === 1 && branch.from === live && branch.moves[0].uci === answered
  const atPuzzle = !reviewing && !exploring && view === live
  const step = line && view > 0 ? line.steps[view - 1] : undefined
  const grade = !exploring && view > 0 ? grades?.[view - 1] : undefined  // the review's grade for the move on the board
  const board = exploring ? { fen: branch.moves[depth - 1].fen, lastMove: branch.moves[depth - 1].uci, arrows: [] }
    : atPuzzle || !line ? { fen, lastMove, arrows }
    : { fen: line.fens[view], lastMove: step?.uci ?? null, arrows: view === playedAt ? [{ uci: step!.uci, color: playedColor }]
      : grade?.bad && grade.best_uci && grade.best_uci !== step?.uci ? [{ uci: grade.best_uci, color: BEST_MOVE }] : [] }

  const [playing, setPlaying] = useState(false)  // the coach's walk playing itself; anything the student does stops it
  const jump = (to: number, stepwise = false) => {
    setPlaying(false)
    setAnimate(stepwise); setBranch(undefined); setDepth(0)
    setView(Math.max(0, Math.min(last, to)))
  }
  const back = () => {
    setPlaying(false)
    setAnimate(true)
    if (branch && depth > 0) setDepth(depth - 1)
    else { setBranch(undefined); setView(Math.max(0, view - 1)) }
  }
  useEffect(() => { if (goto) jump(goto.ply, Math.abs(goto.ply - view) === 1) }, [goto?.at])
  useEffect(() => { onPly?.(exploring ? null : view) }, [view, exploring])
  // Stepping past the last move shown, when the rest of the game is another puzzle: say so, briefly.
  const [note, setNote] = useState('')
  useEffect(() => { if (!note) return; const t = setTimeout(() => setNote(''), 2200); return () => clearTimeout(t) }, [note])
  const forward = () => {
    setPlaying(false)
    // Past the answer that solved it, the game itself goes on: the move played there, then what came next. (If the
    // answer was the game move, that's on the board already, so straight to the reply.)
    const same = hasPlayed && !!branch && branch.moves[0].uci === line!.steps[playedAt - 1].uci
    const onward = !onTry && hasPlayed && onAnswer && branch.moves.length === 1
    const at = onward ? (same ? playedAt : live) : view
    if (branch && depth < branch.moves.length) { setAnimate(true); return setDepth(depth + 1) }
    if (branch && !onward) return setNote('That’s the end of your line. Click a move below to return to the game.')
    if (at === last) return setNote(onTry ? 'Solve it to see what happened next.'
      : moreHidden ? 'The rest of the game is another puzzle, coming up later.' : 'That’s the end of the game.')
    if (onward) jump(at + 1, same)
    else { setAnimate(true); setView(at + 1) }
  }
  // The student's answer: it stays on the board while the coach judges it (as the first move of a line from the puzzle).
  const [answering, setAnswering] = useState(false)
  const answer_ = (uci: string, san: string) => {
    const next = play(fen, uci)
    if (!next || !onTry) return
    setAnimate(true); setAnswering(true); setAnswered(next.uci)
    setEx({ from: live, moves: [next], depth: 1 })
    onTry(uci, san)
  }
  // Once it's checked: a right answer stays on the board (the puzzle is done, so there's no onTry any more); a wrong one
  // goes back to the puzzle to try again, unless the student has carried on exploring from it.
  const [wrong, setWrong] = useState(false)  // a wrong answer shows its red ✗ for a second before the board goes back
  useEffect(() => {
    if (locked || !answering || !onTry) return
    setAnswering(false); setWrong(true)
    const back = setTimeout(() => {
      setWrong(false)
      setEx((now) => (now && now.from === live && now.moves.length === 1 ? undefined : now))
    }, 1000)
    return () => clearTimeout(back)
  }, [locked])
  const explore = (uci: string) => {
    setPlaying(false)
    const next = play(board.fen, uci)
    if (!next) return
    setAnimate(true)
    setEx(ex ? { from: ex.from, moves: [...ex.moves.slice(0, ex.depth), next], depth: ex.depth + 1 } : { from: view, moves: [next], depth: 1 })
    if (replies) answer(next.fen)
  }
  // Stockfish plays the other side, so a line plays itself through: only if the student is still at the end of it.
  const answer = (after: string) => {
    api.eval(after).then((e) => {
      if (!e.best_uci) return
      setEx((now) => {
        if (!now || now.depth !== now.moves.length || now.moves[now.depth - 1].fen !== after) return now
        const reply = play(after, e.best_uci!)
        return reply ? { ...now, moves: [...now.moves, reply], depth: now.depth + 1 } : now
      })
    }, () => {})
  }
  // A hovered line's preview belongs to the position it was hovered on: any move clears it (the lines under the mouse are
  // replaced then, and the browser never says the mouse left them, so the preview would otherwise stick).
  useEffect(() => setPeek(undefined), [board.fen])
  // The coach's walk: its line goes on the board like a line of the student's own, from where it starts (the board as
  // it is, or else that point of the game), and plays itself a move at a time, each move with the coach's note.
  const walked = useRef<Walk | undefined>(undefined)
  useEffect(() => {
    if (!coachWalk || coachWalk === walked.current) return
    walked.current = coachWalk
    const moves: Explored[] = []
    let at = coachWalk.fen
    for (const s of coachWalk.steps) { const m = play(at, s.uci); if (!m) break; moves.push({ ...m, note: s.say }); at = m.fen }
    if (!moves.length) return
    const same = (a: string, b: string) => a.split(' ')[0] === b.split(' ')[0]
    if (same(coachWalk.fen, board.fen) && exploring) setEx({ from: ex.from, moves: [...ex.moves.slice(0, depth), ...moves], depth })
    else {
      const found = same(coachWalk.fen, board.fen) ? view : line ? line.fens.findIndex((f) => same(f, coachWalk.fen)) : -1
      const from = found >= 0 ? found : live
      setView(from); setEx({ from, moves, depth: 0 })
    }
    // the first move plays itself, then the walk waits on every move until the student moves on (→, or Next)
    setAnimate(true); setPlaying(false)
    const first = setTimeout(() => setEx((now) => now && { ...now, depth: now.depth + 1 }), 500)
    return () => clearTimeout(first)
  }, [coachWalk])
  // Each move of the walk is read out loud as it's shown; ▶ then plays on by itself once the voice is done (or after a
  // few seconds when muted), until the end or the student does anything.
  const walkNote = exploring ? branch.moves[depth - 1].note : undefined
  const [heard, setHeard] = useState('')  // the note just finished being said
  useEffect(() => {
    if (!walkNote || !branch) return
    const shown = `${branch.moves[depth - 1].san}. ${walkNote}`
    let live = true
    setHeard('')
    // the walk's first move waits for the coach's reply to be said; later moves cut in, as the student steps
    const first = branch.moves.slice(0, depth).filter((m) => m.note).length === 1
    speak(`${say(branch.moves[depth - 1].san)}. ${walkNote}`, first).then(() => { if (live) setHeard(shown) })
    return () => { live = false }
  }, [walkNote, depth])
  useEffect(() => () => stop(), [])  // leaving the puzzle stops the voice
  useEffect(() => {
    if (!playing || !ex) return
    if (ex.depth >= ex.moves.length) return setPlaying(false)
    const said = !ex.moves[ex.depth - 1]?.note || heard.startsWith(ex.moves[ex.depth - 1].san + '. ')
    const next = setTimeout(() => { setAnimate(true); setEx((now) => now && { ...now, depth: now.depth + 1 }) }, voiceOn() ? (said ? 900 : 15000) : 5000)
    return () => clearTimeout(next)
  }, [playing, ex?.depth, ex?.moves, heard])
  const walkStep = exploring && branch.moves[depth - 1].note
    ? { n: branch.moves.slice(0, depth).filter((m) => m.note).length, of: branch.moves.filter((m) => m.note).length } : undefined
  // the coach's note on the move just played, in a bubble on the board beside that piece
  const callout = walkStep && branch && !peek ? {
    square: branch.moves[depth - 1].uci.slice(2, 4), move: `${branch.moves[depth - 1].number} ${branch.moves[depth - 1].san}`,
    text: branch.moves[depth - 1].note!, n: walkStep.n, of: walkStep.of, playing,
    onPrev: () => back(), onNext: () => forward(), onPlay: () => setPlaying(!playing),
    onClose: () => { stop(); jump(branch.from) },
  } : undefined
  const evaluation = useEval(board.fen, showEval)
  const drawn = coachArrows && coachArrows.fen === board.fen ? coachArrows.arrows.map((uci) => ({ uci, color: COACH })) : []
  // Tell the chat what's on the board, so the coach answers about this position, not just the lesson's.
  const moveName = (i: number) => (line && i > 0 ? `${line.steps[i - 1].number} ${line.steps[i - 1].san}` : 'the start')
  useEffect(() => {
    onContext?.({
      fen: board.fen,
      view: exploring ? 'explored' : atPuzzle ? 'puzzle' : view === playedAt ? 'played' : 'game',
      game_move: exploring || atPuzzle ? null : moveName(view),
      from: exploring ? (ex.from === live ? 'the lesson position' : moveName(ex.from)) : null,
      explored: exploring ? ex.moves.slice(0, depth).map((m) => `${m.number} ${m.san}`) : [],
      eval: evaluation?.fresh ? evalText(evaluation) : null,
    })
  }, [board.fen, view, depth, ex, evaluation?.fresh])

  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      // In the chat box the arrows move the cursor through what's typed. Escape leaves the box, and an empty box has no
      // cursor to move, so there the arrows step through the game.
      const field = (e.target as HTMLElement).closest<HTMLInputElement | HTMLTextAreaElement>('input, textarea')
      if (field) {
        if (e.key === 'Escape') { field.blur(); return }
        if (field.value !== '' || (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight')) return
      }
      if (e.key === 'Escape' && callout) { callout.onClose(); return }  // Escape ends the coach's walkthrough
      if (e.key === 'ArrowLeft') { e.preventDefault(); back() }
      if (e.key === 'ArrowRight') { e.preventDefault(); forward() }
    }
    window.addEventListener('keydown', keys)
    return () => window.removeEventListener('keydown', keys)
  })
  // keep the current move in view, scrolling the move list only (never the page)
  useEffect(() => {
    const box = list.current, item = box?.querySelector<HTMLElement>('[aria-current="true"]')
    if (!box || !item) return
    // whole lines only (24px each), so a line is never cut in half; the list is positioned, so offsets are inside it
    const row = Math.floor((item.offsetTop + item.offsetHeight / 2) / 24), rows = Math.round(box.clientHeight / 24)
    const first = Math.round(box.scrollTop / 24)
    if (row < first || row >= first + rows) box.scrollTop = Math.max(0, row - rows + 1) * 24
  }, [view, depth, branch])

  const shownCaption = wrong && onAnswer
    ? <>{lastVerdict === 'better' ? 'Better, but not best' : 'Not quite'}: <b>{branch.moves[0].san}</b> ({say(branch.moves[0].san)})</>
    : answering && onAnswer ? caption
    : walkStep ? <>Your coach's line, move {walkStep.n} of {walkStep.of}. {walkStep.n < walkStep.of ? '→ for the next move, ' : ''}← to go back.</>
    : exploring
    ? <>Exploring your own line: <b>{branch.moves[depth - 1].san}</b> ({say(branch.moves[depth - 1].san)}). ← to step back.</>
    : atPuzzle ? caption
    : grade && step ? <>{step.number} <b>{step.san}</b> ({say(step.san)}): <span style={{ color: grade.color }}>{grade.name.toLowerCase()}</span>
        {grade.bad && grade.best ? <>. Best was <b>{grade.best}</b></> : null}{grade.note && <span className="grade-note"> · {grade.note}</span>}</>
    : view === playedAt ? playedCaption
    : step ? <>{step.number} {step.side} played <b>{step.san}</b> ({say(step.san)})</>
    : <>The start of the game</>

  // The student's explored line, shown in brackets right after the move it starts from.
  const Branch = () => branch ? (
    <span className="branch">
      {branch.moves.map((m, j) => (
        <button key={j} className="move" aria-current={depth === j + 1} onClick={() => { setAnimate(Math.abs(j + 1 - depth) === 1); setDepth(j + 1) }}>
          {(j === 0 || m.number.endsWith('.')) && <span className="num">{m.number}</span>}{m.san}
        </button>
      ))}
      <button className="drop" aria-label="Clear your line" onClick={() => { setBranch(undefined); setDepth(0) }}>×</button>
    </span>
  ) : null

  const lines = showLines && <Lines fen={board.fen} onPeek={(next) => setPeek((now) => (now && next && now.fen === next.fen && now.uci === next.uci ? now : next))} onPlay={(moves) => {
    // the line goes on from wherever the board is: the end of the explored line, or a game position
    setPeek(undefined)
    const played: Explored[] = []
    let at = board.fen
    for (const uci of moves) { const m = play(at, uci); if (!m) break; played.push(m); at = m.fen }
    if (!played.length) return
    setAnimate(true); setAnswering(false)
    setEx(exploring ? { from: ex.from, moves: [...ex.moves.slice(0, depth), ...played], depth: depth + 1 }
      : { from: view, moves: played, depth: 1 })
  }} />
  const shownFen = peek ? peek.fen : board.fen

  return (
    <div className="stage" onMouseDown={(e) => {
      // a click anywhere on the board's side takes the typing cursor out of the chat, so the arrows step the game again
      const typing = document.activeElement
      if (typing instanceof HTMLElement && typing.matches('input, textarea') && !(e.target as HTMLElement).closest('input, textarea')) typing.blur()
    }}>
      <div className="stage-inner">
        <div className="board-top">
          <Material fen={shownFen} />
          <span className="to-move">{shownFen.split(' ')[1] === 'w' ? 'White' : 'Black'} to move</span>
          {top}
        </div>
        <div className={`board-row ${showEval ? '' : 'no-eval'}`}>
          {showEval && <EvalBar evaluation={evaluation} flip={orientation === 'black'} />}
          {/* never locked: while the coach answers, moves here just explore */}
          <Board fen={shownFen} orientation={orientation} lastMove={board.lastMove} ghost={peek?.uci}
            arrows={peek ? [] : [...board.arrows, ...drawn]} animate={animate && !peek}
            mark={peek ? undefined : answering && !onTry && onAnswer ? { square: ex.moves[0].uci.slice(2, 4), right: true }
              : wrong && onAnswer ? { square: ex.moves[0].uci.slice(2, 4), right: false, close: lastVerdict === 'better' } : undefined}
            onTry={(uci, san) => (atPuzzle && onTry && !locked ? answer_(uci, san) : explore(uci))} callout={callout}
            badge={grade && step && !peek ? { square: step.uci.slice(2, 4), text: grade.mark, color: grade.color, label: grade.name } : undefined} />
          {note && <div className="toast" role="status">{note}</div>}
        </div>
        {line && (
          <div className="strip" role="group" aria-label="Moves">
            <button onClick={() => jump(0)} disabled={view === 0 && !exploring} aria-label="Start of the game"><Icon d="M6 5v14M18 6l-8 6 8 6z" /></button>
            {/* the game as flowing text, the current move kept in view; ← and → step through it */}
            <div className="moveline" ref={list}>
              {branch && branch.from === 0 && <Branch />}
              {line.steps.map((s, i) => {
                const index = i + 1
                return (
                  <Fragment key={index}>
                    {(s.side === 'White' || i === 0) && <span className="num">{s.number}</span>}
                    <button className={`move ${index === playedAt ? (playedGood ? 'played good' : 'played') : ''}`}
                      title={index === playedAt ? playedLabel : undefined}
                      aria-current={!exploring && view === index} onClick={() => jump(index, Math.abs(index - view) === 1)}>{s.san}
                      {(grades?.[i]?.bad || grades?.[i]?.mark === '!!') && <i className="grade" style={{ color: grades[i].color }}>{grades[i].mark}</i>}</button>
                    {branch && branch.from === index && <Branch />}
                  </Fragment>
                )
              })}
            </div>
            <button onClick={() => (view === last && !exploring ? forward() : jump(last, view === last - 1 && !exploring))} disabled={view === last && !exploring && !moreHidden} aria-label={last > playedAt && hasPlayed ? 'Go to the end' : `Go to ${playedLabel}`}><Icon d="M6 6l8 6-8 6zM18 5v14" /></button>
          </div>
        )}
        <div className="under-row">
          <p className={`under ${!exploring && view === playedAt && !playedGood ? 'played' : ''}`}>{shownCaption}</p>
          {line && !atPuzzle && !reviewing && <button className="to-puzzle" onClick={() => jump(live, !exploring && Math.abs(live - view) === 1)}>Back to the puzzle</button>}
        </div>
      </div>
      {lines && (linesTarget ? createPortal(lines, linesTarget) : lines)}
    </div>
  )
}

const VALUE: Record<string, number> = { p: 1, n: 3, b: 3, r: 5, q: 9 }
const GLYPH: Record<string, string> = { q: '♛', r: '♜', b: '♝', n: '♞', p: '♟' }

/** Who's ahead on material in the position shown, and by which pieces: "White +3 ♝". */
function Material({ fen }: { fen: string }) {
  const count: Record<string, number> = {}
  for (const c of fen.split(' ')[0]) if (/[pnbrqPNBRQ]/.test(c)) count[c] = (count[c] ?? 0) + 1
  let white = 0
  const extra: string[] = []  // the pieces one side has more of than the other
  for (const t of 'qrbnp') {
    const d = (count[t.toUpperCase()] ?? 0) - (count[t] ?? 0)
    white += d * VALUE[t]
    for (let i = 0; i < Math.abs(d); i++) extra.push((d > 0 ? 'w' : 'b') + t)
  }
  const pieces = (side: string) => extra.filter((e) => e[0] === side).map((e) => GLYPH[e[1]]).join('')
  const leader = white > 0 ? 'w' : 'b', other = leader === 'w' ? 'b' : 'w'
  // an uneven trade shows both sides' extra pieces: "White +1 ♜♟♟ vs ♝♞"
  return (
    <p className="material" aria-label="Material">
      {white === 0 && !extra.length ? 'Material is even'
        : <>{white === 0 ? 'Even' : <>{leader === 'w' ? 'White' : 'Black'} <b>+{Math.abs(white)}</b></>}
          {' '}<span>{pieces(leader)}</span>{pieces(other) && <> vs <span>{pieces(other)}</span></>}</>}
    </p>
  )
}

export const Icon = ({ d }: { d: string }) => <svg viewBox="0 0 24 24" aria-hidden><path d={d} /></svg>

const COACH = 'rgb(84 156 255 / .85)'  // the coach's arrows
const BEST_MOVE = 'rgb(21 120 27 / .85)'  // a review's better move, where the one played was a mistake

/** A score as the bar shows it: +1.3, −0.4, M3, or the result. */
function evalText(e: Eval) {
  if (e.mate !== null) return e.mate === 0 ? e.winner ?? '' : `M${Math.abs(e.mate)} for ${e.mate > 0 ? 'White' : 'Black'}`
  const p = e.pawns ?? 0
  return Math.abs(p) < 0.05 ? '0.0' : `${p > 0 ? '+' : '−'}${Math.abs(p).toFixed(1)}`
}

/** One move from a position, as an explored move; nothing if it isn't legal there. */
function play(fen: string, uci: string): Explored | undefined {
  try {
    const game = new Chess(fen)
    const number = `${game.moveNumber()}${game.turn() === 'w' ? '.' : '…'}`
    const move = game.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] ?? 'q' })
    return { san: move.san, uci: move.from + move.to + (move.promotion ?? ''), fen: game.fen(), number }
  } catch {
    return undefined
  }
}

/** Stockfish's top lines from the position on the board, each one click to play through. Worked out once the board
 * settles, so stepping through moves quickly doesn't queue up a search for every position passed. The best three show
 * right away; the next few load behind them, ready for when "Show more" is clicked (which then stays on). */
function Lines({ fen, onPlay, onPeek }: {
  fen: string; onPlay: (moves: string[]) => void
  onPeek: (peek?: { fen: string; uci: string }) => void  // pointing at a line: its first move, shown as a ghost (on a real
                                                         // mouse move, not lines appearing under a still mouse)
}) {
  const [best, setBest] = useState<Line[]>()
  const [more, setMore] = useState<Line[]>()
  const [all, setAll] = useState(false)
  const [shown, setShown] = useState<{ fen: string; lines: Line[] }>()  // the last lines worked out, kept while the next load
  useEffect(() => { if (best && (!all || more)) setShown({ fen, lines: [...best, ...(all ? more ?? [] : [])] }) }, [best, more, all])
  useEffect(() => {
    setBest(undefined); setMore(undefined)
    const stop = new AbortController()
    const unless = (then: () => void) => () => { if (!stop.signal.aborted) then() }
    let wait = setTimeout(() => api.lines(fen, stop.signal).then((found) => {
      if (stop.signal.aborted) return
      setBest(found)
      if (found.length < 3) return setMore([])  // that was every legal move
      wait = setTimeout(() => api.lines(fen, stop.signal, true).then(setMore, unless(() => setMore([]))), 400)
    }, unless(() => { setBest([]); setMore([]) })), 250)
    return () => { clearTimeout(wait); stop.abort() }
  }, [fen])
  // Until this position's lines are in, the last ones stay (faded): the card keeps its size and nothing below it jumps.
  const fresh = shown?.fen === fen
  const lines = shown?.lines
  return (
    <div className={`lines ${lines && !fresh ? 'stale' : ''}`}>
      <b>Stockfish lines</b>
      {!lines ? <small>Thinking…</small> : !lines.length ? <small>The game is over here.</small> : lines.map((l, i) => {
        const steps: Explored[] = []
        let at = shown!.fen
        for (const uci of l.moves) { const m = play(at, uci); if (!m) break; steps.push(m); at = m.fen }
        const pawns = Math.abs(l.pawns ?? 0) < 0.05 ? 0 : l.pawns ?? 0  // never "−0.0"
        const score = l.mate !== null ? `M${Math.abs(l.mate)}` : `${pawns > 0 ? '+' : pawns < 0 ? '−' : ''}${Math.abs(pawns).toFixed(1)}`
        return (
          <button key={i} disabled={!fresh} onClick={() => onPlay(l.moves)}
            title={steps.map((m, j) => `${j === 0 || m.number.endsWith('.') ? m.number + ' ' : ''}${m.san}`).join(' ')}
            onMouseMove={() => fresh && steps[0] && onPeek({ fen, uci: steps[0].uci })} onMouseLeave={() => onPeek(undefined)}>
            <span className="score">{score}</span>
            <span>{steps.map((m, j) => `${j === 0 || m.number.endsWith('.') ? m.number + ' ' : ''}${m.san}`).join(' ')}</span>
          </button>
        )
      })}
      {/* the row is always there once lines are, so the card never grows when the extra lines arrive */}
      {lines && (all && !more ? <small className="more">Loading more…</small>
        : <button className="more" disabled={!more?.length} style={more?.length ? undefined : { visibility: 'hidden' }}
            onClick={() => { onPeek(undefined); setAll(!all) }}>{all ? 'Show fewer' : 'Show more'}</button>)}
    </div>
  )
}

/** Stockfish's score for the position on the board; the last one stays (faded) while the next is worked out. */
function useEval(fen: string, on: boolean) {
  const [got, setGot] = useState<{ fen: string; evaluation: Eval }>()
  useEffect(() => {
    if (!on) return
    const stop = new AbortController()
    const wait = setTimeout(() => api.eval(fen, stop.signal).then((evaluation) => setGot({ fen, evaluation }), () => {}), 120)
    return () => { clearTimeout(wait); stop.abort() }
  }, [fen, on])
  return got && { ...got.evaluation, fresh: got.fen === fen }
}

/** The evaluation bar: White's share from White's side of the board, the score at the leading side's end. */
function EvalBar({ evaluation: e, flip }: { evaluation?: Eval & { fresh: boolean }; flip: boolean }) {
  const white = !e ? 50
    : e.mate !== null ? (e.mate > 0 ? 100 : e.mate < 0 ? 0 : e.winner === '1-0' ? 100 : e.winner === '0-1' ? 0 : 50)
    : 100 / (1 + Math.exp(-0.368 * (e.pawns ?? 0)))
  const text = !e ? '' : e.mate !== null ? (e.mate === 0 ? (e.winner === '1/2-1/2' ? '½' : e.winner === '1-0' ? '1-0' : '0-1') : `M${Math.abs(e.mate)}`)
    : Math.abs(e.pawns ?? 0) < 0.05 ? '0.0' : `${(e.pawns ?? 0) > 0 ? '+' : '−'}${Math.abs(e.pawns ?? 0).toFixed(1)}`
  const whiteEnd = flip ? 'top' : 'bottom', blackEnd = flip ? 'bottom' : 'top'
  return (
    <div className={`evalbar ${e && !e.fresh ? 'stale' : ''}`} role="img" aria-label={e ? `Evaluation ${text}` : 'Evaluating'}>
      <i style={{ height: `${white}%`, [whiteEnd]: 0 }} />
      {e && <b className={white >= 50 ? 'on-white' : 'on-black'} style={{ [white >= 50 ? whiteEnd : blackEnd]: 4 }}>{text}</b>}
    </div>
  )
}
