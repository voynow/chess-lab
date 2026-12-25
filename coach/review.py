"""Game review for every game: an accuracy score per side, a grade for every move, and the evaluation after each move.

Accuracy is Lichess's formula (each move scored by how much winning chance it gave away, averaged with extra weight on
the sharp parts of the game), so games can be compared with each other.

Run `uv run python -m coach.review voynow` to review every stored game not yet reviewed, newest first.
"""
import argparse
import io
import json
import math
import os
import statistics
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import chess
import chess.engine
import chess.pgn

from . import db
from .engine import open_engine

DEPTH = 16
VERSION = 1   # bump to re-review every game with new settings
# Grades by winning chance given away, in points out of 100. "best" is Stockfish's own first choice.
GRADES = [(2, "excellent"), (5, "good"), (10, "inaccuracy"), (20, "mistake"), (101, "blunder")]
ORDER = ["best", "excellent", "good", "inaccuracy", "mistake", "blunder"]


def white_chance(score):
    """White's chance of winning, 0 to 100 (Lichess's curve, evaluations capped at ±10 pawns as Lichess does)."""
    cp = max(-1000, min(1000, score.white().score(mate_score=1000)))
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def evaluate(engine, board):
    """White's chance and Stockfish's best move (None once the game is over)."""
    if board.is_checkmate():
        return (0.0 if board.turn == chess.WHITE else 100.0), None
    if board.is_game_over(claim_draw=False):
        return 50.0, None
    info = engine.analyse(board, chess.engine.Limit(depth=DEPTH))
    return white_chance(info["score"]), info["pv"][0] if info.get("pv") else None


def move_accuracy(before, after):
    """0 to 100 for one move, from the mover's chances before and after it."""
    if after >= before:
        return 100.0
    raw = 103.1668100711649 * math.exp(-0.04354415386753951 * (before - after)) - 3.166924740191411
    return max(0.0, min(100.0, raw + 1))


def grade(best, played, lost):
    if played == best:
        return "best"
    return next(name for limit, name in GRADES if lost <= limit)


def accuracies(chances):
    """Each side's game accuracy from White's chance before every move and after the last one (Lichess's method)."""
    moves = len(chances) - 1
    if moves < 1:
        return None, None
    size = max(2, min(8, moves // 10))
    windows = [chances[:size]] * (size - 2) + [chances[i:i + size] for i in range(len(chances) - size + 1)]
    weights = [max(0.5, min(12.0, statistics.pstdev(w))) for w in windows]
    sides = {chess.WHITE: [], chess.BLACK: []}
    for i in range(moves):
        mover = chess.WHITE if i % 2 == 0 else chess.BLACK
        before, after = chances[i], chances[i + 1]
        if mover == chess.BLACK:
            before, after = 100 - before, 100 - after
        sides[mover].append((move_accuracy(before, after), weights[min(i, len(weights) - 1)]))

    def score(pairs):
        if not pairs:
            return None
        weighted = sum(a * w for a, w in pairs) / sum(w for _, w in pairs)
        harmonic = len(pairs) / sum(1 / max(a, 1) for a, _ in pairs)
        return round((weighted + harmonic) / 2, 1)
    return score(sides[chess.WHITE]), score(sides[chess.BLACK])


def review(engine, pgn, color):
    """The whole review of one game: both accuracies, the student's grade tally, and every move."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    board, side = game.board(), chess.WHITE if color == "white" else chess.BLACK
    chances, bests = [], []
    for move in [None, *game.mainline_moves()]:
        if move:
            board.push(move)
        chance, best = evaluate(engine, board)
        chances.append(chance)
        bests.append(best)
    board, moves, tally = game.board(), [], dict.fromkeys(ORDER, 0)
    for i, move in enumerate(game.mainline_moves()):
        mover = board.turn
        before, after = chances[i], chances[i + 1]
        if mover == chess.BLACK:
            before, after = 100 - before, 100 - after
        lost = max(0.0, before - after)
        g = grade(bests[i], move, lost)
        best = bests[i]
        moves.append({"san": board.san(move), "uci": move.uci(), "grade": g, "lost": round(lost, 1),
                      "best": board.san(best) if best else None, "best_uci": best.uci() if best else None,
                      "white": round(chances[i + 1], 1)})
        if mover == side:
            tally[g] += 1
        board.push(move)
    white, black = accuracies(chances)
    mine, theirs = (white, black) if side == chess.WHITE else (black, white)
    return {"accuracy": mine, "opponent_accuracy": theirs, "tally": tally, "start": round(chances[0], 1), "moves": moves}


def save(con, game_id, r):
    con.execute("INSERT OR REPLACE INTO reviews (game_id, version, depth, accuracy, opponent_accuracy, tally, start, moves)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (game_id, VERSION, DEPTH, r["accuracy"], r["opponent_accuracy"], json.dumps(r["tally"]), r["start"],
                 json.dumps(r["moves"])))


def _work(job):
    """One game, in a worker process with its own gentle Stockfish."""
    global _engine
    if _engine is None:
        try:
            os.nice(10)
        except OSError:  # already as gentle as it goes
            pass
        _engine = open_engine()
        _engine.configure({"Threads": 1, "Hash": 32})
    game_id, pgn, color = job
    return game_id, review(_engine, pgn, color)


_engine = None


def backfill(username, workers=1):
    """Review every stored game of the player's that isn't reviewed yet, newest first."""
    db.init()
    with db.connect() as con:
        jobs = [(r["id"], r["pgn"], r["color"]) for r in con.execute(
            "SELECT g.id, g.pgn, g.color FROM games g LEFT JOIN reviews r ON r.game_id = g.id AND r.version = ?"
            " WHERE g.username = ? AND r.game_id IS NULL ORDER BY g.played DESC", (VERSION, username.lower()))]
    print(f"{len(jobs)} games to review", flush=True)
    started, done = time.time(), 0
    pool = ProcessPoolExecutor(workers)
    try:
        for future in as_completed([pool.submit(_work, j) for j in jobs]):
            try:
                game_id, r = future.result()
            except Exception as e:  # one bad game shouldn't stop the rest
                print("failed:", e, flush=True)
                continue
            with db.connect() as con:
                save(con, game_id, r)
            done += 1
            if done % 10 == 0 or done == len(jobs):
                print(f"{done}/{len(jobs)} in {time.time() - started:.0f}s", flush=True)
    finally:
        # each worker's Stockfish keeps that worker alive, so a plain shutdown waits forever: end them outright
        for worker in list(getattr(pool, "_processes", {}).values()):
            worker.terminate()
        pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("username")
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    backfill(args.username, args.workers)


MIN_MOVES = 10  # games where the student made fewer moves than this are listed but not ranked: too short to compare


def listing(con, username):
    """Every stored game of the player's with its review (if done), best-first rank among the ranked ones, and how many
    games each rank is out of: overall and within the game's time class."""
    from .chesscom import describe
    from . import insights
    rows = [dict(r) for r in con.execute(
        "SELECT g.id, g.color, g.opponent, g.rating, g.opponent_rating, g.result, g.time_class, g.played, g.pgn,"
        " r.accuracy, r.opponent_accuracy, r.tally, r.start, r.moves AS plies, r.extras, r.extras_version"
        " FROM games g LEFT JOIN reviews r ON r.game_id = g.id"
        " WHERE g.username = ? ORDER BY g.played DESC", (username.strip().lower(),))]
    for r in rows:
        pgn, plies, extras = r.pop("pgn"), r.pop("plies"), r.pop("extras")
        r |= describe(pgn)
        r["tally"] = json.loads(r["tally"]) if r["tally"] else None
        r["ranked"] = r["accuracy"] is not None and sum(r["tally"].values()) >= MIN_MOVES
        r["insights"] = None
        if plies is not None:
            if extras is None or r["extras_version"] != insights.VERSION:  # worked out once, then kept
                extras = json.dumps(insights.extras(pgn, r["color"], json.loads(plies), r["start"]))
                con.execute("UPDATE reviews SET extras = ?, extras_version = ? WHERE game_id = ?", (extras, insights.VERSION, r["id"]))
            game = json.loads(extras)["game"]
            r["insights"] = game | {"outcome": insights.outcome(r, game)}
        del r["extras_version"], r["start"]
    ranked = [r for r in rows if r["ranked"]]
    by_class = {}
    for r in ranked:
        by_class.setdefault(r["time_class"], []).append(r)
    for r in rows:
        r["rank"] = r["of"] = r["class_rank"] = r["class_of"] = None
        if r["ranked"]:
            r["rank"] = 1 + sum(o["accuracy"] > r["accuracy"] for o in ranked)
            r["of"] = len(ranked)
            peers = by_class[r["time_class"]]
            r["class_rank"] = 1 + sum(o["accuracy"] > r["accuracy"] for o in peers)
            r["class_of"] = len(peers)
    return rows
