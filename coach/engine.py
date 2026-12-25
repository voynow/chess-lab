"""Stockfish, and the one scale the app uses: the side's chance of winning, 0 to 100."""
import itertools
import math
import threading
from contextlib import contextmanager
from pathlib import Path

import chess
import chess.engine

ROOT = Path(__file__).parent.parent
DEPTH = 18


def open_engine():
    path = ROOT / "bin" / "stockfish"
    if not path.exists():
        raise FileNotFoundError("Stockfish is missing. Run ./setup.sh first.")
    engine = chess.engine.SimpleEngine.popen_uci(str(path))
    engine.configure({"Threads": 2, "Hash": 64})
    return engine


_quick, _quick_lock = None, threading.Lock()


@contextmanager
def quick_engine():
    """One Stockfish kept running for quick checks (judging a move, the evaluation bar, top lines), one check at a time:
    no start-up cost each time. Restarted if it ever dies."""
    global _quick
    with _quick_lock:
        if _quick is None:
            _quick = open_engine()
            _quick.configure({"Threads": 1, "Hash": 64})
        try:
            yield _quick
        except chess.engine.EngineTerminatedError:
            _quick = None
            raise


_spare, _spare_lock, _spare_turn = None, threading.Lock(), itertools.count(1)
_spare_newest = 0


def background_lines(board, skip, count, limit):
    """The best `count` lines that don't start with a move in `skip`, worked out on a second Stockfish so the quick checks
    never wait for it. Only the newest request matters: it stops the one before, which gives None."""
    global _spare, _spare_newest
    mine = _spare_newest = next(_spare_turn)
    rest = [m for m in board.legal_moves if m not in skip]
    if not rest:
        return []
    with _spare_lock:
        if _spare_newest != mine:
            return None
        if _spare is None:
            _spare = open_engine()
            _spare.configure({"Threads": 1, "Hash": 64})
        try:
            with _spare.analysis(board, limit, multipv=min(count, len(rest)), root_moves=rest) as search:
                for _ in search:
                    if _spare_newest != mine:
                        return None
                return search.multipv
        except chess.engine.EngineTerminatedError:
            _spare = None
            raise


def win_chance(score, color):
    """0 to 100 for `color`, from a PovScore. Lichess's formula, so 100 centipawns is roughly 59%."""
    cp = score.pov(color).score(mate_score=10_000)
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def pawns(score):
    """+1.25 or #3 style, from White's side."""
    white = score.white()
    return f"#{white.mate()}" if white.is_mate() else f"{white.score() / 100:+.2f}"


def describe(engine, board, lines=3, depth=DEPTH, only=None):
    """Best lines in plain text, for the coach (`only`: just these moves, scored in one search)."""
    if board.is_game_over():
        return f"The game is over: {board.result(claim_draw=True)}."
    infos = engine.analyse(board, chess.engine.Limit(depth=depth), multipv=lines, root_moves=only)
    side = "White" if board.turn else "Black"
    rows = [f"{i}. {pawns(info['score'])}  {board.variation_san(info['pv'][:8])}" for i, info in enumerate(infos, 1)]
    return f"{side} to move. Scores are in pawns, positive favors White.\n" + "\n".join(rows)
