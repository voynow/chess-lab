"""Chess Coach's API, served by server.py under /api/coach."""
import hashlib
from datetime import datetime
import io
import json
import re
import sqlite3
import threading

import chess
import chess.engine
import chess.pgn
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import analysis, chesscom, db, review, tutor
from .engine import ROOT, background_lines, open_engine, quick_engine

router = APIRouter(prefix="/api/coach")
engine_lock = threading.Lock()  # one Stockfish search at a time keeps the laptop responsive


def startup():
    db.init()


def shutdown():
    pass


def fail(e):
    status = 404 if isinstance(e, LookupError) else 422 if isinstance(e, ValueError) else 502
    raise HTTPException(status, str(e)) from None


@router.get("/players/{username}/games")
def games(username: str, saved: bool = False):
    """The player's recent games, fetched fresh from chess.com and merged with what's been reviewed.

    With `saved`, only the games already stored, without asking chess.com: instant, and there when chess.com isn't.
    """
    fresh = []
    if not saved:
        try:
            fresh = chesscom.recent_games(username)
        except Exception as e:
            fail(e)
    with db.connect() as con:
        for g in fresh:
            con.execute("INSERT OR IGNORE INTO games (id, username, color, opponent, rating, opponent_rating, result,"
                        " time_class, played, pgn) VALUES (:id, :username, :color, :opponent, :rating, :opponent_rating,"
                        " :result, :time_class, :played, :pgn)", g)
        rows = con.execute(
            "SELECT g.id, g.color, g.opponent, g.rating, g.opponent_rating, g.result, g.time_class, g.played, g.analysed,"
            " g.pgn, COUNT(m.id) AS moments, SUM(m.status != 'open') AS done FROM games g"
            " LEFT JOIN moments m ON m.game_id = g.id WHERE g.username = ? GROUP BY g.id ORDER BY g.played DESC",
            (username.strip().lower(),))
        return [{k: v for k, v in r.items() if k != "pgn"} | chesscom.describe(r["pgn"]) for r in map(dict, rows)]


@router.get("/players/{username}/reviews")
def reviews(username: str):
    """Every game with its accuracy and how it ranks against the player's other games (reviewed by coach/review.py)."""
    with db.connect() as con:
        return review.listing(con, username)


@router.get("/reviews")
def game_review(id: str):
    """One game's full review: accuracies, grade tally, every move graded, and its rank. Reviewed now if it wasn't yet."""
    with db.connect() as con:
        row = con.execute("SELECT * FROM games WHERE id = ?", (id,)).fetchone()
        done = con.execute("SELECT moves FROM reviews WHERE game_id = ? AND version = ?", (id, review.VERSION)).fetchone()
    if not row:
        raise HTTPException(404, "That game isn't in your saved games.")
    if not done:
        with open_engine() as engine:
            engine.configure({"Threads": 1, "Hash": 32})
            r = review.review(engine, row["pgn"], row["color"])
        with db.connect() as con:
            review.save(con, id, r)
    with db.connect() as con:
        entry = next(g for g in review.listing(con, row["username"]) if g["id"] == id)
        r = con.execute("SELECT start, moves, extras, verdict FROM reviews WHERE game_id = ?", (id,)).fetchone()
    plies = json.loads(r["moves"])
    for m, more in zip(plies, json.loads(r["extras"])["moves"]):  # listing() just made sure extras are there
        m |= {k: more[k] for k in ("brilliant", "clock", "spent", "phase", "hung")}
    return entry | {"start": r["start"], "plies": plies, "verdict": r["verdict"]}


@router.post("/reviews/verdict")
def game_verdict(id: str):
    """The coach's two-sentence take on a reviewed game: asked once, then kept."""
    full = game_review(id)
    if full.get("verdict"):
        return {"verdict": full["verdict"]}
    with db.connect() as con:
        game = dict(con.execute("SELECT * FROM games WHERE id = ?", (id,)).fetchone())
    try:
        text = tutor.verdict(game, full, full["plies"], full["insights"])
    except Exception as e:
        fail(e)
    with db.connect() as con:
        con.execute("UPDATE reviews SET verdict = ? WHERE game_id = ?", (text, id))
    return {"verdict": text}


@router.get("/games")
def game(id: str):
    """One game's lesson. The first visit finds the moments, which takes Stockfish a few seconds."""
    with db.connect() as con:
        row = con.execute("SELECT * FROM games WHERE id = ?", (id,)).fetchone()
    if not row:
        raise HTTPException(404, "Open this game from the player's list first.")
    if not row["analysed"]:
        with engine_lock, open_engine() as engine:
            found = analysis.moments(engine, row["pgn"], row["color"])
        with db.connect() as con:
            for m in found:
                con.execute("INSERT OR IGNORE INTO moments (game_id, ply, fen, history, last_move, played, played_uci,"
                            " before, after, best, best_uci, best_chance, facts) VALUES (:game_id, :ply, :fen, :history,"
                            " :last_move, :played, :played_uci, :before, :after, :best, :best_uci, :best_chance, :facts)",
                            m | {"game_id": id})
                con.execute("UPDATE moments SET in_lesson = 1 WHERE game_id = ? AND ply = ?", (id, m["ply"]))  # was a puzzle
            con.execute("UPDATE games SET analysed = 1 WHERE id = ?", (id,))
    return lesson(id)


def lesson(id):
    """A game and its moments, as the page sees them: its lesson moments, and any practice puzzles from it (in_lesson 0)."""
    with db.connect() as con:
        g = dict(con.execute("SELECT * FROM games WHERE id = ?", (id,)).fetchone())
        moments = [public(con, m) for m in con.execute("SELECT * FROM moments WHERE game_id = ? ORDER BY ply", (id,))]
    g.pop("pgn")
    return g | {"moments": moments}


def public(con, row):
    """One moment for the page: its conversation, and never the answer before the student has it."""
    m = dict(row)
    secret = m["status"] == "open"
    m["messages"] = [dict(r) for r in con.execute("SELECT role, text, move, verdict, work FROM messages"
                                                  " WHERE moment_id = ? ORDER BY id", (m["id"],))]
    for message in m["messages"]:  # the lines the coach checked contain the answer: shown only once it's out
        message["work"] = json.loads(message["work"]) if message["work"] and not secret else []
    m.pop("facts")
    m["before"], m["after"] = round(m["before"]), round(m["after"])
    if secret:  # the page never learns the answer before the student does
        for key in ("best", "best_uci", "best_chance"):
            m.pop(key)
        if m.get("puzzle_kind") == "good":  # here the answer is the student's own game move
            m.pop("played")
            m.pop("played_uci")
    else:
        m["next"], m["more"] = continuation(con, m)
    return m


def complete(con, moment_id, result, answer=None):
    """Mark a moment solved or revealed, and add it to the lasting record (once: not again if it's already done)."""
    if con.execute("UPDATE moments SET status = ? WHERE id = ? AND status = 'open'", (result, moment_id)).rowcount:
        con.execute("INSERT INTO completions (game_id, ply, result, answer, tries) SELECT game_id, ply, ?, ?,"
                    " (SELECT COUNT(*) FROM messages WHERE moment_id = moments.id AND move IS NOT NULL) FROM moments WHERE id = ?",
                    (result, answer, moment_id))


def continuation(con, m):
    """What happened next in the game after this moment's move, as SAN moves, up to the game's next puzzle still to be done
    (so it never gives one away), and whether the game goes on past that."""
    game = con.execute("SELECT pgn FROM games WHERE id = ?", (m["game_id"],)).fetchone()
    if not game:
        return [], False
    status = {r["ply"]: r for r in con.execute("SELECT ply, status, in_lesson FROM moments WHERE game_id = ?", (m["game_id"],))}
    ahead = {ply for ply, r in status.items() if r["in_lesson"] and m.get("in_lesson")}
    try:  # the game's puzzles that are really in the feed
        ahead |= {p["ply"] for p in repeats_dropped([dict(r) for r in con.execute(
            "SELECT game_id, ply, best_uci FROM puzzles WHERE game_id = ? AND (kind != 'good' OR source IS NOT NULL)",
            (m["game_id"],))])}
    except sqlite3.OperationalError:  # no puzzles table yet
        pass
    finished = {r["ply"] for r in con.execute("SELECT ply FROM completions WHERE game_id = ?", (m["game_id"],))}
    finished |= {ply for ply, r in status.items() if r["status"] != "open"}
    stop = min((ply for ply in ahead - finished if ply > m["ply"]), default=None)
    board, sans = chess.Board(), []
    for move in chess.pgn.read_game(io.StringIO(game["pgn"])).mainline_moves():
        sans.append(board.san(move))
        board.push(move)
    return sans[m["ply"] + 1:stop], stop is not None and stop < len(sans)


evals = {}  # fen -> Stockfish's quick view, kept while the server runs


@router.get("/eval")
def evaluate(fen: str):
    """Stockfish's quick view of any position, for the evaluation bar and for playing lines through:
    the score from White's side (pawns, or mate in N) and its best move. One thread, at most a second."""
    if fen in evals:
        return evals[fen]
    try:
        board = chess.Board(fen)
    except ValueError:
        raise HTTPException(422, "That isn't a chess position.") from None
    if board.is_game_over():
        mated = board.is_checkmate()
        result = {"pawns": None if mated else 0.0, "mate": (0 if mated else None), "winner": board.result(claim_draw=True),
                  "best": None, "best_uci": None}
    else:
        with quick_engine() as engine:
            info = engine.analyse(board, chess.engine.Limit(depth=16, time=0.5))
        score, best = info["score"].white(), info["pv"][0]
        result = {"pawns": None if score.is_mate() else score.score() / 100, "mate": score.mate(), "winner": None,
                  "best": board.san(best), "best_uci": best.uci()}
    if len(evals) > 20_000:
        evals.clear()
    evals[fen] = result
    return result


lines_seen = {}  # fen -> Stockfish's top lines, kept while the server runs


@router.get("/lines")
def top_lines(fen: str):
    """Stockfish's three best lines from a position (shown once a puzzle is done): score from White's side, and moves."""
    if fen in lines_seen:
        return lines_seen[fen]
    board = position(fen)
    if board.is_game_over():
        return []
    with quick_engine() as engine:
        infos = engine.analyse(board, chess.engine.Limit(depth=18, time=1.5), multipv=3)
    lines_seen[fen] = [shown_line(info) for info in infos]
    return lines_seen[fen]


more_lines_seen = {}  # fen -> the lines after the best three


@router.get("/lines/more")
def more_lines(fen: str):
    """The next five lines after the best three. The page asks for them in the background once the three are up, on a
    Stockfish of their own; asking about another position drops this one (409)."""
    if fen in more_lines_seen:
        return more_lines_seen[fen]
    board = position(fen)
    first = {chess.Move.from_uci(line["moves"][0]) for line in top_lines(fen) if line["moves"]}
    infos = background_lines(board, first, 5, chess.engine.Limit(depth=18, time=2.5))
    if infos is None:
        raise HTTPException(409, "Another position was asked about since.")
    more_lines_seen[fen] = [shown_line(info) for info in infos if info.get("pv")]
    return more_lines_seen[fen]


def position(fen):
    try:
        return chess.Board(fen)
    except ValueError:
        raise HTTPException(422, "That isn't a chess position.") from None


def shown_line(info):
    score = info["score"].white()
    return {"pawns": None if score.is_mate() else score.score() / 100, "mate": score.mate(),
            "moves": [m.uci() for m in info.get("pv", [])[:10]]}


@router.get("/players/{username}/practice")
def practice(username: str):
    """Puzzles from the player's games (found by coach/puzzles.py): positions they were winning and let slip.

    Each is played as a lesson moment, so opening one for the first time makes one (not part of the game's lesson).
    """
    username = username.strip().lower()
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        found = [dict(r) for r in con.execute(
            "SELECT p.*, g.opponent, g.opponent_rating, g.played AS game_played, g.result, g.time_class, g.color"
            " FROM puzzles p JOIN games g ON g.id = p.game_id WHERE g.username = ?"
            " AND (p.kind != 'good' OR p.source IS NOT NULL)"  # good moves picked the first way were mostly forced: hidden
            " ORDER BY p.featured DESC, p.score DESC, g.played DESC, p.ply", (username,))]  # featured first, best first
        done = {(r["game_id"], r["ply"]): {"at": r["at"], "result": r["result"], "times": r["times"]} for r in con.execute(
            "SELECT game_id, ply, result, MAX(at) AS at, COUNT(*) AS times FROM completions GROUP BY game_id, ply")}
        puzzles = []
        for p in repeats_dropped(found):
            row = con.execute("SELECT * FROM moments WHERE game_id = ? AND ply = ?", (p["game_id"], p["ply"])).fetchone()
            if not row:
                con.execute("INSERT INTO moments (game_id, ply, fen, history, last_move, played, played_uci, before, after,"
                            " best, best_uci, best_chance, facts, in_lesson, puzzle_kind) VALUES (:game_id, :ply, :fen,"
                            " :history, :last_move, :played, :played_uci, :before, :after, :best, :best_uci, :best_chance,"
                            " :facts, 0, :kind)", p)
                row = con.execute("SELECT * FROM moments WHERE game_id = ? AND ply = ?", (p["game_id"], p["ply"])).fetchone()
            elif not row["in_lesson"] and (row["puzzle_kind"] != p["kind"] or row["best_uci"] != p["best_uci"]):
                # the puzzle was found again differently (say, by a newer way of picking): the moment follows it
                con.execute("UPDATE moments SET puzzle_kind = :kind, played = :played, played_uci = :played_uci, before = :before,"
                            " after = :after, best = :best, best_uci = :best_uci, best_chance = :best_chance, facts = :facts"
                            " WHERE id = :id", p | {"id": row["id"]})
                row = con.execute("SELECT * FROM moments WHERE id = ?", (row["id"],)).fetchone()
            game = {k: p[k] for k in ("game_id", "opponent", "opponent_rating", "result", "time_class", "color")}
            puzzles.append({"id": p["id"], "kind": p["kind"], "game": game | {"played": p["game_played"]}, "moment": public(con, row),
                            "done": done.get((p["game_id"], p["ply"]))})
        puzzles = order(username, puzzles)
        scanned = con.execute("SELECT COUNT(*) FROM practice_scans s JOIN games g ON g.id = s.game_id WHERE g.username = ?",
                              (username,)).fetchone()[0]
        total = con.execute("SELECT COUNT(*) FROM games WHERE username = ?", (username,)).fetchone()[0]
    return {"puzzles": puzzles, "scanned": scanned, "games": total}


REPEAT = 4  # plies: a puzzle whose answer is the same move as one at most two moves earlier in the game is left out


def repeats_dropped(found):
    """Leave out a puzzle whose answer repeats the one just before it in the same game (the student missed the same move
    again a move or two later): it's the same lesson twice."""
    seen, kept = {}, []
    for p in sorted(found, key=lambda p: (p["game_id"], p["ply"])):
        before = seen.get(p["game_id"])
        seen[p["game_id"]] = (p["ply"], p["best_uci"])
        if not (before and before[1] == p["best_uci"] and p["ply"] - before[0] <= REPEAT):
            kept.append(p)
    return kept


RECENT = 90  # days: a game this much older than the newest one counts half as much toward coming up early


def order(username, puzzles):
    """The feed's order: puzzles not done yet first, then the done pile, latest first. Games come in a shuffled order that leans toward
    recent games (fixed per player, so a refresh doesn't reshuffle, and new games slot in without moving the rest), and a
    game's puzzles in game order: solving a late moment first would give away what happens earlier."""
    newest = max((datetime.fromisoformat(p["game"]["played"].replace("Z", "+00:00")) for p in puzzles), default=None)

    def shuffled(p):
        # a weighted shuffle: each game draws a fixed random number, and recent games' draws count up to 3 times as much
        draw = int(hashlib.sha256(f"{username}:{p['game']['game_id']}".encode()).hexdigest()[:12], 16) / 16 ** 12
        age = (newest - datetime.fromisoformat(p["game"]["played"].replace("Z", "+00:00"))).days
        return -(draw ** (1 / (1 + 2 * 0.5 ** (age / RECENT)))), p["game"]["game_id"], p["moment"]["ply"]
    return (sorted((p for p in puzzles if not p["done"]), key=shuffled)
            + sorted((p for p in puzzles if p["done"]), key=lambda p: p["done"]["at"], reverse=True))


@router.get("/games/highlights")
def good_moves(id: str):
    """The student's best quiet moves in one game. The first visit finds them, which takes Stockfish a few seconds."""
    with db.connect() as con:
        row = con.execute("SELECT * FROM games WHERE id = ?", (id,)).fetchone()
    if not row:
        raise HTTPException(404, "Open this game from the player's list first.")
    if not row["highlighted"]:
        with engine_lock, open_engine() as engine:
            found = analysis.highlights(engine, row["pgn"], row["color"])
        with db.connect() as con:
            for h in found:
                con.execute("INSERT OR IGNORE INTO highlights (game_id, ply, fen, history, last_move, played, played_uci, kind,"
                            " threat, threat_uci, alternative, alternative_uci, facts) VALUES (:game_id, :ply, :fen, :history,"
                            " :last_move, :played, :played_uci, :kind, :threat, :threat_uci, :alternative, :alternative_uci,"
                            " :facts)", h | {"game_id": id})
            con.execute("UPDATE games SET highlighted = 1 WHERE id = ?", (id,))
    with db.connect() as con:
        return [{k: v for k, v in dict(r).items() if k != "facts"}
                for r in con.execute("SELECT * FROM highlights WHERE game_id = ? ORDER BY ply", (id,))]


@router.post("/highlights/{highlight_id}/explain")
def explain(highlight_id: int):
    """The coach's why for one good move, streamed as JSON lines ("text", then "done"); written once, then kept."""
    with db.connect() as con:
        h = con.execute("SELECT * FROM highlights WHERE id = ?", (highlight_id,)).fetchone()
        if not h:
            raise HTTPException(404, "No such move.")
        game = con.execute("SELECT * FROM games WHERE id = ?", (h["game_id"],)).fetchone()
    h, game = dict(h), dict(game)

    def events():
        if h["explanation"]:
            yield {"type": "text", "text": h["explanation"]}
        else:
            text, shown = "", ""
            try:
                for what, value in tutor.ask_stream(tutor.praise_prompt(game, h)):
                    if what == "turn":
                        if shown:
                            yield {"type": "reset", "text": ""}
                        text = shown = ""
                    elif what == "tool":
                        yield {"type": "status", "text": "Checking a line on the board…"}
                    elif what == "text":
                        text += value
                        yield {"type": "text", "text": value}
                        shown = text
                    elif what == "result":
                        if value != shown:
                            yield {"type": "replace", "text": value}
                        text = value
            except Exception as e:
                yield {"type": "error", "message": str(e) or type(e).__name__}
                return
            with db.connect() as con:
                con.execute("UPDATE highlights SET explanation = ? WHERE id = ?", (text, highlight_id))
            h["explanation"] = text
        yield {"type": "done", "highlight": {k: v for k, v in h.items() if k != "facts"}}

    return StreamingResponse((json.dumps(e) + "\n" for e in events()), media_type="application/x-ndjson")


class Attempt(BaseModel):
    move: str = Field(pattern=r"^[a-h][1-8][a-h][1-8][qrbn]?$")
    reason: str = Field("", max_length=1000)


class Question(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    context: dict | None = None  # what the student's board shows: fen, view, game_move, from, explored, eval


def load(moment_id):
    with db.connect() as con:
        m = con.execute("SELECT * FROM moments WHERE id = ?", (moment_id,)).fetchone()
        if not m:
            raise HTTPException(404, "No such moment.")
        g = con.execute("SELECT * FROM games WHERE id = ?", (m["game_id"],)).fetchone()
        messages = [dict(r) for r in con.execute("SELECT role, text, move, verdict FROM messages WHERE moment_id = ? ORDER BY id",
                                                 (moment_id,))]
    return dict(g), dict(m), messages


def hint_level(messages):
    """Hints get stronger with every try: 1, 2, then 3."""
    return min(3, 1 + sum(m["role"] == "student" for m in messages))


def respond(moment_id, student, kind, status=None, move=None, verdict=None, stream=False, board=None, **details):
    """Ask the coach for its next message, then save both sides of the exchange.

    With `stream`, the answer is a stream of JSON lines: the student's message (with the verdict on a move) at once,
    then the coach's reply as it's written ("text", "status", "reset", "replace"), then "done" with the whole lesson.
    """
    game, moment, messages = load(moment_id)

    def events():
        yield {"type": "student", "text": student, "move": move, "verdict": verdict}
        try:
            for what, value in tutor.reply_stream(game, moment, messages + [{"role": "student", "text": student}], kind,
                                                  board=board, hint=hint_level(messages), move=move, **details):
                if what == "final":
                    text, work = value
                elif what == "arrows":
                    yield {"type": "arrows", **value}
                elif what == "walk":
                    yield {"type": "walk", **value}
                else:
                    yield {"type": what, "text": value}
        except Exception as e:
            yield {"type": "error", "message": str(e) or type(e).__name__}
            return
        with db.connect() as con:
            con.execute("INSERT INTO messages (moment_id, role, text, move, verdict) VALUES (?, 'student', ?, ?, ?)",
                        (moment_id, student, move, verdict))
            con.execute("INSERT INTO messages (moment_id, role, text, work) VALUES (?, 'coach', ?, ?)",
                        (moment_id, text, json.dumps(work)))
            if status:
                complete(con, moment_id, status)
        yield {"type": "done", "lesson": lesson(game["id"])}

    if stream:
        return StreamingResponse((json.dumps(e) + "\n" for e in events()), media_type="application/x-ndjson")
    for event in events():
        if event["type"] == "error":
            raise HTTPException(502, event["message"])
        if event["type"] == "done":
            return event["lesson"]


@router.post("/moments/{moment_id}/attempt")
def attempt(moment_id: int, body: Attempt, stream: bool = False):
    _, moment, _ = load(moment_id)
    if moment["status"] != "open":
        raise HTTPException(409, "This moment is already done.")
    try:
        with quick_engine() as engine:
            judged = analysis.judge(engine, moment["fen"], body.move, moment["best_chance"], moment["after"],
                                    moment["best_uci"], moment["played_uci"])
    except ValueError as e:
        fail(e)
    moment["facts"] += "\n\n" + judged["facts"]
    with db.connect() as con:
        con.execute("UPDATE moments SET facts = ? WHERE id = ?", (moment["facts"], moment_id))
    # A move gets Stockfish's verdict at once; the coach only speaks when asked (and then knows every try and its verdict).
    said = f"I'd play {judged['san']}." + (f" {body.reason.strip()}" if body.reason.strip() else "")
    with db.connect() as con:
        con.execute("INSERT INTO messages (moment_id, role, text, move, verdict) VALUES (?, 'student', ?, ?, ?)",
                    (moment_id, said, judged["san"], judged["verdict"]))
        if judged["verdict"] == "best":
            complete(con, moment_id, "solved", judged["san"])
    result = lesson(moment["game_id"])
    if not stream:
        return result
    events = [{"type": "student", "text": said, "move": judged["san"], "verdict": judged["verdict"]}, {"type": "done", "lesson": result}]
    return StreamingResponse((json.dumps(e) + "\n" for e in events), media_type="application/x-ndjson")


@router.post("/moments/{moment_id}/hint")
def hint(moment_id: int, stream: bool = False):
    return respond(moment_id, "Can I have a hint?", "hint", stream=stream)


# Asking to see the answer, in the chat: "show me", "I give up", "what's the best move?"
GIVE_UP = re.compile(r"^\W*(?:ok(?:ay)?\W+)?(?:just\W+)?show me\W*$|show me the (?:answer|move|solution)|\bgive up\b|"
                     r"tell me the (?:answer|move)|\bjust tell me\b|what(?:'s|’s| is| was) the (?:answer|best move|right move)",
                     re.I)


@router.post("/moments/{moment_id}/ask")
def question(moment_id: int, body: Question, stream: bool = False):
    """Everything the student types. A hint request is just a question; asking for the answer reveals it after two tries."""
    text = body.text.strip()
    _, moment, _ = load(moment_id)
    if moment["status"] == "open" and GIVE_UP.search(text):
        with db.connect() as con:
            tries = con.execute("SELECT COUNT(*) FROM messages WHERE moment_id = ? AND role = 'student' AND move IS NOT NULL",
                                (moment_id,)).fetchone()[0]
        if tries >= 2:
            return respond(moment_id, text, "reveal", "revealed", stream=stream, board=body.context)
        return respond(moment_id, text, "not_yet", text=text, stream=stream, board=body.context)
    return respond(moment_id, text, "question", text=text, stream=stream, board=body.context)


@router.post("/moments/{moment_id}/show")
def show(moment_id: int):
    """Show the answer without the coach (a good-move puzzle's answer is just the student's own move)."""
    with db.connect() as con:
        if not con.execute("SELECT 1 FROM moments WHERE id = ?", (moment_id,)).fetchone():
            raise HTTPException(404, "No such moment.")
        complete(con, moment_id, "revealed")
        return public(con, con.execute("SELECT * FROM moments WHERE id = ?", (moment_id,)).fetchone())


@router.post("/moments/{moment_id}/fresh")
def fresh(moment_id: int):
    """A puzzle starts over each time it's opened: its conversation, the coach's notes from earlier tries, and whether it
    was solved are all cleared, so it never shows the answer."""
    with db.connect() as con:
        row = con.execute("SELECT * FROM moments WHERE id = ?", (moment_id,)).fetchone()
        if not row:
            raise HTTPException(404, "No such moment.")
        con.execute("DELETE FROM messages WHERE moment_id = ?", (moment_id,))
        con.execute("UPDATE moments SET status = 'open' WHERE id = ?", (moment_id,))
        original = con.execute("SELECT facts FROM puzzles WHERE game_id = ? AND ply = ?", (row["game_id"], row["ply"])).fetchone()
        if original and not row["in_lesson"]:
            con.execute("UPDATE moments SET facts = ? WHERE id = ?", (original["facts"], moment_id))
        return public(con, con.execute("SELECT * FROM moments WHERE id = ?", (moment_id,)).fetchone())


@router.post("/moments/{moment_id}/reveal")
def reveal(moment_id: int, stream: bool = False):
    return respond(moment_id, "Show me the answer.", "reveal", "revealed", stream=stream)


@router.post("/games/summary")
def wrap_up(id: str):
    with db.connect() as con:
        game = con.execute("SELECT * FROM games WHERE id = ?", (id,)).fetchone()
        moments = [dict(m) for m in con.execute("SELECT * FROM moments WHERE game_id = ? ORDER BY ply", (id,))]
        for m in moments:
            m["messages"] = [dict(r) for r in con.execute("SELECT role, text FROM messages WHERE moment_id = ? ORDER BY id",
                                                          (m["id"],))]
    if not moments or any(m["status"] == "open" for m in moments):
        raise HTTPException(409, "Finish every moment first.")
    try:
        text = tutor.summary(dict(game), moments)
    except Exception as e:
        fail(e)
    with db.connect() as con:
        con.execute("UPDATE games SET summary = ? WHERE id = ?", (text, id))
    return lesson(id)
