export type GameRow = {
  id: string; color: 'white' | 'black'; opponent: string; rating: number | null; opponent_rating: number | null
  result: 'win' | 'loss' | 'draw'; time_class: string; played: string; analysed: number; moments: number; done: number | null
  time_control: string; moves: number; opening: string
}
export type Highlight = {
  id: number; game_id: string; ply: number; fen: string; history: string; last_move: string | null; played: string
  played_uci: string; kind: 'prevented' | 'key'; threat: string | null; threat_uci: string | null
  alternative: string; alternative_uci: string; explanation: string | null
}
export type Grade = 'best' | 'excellent' | 'good' | 'inaccuracy' | 'mistake' | 'blunder'
/** A game with its review, if it has one: accuracy 0-100 for each side, the student's grades, and its rank (1 = best)
 * among their games long enough to rank, overall and in its time class. */
export type ReviewRow = {
  id: string; color: 'white' | 'black'; opponent: string; rating: number | null; opponent_rating: number | null
  result: 'win' | 'loss' | 'draw'; time_class: string; played: string; time_control: string; moves: number; opening: string
  accuracy: number | null; opponent_accuracy: number | null; tally: Record<Grade, number> | null
  ranked: boolean; rank: number | null; of: number | null; class_rank: number | null; class_of: number | null
  insights: Insights | null
}
/** What coach/insights.py adds to a reviewed game. Chances are the student's, 0-100; plies count from 0; clocks in seconds. */
export type Insights = {
  peak: number; low: number; turning: number | null; outcome: 'thrown' | 'comeback' | null
  brilliant: number; brilliant_plies: number[]
  phases: { opening: number | null; middlegame: number | null; endgame: number | null }
  clocked: boolean; time_left: number | null; lowest_clock: number | null; average_spent: number
  blunders: number; blunders_low_time: number; blunders_rushed: number
  me: Side; them: Side  // the same counts for the student and their opponent, to compare like with like
}
export type Side = {
  moves: number; blunders: number; hung: number; brilliant: number; fast_moves: number; fast_blunders: number; slow_moves: number; slow_blunders: number
  phases: Record<'opening' | 'middlegame' | 'endgame', [number, number]>  // accuracy summed over moves, and the moves
}
/** One move of a review: its grade, winning chance given away, Stockfish's choice, and White's chance after it. */
export type ReviewMove = {
  san: string; uci: string; grade: Grade; lost: number; best: string | null; best_uci: string | null; white: number
  brilliant: boolean; clock: number | null; spent: number | null; phase: 'opening' | 'middlegame' | 'endgame'
  hung: boolean  // a blunder that left material the opponent could simply take
}
export type Review = ReviewRow & { start: number; plies: ReviewMove[]; verdict: string | null }
export type Eval = { pawns: number | null; mate: number | null; winner: string | null; best: string | null; best_uci: string | null }
export type Puzzle = {
  id: number; kind: string; moment: Moment
  done?: { at: string; result: 'solved' | 'revealed'; times: number } | null  // last completed, from the lasting record
  game: { game_id: string; opponent: string; opponent_rating: number | null; result: string; time_class: string; color: 'white' | 'black'; played: string }
}
/** One of Stockfish's lines: the score from White's side, and the moves (UCI). */
export type Line = { pawns: number | null; mate: number | null; moves: string[] }
export type Practice = { puzzles: Puzzle[]; scanned: number; games: number }
export type Check = { check: { fen?: string; moves?: string[]; lines?: number }; stockfish: string }
export type Message = { role: 'student' | 'coach'; text: string; move: string | null; verdict: string | null; work?: Check[] }
export type Arrows = { fen: string; arrows: string[] }  // the coach's arrows, for the position they were drawn on
/** A line the coach plays on the board, move by move, from the position `fen`, with a note on each move. */
export type Walk = { fen: string; steps: { uci: string; san: string; say: string }[] }
export type Live = { student: { text: string; move: string | null; verdict: string | null }; coach: string; status: string; arrows?: Arrows; walk?: Walk }
/** What the student's board shows, sent with each question so the coach sees it too. */
export type BoardContext = { fen: string; view: 'puzzle' | 'game' | 'played' | 'explored'; game_move: string | null; from: string | null; explored: string[]; eval: string | null }
type Event = { type: 'student'; text: string; move: string | null; verdict: string | null }
  | { type: 'text' | 'status' | 'reset' | 'replace'; text: string } | { type: 'error'; message: string } | { type: 'done'; lesson: Lesson }
  | ({ type: 'arrows' } & Arrows)
  | ({ type: 'walk' } & Walk)

/** A lesson action whose answer streams in: `onChange` gets the exchange as it grows; resolves with the saved lesson. */
async function stream(path: string, body: unknown, live: Live, onChange: (live: Live) => void): Promise<Lesson> {
  let response: Response
  try {
    response = await reach(`/api/coach/${path}${path.includes('?') ? '&' : '?'}stream=true`, {
      method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' },
    })
  } catch {
    throw new Error(UNREACHABLE)
  }
  if (!response.ok || !response.body) {
    const data = await response.json().catch(() => null)
    throw new Error(typeof data?.detail === 'string' ? data.detail : [502, 503, 504].includes(response.status) ? UNREACHABLE : `Something went wrong (error ${response.status}).`)
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines.filter(Boolean)) {
      const event = JSON.parse(line) as Event
      if (event.type === 'done') return event.lesson
      if (event.type === 'error') throw new Error(event.message)
      live = event.type === 'arrows' ? { ...live, arrows: { fen: event.fen, arrows: event.arrows } }
        : event.type === 'walk' ? { ...live, walk: { fen: event.fen, steps: event.steps } }
        : event.type === 'student' ? { ...live, student: { text: event.text, move: event.move, verdict: event.verdict } }
        : event.type === 'text' ? { ...live, coach: live.coach + event.text, status: '' }
        : event.type === 'status' ? { ...live, status: event.text }
        : event.type === 'reset' ? { ...live, coach: '' }
        : { ...live, coach: event.text, status: '' }
      onChange(live)
    }
  }
  throw new Error('The coach stopped before finishing. Try again.')
}
export type Moment = {
  id: number; ply: number; fen: string; history: string; last_move: string | null
  played?: string; played_uci?: string  // hidden while a good-move puzzle is open: there it's the answer
  puzzle_kind?: 'closing' | 'subtle' | 'good' | null
  before: number; after: number; status: 'open' | 'solved' | 'revealed'; messages: Message[]
  best?: string; best_uci?: string; in_lesson?: number
  next?: string[]  // once it's done: what happened next in the game, up to its next puzzle
  more?: boolean   // ... and the game goes on past that, hidden because it's another puzzle
}
export type Lesson = {
  id: string; username: string; color: 'white' | 'black'; opponent: string; rating: number | null
  opponent_rating: number | null; result: string; time_class: string; played: string; summary: string | null
  moments: Moment[]
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await reach(`/api/coach/${path}`, {
      method, body: body ? JSON.stringify(body) : undefined, headers: { 'Content-Type': 'application/json' },
    })
  } catch {
    throw new Error(UNREACHABLE)
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) throw new Error(typeof data?.detail === 'string' ? data.detail : [502, 503, 504].includes(response.status) ? UNREACHABLE : `Something went wrong (error ${response.status}).`)
  return data
}

const id = (game: string) => `id=${encodeURIComponent(game)}`
export const api = {
  games: (username: string) => call<GameRow[]>('GET', `players/${encodeURIComponent(username)}/games`),
  savedGames: (username: string) => call<GameRow[]>('GET', `players/${encodeURIComponent(username)}/games?saved=true`),
  lesson: (game: string) => call<Lesson>('GET', `games?${id(game)}`),
  attempt: (moment: number, move: string, reason: string) => call<Lesson>('POST', `moments/${moment}/attempt`, { move, reason }),
  hint: (moment: number) => call<Lesson>('POST', `moments/${moment}/hint`),
  ask: (moment: number, text: string) => call<Lesson>('POST', `moments/${moment}/ask`, { text }),
  reveal: (moment: number) => call<Lesson>('POST', `moments/${moment}/reveal`),
  summary: (game: string) => call<Lesson>('POST', `games/summary?${id(game)}`),
  stream,
  /** Stockfish's best three lines, or with `more` the five after those (slower, on an engine of their own). */
  lines: (fen: string, signal?: AbortSignal, more = false) =>
    fetch(`/api/coach/lines${more ? '/more' : ''}?fen=${encodeURIComponent(fen)}`, { signal })
      .then((r) => (r.ok ? (r.json() as Promise<Line[]>) : Promise.reject(new Error('No lines')))),
  show: (moment: number) => call<Moment>('POST', `moments/${moment}/show`),
  fresh: (moment: number) => call<Moment>('POST', `moments/${moment}/fresh`),
  highlights: (game: string) => call<Highlight[]>('GET', `games/highlights?${id(game)}`),
  explain,
  reviews: (username: string) => call<ReviewRow[]>('GET', `players/${encodeURIComponent(username)}/reviews`),
  review: (game: string) => call<Review>('GET', `reviews?${id(game)}`),
  verdict: (game: string) => call<{ verdict: string }>('POST', `reviews/verdict?${id(game)}`),
  practice: (username: string) => call<Practice>('GET', `players/${encodeURIComponent(username)}/practice`),
  eval: (fen: string, signal?: AbortSignal) =>
    fetch(`/api/coach/eval?fen=${encodeURIComponent(fen)}`, { signal }).then((r) => (r.ok ? (r.json() as Promise<Eval>) : Promise.reject(new Error('No evaluation')))),
}

export const moveNumber = (ply: number) => `${Math.floor(ply / 2) + 1}${ply % 2 ? '…' : '.'}`
export const date = (iso: string) => new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })

const GAMES = 'https://www.chess.com/game/'
/** A player's home in Coach: their puzzles. Their games list is one click away, at gamesPath. */
export const playerPath = (username: string) => `/coach/players/${encodeURIComponent(username)}`
/** A player's games: the Games tab (the older list at /coach/players/<name>/games still works). */
export const gamesPath = (username: string) => `/games/${encodeURIComponent(username)}`
/** chess.com's https://www.chess.com/game/live/123 opens at /coach/games/live/123. */
export const gamePath = (id: string) => `/coach/games/${id.startsWith(GAMES) ? id.slice(GAMES.length) : encodeURIComponent(id)}`
/** The Games tab: a player's games ranked, and one game's review at /games/<name>/live/123. */
export const reviewsPath = (username: string) => `/games/${encodeURIComponent(username)}`
export const reviewPath = (username: string, id: string) => `${reviewsPath(username)}/${id.startsWith(GAMES) ? id.slice(GAMES.length) : encodeURIComponent(id)}`
export const gameId = (path: string) => (path.startsWith('http') ? decodeURIComponent(path) : GAMES + path)

/** The coach's why for one good move, as it's written: `onText` gets the text so far, `onStatus` what it's doing. */
async function explain(highlight: number, onText: (text: string) => void, onStatus: (status: string) => void): Promise<Highlight> {
  let response: Response
  try {
    response = await reach(`/api/coach/highlights/${highlight}/explain`, { method: 'POST' })
  } catch {
    throw new Error(UNREACHABLE)
  }
  if (!response.ok || !response.body) throw new Error(`Something went wrong (error ${response.status}).`)
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = '', text = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines.filter(Boolean)) {
      const event = JSON.parse(line)
      if (event.type === 'done') return event.highlight
      if (event.type === 'error') throw new Error(event.message)
      if (event.type === 'status') { onStatus(event.text); continue }
      text = event.type === 'text' ? text + event.text : event.text
      onText(text)
    }
  }
  throw new Error('The coach stopped before finishing. Try again.')
}

const UNREACHABLE = 'Can’t reach Chess Lab right now. It may be restarting, so try again in a few seconds.'

/** fetch, but riding out a few seconds of the server being away (say, while it restarts): a failed connection or a
 * gateway error is retried, and only then reported. */
async function reach(url: string, init?: RequestInit): Promise<Response> {
  for (let attempt = 0; ; attempt++) {
    try {
      const response = await fetch(url, init)
      if (![502, 503, 504].includes(response.status) || attempt === 3) return response
    } catch (e) {
      if (attempt === 3) throw e
    }
    await new Promise((r) => setTimeout(r, 1500))
  }
}
