# Chess Lab

A chess coach for your own chess.com games, running locally: Stockfish finds what matters, Claude coaches, and you do the
finding. Three tabs:

- **Puzzles**: positions from your games where a better move was there, found by you on the board while the coach asks
  questions, checks your ideas with Stockfish, and can take over the board to walk you through a line (out loud).
- **Blunders**: a drill on the one habit that costs club players the most: the positions right before you hung a piece.
  Look at their reply first, then make your move.
- **Games**: every game reviewed by Stockfish: accuracy, a grade for every move (brilliant to blunder), the clock, your
  winning chance, the turning point, and whether you are trending up, week by week.

![Solve a puzzle from your own game, ask "show me the idea here", and the coach takes over the board: it plays its line one move at a time, a note beside each piece](docs/coach.gif)

**Every game, reviewed.** Step through any game: every move graded (here a brilliant knight sacrifice), the clock, the
winning chance, the moments that mattered.

![Stepping through a reviewed game: every move graded, a brilliant knight sacrifice, the clock and the winning chance](docs/review.gif)

| Are you getting better? | The blunder drill |
|---|---|
| ![The Games tab: trends by week and every game ranked](docs/games.png) | ![A position right before a hung piece: look at their reply first](docs/blunders.png) |

```sh
./start      # then open http://127.0.0.1:8123
```

You need [uv](https://docs.astral.sh/uv/), Node 22+, and for Chess Coach the Claude Code CLI (`claude`), logged in.
Stockfish 19 is downloaded and checked on first start (`./setup.sh`).

## Layout

| Path | What |
|---|---|
| `server.py` | The one server: every app's API under `/api/<app>`, plus the built page |
| `coach/` | The Python package. `app.py` holds its `router`, `startup()` and `shutdown()` |
| `web/src/apps.tsx`, `Shell.tsx`, `nav.ts` | The top bar, home page and routing: real paths like `/games/<name>` and `/coach/players/<name>` |
| `web/src/coach/` | The pages, with a stylesheet scoped to `.app-coach` |
| `data/` | Your local databases, never committed: `coach.db` (games, reviews, puzzles, lessons) |
| `bin/stockfish` | The one pinned Stockfish build |
| `tests/` | `uv run pytest -q tests`. Tests never touch the real databases |

### Adding an app

1. A Python package next to the others, with `app.py` exposing `router = APIRouter(prefix="/api/<name>")`, `startup()` and
   `shutdown()`. List it in `APPS` in `server.py`. Keep its SQLite file in `data/`.
2. A folder `web/src/<name>/` with an `App({ path })` that renders `<Top current="<name>">` inside `<div className="app-<name>">`
   and imports its own `style.css`, scoped to `.app-<name>`. Add it to `APPS` in `web/src/apps.tsx` and to `Shell.tsx`.
3. Tests in `tests/test_<name>.py`, using `TestClient(server.app)`.

---

# Chess Coach (Puzzles, Blunders, Games)

A coach for your own chess.com games. It finds the moves that cost you the most, puts you back in that position and makes
you find the better move yourself. Claude Fable coaches; Stockfish keeps it honest. You never see the engine.

### How a lesson works

1. Your recent games come from chess.com's public archive (the last two months). No login.
2. Opening a game runs Stockfish over every move. The coach picks your three moves that lost the most winning chances,
   skipping positions that were already won or lost.
3. For each one you play a better move on the board and say why. Stockfish judges it. Fable replies like a coach: what's
   right in your thinking, what you missed, a question to push you. It never names the answer until you find it or, after
   two tries, ask to be shown.
4. When every moment is done, the coach writes two or three things to practice, based on what you said and did.

### Puzzles

The coach opens on puzzles from your own games. Two commands fill them, and each only looks at games it hasn't checked:

    uv run python -m coach.puzzles <username> --games 100   # mistakes: moves that cost a lot without just hanging material
    uv run python -m coach.finds <username> --games 100     # good moves: your non-obvious finds

To do both over the last two weeks of games, newest first, a few games at a time (stop and rerun any time; `--days 30`
reaches further back):

    uv run python -m coach.harvest <username>

The feed shuffles games (leaning toward recent ones), keeps each game's puzzles in game order, and puts done ones last.

A good-move puzzle ("find") is a move you played where only that move kept the evaluation, and that a ~1000-rated player
wouldn't find easily. Stockfish finds the only-move positions, plain code drops the obvious kinds (taking back, free
material, saving an attacked piece), and Claude, through the local CLI in parallel batches, judges the rest from
Stockfish's facts. The rubric it uses (`coach/finds.py`) comes from your own verdicts on earlier puzzles. Run it again
after new games come in.

Every completed puzzle is recorded for good in the `completions` table of `data/coach.db` (when, solved or revealed, the
answer, how many tries). Starting a puzzle over clears its board and chat but not that record, which is what "Done" counts.

### Games: every game reviewed

`coach/review.py` runs Stockfish (depth 16) over every move of every stored game, one game at a time:

    uv run python -m coach.review <username>       # reviews every game not reviewed yet; --workers 1 by default

Accuracy is Lichess's formula, so games compare fairly. Each move is graded by the winning chance it gave away (best,
excellent ≤2, good ≤5, inaccuracy ≤10, mistake ≤20, blunder). `coach/insights.py` then works out, with no more engine
time: brilliant moves (a sound sacrifice of 2+ pawns' worth that Stockfish rates best or nearly), the clock on every move,
your best and worst winning chance (thrown games and comebacks), the turning point, accuracy by phase, and how many
blunders hung material. The Games tab charts each of those as a trend line through every game, green only when the
change is bigger than the game-to-game noise.

### Blunders: the hung-piece drill

`coach/drill.py` picks, from the reviews, the positions right before you hung material that the opponent's very next
capture or check punished (worth 2+ pawns, while the game was still live). They're puzzles on their own tab: any move
that keeps the position counts.

    uv run python -m coach.drill <username> --days 7

### Sandbox

A private copy for testing, at http://127.0.0.1:8124, with its own database (a copy of the real one), its own build of the
page and its own port, so the real app and its puzzles are never touched:

    sandbox/start [--fresh]                        # build and start it (--fresh: copy the real database again)
    node sandbox/play.mjs sandbox/scenarios/audit.mjs  # play through a puzzle in a hidden Chrome and report anything that jumps, freezes or lags
    sandbox/stop

### How the coach is kept honest

- Fable gets Stockfish's lines for the position, your game move and every move you try, and can call Stockfish itself
  through a small tool server (`coach/engine_mcp.py`) to check any line before it mentions it.
- It runs through the Claude CLI from an empty folder with every other tool and the browser turned off.
- Before you solve a moment, any reply that names the answer is rewritten, and if needed the move is masked.
- The page itself never receives the answer until you've earned it.

Change the model or effort with `COACH_MODEL` and `COACH_EFFORT` (defaults: claude-fable-5-2, medium).

chess.com is asked politely: one request at a time, each answer cached in `coach.db` (reused for 10 minutes, then only
checked for changes; finished months are never asked for again). chess.com asks API clients to include a contact in
their User-Agent: set `CHESSCOM_CONTACT` (an email or URL) to add one.

### Code

`coach/` has `chesscom` (games), `analysis` (finding moments, judging tries), `puzzles`, `finds` and `harvest` (puzzles),
`review` and `insights` (game reviews), `drill` (the hung-piece drill), `tutor` (the coach's prompts and the CLI call),
`engine_mcp` (Stockfish as a tool), `db` (SQLite) and `app` (API under `/api/coach`). `web/src/coach/` is its page; its board is lichess's chessground (GPL-3.0), for smooth moves and animation.
Tests: `tests/test_coach.py`.
