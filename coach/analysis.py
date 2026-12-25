"""Find the moves that cost the student the most, and judge the moves they try instead."""
import io
import logging

import chess
import chess.engine
import chess.pgn

from .engine import DEPTH, describe, win_chance

logging.getLogger("chess.engine").setLevel(logging.ERROR)  # null moves (for "what if they could move") are expected

SCAN_DEPTH = 12  # for every move of a game: quick (a first game review was 20+ seconds at 14)
NOTES_DEPTH = 16  # for the few moments kept
MISTAKE = 10    # chance of winning lost, in points out of 100
MOMENTS = 3     # most moments per game
GOOD = 4        # within this many points of the best move counts as finding it


def moments(engine, pgn, color):
    """The student's worst moves in one game, at most MOMENTS, in game order."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    side = chess.WHITE if color == "white" else chess.BLACK
    board, found = game.board(), []
    chances = [scan(engine, board, side)]
    moves = list(game.mainline_moves())
    for move in moves:
        board.push(move)
        chances.append(scan(engine, board, side))
    board = game.board()
    for ply, move in enumerate(moves):
        lost = chances[ply] - chances[ply + 1]
        # A move matters if it threw away real chances and the game wasn't already gone either way.
        if board.turn == side and lost >= MISTAKE and 10 <= chances[ply] <= 97:
            found.append((lost, ply, board.copy(), move))
        board.push(move)
    worst = sorted(found, key=lambda f: -f[0])[:MOMENTS]
    return [moment(engine, before, move, side) | {"ply": ply} for _, ply, before, move in sorted(worst, key=lambda f: f[1])]


def scan(engine, board, side):
    if board.is_game_over():
        result = board.result(claim_draw=True)
        return 50 if result == "1/2-1/2" else 100 if (result == "1-0") == (side == chess.WHITE) else 0
    return win_chance(engine.analyse(board, chess.engine.Limit(depth=SCAN_DEPTH))["score"], side)


def moment(engine, board, played, side):
    """Everything about one mistake: the position, what was played, what was best, and the facts for the coach."""
    infos = engine.analyse(board, chess.engine.Limit(depth=NOTES_DEPTH), multipv=3)
    best = infos[0]["pv"][0]
    after = board.copy()
    after.push(played)
    return {
        "fen": board.fen(), "history": chess.Board().variation_san(board.move_stack),
        "last_move": board.peek().uci() if board.move_stack else None,
        "played": board.san(played), "played_uci": played.uci(),
        "before": win_chance(infos[0]["score"], side), "after": chance(engine, after, side),
        "best": board.san(best), "best_uci": best.uci(), "best_chance": win_chance(infos[0]["score"], side),
        "facts": f"Best lines here:\n{describe(engine, board, depth=NOTES_DEPTH)}\n\n"
                 f"After the student's move {board.san(played)}:\n{describe(engine, after, depth=NOTES_DEPTH)}",
    }


def chance(engine, board, side):
    if board.is_game_over():
        return scan(engine, board, side)
    return win_chance(engine.analyse(board, chess.engine.Limit(depth=DEPTH))["score"], side)


def judge(engine, fen, uci, best_chance, played_chance, best_uci=None, played_uci=None):
    """How good the student's new try is: best, better (than the game move, but not enough) or no."""
    board = chess.Board(fen)
    move = chess.Move.from_uci(uci)
    if move not in board.legal_moves:
        raise ValueError("That move isn't legal here.")
    side, san = board.turn, board.san(move)
    before = board.copy()
    board.push(move)
    # a quick search: enough to tell whether the try is as good as the answer, and fast enough to feel instant
    got = scan(engine, board, side) if board.is_game_over() else \
        win_chance(engine.analyse(board, chess.engine.Limit(depth=14, time=0.6))["score"], side)
    if move.uci() == best_uci:
        verdict = "best"
    elif got < best_chance - GOOD and got >= played_chance + MISTAKE / 2 and best_uci and not board.is_game_over():
        # Quick searches of two different moves don't compare well: the stored answer came from another search, and in
        # a position with several good moves the gap is noise. So the try and the answer get one search together, and a
        # try as good as the answer counts as finding it.
        both = engine.analyse(before, chess.engine.Limit(depth=18, time=1.5), multipv=2,
                              root_moves=[move, chess.Move.from_uci(best_uci)])
        scores = {i["pv"][0]: win_chance(i["score"], side) for i in both if i.get("pv")}
        verdict = "best" if move in scores and scores[move] >= max(scores.values()) - GOOD else "better"
    else:
        verdict = "best" if got >= best_chance - GOOD else "better" if got >= played_chance + MISTAKE / 2 else "no"
    if verdict == "better" and move.uci() == played_uci:
        verdict = "no"  # the game move again: scored a little higher this time, but it can't be better than itself
    return {"san": san, "chance": got, "verdict": verdict,
            "facts": f"The student tried {san}: afterwards their chance of winning is about {round(got)} in 100."}


# ---------- good moves ----------

NOTABLE = 8      # points: a good move is worth showing if it stopped a plan, or beat the alternatives, by this much
HIGHLIGHTS = 3   # most good moves per game


def highlights(engine, pgn, color):
    """The student's best quiet moves in one game, at most HIGHLIGHTS, in game order.

    Only quiet moves count (no captures, checks or promotions) from move 7 on, in positions not yet decided, and only
    if they were as good as the engine's choice. Each is kept for one of two reasons:
    - "prevented": if the student had passed instead, the opponent had a quiet plan worth NOTABLE or more, and this
      move took it away. The cutting-off kind of move.
    - "key": the next-best move was NOTABLE or more worse. The move mattered far more than it looks.
    """
    game = chess.pgn.read_game(io.StringIO(pgn))
    side = chess.WHITE if color == "white" else chess.BLACK
    board, found = game.board(), []
    for ply, move in enumerate(game.mainline_moves()):
        if (board.turn == side and board.fullmove_number > 6 and not board.is_check() and board.legal_moves.count() >= 3
                and not board.is_capture(move) and not board.gives_check(move) and not move.promotion):
            spotted = notable(engine, board, move, side)
            if spotted:
                found.append((spotted["score"], ply, board.copy(), move, spotted))
        board.push(move)
    best = sorted(found, key=lambda f: -f[0])[:HIGHLIGHTS]
    return [highlight(engine, before, move, side, spotted) | {"ply": ply}
            for _, ply, before, move, spotted in sorted(best, key=lambda f: f[1])]


def notable(engine, board, move, side):
    """Why this move stands out, if it does: the plan it stopped, or how much worse the next-best move was."""
    infos = engine.analyse(board, chess.engine.Limit(depth=SCAN_DEPTH), multipv=4)
    options = [(info["pv"][0], win_chance(info["score"], side)) for info in infos if info.get("pv")]
    best = options[0][1]
    if not 10 <= best <= 92 or len(options) < 2:
        return None
    played = next((c for m, c in options if m == move), None)
    if played is None:
        after = board.copy()
        after.push(move)
        played = scan(engine, after, side)
    if best - played > GOOD:
        return None
    gap = played - max(c for m, c in options if m != move)  # what the next-best move would have cost
    alternative = next(m for m, c in options if m != move)
    # The opponent's idea: what would they play if the student did nothing? If it's a quiet plan (not just grabbing
    # material) and passing would cost a lot, the move that kept the position this good is the one that took it away.
    passed = board.copy()
    passed.push(chess.Move.null())
    threat, threat_size = None, 0
    if not passed.is_game_over():
        info = engine.analyse(passed, chess.engine.Limit(depth=SCAN_DEPTH))
        idea = info.get("pv", [None])[0]
        if idea and not passed.is_capture(idea) and defused(engine, board, move, idea, side, played):
            threat, threat_size = idea, played - win_chance(info["score"], side)
    prevented = threat_size if threat else 0
    score = max(gap, prevented)
    if score < NOTABLE:
        return None
    return {"score": score, "kind": "prevented" if prevented >= gap else "key", "threat": threat if prevented >= NOTABLE else None,
            "alternative": alternative, "passed": passed}


def defused(engine, board, move, idea, side, played):
    """Whether the move took the opponent's idea away: after it, the idea is illegal or clearly worse than their best."""
    after = board.copy()
    after.push(move)
    if idea not in after.legal_moves:
        return True
    after.push(idea)
    return scan(engine, after, side) - played >= NOTABLE  # the student would now be this much better off if they tried it


def highlight(engine, board, played, side, spotted):
    """Everything about one good move: the position, the move, what it stopped or beat, and the facts for the coach."""
    after = board.copy()
    after.push(played)
    alt = board.copy()
    alt.push(spotted["alternative"])
    facts = [f"Best lines here (the student's move {board.san(played)} is among the best):\n{describe(engine, board)}",
             f"After the student's move {board.san(played)}:\n{describe(engine, after)}",
             f"If they had played the next-best move {board.san(spotted['alternative'])} instead:\n{describe(engine, alt)}"]
    threat = spotted["threat"]
    if threat:
        passed = spotted["passed"]
        facts.insert(1, f"The opponent's plan if the student had done nothing (it was the opponent's move): "
                        f"{passed.variation_san(engine.analyse(passed, chess.engine.Limit(depth=DEPTH))['pv'][:6])}\n"
                        f"{describe(engine, passed)}")
    return {
        "fen": board.fen(), "history": chess.Board().variation_san(board.move_stack),
        "last_move": board.peek().uci() if board.move_stack else None,
        "played": board.san(played), "played_uci": played.uci(), "kind": spotted["kind"],
        "threat": spotted["passed"].san(threat) if threat else None, "threat_uci": threat.uci() if threat else None,
        "alternative": board.san(spotted["alternative"]), "alternative_uci": spotted["alternative"].uci(),
        "facts": "\n\n".join(facts),
    }
