import pytest


@pytest.fixture(autouse=True)
def private_databases(tmp_path, monkeypatch):
    """The server starts every app, so no test may touch the real databases in data/."""
    monkeypatch.setenv("COACH_DB", str(tmp_path / "coach.db"))


_analysed = {}


@pytest.fixture(autouse=True)
def analyse_each_game_once(monkeypatch):
    """Finding a game's moments runs Stockfish over every move (seconds). Several tests open the same game, so it's
    worked out once per test run and handed out as fresh copies after that."""
    import copy

    from coach import analysis
    real = analysis.moments

    def once(engine, pgn, color):
        if (pgn, color) not in _analysed:
            _analysed[pgn, color] = real(engine, pgn, color)
        return copy.deepcopy(_analysed[pgn, color])
    monkeypatch.setattr(analysis, "moments", once)
