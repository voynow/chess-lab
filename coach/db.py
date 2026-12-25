"""One SQLite file: games, the moments worth coaching, every message of every lesson, and chess.com's answers."""
import os
import sqlite3
from contextlib import contextmanager

from .engine import ROOT

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  id TEXT PRIMARY KEY,                   -- chess.com's game URL
  username TEXT NOT NULL, color TEXT NOT NULL, opponent TEXT NOT NULL,
  rating INTEGER, opponent_rating INTEGER, result TEXT NOT NULL, time_class TEXT NOT NULL,
  played TEXT NOT NULL, pgn TEXT NOT NULL,
  analysed INTEGER NOT NULL DEFAULT 0, summary TEXT
);
CREATE TABLE IF NOT EXISTS moments (
  id INTEGER PRIMARY KEY, game_id TEXT NOT NULL REFERENCES games(id),
  ply INTEGER NOT NULL,                  -- the student's move is ply + 1
  fen TEXT NOT NULL, history TEXT NOT NULL, last_move TEXT,
  played TEXT NOT NULL, played_uci TEXT NOT NULL,
  before REAL NOT NULL, after REAL NOT NULL,   -- the student's chance of winning, 0 to 100
  best TEXT NOT NULL, best_uci TEXT NOT NULL, best_chance REAL NOT NULL,
  facts TEXT NOT NULL,                   -- what Stockfish says, for the coach only
  status TEXT NOT NULL DEFAULT 'open',   -- open, solved, revealed
  UNIQUE (game_id, ply)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, moment_id INTEGER NOT NULL REFERENCES moments(id),
  role TEXT NOT NULL,                    -- student or coach
  text TEXT NOT NULL, move TEXT, verdict TEXT,
  work TEXT,                             -- the coach's: each line it checked with Stockfish, as JSON
  created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE TABLE IF NOT EXISTS highlights (       -- the student's best quiet moves
  id INTEGER PRIMARY KEY, game_id TEXT NOT NULL REFERENCES games(id), ply INTEGER NOT NULL,
  fen TEXT NOT NULL, history TEXT NOT NULL, last_move TEXT, played TEXT NOT NULL, played_uci TEXT NOT NULL,
  kind TEXT NOT NULL,                    -- prevented (took away the opponent's plan) or key (the alternatives were much worse)
  threat TEXT, threat_uci TEXT,          -- the plan it took away
  alternative TEXT NOT NULL, alternative_uci TEXT NOT NULL,  -- the next-best move
  facts TEXT NOT NULL,                   -- what Stockfish says, for the coach only
  explanation TEXT,                      -- the coach's why, once written
  UNIQUE (game_id, ply)
);
CREATE TABLE IF NOT EXISTS chesscom_cache (
  url TEXT PRIMARY KEY, body TEXT NOT NULL,   -- chess.com's last good answer
  etag TEXT, last_modified TEXT,              -- so the next request can ask "changed?" and get a 304
  fetched REAL NOT NULL,                      -- unix time of that answer
  complete INTEGER NOT NULL DEFAULT 1         -- 0: chess.com cut it off, so it's never treated as final
);
"""


PRACTICE = """
CREATE TABLE IF NOT EXISTS puzzles (
  id INTEGER PRIMARY KEY, game_id TEXT NOT NULL REFERENCES games(id), ply INTEGER NOT NULL,
  kind TEXT NOT NULL,                    -- closing: was clearly winning, let it slip without hanging material
  fen TEXT NOT NULL, history TEXT NOT NULL, last_move TEXT, played TEXT NOT NULL, played_uci TEXT NOT NULL,
  before REAL NOT NULL, after REAL NOT NULL, best TEXT NOT NULL, best_uci TEXT NOT NULL, best_chance REAL NOT NULL,
  facts TEXT NOT NULL,
  peak REAL NOT NULL,                    -- the best the student's chances got before this move
  low REAL NOT NULL,                     -- the worst they got after it
  UNIQUE (game_id, ply)
);
-- Every time a puzzle was completed. Kept for good: starting a puzzle over clears its board and chat, never this.
CREATE TABLE IF NOT EXISTS completions (
  id INTEGER PRIMARY KEY, game_id TEXT NOT NULL REFERENCES games(id), ply INTEGER NOT NULL,
  result TEXT NOT NULL,                  -- solved, or revealed (asked to be shown)
  answer TEXT, tries INTEGER,            -- the move that solved it, and how many moves it took
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  source TEXT NOT NULL DEFAULT 'app'     -- app, or recovered (from before this table existed)
);
CREATE INDEX IF NOT EXISTS completions_puzzle ON completions (game_id, ply);
CREATE TABLE IF NOT EXISTS practice_scans (game_id TEXT PRIMARY KEY REFERENCES games(id));
"""


@contextmanager
def connect():
    con = sqlite3.connect(os.environ.get("COACH_DB", ROOT / "data" / "coach.db"), timeout=30)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def practice_columns(con):
    """Columns added to the puzzles table later: its hidden-impact score, and whether it leads the feed."""
    have = {r["name"] for r in con.execute("PRAGMA table_info(puzzles)")}
    if "score" not in have:
        con.execute("ALTER TABLE puzzles ADD COLUMN score REAL")
    if "featured" not in have:
        con.execute("ALTER TABLE puzzles ADD COLUMN featured INTEGER NOT NULL DEFAULT 0")
    if "source" not in have:  # how a good-move puzzle was picked: 'find' (coach/finds.py) or 'setup'; the first way had none
        con.execute("ALTER TABLE puzzles ADD COLUMN source TEXT")


REVIEWS = """
CREATE TABLE IF NOT EXISTS reviews (     -- a full game review (coach/review.py): accuracy, grades, evaluation per move
  game_id TEXT PRIMARY KEY REFERENCES games(id),
  version INTEGER NOT NULL, depth INTEGER NOT NULL,
  accuracy REAL, opponent_accuracy REAL,  -- 0 to 100, Lichess's formula
  tally TEXT NOT NULL,                   -- JSON: how many of the student's moves got each grade
  start REAL NOT NULL,                   -- White's chance of winning before the first move
  moves TEXT NOT NULL,                   -- JSON: per move san, uci, grade, lost, best, best_uci, white (chance after)
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
"""


def init():
    with connect() as con:
        con.executescript(SCHEMA + PRACTICE + REVIEWS)
        if "extras" not in {r["name"] for r in con.execute("PRAGMA table_info(reviews)")}:  # added later
            # what coach/insights.py works out from the review and the PGN: brilliant moves, clocks, peaks, phases
            con.execute("ALTER TABLE reviews ADD COLUMN extras TEXT")
            con.execute("ALTER TABLE reviews ADD COLUMN extras_version INTEGER")
        if "verdict" not in {r["name"] for r in con.execute("PRAGMA table_info(reviews)")}:  # the coach's take, once asked
            con.execute("ALTER TABLE reviews ADD COLUMN verdict TEXT")
        practice_columns(con)
        if "in_lesson" not in {r["name"] for r in con.execute("PRAGMA table_info(moments)")}:  # added later
            # 1: one of the game's lesson moments. 0: only a practice puzzle (from coach/puzzles.py)
            con.execute("ALTER TABLE moments ADD COLUMN in_lesson INTEGER NOT NULL DEFAULT 1")
        if "puzzle_kind" not in {r["name"] for r in con.execute("PRAGMA table_info(moments)")}:  # added later
            # for a puzzle: closing, subtle, or good (find the student's own strong move again)
            con.execute("ALTER TABLE moments ADD COLUMN puzzle_kind TEXT")
        if "highlighted" not in {r["name"] for r in con.execute("PRAGMA table_info(games)")}:  # added later
            con.execute("ALTER TABLE games ADD COLUMN highlighted INTEGER NOT NULL DEFAULT 0")
        if "work" not in {r["name"] for r in con.execute("PRAGMA table_info(messages)")}:  # added later
            con.execute("ALTER TABLE messages ADD COLUMN work TEXT")
        if "complete" not in {r["name"] for r in con.execute("PRAGMA table_info(chesscom_cache)")}:  # added later
            con.execute("ALTER TABLE chesscom_cache ADD COLUMN complete INTEGER NOT NULL DEFAULT 1")
