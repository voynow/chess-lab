import { Chess } from 'chess.js'

const PIECES: Record<string, string> = { K: 'king', Q: 'queen', R: 'rook', B: 'bishop', N: 'knight' }

/** A move in words: Bd4+ -> "bishop to d4, check", exd5 -> "pawn takes on d5", O-O -> "castle kingside". */
export function say(san: string) {
  const check = san.includes('#') ? ', checkmate' : san.includes('+') ? ', check' : ''
  const move = san.replace(/[+#!?]+$/, '')
  if (move.startsWith('O-O-O')) return `castle queenside${check}`
  if (move.startsWith('O-O')) return `castle kingside${check}`
  const found = move.match(/^([KQRBN])?[a-h]?[1-8]?(x)?([a-h][1-8])(?:=([QRBN]))?$/)
  if (!found) return san
  const [, piece, takes, square, promotion] = found
  return `${piece ? PIECES[piece] : 'pawn'} ${takes ? 'takes on' : 'to'} ${square}` +
    `${promotion ? `, becomes a ${PIECES[promotion]}` : ''}${check}`
}

export type Step = { fen: string; san: string; uci: string; number: string; side: 'White' | 'Black' }

/** The game from the start to the moment, plus the move actually played there and, once it's done, what came next.
 * `fens[i]` is after `steps[i - 1]`. */
export function replay(history: string, played: string, next: string[] = []) {
  const game = new Chess()
  const fens = [game.fen()]
  const steps: Step[] = []
  const push = (san: string) => {
    const side = game.turn() === 'w' ? 'White' : 'Black'
    const number = `${game.moveNumber()}${side === 'White' ? '.' : '…'}`
    const move = game.move(san)
    steps.push({ fen: game.fen(), san: move.san, uci: move.from + move.to + (move.promotion ?? ''), number, side })
    fens.push(game.fen())
  }
  try {
    for (const token of history.split(/\s+/)) if (token && !/^\d+\./.test(token)) push(token)
    const moment = steps.length
    if (played) {  // none for a good-move puzzle: the answer is the move played
      push(played)
      for (const san of next) push(san)
    }
    return { fens, steps, moment }
  } catch {
    return undefined // a history the board can't follow: the lesson still works, just without replay
  }
}
