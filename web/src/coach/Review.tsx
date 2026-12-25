import { useEffect, useMemo, useState } from 'react'
import { navigate } from '../nav'
import { api, date, gamePath, reviewPath, reviewsPath, type Grade, type Insights, type Review, type ReviewMove, type ReviewRow } from './api'
import { Analysis, type MoveGrade } from './Analysis'
import { speak, stop } from './voice'

/** The Games tab: every game reviewed by Stockfish (coach/review.py), ranked by accuracy against the player's others,
 * with what coach/insights.py adds (brilliant moves, thrown games, the clock, phases). */

type Shown = Grade | 'brilliant'
export const GRADES: { grade: Shown; name: string; mark: string; color: string }[] = [
  { grade: 'brilliant', name: 'Brilliant', mark: '!!', color: '#1baca6' },
  { grade: 'best', name: 'Best', mark: '★', color: '#81b64c' },
  { grade: 'excellent', name: 'Excellent', mark: '!', color: '#96bc4b' },
  { grade: 'good', name: 'Good', mark: '✓', color: '#97af8b' },
  { grade: 'inaccuracy', name: 'Inaccuracy', mark: '?!', color: '#f7c631' },
  { grade: 'mistake', name: 'Mistake', mark: '?', color: '#ffa459' },
  { grade: 'blunder', name: 'Blunder', mark: '??', color: '#fa412d' },
]
const look = (g: Shown) => GRADES.find((x) => x.grade === g)!
const shown = (m: ReviewMove): Shown => (m.brilliant ? 'brilliant' : m.grade)
const BAD: Shown[] = ['inaccuracy', 'mistake', 'blunder']

const ordinal = (n: number) => n + (n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] ?? 'th')
const tier = (a: number | null | undefined) => a == null ? '' : a >= 90 ? 'great' : a >= 80 ? 'good' : a >= 65 ? 'ok' : 'poor'
const mean = (xs: number[]) => (xs.length ? xs.reduce((s, x) => s + x, 0) / xs.length : null)
const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`
/** "Your best game", "2nd best of 540" */
const place = (rank: number, of: number, what: string) =>
  rank === 1 ? `Your best ${what}` : rank === of ? `Your least accurate ${what}` : `${ordinal(rank)} best of ${of} ${what}s`
/** "top 3%" for the good half, "bottom 10%" for the rest */
const share = (rank: number, of: number) => {
  const top = Math.max(1, Math.round((100 * rank) / of))
  return top <= 50 ? `top ${top}%` : `bottom ${Math.max(1, Math.round((100 * (of - rank + 1)) / of))}%`
}

/** The table's sortable columns: each one's value for a game (missing ones always sort last), and which way a first
 * click sorts it (best accuracy, best rank, newest date first). */
type Column = 'result' | 'opponent' | 'opening' | 'you' | 'them' | 'rank' | 'errors' | 'brilliant' | 'peak' | 'pace' | 'date'
const COLUMNS: Record<Column, { value: (g: ReviewRow, kind: string) => number | string | null; first: 'asc' | 'desc' }> = {
  result: { value: (g) => ({ win: 0, draw: 1, loss: 2 })[g.result], first: 'asc' },
  opponent: { value: (g) => g.opponent.toLowerCase(), first: 'asc' },
  opening: { value: (g) => g.opening || null, first: 'asc' },
  you: { value: (g) => g.accuracy, first: 'desc' },
  them: { value: (g) => g.opponent_accuracy, first: 'desc' },
  rank: { value: (g, kind) => (kind === 'all' ? g.rank : g.class_rank), first: 'asc' },
  errors: { value: (g) => (g.tally ? g.tally.blunder * 100 + g.tally.mistake : null), first: 'desc' },
  brilliant: { value: (g) => g.insights?.brilliant ?? null, first: 'desc' },
  peak: { value: (g) => g.insights?.peak ?? null, first: 'desc' },
  pace: { value: (g) => (g.insights?.clocked ? g.insights.average_spent : null), first: 'asc' },
  date: { value: (g) => g.played, first: 'desc' },
}
const CLASSES = ['all', 'rapid', 'blitz'] as const
/** What an insight card narrows the table to. */
type Focus = { name: string; test: (g: ReviewRow) => boolean }

export function ReviewList({ username }: { username: string }) {
  const [rows, setRows] = useState<ReviewRow[]>()
  const [error, setError] = useState('')
  const [sort, setSort] = useState<{ by: Column; dir: 'asc' | 'desc' }>({ by: 'date', dir: 'desc' })
  const [kind, setKind] = useState<(typeof CLASSES)[number]>('all')
  const [tab, setTab] = useState<'games' | 'openings' | 'days'>('games')
  const [focus, setFocus] = useState<Focus>()
  const [count, setCount] = useState(50)
  const waiting = !!rows?.some((r) => r.accuracy == null)
  useEffect(() => {
    let live = true
    const load = () => api.reviews(username).then((r) => live && setRows(r), (e) => live && setError(e.message))
    load()
    const timer = setInterval(() => { if (waiting) load() }, 15000)  // while the rest are being reviewed
    return () => { live = false; clearInterval(timer) }
  }, [username, waiting])

  if (!rows) return error ? <div className="empty"><h1>{error}</h1></div> : <div className="empty"><span className="spinner" />Loading your games…</div>
  const inKind = rows.filter((r) => kind === 'all' || r.time_class === kind)
  const list = focus ? inKind.filter(focus.test) : inKind
  const value = COLUMNS[sort.by].value
  const sorted = [...list].sort((a, b) => {
    const x = value(a, kind), y = value(b, kind)
    if (x == null || y == null) return x == null && y == null ? 0 : x == null ? 1 : -1
    const order = x < y ? -1 : x > y ? 1 : 0
    return sort.dir === 'asc' ? order : -order
  })
  const by = (column: Column) => { setSort((s) => s.by === column ? { by: column, dir: s.dir === 'asc' ? 'desc' : 'asc' } : { by: column, dir: COLUMNS[column].first }); setCount(50) }
  const Head = ({ column, label, className = '', title }: { column: Column; label: string; className?: string; title?: string }) => (
    <th className={`${className} sortable`} title={title} aria-sort={sort.by === column ? (sort.dir === 'asc' ? 'ascending' : 'descending') : undefined}>
      <button onClick={() => by(column)}>{label}<span className="arrow">{sort.by === column ? (sort.dir === 'asc' ? '▲' : '▼') : ''}</span></button>
    </th>
  )
  const reviewed = rows.filter((r) => r.accuracy != null).length
  const pick = (f: Focus) => { setFocus((now) => (now?.name === f.name ? undefined : f)); setTab('games'); setCount(50) }
  return (
    <section className="reviews">
      <Cards rows={inKind} focus={focus} onPick={pick} username={username} />
      <div className="review-toolbar">
        <div className="segmented" role="group" aria-label="View">
          <button aria-pressed={tab === 'games'} onClick={() => setTab('games')}>Games</button>
          <button aria-pressed={tab === 'openings'} onClick={() => setTab('openings')}>Openings</button>
          <button aria-pressed={tab === 'days'} onClick={() => setTab('days')}>Calendar</button>
        </div>
        <div className="segmented" role="group" aria-label="Time control">
          {CLASSES.map((c) => <button key={c} aria-pressed={kind === c} onClick={() => { setKind(c); setCount(50) }}>{c === 'all' ? 'All' : c[0].toUpperCase() + c.slice(1)}</button>)}
        </div>
        <button className="toggle" aria-pressed={focus?.name === 'Brilliant'} onClick={() => pick({ name: 'Brilliant', test: (g) => !!g.insights?.brilliant })}>
          <b className="brill">!!</b> Brilliant</button>
        {focus && focus.name !== 'Brilliant' && <button className="chip" onClick={() => setFocus(undefined)}>{focus.name} <span aria-hidden>×</span></button>}
        <span className="grow" />
        {reviewed < rows.length && (
          <span className="progress" title="Games still being reviewed by Stockfish">
            <span className="bar"><span style={{ width: `${(100 * reviewed) / rows.length}%` }} /></span>{reviewed}/{rows.length} reviewed
          </span>
        )}
      </div>
      {tab === 'days' ? <Days rows={inKind} onPick={(day) => pick({ name: new Date(day + 'T12:00').toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }), test: (g) => localDay(g.played) === day })} />
        : tab === 'openings' ? <Openings rows={inKind} onPick={(name) => pick({ name, test: (g) => g.opening === name })} /> : (
        <div className="panel table-wrap">
          <table className="review-table">
            <thead>
              <tr><Head column="result" label="" /><Head column="opponent" label="Opponent" /><Head column="opening" label="Opening" className="hide-narrow" />
                <Head column="you" label="You" className="num" /><Head column="them" label="Them" className="num hide-narrow" />
                <Head column="rank" label="Rank" className="num" /><Head column="errors" label="Errors" className="hide-narrow" />
                <Head column="brilliant" label="!!" className="num hide-narrow" title="Brilliant moves: sound sacrifices" />
                <Head column="peak" label="Peak" className="hide-narrow" title="Your best winning chance in the game" />
                <Head column="pace" label="Pace" className="num hide-narrow" title="Your average seconds per move" />
                <Head column="date" label="Date" className="num" /></tr>
            </thead>
            <tbody>
              {sorted.slice(0, count).map((g) => {
                const rank = kind === 'all' ? g.rank : g.class_rank, i = g.insights
                return (
                  <tr key={g.id} onClick={() => navigate(reviewPath(username, g.id))}>
                    <td><b className={`result ${g.result}`}>{g.result === 'win' ? 'W' : g.result === 'loss' ? 'L' : 'D'}</b></td>
                    <td className="who"><span className="who-in">
                      <i className={`piece ${g.color}`} aria-label={`You played ${g.color}`} />
                      <a href={reviewPath(username, g.id)} onClick={(e) => e.stopPropagation()}>{g.opponent}</a>
                      {g.opponent_rating && <small>{g.opponent_rating}</small>}</span>
                    </td>
                    <td className="opening hide-narrow" title={g.opening}>{g.opening || '—'}</td>
                    <td className="num">{g.accuracy == null ? <span className="muted">…</span> : <b className={`acc ${tier(g.accuracy)}`}>{g.accuracy.toFixed(1)}</b>}</td>
                    <td className="num muted hide-narrow">{g.opponent_accuracy?.toFixed(1) ?? ''}</td>
                    <td className="num">{rank ? <span className={rank <= 3 ? 'podium' : ''}>#{rank}</span> : <span className="muted" title="Under 10 moves: too short to rank">—</span>}</td>
                    <td className="errors hide-narrow">{g.tally && <Errors tally={g.tally} />}</td>
                    <td className="num hide-narrow">{i?.brilliant ? <b className="brill">{i.brilliant}!!</b> : ''}</td>
                    <td className="hide-narrow">{i && <Peak insights={i} />}</td>
                    <td className="num muted hide-narrow">{i?.clocked ? `${i.average_spent.toFixed(0)}s` : ''}</td>
                    <td className="num muted">{date(g.played)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {!sorted.length && <p className="empty-row">No games here yet.</p>}
        </div>
      )}
      {tab === 'games' && sorted.length > count && <div className="more"><button onClick={() => setCount(count + 50)}>Show more</button></div>}
    </section>
  )
}

/** The student's blunders and mistakes in a game, as small colored marks: nothing when there were none. */
function Errors({ tally }: { tally: Record<Grade, number> }) {
  return <>{(['blunder', 'mistake'] as Grade[]).filter((g) => tally[g]).map((g) =>
    <span key={g} className="err" style={{ color: look(g).color }} title={`${look(g).name}s: ${tally[g]}`}>{tally[g]}{look(g).mark}</span>)}</>
}

/** The best winning chance the student had, as a small bar, tagged when a won position was thrown or a lost one saved. */
function Peak({ insights: i }: { insights: Insights }) {
  return (
    <span className="peak" title={`Your best winning chance: ${Math.round(i.peak)}%. Your worst: ${Math.round(i.low)}%.`}>
      <span className="peak-bar"><span style={{ width: `${i.peak}%` }} /></span>
      {i.outcome === 'thrown' ? <span className="tag thrown">Thrown</span> : i.outcome === 'comeback' ? <span className="tag comeback">Comeback</span> : <small>{Math.round(i.peak)}%</small>}
    </span>
  )
}

/** Is the student getting better? Each number is fitted with a straight line through every game, oldest to newest: the
 * tile shows how much that line rose or fell over the period, green or red only when the rise or fall is bigger than the
 * game-to-game noise (else gray: flat, as far as these games can tell). The chosen one is charted underneath: the
 * weekly averages and the fitted line. */
type Metric = { title: string; about: string; value: (r: ReviewRow) => number | null; digits: number; unit?: string; lower?: boolean; games?: Focus
  target?: number }  // a goal, drawn on the chart
const DAY = 86_400_000

const phaseValue = (p: 'opening' | 'middlegame' | 'endgame') => (r: ReviewRow) => {
  const [total, n] = r.insights!.me.phases[p]
  return n >= 3 ? total / n : null
}
const METRICS: Metric[] = [
  { title: 'Hung pieces / game', about: 'Blunders that left material they could simply take. Baseline 0.9, target under 0.5',
    value: (r) => r.insights!.me.hung ?? null, digits: 2, lower: true, target: 0.5, games: { name: 'Games with a hung piece', test: (g) => !!g.insights?.me?.hung } },
  { title: 'Accuracy', about: 'Out of 100, per game', value: (r) => r.accuracy, digits: 1 },
  { title: 'Blunders / 100 moves', about: 'A blunder gives away 20%+ of your winning chance', value: (r) => (100 * r.insights!.me.blunders) / Math.max(1, r.insights!.me.moves), digits: 1, lower: true },
  { title: 'Won positions won', about: 'Of the games where you reached 85%+ to win, the share you went on to win', unit: '%', digits: 0,
    value: (r) => (r.insights!.peak >= 85 ? (r.result === 'win' ? 100 : 0) : null), games: { name: 'Thrown games', test: (g) => g.insights?.outcome === 'thrown' } },
  { title: 'Opening', about: 'Accuracy in your first 10 moves', value: phaseValue('opening'), digits: 1 },
  { title: 'Middlegame', about: 'Accuracy after move 10, before the endgame', value: phaseValue('middlegame'), digits: 1 },
  { title: 'Endgame', about: 'Accuracy once most pieces are off', value: phaseValue('endgame'), digits: 1 },
]

/** The straight line through (day, value) points: where it starts and ends over the period, and whether its slope is
 * clearly not zero (more than twice its standard error). */
function fit(points: { t: number; v: number }[]) {
  const n = points.length
  if (n < 8) return null
  const mt = points.reduce((s, p) => s + p.t, 0) / n, mv = points.reduce((s, p) => s + p.v, 0) / n
  const sxx = points.reduce((s, p) => s + (p.t - mt) ** 2, 0)
  if (!sxx) return null
  const slope = points.reduce((s, p) => s + (p.t - mt) * (p.v - mv), 0) / sxx
  const residual = points.reduce((s, p) => s + (p.v - (mv + slope * (p.t - mt))) ** 2, 0) / Math.max(1, n - 2)
  const se = Math.sqrt(residual / sxx)
  const t0 = Math.min(...points.map((p) => p.t)), t1 = Math.max(...points.map((p) => p.t))
  return { from: mv + slope * (t0 - mt), to: mv + slope * (t1 - mt), at: (t: number) => mv + slope * (t - mt), sure: Math.abs(slope) > 2 * se, t0, t1 }
}

function Cards({ rows, focus, onPick, username }: { rows: ReviewRow[]; focus?: Focus; onPick: (f: Focus) => void; username: string }) {
  const [chosen, setChosen] = useState(0)
  const [by, setBy] = useState<'week' | 'day'>('week')
  const done = rows.filter((r) => r.ranked && r.insights?.me).sort((a, b) => (a.played < b.played ? -1 : 1))
  if (done.length < 8) return null
  const series = (m: Metric) => done.map((r) => ({ t: new Date(r.played).getTime() / DAY, v: m.value(r) }))
    .filter((p): p is { t: number; v: number } => p.v != null)
  const fits = METRICS.map((m) => fit(series(m)))
  const tone = (m: Metric, f: ReturnType<typeof fit>) => !f || !f.sure ? 'same' : (f.to > f.from) !== !!m.lower ? 'up' : 'down'
  const m = METRICS[chosen], f = fits[chosen]
  const weeksSpan = f ? Math.max(1, Math.round((f.t1 - f.t0) / 7)) : 0
  return (
    <div className="panel stats">
      <div className="stat-tabs" role="tablist">
        {METRICS.map((x, i) => {
          const g = fits[i], t = tone(x, g)
          return (
            <button key={x.title} role="tab" aria-selected={i === chosen} className={t} onClick={() => setChosen(i)}>
              <small>{x.title}</small>
              <span className="big"><b>{g ? `${g.to.toFixed(x.digits)}${x.unit ?? ''}` : '–'}</b></span>
              {g && <span className={`trend-note ${t}`}>{t === 'same' ? 'No clear change'
                : `${g.to > g.from ? '▲' : '▼'} ${Math.abs(g.to - g.from).toFixed(x.digits)}${x.unit ?? ''} · ${t === 'up' ? 'improving' : 'getting worse'}`}</span>}
            </button>
          )
        })}
      </div>
      <div className="stat-chart">
        <div className="stat-head">
          <span>{m.about}{f && <>. Over {weeksSpan} weeks: <b className={tone(m, f)}>{tone(m, f) === 'up' ? 'improving' : tone(m, f) === 'down' ? 'getting worse' : 'no clear change'}</b>{m.lower ? ' (lower is better)' : ''}</>}</span>
          {m.games && <button className="link" onClick={() => onPick(m.games!)} aria-pressed={focus?.name === m.games.name}>{m.games.name === 'Thrown games' ? 'See the games you didn’t finish →' : 'See those games →'}</button>}
          {m.target != null && <a className="link drill" href={`/coach/players/${encodeURIComponent(username)}/hung`}>Drill them →</a>}
          <span className="segmented small" role="group" aria-label="Group by">
            <button aria-pressed={by === 'week'} onClick={() => setBy('week')}>By week</button>
            <button aria-pressed={by === 'day'} onClick={() => setBy('day')}>By day</button>
          </span>
          <span className="legend"><span><i className="me" />{by === 'week' ? 'Weekly' : 'Daily'} average</span><span><i className="fit" />Trend</span></span>
        </div>
        <Trend games={done} metric={m} fitted={f} by={by} />
      </div>
    </div>
  )
}

/** The chosen number week by week, with the fitted trend line over it; pointing at a week gives its average. */
function Trend({ games, metric, fitted, by }: { games: ReviewRow[]; metric: Metric; fitted: ReturnType<typeof fit>; by: 'week' | 'day' }) {
  const weeks: { start: string; values: number[]; t: number }[] = []
  for (const r of games) {
    const v = metric.value(r), start = by === 'week' ? weekOf(r.played) : localDay(r.played)
    if (weeks[weeks.length - 1]?.start !== start) weeks.push({ start, values: [], t: new Date(start + 'T12:00').getTime() / DAY + (by === 'week' ? 3.5 : 0) })
    if (v != null) weeks[weeks.length - 1].values.push(v)
  }
  const points = weeks.map((w) => ({ ...w, v: mean(w.values) }))
  const shown = points.map((p) => p.v).filter((v): v is number => v != null)
  if (points.length < 2 || !shown.length) return null
  const all = [...shown, ...(fitted ? [fitted.from, fitted.to] : []), ...(metric.target != null ? [metric.target] : [])]
  const lo = Math.floor(Math.min(...all)), hi = Math.ceil(Math.max(...all)), span = Math.max(metric.digits > 1 ? 0.5 : 1, hi - lo)
  const t0 = points[0].t, t1 = points[points.length - 1].t
  const x = (t: number) => (100 * (t - t0)) / Math.max(1, t1 - t0), y = (v: number) => 100 - (100 * (v - lo)) / span
  const line = points.filter((p) => p.v != null).map((p) => `${x(p.t).toFixed(1)},${y(p.v!).toFixed(1)}`).join(' ')
  const label = (d: string) => new Date(d + 'T12:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  const unit = metric.unit ?? ''
  return (
    <span className="trend">
      <span className="trend-y"><small>{hi}{unit}</small><small>{lo}{unit}</small></span>
      <span className="trend-plot">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
          {fitted && <line className="fit" x1={x(t0)} y1={y(fitted.at(t0))} x2={x(t1)} y2={y(fitted.at(t1))} />}
          {metric.target != null && <line className="target" x1={0} x2={100} y1={y(metric.target)} y2={y(metric.target)} />}
          <polyline className="me" points={line} />
        </svg>
        {points.map((p) => (
          <span key={p.start} className="trend-hit" style={{ left: `${x(p.t)}%`, width: `${100 / points.length}%` }}
            title={`${by === 'week' ? 'Week of ' : ''}${label(p.start)}: ${p.v == null ? 'no games' : `${p.v.toFixed(metric.digits)}${unit}`} (${p.values.length} games)`}>
            {p.v != null && <i style={{ top: `${y(p.v)}%` }} />}
          </span>
        ))}
      </span>
      <span className="trend-x">{points.map((p, i) => (
        <small key={p.start} style={{ left: `${x(p.t)}%` }}>{i % Math.ceil(points.length / 12) === 0 ? label(p.start) : ''}</small>
      ))}</span>
    </span>
  )
}

/** Every opening played, with the record and accuracy in it; clicking one shows its games. */
function Openings({ rows, onPick }: { rows: ReviewRow[]; onPick: (name: string) => void }) {
  const [sortBy, setSortBy] = useState<'games' | 'accuracy' | 'score'>('games')
  const groups = new Map<string, ReviewRow[]>()
  for (const r of rows) if (r.opening) groups.set(r.opening, [...(groups.get(r.opening) ?? []), r])
  const stats = [...groups].map(([name, games]) => {
    const w = games.filter((g) => g.result === 'win').length, d = games.filter((g) => g.result === 'draw').length, l = games.length - w - d
    return { name, games: games.length, w, d, l, score: (w + d / 2) / games.length, accuracy: mean(games.filter((g) => g.ranked).map((g) => g.accuracy!)),
      thrown: games.filter((g) => g.insights?.outcome === 'thrown').length, white: games.filter((g) => g.color === 'white').length }
  }).sort((a, b) => sortBy === 'games' ? b.games - a.games : sortBy === 'score' ? b.score - a.score : (b.accuracy ?? -1) - (a.accuracy ?? -1))
  const head = (key: typeof sortBy, label: string) => (
    <th className="num sortable" aria-sort={sortBy === key ? 'descending' : undefined}><button onClick={() => setSortBy(key)}>{label}<span className="arrow">{sortBy === key ? '▼' : ''}</span></button></th>
  )
  return (
    <div className="panel table-wrap">
      <table className="review-table openings-table">
        <thead><tr><th>Opening</th>{head('games', 'Games')}<th className="record-head">Won · drawn · lost</th>{head('score', 'Score')}{head('accuracy', 'Accuracy')}<th className="num hide-narrow">Thrown</th></tr></thead>
        <tbody>
          {stats.map((s) => (
            <tr key={s.name} onClick={() => onPick(s.name)}>
              <td className="opening-name" title={s.name}>{s.name}<small className="muted"> · as {s.white * 2 >= s.games ? 'White' : 'Black'}</small></td>
              <td className="num">{s.games}</td>
              <td><span className="record"><i className="w" style={{ flex: s.w }} /><i className="d" style={{ flex: s.d }} /><i className="l" style={{ flex: s.l }} /></span>
                <small className="muted">{s.w} · {s.d} · {s.l}</small></td>
              <td className="num">{Math.round(100 * s.score)}%</td>
              <td className="num">{s.accuracy == null ? <span className="muted">…</span> : <b className={tier(s.accuracy)}>{s.accuracy.toFixed(1)}</b>}</td>
              <td className="num muted hide-narrow">{s.thrown || ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function ReviewGame({ gameId, username }: { gameId: string; username: string }) {
  const [review, setReview] = useState<Review>()
  const [error, setError] = useState('')
  const [slot, setSlot] = useState<HTMLElement | null>(null)
  const [goto, setGoto] = useState<{ ply: number; at: number }>()
  const [ply, setPly] = useState<number | null>(0)
  useEffect(() => { api.review(gameId).then(setReview, (e) => setError(e.message)) }, [gameId])
  const grades = useMemo(() => review?.plies.map((m): MoveGrade => {
    const g = look(shown(m))
    const note = [m.spent != null && `${m.spent < 10 ? m.spent.toFixed(1) : Math.round(m.spent)}s`, m.clock != null && `${clock(m.clock)} left`].filter(Boolean).join(', ')
    return { ...g, bad: BAD.includes(m.grade), best: m.best, best_uci: m.best_uci, note: note || undefined }
  }), [review])

  if (error) return <div className="empty"><h1>{error}</h1><a className="button" href={reviewsPath(username)}>Back to your games</a></div>
  if (!review || !grades) return <div className="empty"><span className="spinner" />Reviewing this game…</div>
  const jump = (to: number) => setGoto({ ply: to, at: Date.now() })
  // the same board screen as a puzzle, opened at the start of the game; the review sits where the chat would be
  const top = (
    <header className="lesson-head">
      <a href={reviewsPath(username)}>← All games</a>
      <h1>vs {review.opponent} <small>{review.result === 'win' ? 'You won' : review.result === 'loss' ? 'You lost' : 'Draw'} · {review.time_class} · {date(review.played)}</small></h1>
    </header>
  )
  const i = review.insights
  return (
    <section className="lesson">
      <Analysis top={top} orientation={review.color} history={review.plies.map((m) => m.san).join(' ')} played="" fen={START}
        lastMove={null} arrows={[]} caption={null} playedColor="" playedCaption={null} playedLabel="the end"
        showLines linesTarget={slot} grades={grades} startAt={0} goto={goto} onPly={setPly} />
      <aside className="chat-pane" aria-label="Game review">
        <header className="chat-head">
          <b>Game review</b>
          {i?.outcome === 'thrown' ? <span className="tag thrown">Thrown · you had {Math.round(i.peak)}%</span>
            : i?.outcome === 'comeback' ? <span className="tag comeback">Comeback · from {Math.round(i.low)}%</span>
            : <span>{review.opening}</span>}
        </header>
        <div className="lines-slot" ref={setSlot} />
        <div className="review-scroll">
          <Verdict review={review} />
          <Summary review={review} ply={ply} onPick={jump} />
          <Graph review={review} ply={ply} onPick={jump} />
          <Moments review={review} onPick={jump} />
          {i?.clocked && <TimeChart review={review} ply={ply} onPick={jump} />}
          <p className="review-links"><a href={gamePath(review.id)}>Puzzles from this game</a><a href={review.id} target="_blank" rel="noreferrer">Open on chess.com</a></p>
        </div>
      </aside>
    </section>
  )
}

const START = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1'
const mineAt = (review: Review, index: number) => (index % 2 === 0) === (review.color === 'white')

function Summary({ review, ply, onPick }: { review: Review; ply: number | null; onPick: (ply: number) => void }) {
  // the student's moves of one grade, in game order: clicking the grade goes to the next one after the board's position
  const movesOf = (g: Shown) => review.plies.map((m, k) => ({ m, k })).filter(({ m, k }) => mineAt(review, k) && shown(m) === g).map(({ k }) => k + 1)
  const next = (g: Shown) => { const at = movesOf(g); if (at.length) onPick(at.find((p) => p > (ply ?? 0)) ?? at[0]) }
  const i = review.insights
  const tally: Record<Shown, number> | null = review.tally && {
    ...review.tally, brilliant: i?.brilliant ?? 0,
    best: review.tally.best - review.plies.filter((m, k) => m.brilliant && mineAt(review, k) && m.grade === 'best').length,
    excellent: review.tally.excellent - review.plies.filter((m, k) => m.brilliant && mineAt(review, k) && m.grade === 'excellent').length,
  }
  return (
    <div className="review-summary">
      <div className="accuracies">
        <div><b className={tier(review.accuracy)}>{review.accuracy?.toFixed(1) ?? '–'}</b><small>You</small></div>
        <div><b className="them">{review.opponent_accuracy?.toFixed(1) ?? '–'}</b><small>{review.opponent}</small></div>
      </div>
      {review.rank && review.of && review.class_rank && review.class_of ? (
        <p className="standing"><b>{place(review.rank, review.of, 'game')}</b>
          <span>{review.class_rank === 1 ? `Best of your ${review.class_of} ${review.time_class} games` : `${ordinal(review.class_rank)} of your ${review.class_of} ${review.time_class} games`}
            {' · '}{share(review.rank, review.of)}</span></p>
      ) : <p className="standing"><span>Too short to rank (under 10 moves)</span></p>}
      {i && (
        <div className="phase-row">
          {(['opening', 'middlegame', 'endgame'] as const).map((p) => (
            <span key={p}><b className={tier(i.phases[p])}>{i.phases[p]?.toFixed(0) ?? '–'}</b><small>{p}</small></span>
          ))}
        </div>
      )}
      {tally && (
        <ul className="tally">
          {GRADES.map((g) => (
            <li key={g.grade}>
              <button disabled={!tally[g.grade]} onClick={() => next(g.grade)}
                title={tally[g.grade] ? `Go to your ${tally[g.grade] > 1 ? `next ${g.name.toLowerCase()}` : g.name.toLowerCase()} move` : undefined}>
                <i style={{ background: g.color }} /><b>{tally[g.grade]}</b><span>{g.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** The student's winning chance through the game: click anywhere to go there. Brilliant moves and blunders are dots,
 * the turning point a dashed line. */
function Graph({ review, ply, onPick }: { review: Review; ply: number | null; onPick: (ply: number) => void }) {
  const flip = review.color === 'black'
  const points = [review.start, ...review.plies.map((m) => m.white)].map((c) => (flip ? 100 - c : c))
  const W = 300, H = 70, n = Math.max(1, points.length - 1)
  const line = points.map((c, i) => `${((i / n) * W).toFixed(1)},${(H - (c / 100) * H).toFixed(1)}`).join(' L')
  const turning = review.insights?.turning
  return (
    <div className="pane-block">
      <small className="pane-label">Your winning chance</small>
      {/* the curve stretches to the pane's width; the dots and lines sit over it in percentages, so they stay round */}
      <div className="pane-graph" onClick={(e) => {
        const box = e.currentTarget.getBoundingClientRect()
        onPick(Math.round(((e.clientX - box.left) / box.width) * n))
      }}>
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden>
          <path d={`M0,${H} L${line} L${W},${H} Z`} className="area" />
          <line x1={0} x2={W} y1={H / 2} y2={H / 2} className="mid" />
        </svg>
        {turning != null && <span className="vline turn" style={{ left: `${(100 * (turning + 1)) / n}%` }} title="Turning point" />}
        {ply != null && <span className="vline now" style={{ left: `${(100 * ply) / n}%` }} />}
        {review.plies.map((m, i) => mineAt(review, i) && (m.brilliant || m.grade === 'blunder') &&
          <span key={i} className="dot" title={`${Math.floor(i / 2) + 1}. ${m.san}`}
            style={{ left: `${(100 * (i + 1)) / n}%`, top: `${100 - points[i + 1]}%`, background: look(shown(m)).color }}
            onClick={(e) => { e.stopPropagation(); onPick(i + 1) }} />)}
      </div>
    </div>
  )
}

/** Seconds the student spent on each of their moves: blunders in red, brilliant moves in teal. */
function TimeChart({ review, ply, onPick }: { review: Review; ply: number | null; onPick: (ply: number) => void }) {
  const mine = review.plies.map((m, i) => ({ m, i })).filter(({ i }) => mineAt(review, i))
  const most = Math.max(10, ...mine.map(({ m }) => m.spent ?? 0))
  return (
    <div className="pane-block">
      <small className="pane-label">Your time per move <span className="muted">· longest {Math.round(most)}s</span></small>
      <div className="time-bars">
        {mine.map(({ m, i }) => (
          <button key={i} title={`${Math.floor(i / 2) + 1}. ${m.san}: ${m.spent ?? '?'}s${m.clock != null ? `, ${clock(m.clock)} left` : ''}`}
            className={ply === i + 1 ? 'on' : ''} onClick={() => onPick(i + 1)}>
            <i style={{ height: `${Math.max(4, (100 * (m.spent ?? 0)) / most)}%`, background: m.brilliant ? look('brilliant').color : BAD.includes(m.grade) ? look(m.grade).color : undefined }} />
          </button>
        ))}
      </div>
    </div>
  )
}

/** The moments worth going back to, in game order: one click puts each on the board. */
function Moments({ review, onPick }: { review: Review; onPick: (ply: number) => void }) {
  const turning = review.insights?.turning
  const items = review.plies.map((m, i) => ({ m, i })).filter(({ m, i }) =>
    (mineAt(review, i) && (m.brilliant || m.grade === 'blunder' || m.grade === 'mistake')) || i === turning)
  if (!items.length) return null
  return (
    <div className="pane-block">
      <small className="pane-label">Key moments</small>
      <ul className="moments">
        {items.map(({ m, i }) => {
          const g = look(shown(m))
          return (
            <li key={i}><button onClick={() => onPick(i + 1)}>
              <i style={{ background: g.color }}>{g.mark}</i>
              <span><b>{Math.floor(i / 2) + 1}{i % 2 ? '…' : '.'} {m.san}</b> {i === turning ? <em>turning point</em> : null}
                {m.hung && mineAt(review, i) && <em className="hung">hung</em>}
                {BAD.includes(m.grade) && m.best && <small> best {m.best}</small>}</span>
              {m.spent != null && <small className="spent">{m.spent < 10 ? m.spent.toFixed(1) : Math.round(m.spent)}s</small>}
            </button></li>
          )
        })}
      </ul>
    </div>
  )
}

/** The coach's two-sentence take on the game, asked for with one click (it takes the coach a few seconds), then kept. */
function Verdict({ review }: { review: Review }) {
  const [text, setText] = useState(review.verdict)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => () => stop(), [])
  const ask = () => {
    setBusy(true); setError('')
    api.verdict(review.id).then((r) => { setText(r.verdict); speak(r.verdict) }, (e) => setError(e.message)).finally(() => setBusy(false))
  }
  return (
    <div className="verdict">
      {text ? <p><b>Coach’s take</b> {text}</p>
        : <button className="button quiet" onClick={ask} disabled={busy}>{busy ? <><span className="spinner small" />Your coach is looking at the game…</> : 'Coach’s take on this game'}</button>}
      {error && <small className="muted">{error}</small>}
    </div>
  )
}

/** A game's day where the player is: YYYY-MM-DD. */
const localDay = (iso: string) => { const d = new Date(iso); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }
/** The Monday of a game's week, YYYY-MM-DD. */
const weekOf = (iso: string) => {
  const d = new Date(iso); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return localDay(d.toISOString())
}

/** Every day of the last weeks as a square, colored by that day's accuracy, sized by how much was played; under it, the
 * days in a list with the record, accuracy and rating. Clicking a day shows its games. */
function Days({ rows, onPick }: { rows: ReviewRow[]; onPick: (day: string) => void }) {
  const days = new Map<string, ReviewRow[]>()
  for (const r of rows) days.set(localDay(r.played), [...(days.get(localDay(r.played)) ?? []), r])
  if (!days.size) return null
  const keys = [...days.keys()].sort()
  const first = new Date(keys[0] + 'T12:00'), last = new Date(keys[keys.length - 1] + 'T12:00')
  first.setDate(first.getDate() - ((first.getDay() + 6) % 7))  // back to a Monday
  const weeks: string[][] = []
  for (const d = new Date(first); d <= last; d.setDate(d.getDate() + 1)) {
    if ((d.getDay() + 6) % 7 === 0) weeks.push([])
    weeks[weeks.length - 1].push(localDay(d.toISOString()))
  }
  const stat = (day: string) => {
    const games = days.get(day) ?? []
    const acc = mean(games.filter((g) => g.ranked).map((g) => g.accuracy!))
    const w = games.filter((g) => g.result === 'win').length, l = games.filter((g) => g.result === 'loss').length
    const rated = games.filter((g) => g.time_class === 'rapid' && g.rating).sort((a, b) => (a.played < b.played ? 1 : -1))
    return { games, acc, w, l, d: games.length - w - l, rating: rated[0]?.rating ?? null, thrown: games.filter((g) => g.insights?.outcome === 'thrown').length }
  }
  const color = (acc: number | null, n: number) => !n ? 'var(--control)' : acc == null ? '#55524d'
    : `hsl(${Math.max(0, Math.min(110, (acc - 55) * 3.4))} 55% ${n > 6 ? 42 : n > 2 ? 48 : 54}%)`
  const list = keys.slice().reverse()
  return (
    <div className="days">
      <div className="panel heat">
        <div className="heat-grid">
          <span className="heat-days"><small>Mon</small><small /><small>Wed</small><small /><small>Fri</small><small /><small>Sun</small></span>
          {weeks.map((week, i) => (
            <span key={i} className="heat-week">
              {week.map((day) => {
                const s = stat(day)
                return <button key={day} style={{ background: color(s.acc, s.games.length) }} disabled={!s.games.length} onClick={() => onPick(day)}
                  title={s.games.length ? `${day}: ${s.games.length} games, ${s.w}–${s.l}${s.acc != null ? `, accuracy ${s.acc.toFixed(1)}` : ''}` : day} />
              })}
            </span>
          ))}
        </div>
        <div className="heat-legend"><small>Accuracy</small>{[60, 68, 76, 84, 92].map((a) => <i key={a} style={{ background: color(a, 3) }} title={String(a)} />)}<small>60 → 92</small></div>
      </div>
      <div className="panel table-wrap">
        <table className="review-table days-table">
          <thead><tr><th>Day</th><th className="num">Games</th><th>Record</th><th className="num">Accuracy</th><th className="num">Thrown</th><th className="num">Rapid rating</th></tr></thead>
          <tbody>
            {list.map((day) => {
              const s = stat(day)
              return (
                <tr key={day} onClick={() => onPick(day)}>
                  <td><b>{new Date(day + 'T12:00').toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })}</b></td>
                  <td className="num">{s.games.length}</td>
                  <td><span className="record"><i className="w" style={{ flex: s.w }} /><i className="d" style={{ flex: s.d }} /><i className="l" style={{ flex: s.l }} /></span><small className="muted">{s.w}–{s.l}{s.d ? `–${s.d}` : ''}</small></td>
                  <td className="num">{s.acc == null ? <span className="muted">…</span> : <b className={tier(s.acc)}>{s.acc.toFixed(1)}</b>}</td>
                  <td className="num muted">{s.thrown || ''}</td>
                  <td className="num">{s.rating ?? ''}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
