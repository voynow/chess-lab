"""What a game review can say beyond accuracy, worked out from the review's evaluations and the game's PGN, with no more
Stockfish: brilliant moves (sound sacrifices), the clock on every move, how far ahead or behind the student got, the
turning point, and accuracy in each phase of the game.
"""
import io
import re

import chess
import chess.pgn

from .review import move_accuracy

VERSION = 3   # bump to work these out again for every review
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}
THROWN = 85     # had at least this chance of winning and still didn't win
COMEBACK = 15   # had at most this chance and still won
LOW_TIME = 60   # seconds left that count as time trouble
RUSHED = 5      # a move made in fewer seconds than this


def exchange(board, square, side):
    """What `side` wins by capturing on `square` and letting the exchanges there play out, smallest attacker first
    (0 if it shouldn't capture). Static, like an engine's SEE: no checks, no tactics elsewhere."""
    target = board.piece_at(square)
    if target is None or target.color == side:
        return 0
    attackers = sorted(board.attackers(side, square), key=lambda s: VALUES[board.piece_type_at(s)])
    after = board.copy(stack=False)
    after.turn = side
    for origin in attackers:
        move = chess.Move(origin, square)
        if after.piece_type_at(origin) == chess.PAWN and chess.square_rank(square) in (0, 7):
            move.promotion = chess.QUEEN
        if after.is_legal(move):
            after.push(move)
            return max(0, VALUES[target.piece_type] - exchange(after, square, not side))
    return 0


def sacrifice(board, move):
    """How much material the move gives away, in pawns, if the opponent takes the best of what it leaves en prise
    (0 when nothing: a fair trade, or a capture that wins its material back)."""
    side = board.turn
    taken = VALUES[chess.PAWN] if board.is_en_passant(move) else VALUES[board.piece_type_at(move.to_square)] \
        if board.piece_at(move.to_square) else 0
    after = board.copy(stack=False)
    after.push(move)
    if after.is_checkmate():
        return 0
    # what was already en prise doesn't count: only what the move itself leaves to be taken
    before = board.copy(stack=False)
    before.turn = not side
    return max(0, threat(after, side) - threat(before, side) - taken)


def threat(board, side):
    """The most material the other side could win on one square right now, from `side`'s pieces (kings aside)."""
    return max((exchange(board, sq, not side) for sq in chess.SQUARES
                if (p := board.piece_at(sq)) and p.color == side and p.piece_type != chess.KING), default=0)


def _after(board, move):
    after = board.copy(stack=False)
    after.push(move)
    return after


def phase(board):
    """opening, middlegame or endgame, from the position before a move."""
    pieces = sum(VALUES[p.piece_type] for p in board.piece_map().values() if p.piece_type not in (chess.PAWN, chess.KING))
    if pieces <= 26:  # e.g. a rook and two minor pieces each, or less
        return "endgame"
    return "opening" if board.fullmove_number <= 10 else "middlegame"


def control(pgn):
    """(starting seconds, increment) from the PGN's TimeControl, or None for daily games."""
    m = re.search(r'\[TimeControl "(\d+)(?:\+(\d+))?"\]', pgn)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else None


def extras(pgn, color, moves, start):
    """Everything this module adds to one reviewed game: per move (brilliant, clock, seconds spent, phase) and for the
    game (peak and low chance, thrown or comeback, turning point, brilliant moves, phase accuracies, clock summary)."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    side = chess.WHITE if color == "white" else chess.BLACK
    clock = control(pgn)
    board, per, last = game.board(), [], {chess.WHITE: None, chess.BLACK: None}
    chances = [start] + [m["white"] for m in moves]
    for i, node in enumerate(game.mainline()):
        if i >= len(moves):
            break
        move, mover = node.move, board.turn
        before, after = (chances[i], chances[i + 1]) if mover == chess.WHITE else (100 - chances[i], 100 - chances[i + 1])
        given = sacrifice(board, move)
        # brilliant: a real sacrifice (2+ pawns of material left to be taken) that Stockfish rates as the best move or
        # all but, played when the game wasn't already won anyway, and that leaves the mover no worse than level
        brilliant = (given >= 2 and moves[i]["grade"] in ("best", "excellent") and before <= 90 and after >= 45)
        left = node.clock()
        spent = None
        if clock and left is not None:
            previous = last[mover] if last[mover] is not None else clock[0]
            spent = max(0.0, round(previous - left + (clock[1] if last[mover] is not None else 0), 1))
            last[mover] = left
        # hung: a blunder after which the opponent can simply take material (a static exchange count says so)
        hung = moves[i]["grade"] == "blunder" and threat(_after(board, move), mover) > 0
        per.append({"brilliant": brilliant, "clock": left, "spent": spent, "phase": phase(board),
                    "accuracy": round(move_accuracy(before, after), 1), "hung": hung})
        board.push(move)

    mine = [i for i in range(len(per)) if (i % 2 == 0) == (side == chess.WHITE)]
    mine_chances = [c if side == chess.WHITE else 100 - c for c in chances]
    peak, low = max(mine_chances), min(mine_chances)
    swings = [(abs(mine_chances[i + 1] - mine_chances[i]), i) for i in range(len(per))]
    turning = max(swings)[1] if swings and max(swings)[0] >= 15 else None
    phases = {}
    for name in ("opening", "middlegame", "endgame"):
        scores = [per[i]["accuracy"] for i in mine if per[i]["phase"] == name]
        phases[name] = round(sum(scores) / len(scores), 1) if len(scores) >= 3 else None
    blunders = [i for i in mine if moves[i]["grade"] == "blunder"]
    theirs = [i for i in range(len(per)) if i not in set(mine)]

    def side_stats(plies):
        """The same counts for either player, so the student can be compared with their opponents in the same games."""
        timed = [i for i in plies if per[i]["spent"] is not None]
        fast = [i for i in timed if per[i]["spent"] < RUSHED]
        return {
            "moves": len(plies), "blunders": sum(1 for i in plies if moves[i]["grade"] == "blunder"),
            "hung": sum(1 for i in plies if per[i]["hung"]),
            "brilliant": sum(per[i]["brilliant"] for i in plies),
            "fast_moves": len(fast), "fast_blunders": sum(1 for i in fast if moves[i]["grade"] == "blunder"),
            "slow_moves": len(timed) - len(fast),
            "slow_blunders": sum(1 for i in timed if i not in set(fast) and moves[i]["grade"] == "blunder"),
            "phases": {name: [round(sum(xs), 1), len(xs)] for name in ("opening", "middlegame", "endgame")
                       for xs in [[per[i]["accuracy"] for i in plies if per[i]["phase"] == name]]},  # sum and count
        }
    return {
        "moves": per,
        "game": {
            "peak": round(peak, 1), "low": round(low, 1), "turning": turning,
            "brilliant": sum(per[i]["brilliant"] for i in mine),
            "brilliant_plies": [i for i in mine if per[i]["brilliant"]],
            "phases": phases,
            "clocked": bool(clock) and any(p["clock"] is not None for p in per),
            "time_left": next((per[i]["clock"] for i in reversed(mine) if per[i]["clock"] is not None), None),
            "lowest_clock": min((per[i]["clock"] for i in mine if per[i]["clock"] is not None), default=None),
            "blunders": len(blunders),
            "blunders_low_time": sum(1 for i in blunders if per[i]["clock"] is not None and per[i]["clock"] < LOW_TIME),
            "blunders_rushed": sum(1 for i in blunders if per[i]["spent"] is not None and per[i]["spent"] < RUSHED),
            "average_spent": round(sum(s for i in mine if (s := per[i]["spent"]) is not None) /
                                   max(1, sum(1 for i in mine if per[i]["spent"] is not None)), 1),
            "me": side_stats(mine), "them": side_stats(theirs),
        },
    }


def outcome(row, g):
    """thrown (was winning, didn't win), comeback (was lost, won) or None."""
    if row["result"] != "win" and g["peak"] >= THROWN:
        return "thrown"
    if row["result"] == "win" and g["low"] <= COMEBACK:
        return "comeback"
    return None
