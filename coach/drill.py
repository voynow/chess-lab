"""Hung-piece puzzles: positions from the student's own games right before they hung material, where looking at the
opponent's reply first (their captures and checks) would have stopped the blunder. They're puzzles like any other (kind
"hung"), played on the usual puzzle screen: the student makes their move, and a move that keeps the position counts.

Picked from the reviews (coach/review.py, coach/insights.py), so no engine is needed to find them:
- the student's move was a blunder that left material the opponent could simply take (insights' "hung"),
- what it left is worth at least 2 pawns (a minor piece, the exchange, or more),
- the opponent's punishment (Stockfish's best reply) is a capture or a check,
- the game was still live before it (the student's chance between 25% and 95%),
- and not within 4 plies of another one from the same game.
Only the coach's notes on each position (its facts) take a short Stockfish look, one position at a time.

Run `uv run python -m coach.drill voynow --days 7` to add the last week's.
"""
import argparse
import json
from datetime import datetime, timedelta, timezone

import chess

from . import db
from .engine import describe, open_engine
from .insights import threat

MIN_GAIN = 2
DEPTH = 16


def setups(con, username, since=""):
    """The hung-piece positions in the player's reviewed games played since `since` (ISO date), newest game first."""
    rows = con.execute(
        "SELECT g.id, g.color, g.played, r.moves, r.extras, r.start FROM games g JOIN reviews r ON r.game_id = g.id"
        " WHERE g.username = ? AND g.played >= ? AND r.extras IS NOT NULL ORDER BY g.played DESC",
        (username.strip().lower(), since))
    found = []
    for r in rows:
        plies, extras = json.loads(r["moves"]), json.loads(r["extras"])["moves"]
        side = chess.WHITE if r["color"] == "white" else chess.BLACK
        mine = [(c if side == chess.WHITE else 100 - c) for c in [r["start"]] + [p["white"] for p in plies]]
        board, last = chess.Board(), -99
        for i, p in enumerate(plies):
            before = board.copy()
            board.push_uci(p["uci"])
            if before.turn != side or i + 1 >= len(plies) or not extras[i].get("hung") or not plies[i + 1]["best_uci"]:
                continue
            reply = chess.Move.from_uci(plies[i + 1]["best_uci"])
            gain = threat(board, side)
            if not 25 <= mine[i] <= 95 or gain < MIN_GAIN or not (board.is_capture(reply) or board.gives_check(reply)):
                continue
            if i - last <= 4 or not p["best_uci"]:
                continue
            last = i
            found.append({
                "game_id": r["id"], "ply": i, "board": before, "after": board.copy(), "fen": before.fen(),
                "history": chess.Board().variation_san(before.move_stack),
                "last_move": before.peek().uci() if before.move_stack else None,
                "played": p["san"], "played_uci": p["uci"], "best": p["best"], "best_uci": p["best_uci"],
                "before": mine[i], "after_chance": mine[i + 1], "best_chance": mine[i],
                "reply": board.san(reply), "gain": gain, "peak": max(mine[:i + 1]), "low": min(mine[i + 1:]),
            })
    return found


def harvest(username, days=7):
    """Add the last `days` days' hung-piece positions to the player's puzzles (kind "hung"). Positions already puzzles of
    another kind become hung-piece puzzles, since that's what they are."""
    db.init()
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        found = setups(con, username, since)
        have = {(r["game_id"], r["ply"]): r for r in con.execute("SELECT game_id, ply, kind, source FROM puzzles")}
    print(f"{len(found)} hung-piece positions since {since}", flush=True)
    with open_engine() as engine:
        engine.configure({"Threads": 1, "Hash": 64})
        for n, s in enumerate(found, 1):
            old = have.get((s["game_id"], s["ply"]))
            if old and old["kind"] == "hung":
                continue
            facts = (f"Best lines here:\n{describe(engine, s['board'], depth=DEPTH)}\n\n"
                     f"After the student's move {s['played']} (it hung material: the opponent's best reply is {s['reply']}):\n"
                     f"{describe(engine, s['after'], depth=DEPTH)}")
            row = {k: s[k] for k in ("game_id", "ply", "fen", "history", "last_move", "played", "played_uci", "best",
                                     "best_uci", "best_chance", "peak", "low")} | {
                "kind": "hung", "before": s["before"], "after": s["after_chance"], "facts": facts, "score": s["gain"]}
            with db.connect() as con:
                if old:
                    con.execute("UPDATE puzzles SET kind = 'hung', source = 'drill', facts = :facts WHERE game_id = :game_id"
                                " AND ply = :ply", row)
                else:
                    con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before,"
                                " after, best, best_uci, best_chance, facts, peak, low, score, source) VALUES (:game_id, :ply,"
                                " :kind, :fen, :history, :last_move, :played, :played_uci, :before, :after, :best, :best_uci,"
                                " :best_chance, :facts, :peak, :low, :score, 'drill')", row)
            print(f"{n}/{len(found)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Add hung-piece puzzles from a player's reviewed games.")
    parser.add_argument("username")
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    harvest(args.username, args.days)
