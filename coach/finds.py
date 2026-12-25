"""Good-move puzzles ("finds"): moves the student played where only that move kept the evaluation, and that a
~1000-rated player would not find easily. Solving one reinforces something the student got right.

Two steps, so the expensive judgment only sees a few positions:
1. Stockfish, one thread: every position where the student found the move that clearly beat every other move. Plain
   code drops the obvious kinds the student called a waste of time (taking back, free material, saving an attacked
   piece).
2. Claude (the local CLI, batches in parallel): is the move obvious to a ~1000 player? It gets Stockfish's facts, not
   just the board, and the student's own verdicts as its guide.

Each game is checked once, so running it again only looks at new games:

    uv run python -m coach.finds <username> [--games 50]
"""
import argparse
import io
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

import chess
import chess.engine
import chess.pgn

from . import db, tutor
from .engine import ROOT, win_chance
from .puzzles import good_puzzle

DEPTH = 12        # enough to tell the one good move from the rest, quick on one thread
GAP = 8           # the move beat the next-best by at least this many winning-chance points...
CP_GAP = 250      # ... or by 2.5 pawns while the next-best still wasn't crushing (chances flatten out near winning)
BATCH = 14        # positions per Claude request
PARALLEL = 4      # requests at once

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}

RUBRIC = """You judge chess puzzles for a ~1000-rated chess.com player. Each position is one where the player found the
only move that kept their advantage. Decide whether that BEST move (given, with Stockfish facts) is OBVIOUS to such a
player, i.e. most 1000s would find it within a few seconds.

Obvious (the player has said these waste their time):
- taking back a piece that was just captured; taking free or undefended material
- answering a direct threat in the only reasonable way (moving an attacked piece to the one safe square)
- a forced reply where the alternatives plainly hang something
- a simple check that also wins a loose piece (a one-move fork)
Not obvious (the player wants these):
- quiet moves (no capture or check) whose point is positional or shows up 2+ moves later
- positions where the NATURAL-looking move (a trade, a retreat, a grab, a check) is wrong and only one move keeps the edge
  (example: queen attacked, trading queens looks natural and gives the win away; the only winning move is a rook check)
- setting a trap; prophylaxis; well-timed pawn breaks and trades that change the phase of the game
- a capture or check that only works because of a follow-up two or more moves deep

Use the facts (tags, the other moves and what they lead to, the best line). Be strict: when unsure, call it obvious.
Reply with ONLY a JSON array, one object per position: {"id": <id>, "obvious": true|false, "why": "<one short sentence>"}"""


def init():
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        con.execute("CREATE TABLE IF NOT EXISTS find_scans (game_id TEXT PRIMARY KEY REFERENCES games(id))")


def tags(board, move):
    """Plain facts about a move: capture, take-back, undefended target, check, moving an attacked piece, or quiet."""
    out = []
    if board.is_capture(move):
        out.append("capture")
        if board.move_stack and board.peek().to_square == move.to_square:
            before = board.copy()
            last = before.pop()
            out.append("takes back on the square the opponent just captured on" if before.is_capture(last)
                       else "takes the piece that just moved")
        elif not board.is_attacked_by(not board.turn, move.to_square):
            out.append("takes an undefended piece")
    if board.gives_check(move):
        out.append("check")
    piece = board.piece_at(move.from_square)
    if piece and board.is_attacked_by(not board.turn, move.from_square):
        cheapest = min(VALUES[board.piece_at(s).piece_type] for s in board.attackers(not board.turn, move.from_square))
        if not board.is_attacked_by(board.turn, move.from_square) or cheapest < VALUES[piece.piece_type]:
            out.append("moves a piece that was under attack")
    return out or ["quiet move"]


def obvious_by_rule(board, move):
    """The obvious kinds plain code can spot, or None."""
    found = tags(board, move)
    if any(t.startswith("takes back") for t in found):
        return "take-back"
    if "takes an undefended piece" in found:
        return "free material"
    if "moves a piece that was under attack" in found and not board.is_capture(move):
        return "saves an attacked piece"
    return None


def candidates(engine, pgn, color):
    """Step 1 for one game: the student's moves that were the only move keeping the evaluation, with Stockfish's facts."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    side = chess.WHITE if color == "white" else chess.BLACK
    board, out = game.board(), []
    for ply, move in enumerate(game.mainline_moves()):
        if board.turn == side and board.fullmove_number > 3 and not board.is_check() and board.legal_moves.count() > 1:
            found = examine(engine, board, move, side)
            if found:
                out.append(found | {"ply": ply, "board": board.copy()})
        board.push(move)
    return out


def examine(engine, board, move, side):
    infos = [i for i in engine.analyse(board, chess.engine.Limit(depth=DEPTH), multipv=4) if i.get("pv")]
    if len(infos) < 2 or infos[0]["pv"][0] != move:
        return None  # not the student's find
    best, second = infos[0], infos[1]
    chances = [win_chance(i["score"], side) for i in infos]
    cps = [i["score"].pov(side).score(mate_score=10_000) for i in infos]
    if chances[0] < 15:
        return None  # lost anyway
    if chances[0] - chances[1] < GAP and not (cps[0] - cps[1] >= CP_GAP and cps[1] < 600):
        return None  # other moves were about as good
    return {"move": move, "best": board.san(move), "best_tags": tags(board, move), "best_eval": round(cps[0] / 100, 1),
            "best_line": board.variation_san(best["pv"][:6]), "rule": obvious_by_rule(board, move),
            "gap": round(chances[0] - chances[1], 1), "alternative": second["pv"][0],
            "chances": chances[:2],
            "others": [{"move": board.san(i["pv"][0]), "tags": tags(board, i["pv"][0]), "eval": round(cp / 100, 1),
                        "line": board.variation_san(i["pv"][:5])} for i, cp in zip(infos[1:], cps[1:])]}


def brief(n, c):
    board = c["board"]
    mover = "white" if board.turn else "black"
    last = None
    if board.move_stack:
        before = board.copy()
        last = before.san(before.pop())
    others = "\n".join(f"   - {o['move']} ({', '.join(o['tags'])}): eval {o['eval']:+}, line {o['line']}" for o in c["others"])
    return (f"id {n}: {mover} to move (evals from {mover}'s side). Opponent's last move: {last}.\n"
            f"Board (uppercase = white):\n{board}\nFEN {board.fen()}\n"
            f"BEST: {c['best']} ({', '.join(c['best_tags'])}): eval {c['best_eval']:+}, line {c['best_line']}\n"
            f"Other moves:\n{others}\n")


def ask(batch):
    """One Claude request for a batch of (id, candidate): {id: verdict}. A bad reply counts as no verdict."""
    prompt = RUBRIC + "\n\nPositions:\n\n" + "\n".join(brief(n, c) for n, c in batch)
    try:
        reply = subprocess.run(["claude", "-p", "--model", tutor.MODEL, "--effort", "medium", "--no-session-persistence",
                                "--no-chrome", "--disable-slash-commands", "--strict-mcp-config", "--tools", ""],
                               input=prompt, capture_output=True, text=True, timeout=600).stdout
        found = re.search(r"\[.*\]", reply, re.S)
        return {v["id"]: v for v in json.loads(found.group(0))} if found else {}
    except (subprocess.SubprocessError, json.JSONDecodeError, KeyError, TypeError):
        return {}


def judge(found):
    """Step 2: Claude's verdict for each candidate that plain code didn't already call obvious. Sets obvious and why."""
    todo = [(n, c) for n, c in enumerate(found) if not c["rule"]]
    verdicts = {}
    with ThreadPoolExecutor(PARALLEL) as pool:
        for part in pool.map(ask, [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]):
            verdicts |= part
    for n, c in enumerate(found):
        if c["rule"]:
            c["obvious"], c["why"] = True, c["rule"]
        else:
            v = verdicts.get(n)
            c["obvious"], c["why"] = (v.get("obvious") is not False, v.get("why", "")) if v else (None, "")
    return found


def scan(username, games, chunk=20, since=""):
    """Check the player's newest `games` games not checked yet, saving the finds after every `chunk` games."""
    init()
    with db.connect() as con:
        todo = list(con.execute("SELECT id, pgn, color FROM games WHERE username = ? AND id NOT IN"
                                " (SELECT game_id FROM find_scans) AND played >= ? ORDER BY played DESC LIMIT ?", (username, since, games)))
    kept = 0
    with chess.engine.SimpleEngine.popen_uci(str(ROOT / "bin" / "stockfish")) as engine:
        engine.configure({"Threads": 1, "Hash": 64})
        for start in range(0, len(todo), chunk):
            part = todo[start:start + chunk]
            found = [c | {"game_id": gid, "side": chess.WHITE if color == "white" else chess.BLACK}
                     for gid, pgn, color in part for c in candidates(engine, pgn, color)]
            judge(found)
            with db.connect() as con:
                for c in found:
                    if c["obvious"] is False:
                        save(con, engine, c)
                        kept += 1
                for gid, _, _ in part:
                    if all(c["obvious"] is not None for c in found if c["game_id"] == gid):  # unjudged: try again next time
                        con.execute("INSERT OR IGNORE INTO find_scans (game_id) VALUES (?)", (gid,))
            print(f"{start + len(part)}/{len(todo)} games, {kept} finds", flush=True)
    return kept


def save(con, engine, c):
    board, move = c["board"], c["move"]
    p = good_puzzle(engine, board, move, c["side"], {"alternative": c["alternative"], "alt_chance": c["chances"][1],
                                                     "played_chance": c["chances"][0], "best_chance": c["chances"][0],
                                                     "threat": None, "passed": None})
    p["facts"] += f"\nWhy this is a puzzle: {c['why']}"
    con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                " best_uci, best_chance, facts, peak, low, score, featured, source) VALUES (:game_id, :ply, 'good', :fen,"
                " :history, :last_move, :played, :played_uci, :before, :after, :best, :best_uci, :best_chance, :facts, 0, 0,"
                " :score, 1, 'find') ON CONFLICT (game_id, ply) DO UPDATE SET kind = 'good', fen = excluded.fen,"
                " history = excluded.history, last_move = excluded.last_move, played = excluded.played,"
                " played_uci = excluded.played_uci, before = excluded.before, after = excluded.after, best = excluded.best,"
                " best_uci = excluded.best_uci, best_chance = excluded.best_chance, facts = excluded.facts,"
                " score = excluded.score, featured = 1, source = 'find'", p | {"game_id": c["game_id"], "ply": c["ply"], "score": c["gap"]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Find good-move puzzles (the student's non-obvious finds) in saved games.")
    parser.add_argument("username")
    parser.add_argument("--games", type=int, default=50)
    args = parser.parse_args()
    scan(args.username.strip().lower(), args.games)
