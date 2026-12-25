"""Puzzles from the student's own games, of three kinds:
- closing: they were clearly winning and let it slip ("You're winning. Keep it.")
- subtle: any other move that cost a lot
- good: a strong quiet move they found, to find again (the coach then says why it worked). Not one that merely
  avoided a blunder, like moving an attacked piece away when the other moves would just lose it.
Mistakes never count if they're obvious: hanging material to the very next move, or allowing a quick mate. What's left
are positional slips and tactics a few moves deep.

Scanning is slow (Stockfish on every move), so it runs on its own, gently, and fills the `puzzles` table:

    uv run python -m coach.puzzles <username> [--games 100]

The app reads that table and turns a puzzle into a lesson moment the first time it's opened.
"""
import argparse
import io

import chess
import chess.engine
import chess.pgn

from . import analysis, db
from .engine import ROOT, describe, win_chance


DEPTH = 10        # for scanning every move: quick, and gentle on the laptop
NOTES = 14        # for the few positions kept: the best move and the facts for the coach
WINNING = 85      # chances this high mean the game should be won
STILL = 65        # ... and the student was still clearly better when they played the move
SLIP = 15         # the move gave away at least this much
THROWN = 50       # ... and later the game fell to even or worse
PER_GAME = None   # of each kind of mistake: all of them (harvest as many as the games give)
GOOD_PER_GAME = 0 # good moves now come from coach/finds.py
NOTABLE = 10      # a good move counts if it beat the next-best move, or took away a plan, by this much


def init():
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)


def chance(engine, board, side):
    if board.is_game_over():
        return analysis.scan(engine, board, side)
    return win_chance(engine.analyse(board, chess.engine.Limit(depth=DEPTH))["score"], side)


def obvious(engine, board, move, side):
    """Whether the move is a plain blunder, easy to see in hindsight: the opponent's very next move wins material
    (counting the student's best answer), or it allows mate in one or two. Deeper tactics and positional slips stay."""
    after = board.copy()
    after.push(move)
    if after.is_game_over():
        return False
    info = engine.analyse(after, chess.engine.Limit(depth=DEPTH + 2))
    score = info["score"].pov(side)
    if score.is_mate() and score.mate() < 0 and -score.mate() <= 2:
        return True
    start, line = material(board, side), after.copy()
    for step in info.get("pv", [])[:2]:  # their reply, then the student's best answer
        if step not in line.legal_moves:
            break
        line.push(step)
        if material(line, side) - start <= -2:
            return True
    return False


VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}


def material(board, side):
    return sum(VALUES.get(p.piece_type, 0) * (1 if p.color == side else -1) for p in board.piece_map().values())


def find(engine, pgn, color):
    """The puzzles in one game: wins let slip, other subtle mistakes, and the student's best quiet move."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    side = chess.WHITE if color == "white" else chess.BLACK
    board, moves = game.board(), list(game.mainline_moves())
    chances = [chance(engine, board, side)]
    for move in moves:
        board.push(move)
        chances.append(chance(engine, board, side))
    board, closing, subtle, good = game.board(), [], [], []
    for ply, move in enumerate(moves):
        if board.turn == side:
            before, after = chances[ply], chances[ply + 1]
            peak, low = max(chances[:ply + 1]), min(chances[ply + 1:])
            if before - after >= SLIP and before >= 15 and not obvious(engine, board, move, side):
                spot = (before - after, ply, board.copy(), move, {"peak": peak, "low": low})
                (closing if peak >= WINNING and before >= STILL and low <= THROWN else subtle).append(spot)
            elif (GOOD_PER_GAME and before - after <= 2 and 15 <= before <= 90 and board.fullmove_number > 6 and quiet(board, move)
                  and (spotted := standout(engine, board, move, side))):
                good.append((spotted["score"], ply, board.copy(), move, spotted))
        board.push(move)
    chosen = ([("closing", f) for f in sorted(closing, key=lambda f: -f[0])[:PER_GAME]] +
              [("subtle", f) for f in sorted(subtle, key=lambda f: -f[0])[:PER_GAME]] +
              [("good", f) for f in sorted(good, key=lambda f: -f[0])[:GOOD_PER_GAME]])
    out = []
    for kind, (_, ply, before, move, extra) in sorted(chosen, key=lambda c: c[1][1]):
        record = good_puzzle(engine, before, move, side, extra) if kind == "good" else puzzle(engine, before, move, side, kind)
        out.append(record | {"ply": ply, "kind": kind, "peak": extra.get("peak", 0), "low": extra.get("low", 0)})
    return out


def quiet(board, move):
    return not board.is_check() and not board.is_capture(move) and not board.gives_check(move) and not move.promotion


def standout(engine, board, move, side):
    """Why a quiet move stands out, if it does: every other move was clearly worse, or it took away the opponent's plan."""
    infos = engine.analyse(board, chess.engine.Limit(depth=DEPTH + 2), multipv=3)
    options = [(info["pv"][0], win_chance(info["score"], side)) for info in infos if info.get("pv")]
    played = next((c for m, c in options if m == move), None)
    if played is None or len(options) < 2 or options[0][1] - played > 3:
        return None
    alternative, alt_chance = next((m, c) for m, c in options if m != move)
    if obvious(engine, board, alternative, side):
        return None  # the next-best move just hangs something: this move only avoided a blunder (saving an attacked piece)
    gap, threat, prevented = played - alt_chance, None, 0
    passed = board.copy()
    passed.push(chess.Move.null())  # the opponent's idea: what would they play if the student did nothing?
    if not passed.is_game_over():
        info = engine.analyse(passed, chess.engine.Limit(depth=DEPTH))
        idea = info.get("pv", [None])[0]
        size = played - win_chance(info["score"], side)
        if idea and not passed.is_capture(idea) and size >= NOTABLE and analysis.defused(engine, board, move, idea, side, played):
            threat, prevented = idea, size
    if max(gap, prevented) < NOTABLE:
        return None
    return {"score": max(gap, prevented), "alternative": alternative, "alt_chance": alt_chance, "played_chance": played,
            "best_chance": options[0][1], "threat": threat, "passed": passed}


def good_puzzle(engine, board, played, side, spotted):
    """A good move to find again: the answer is the student's own move, and the next-best move is the bar to beat."""
    alt = board.copy()
    alt.push(spotted["alternative"])
    why = ""
    if spotted["threat"]:
        passed = spotted["passed"]
        line = passed.variation_san(engine.analyse(passed, chess.engine.Limit(depth=NOTES))["pv"][:6])
        why = f"\nIt took away the opponent's plan. If the student had done nothing (the opponent to move): {line}"
    return {
        "fen": board.fen(), "history": chess.Board().variation_san(board.move_stack),
        "last_move": board.peek().uci() if board.move_stack else None,
        "played": board.san(played), "played_uci": played.uci(),
        "before": spotted["best_chance"], "after": spotted["alt_chance"],
        "best": board.san(played), "best_uci": played.uci(), "best_chance": spotted["played_chance"],
        "facts": f"In the game the student found {board.san(played)}, a strong quiet move, and is trying to find it again."
                 f"{why}\nBest lines here:\n{describe(engine, board, depth=NOTES)}\n\n"
                 f"The next-best move {board.san(spotted['alternative'])} was clearly worse:\n{describe(engine, alt, depth=NOTES)}",
    }


def puzzle(engine, board, played, side, kind="closing"):
    """One mistake puzzle, shaped like a lesson moment: the position, the move played, the best move, the coach's facts."""
    info = engine.analyse(board, chess.engine.Limit(depth=NOTES))
    best = info["pv"][0]
    after = board.copy()
    after.push(played)
    setting = "The student was clearly winning here." if kind == "closing" else "Nothing hung here, but this move cost a lot."
    return {
        "fen": board.fen(), "history": chess.Board().variation_san(board.move_stack),
        "last_move": board.peek().uci() if board.move_stack else None,
        "played": board.san(played), "played_uci": played.uci(),
        "before": win_chance(info["score"], side), "after": chance(engine, after, side),
        "best": board.san(best), "best_uci": best.uci(), "best_chance": win_chance(info["score"], side),
        "facts": f"{setting}\nBest lines here:\n{describe(engine, board, depth=NOTES)}\n\n"
                 f"After the student's move {board.san(played)}:\n{describe(engine, after, depth=NOTES)}",
    }


# ---------- hidden impact: how much a move mattered beyond what material explains ----------

HIDDEN = 12       # win-chance points of impact the material count doesn't explain, for a move to be a puzzle


def line(engine, board, move, side):
    """If `move` is played: the student's winning chances (from the score in centipawns), whether the line has a mate,
    and the material balance at the end of the engine's line (trades finished)."""
    after = board.copy()
    after.push(move)
    if after.is_game_over():
        return {"cp": 10_000 if after.is_checkmate() else 0, "mate": after.is_checkmate(), "material": material(after, side)}
    info = engine.analyse(after, chess.engine.Limit(depth=DEPTH + 2))
    score = info["score"].pov(side)
    end = after.copy()
    for step in info.get("pv", []):
        if step not in end.legal_moves:
            break
        end.push(step)
    return {"cp": score.score(mate_score=10_000), "mate": score.is_mate(), "material": material(end, side)}


def pct(cp):
    """Centipawns to winning chances, 0 to 100 (the same curve as win_chance)."""
    import math
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def hidden_impact(engine, board, move, side):
    """How much this move mattered against the best other choice, minus what the material count explains.

    For a mistake the comparison is the best move; for a move that was (nearly) the best, the next-best move. The
    material gap at the end of the two lines is turned into the winning chances it alone would be worth here, from the
    weaker line's score, so a piece counts for less when the game is already lopsided. Lines with a mate are skipped.
    """
    infos = engine.analyse(board, chess.engine.Limit(depth=DEPTH + 2), multipv=2)
    if len(infos) < 2 or not all(i.get("pv") for i in infos):
        return None
    best, second = infos[0]["pv"][0], infos[1]["pv"][0]
    good = move == best  # the student found the best move: measure it against the next-best; else against the best
    other_move = second if good else best
    played, other = line(engine, board, move, side), line(engine, board, other_move, side)
    if played["mate"] or other["mate"]:
        return None  # a mate is a tactic, never hidden
    high, low = (played, other) if good else (other, played)
    impact = pct(high["cp"]) - pct(low["cp"])
    explained = pct(low["cp"] + 100 * (high["material"] - low["material"])) - pct(low["cp"])
    hidden = impact - max(0.0, explained)
    return {"kind": "good" if good else "subtle", "hidden": hidden, "impact": impact, "explained": explained,
            "other": other_move, "other_chance": pct(other["cp"]), "played_chance": pct(played["cp"]),
            "best_chance": pct(infos[0]["score"].pov(side).score(mate_score=10_000)),
            "material": high["material"] - low["material"]}


def recapture(board, move):
    """Taking back on the square where the opponent just captured: never a puzzle."""
    if not board.move_stack or not board.is_capture(move) or board.peek().to_square != move.to_square:
        return False
    before = board.copy()
    last = before.pop()
    return before.is_capture(last)


def interesting(engine, board, move, side, spotted):
    """Whether a move is a good puzzle: it mattered a lot, mostly in ways the material count doesn't show, and it
    isn't something obvious (a blunder that hangs material, a recapture, or the only move that doesn't drop a piece)."""
    if spotted["hidden"] < HIDDEN or spotted["hidden"] < 0.5 * spotted["impact"]:
        return False
    if spotted["kind"] == "subtle":
        return not obvious(engine, board, move, side)
    return not obvious_punishment(board, move) and not obvious(engine, board, spotted["other"], side)


def obvious_punishment(board, move):
    """A good move anyone would find: a check, taking the piece that just moved (a recapture, or grabbing a piece the
    opponent just put en prise), or taking a piece nothing defends."""
    if board.gives_check(move):
        return True
    if not board.is_capture(move):
        return False
    if board.move_stack and board.peek().to_square == move.to_square:
        return True
    return not board.is_attacked_by(not board.turn, move.to_square)  # the piece taken had no defender


def find_hidden(engine, pgn, color, top=2):
    """A game's puzzles by hidden impact: the student's moves (good or bad) that mattered most beyond material."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    side = chess.WHITE if color == "white" else chess.BLACK
    board, found = game.board(), []
    for ply, move in enumerate(game.mainline_moves()):
        if board.turn == side and board.fullmove_number > 4 and board.legal_moves.count() >= 2:
            now = chance(engine, board, side)
            if 10 <= now <= 90:  # not yet decided
                spotted = hidden_impact(engine, board, move, side)
                if spotted and interesting(engine, board, move, side, spotted):
                    found.append((spotted["hidden"], ply, board.copy(), move, spotted))
        board.push(move)
    out = []
    for score, ply, before, move, s in sorted(found, key=lambda f: -f[0])[:top]:
        if s["kind"] == "good":
            record = good_puzzle(engine, before, move, side, {"alternative": s["other"], "alt_chance": s["other_chance"],
                                                            "played_chance": s["played_chance"], "best_chance": s["best_chance"],
                                                            "threat": None, "passed": None})
        else:
            record = puzzle(engine, before, move, side, "subtle")
        why = (f"\nWhy this is a puzzle: it changed the student's winning chances by about {round(s['impact'])} in 100 compared "
               f"with {before.san(s['other'])}, and only about {round(max(0, s['explained']))} of that is explained by material.")
        record["facts"] += why
        out.append(record | {"ply": ply, "kind": s["kind"], "peak": 0, "low": 0, "score": round(score, 1),
                             "impact": round(s["impact"], 1), "explained": round(s["explained"], 1), "material": s["material"]})
    return out


def feature(username, games, top=2):
    """Find puzzles by hidden impact in the player's newest `games` games and put them at the front of the feed."""
    init()
    with db.connect() as con:
        todo = list(con.execute("SELECT id, pgn, color, opponent FROM games WHERE username = ? ORDER BY played DESC LIMIT ?",
                                (username, games)))
    picked = []
    with chess.engine.SimpleEngine.popen_uci(str(ROOT / "bin" / "stockfish")) as engine:
        engine.configure({"Threads": 1, "Hash": 32})
        for n, (game_id, pgn, color, opponent) in enumerate(todo, 1):
            for p in find_hidden(engine, pgn, color, top):
                picked.append(p | {"game_id": game_id})
                print(f"  vs {opponent}: move {p['ply'] // 2 + 1} {p['played']} ({p['kind']}) hidden {p['score']} "
                      f"= impact {p['impact']} - material {p['explained']} (material gap {p['material']}), answer {p['best']}", flush=True)
            print(f"{n}/{len(todo)} games", flush=True)
    with db.connect() as con:
        con.execute("UPDATE puzzles SET featured = 0")
        for p in picked:
            con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                        " best_uci, best_chance, facts, peak, low, score, featured) VALUES (:game_id, :ply, :kind, :fen, :history,"
                        " :last_move, :played, :played_uci, :before, :after, :best, :best_uci, :best_chance, :facts, :peak, :low,"
                        " :score, 1) ON CONFLICT (game_id, ply) DO UPDATE SET kind = excluded.kind, fen = excluded.fen,"
                        " history = excluded.history, last_move = excluded.last_move, played = excluded.played,"
                        " played_uci = excluded.played_uci, before = excluded.before, after = excluded.after,"
                        " best = excluded.best, best_uci = excluded.best_uci, best_chance = excluded.best_chance,"
                        " facts = excluded.facts, score = excluded.score, featured = 1", p)
    return picked


def scan(username, games, since=""):
    """Look through the player's newest `games` games not scanned yet, one engine thread, saving as it goes."""
    init()
    with db.connect() as con:
        todo = list(con.execute("SELECT id, pgn, color FROM games WHERE username = ? AND id NOT IN"
                                " (SELECT game_id FROM practice_scans) AND played >= ? ORDER BY played DESC LIMIT ?", (username, since, games)))
    with chess.engine.SimpleEngine.popen_uci(str(ROOT / "bin" / "stockfish")) as engine:
        engine.configure({"Threads": 1, "Hash": 16})
        for n, (game_id, pgn, color) in enumerate(todo, 1):
            found = find(engine, pgn, color)
            with db.connect() as con:
                for p in found:
                    con.execute("INSERT OR IGNORE INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci,"
                                " before, after, best, best_uci, best_chance, facts, peak, low) VALUES (:game_id, :ply, :kind,"
                                " :fen, :history, :last_move, :played, :played_uci, :before, :after, :best, :best_uci,"
                                " :best_chance, :facts, :peak, :low)", p | {"game_id": game_id})
                con.execute("INSERT OR IGNORE INTO practice_scans (game_id) VALUES (?)", (game_id,))
            print(f"{n}/{len(todo)} games, {len(found)} puzzles", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Find practice puzzles in a player's saved games.")
    parser.add_argument("username")
    parser.add_argument("--games", type=int, default=100)
    parser.add_argument("--featured", action="store_true", help="find puzzles by hidden impact and put them first")
    args = parser.parse_args()
    if args.featured:
        feature(args.username.strip().lower(), args.games)
    else:
        scan(args.username.strip().lower(), args.games)
