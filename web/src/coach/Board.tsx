import { Chess, type Square } from 'chess.js'
import { Chessground } from 'chessground'
import type { Api } from 'chessground/api'
import type { Config } from 'chessground/config'
import type { DrawBrushes, DrawShape } from 'chessground/draw'
import type { Key, Role } from 'chessground/types'
import 'chessground/assets/chessground.base.css'
import 'chessground/assets/chessground.cburnett.css'
import { useEffect, useLayoutEffect, useRef } from 'react'

// The board is lichess's chessground: a move animates from the very next frame, a move that interrupts another carries on
// from wherever the piece is, and dragging follows the hand. React only tells it what to show.

const ROLES: Record<string, Role> = { p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king' }
const ANIMATION_MS = 160

/** The lesson board. The student plays one try at a time; `tried` shows it while it's being checked. */
export type Callout = {
  square: string; move: string; text: string; n: number; of: number; playing: boolean
  onPrev: () => void; onNext: () => void; onPlay: () => void; onClose: () => void
}

export function Board({ fen, orientation, lastMove, tried, onTry, locked, arrows = [], animate = true, mark, ghost, callout, badge }: {
  fen: string; orientation: 'white' | 'black'; lastMove?: string | null; tried?: string
  onTry?: (uci: string, san: string) => void; locked?: boolean; arrows?: { uci: string; color: string }[]
  animate?: boolean // off for jumps, so pieces never slide across the board
  mark?: { square: string; right: boolean; close?: boolean }  // where a tried move landed: ✓ green, ✗ red, or yellow if close
  ghost?: string  // a move only being looked at (hovering a line): an arrow and a faint piece where it would land
  callout?: Callout  // the coach's note on a move it's walking through, in a bubble beside that piece
  badge?: { square: string; text: string; color: string; label: string }  // a game review's grade for the move that landed here
}) {
  const el = useRef<HTMLDivElement>(null)
  const cg = useRef<Api | undefined>(undefined)
  const game = new Chess(fen)
  if (tried) game.move({ from: tried.slice(0, 2), to: tried.slice(2, 4), promotion: tried[4] ?? 'q' })
  const turn = game.turn() === 'w' ? 'white' : 'black'
  const frozen = locked || !!tried || !onTry
  // what a move on the board is played against: the position as it is now (read when the move is made)
  const now = useRef({ fen: game.fen(), onTry })
  now.current = { fen: game.fen(), onTry }

  const highlight = tried ?? lastMove
  const dests = new Map<Key, Key[]>()
  if (!frozen) for (const m of game.moves({ verbose: true })) dests.set(m.from as Key, [...(dests.get(m.from as Key) ?? []), m.to as Key])
  // the student's own arrows (right-click and drag), lichess's colors; ours for the coach and for a hovered line
  const brushes: DrawBrushes = {
    green: { key: 'g', color: '#15781b', opacity: 1, lineWidth: 10 }, red: { key: 'r', color: '#882020', opacity: 1, lineWidth: 10 },
    blue: { key: 'b', color: '#003088', opacity: 1, lineWidth: 10 }, yellow: { key: 'y', color: '#e68f00', opacity: 1, lineWidth: 10 },
    ghost: { key: 'ghost', color: '#2b2a28', opacity: 0.55, lineWidth: 11 },
  }
  const shapes: DrawShape[] = arrows.map((a) => {
    const key = 'c' + a.color.replace(/[^a-z0-9]/gi, '')
    brushes[key] = { key, color: a.color, opacity: 1, lineWidth: 11 }
    return { orig: a.uci.slice(0, 2) as Key, dest: a.uci.slice(2, 4) as Key, brush: key }
  })
  if (ghost) {
    const piece = game.get(ghost.slice(0, 2) as Square)
    shapes.push({ orig: ghost.slice(0, 2) as Key, dest: ghost.slice(2, 4) as Key, brush: 'ghost' })
    if (piece) shapes.push({ orig: ghost.slice(2, 4) as Key, piece: { role: ROLES[piece.type], color: piece.color === 'w' ? 'white' : 'black' } })
  }
  const config = {
    fen: game.fen(),
    orientation,
    turnColor: turn,
    check: game.inCheck() ? turn : false,
    lastMove: highlight ? [highlight.slice(0, 2), highlight.slice(2, 4)] as Key[] : undefined,
    animation: { enabled: animate, duration: ANIMATION_MS },
    highlight: { lastMove: true, check: true, custom: new Map(tried ? [[tried.slice(0, 2) as Key, 'tried'], [tried.slice(2, 4) as Key, 'tried']] : []) },
    movable: { free: false, color: frozen ? undefined : turn, dests, showDests: true },
    draggable: { enabled: true, showGhost: true, distance: 3 },
    selectable: { enabled: true },
    drawable: { enabled: true, visible: true, eraseOnClick: true, autoShapes: shapes, brushes },
    coordinates: true,
  } satisfies Config

  useLayoutEffect(() => {
    cg.current = Chessground(el.current!, {
      ...config,
      movable: {
        ...config.movable,
        events: {
          after: (from: Key, to: Key) => {
            const { fen, onTry } = now.current
            try {
              const move = new Chess(fen).move({ from, to, promotion: 'q' })
              onTry?.(move.from + move.to + (move.promotion ?? ''), move.san)
            } catch { /* not legal: the next update puts the board back */ }
          },
        },
      },
    })
    const resized = new ResizeObserver(() => cg.current?.redrawAll())
    resized.observe(el.current!)
    return () => { resized.disconnect(); cg.current?.destroy(); cg.current = undefined }
  }, [])
  // Every render tells the board what to show; it works out what moved and animates just that. A jump (no animation) to a
  // new position first stops any slide still running and redraws from scratch: chessground would otherwise leave the
  // fading copy of a piece from the stopped slide on the board for good.
  const shownFen = useRef(config.fen)
  useEffect(() => {
    const api = cg.current
    if (!api) return
    const jump = !animate && shownFen.current !== config.fen
    shownFen.current = config.fen
    if (jump) api.state.animation.current = undefined
    api.set(config)
    if (jump) api.redrawAll()
  })

  return (
    <div className="board" data-fen={game.fen()}>
      <div ref={el} className="cg" />
      {mark && <span key={mark.square + mark.right} className={`verdict-mark ${mark.right ? '' : mark.close ? 'close' : 'wrong'}`} aria-label={mark.right ? 'Found it' : 'Not it'}
        style={corner(mark.square, orientation)}>{mark.right ? '✓' : '✕'}</span>}
      {badge && <span key={badge.square + badge.text + fen} className="verdict-mark graded" aria-label={badge.label}
        style={{ ...corner(badge.square, orientation), background: badge.color }}>{badge.text}</span>}
      {callout && <Bubble {...callout} orientation={orientation} />}
    </div>
  )
}

/** The coach's note beside the piece it just moved: to the right of it on the left half of the board, else to its left;
 * level with it, or rising from it on the lower half. Steps with ‹ ›, plays on by itself with ▶, ends with ✕. */
function Bubble({ square, move, text, n, of, playing, onPrev, onNext, onPlay, onClose, orientation }: Callout & { orientation: 'white' | 'black' }) {
  const file = square.charCodeAt(0) - 97, rank = Number(square[1]) - 1
  const col = orientation === 'white' ? file : 7 - file, row = orientation === 'white' ? 7 - rank : rank
  const place = {
    ...(col < 4 ? { left: `${(col + 1) * 12.5 + 1}%` } : { right: `${(8 - col) * 12.5 + 1}%` }),
    ...(row < 5 ? { top: `${row * 12.5 + 1}%` } : { bottom: `${(7 - row) * 12.5 + 1}%` }),
  }
  return (
    <div className={`bubble ${col < 4 ? 'from-left' : 'from-right'} ${row < 5 ? 'from-top' : 'from-bottom'}`} style={place}
      onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-label={`Your coach, move ${n} of ${of}`}>
      <p><b>{move}</b> {text}</p>
      <div className="bubble-bar">
        <span>{n} / {of}</span>
        <button onClick={onPrev} aria-label="Back one move">‹</button>
        <button onClick={onNext} disabled={n === of} aria-label="Next move">›</button>
        <button onClick={onPlay} disabled={n === of && !playing} aria-label={playing ? 'Pause' : 'Play on by itself'}>{playing ? '❚❚' : '▶'}</button>
        <button onClick={onClose} aria-label="End the walkthrough">✕</button>
      </div>
    </div>
  )
}

/** Where a square's top-right corner is on the board, as percentages, for a badge sitting in that corner. */
function corner(square: string, orientation: 'white' | 'black') {
  const file = square.charCodeAt(0) - 97, rank = Number(square[1]) - 1
  const col = orientation === 'white' ? file : 7 - file, row = orientation === 'white' ? 7 - rank : rank
  return { left: `${(col + 1) * 12.5}%`, top: `${row * 12.5}%` }
}
