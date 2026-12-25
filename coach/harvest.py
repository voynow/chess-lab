"""Build the puzzle bank: the saved games from the last few weeks, newest first, checked for both mistakes (coach/puzzles.py) and good
moves (coach/finds.py), a few games at a time so recent puzzles arrive first. One Stockfish thread throughout; stop it any
time and run it again, it carries on where it left off.

    uv run python -m coach.harvest <username> [--days 14] [--step 25]
"""
import argparse
from datetime import datetime, timedelta, timezone

from . import db, finds, puzzles


def left(username, since):
    with db.connect() as con:
        return [con.execute(f"SELECT COUNT(*) FROM games WHERE username = ? AND played >= ? AND id NOT IN"
                            f" (SELECT game_id FROM {table})", (username, since)).fetchone()[0]
                for table in ("practice_scans", "find_scans")]


def harvest(username, days=14, step=25):
    puzzles.init()
    finds.init()
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    while any(left(username, since)):
        mistakes, good = left(username, since)
        print(f"left: {mistakes} games for mistakes, {good} for good moves (since {since})", flush=True)
        if mistakes:
            puzzles.scan(username, step, since)
        if good:
            finds.scan(username, step, since=since)
            if left(username, since)[1] == good:
                break  # nothing got judged (Claude unreachable?): stop rather than loop


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Find every puzzle in a player's saved games.")
    parser.add_argument("username")
    parser.add_argument("--days", type=int, default=14, help="how far back to go (default: two weeks)")
    parser.add_argument("--step", type=int, default=25)
    args = parser.parse_args()
    harvest(args.username.strip().lower(), args.days, args.step)
