import json
import subprocess
import sys

import chess
import pytest
from fastapi.testclient import TestClient

from coach import analysis, chesscom, db, tutor
from coach.app import complete
from coach.engine import open_engine
from server import app

# The Blackburne Shilling trap: White grabs on e5 and f7 and gets mated.
HANG = """[White "a"]
[Black "b"]
[Result "0-1"]

1. e4 e5 2. Nf3 Nc6 3. Bc4 Nd4 4. Nxe5 Qg5 5. Nxf7 Qxg2 6. Rf1 Qxe4+ 7. Be2 Nf3# 0-1
"""


def coach_says(*answers, checks=()):
    """A stand-in for the coach model: each call streams the next answer a few characters at a time."""
    answers = iter(answers)

    def ask_stream(prompt):
        text = next(answers)
        text = text(prompt) if callable(text) else text
        yield "turn", None
        for check in checks:
            yield "tool", check
            yield "tool_result", "1. +0.50 1... Qe7"
        for i in range(0, len(text), 3):
            yield "text", text[i:i + 3]
        yield "result", text
    return ask_stream


def archive(games):
    return lambda url: {"archives": ["m1", "m2", "m3"]} if url.endswith("archives") else {"games": games[url]}


def game(url, white, black, end, rules="chess", result=("win", "resigned"), time_class="blitz"):
    return {"url": url, "end_time": end, "rules": rules, "pgn": HANG, "time_class": time_class,
            "white": {"username": white, "rating": 1500, "result": result[0]},
            "black": {"username": black, "rating": 1480, "result": result[1]}}


def test_recent_games_are_shaped_from_the_players_side():
    data = {"m2": [game("u1", "Mee", "x", 10), game("u2", "y", "mee", 30, result=("agreed", "agreed"))],
            "m3": [game("u3", "z", "MEE", 20, result=("win", "checkmated")), game("u4", "mee", "q", 40, rules="chess960"),
                   game("u5", "mee", "b", 50, time_class="bullet")]}  # bullet games are left out
    got = chesscom.recent_games(" Mee ", fetch=archive(data))
    assert [(g["id"], g["color"], g["result"], g["opponent"]) for g in got] == \
        [("u2", "black", "draw", "y"), ("u3", "black", "loss", "z"), ("u1", "white", "win", "x")]
    with pytest.raises(LookupError):
        chesscom.recent_games("no spaces allowed", fetch=archive(data))


def test_the_worst_move_is_found_and_judged():
    with open_engine() as engine:
        found = analysis.moments(engine, HANG, "white")
        worst = max(found, key=lambda m: m["before"] - m["after"])
        assert worst["played"] in ("Nxe5", "Nxf7", "Rf1") and worst["before"] - worst["after"] >= analysis.MISTAKE
        assert analysis.judge(engine, worst["fen"], worst["played_uci"], worst["best_chance"], worst["after"])["verdict"] == "no"
        assert analysis.judge(engine, worst["fen"], worst["best_uci"], worst["best_chance"], worst["after"])["verdict"] == "best"
        with pytest.raises(ValueError):
            analysis.judge(engine, worst["fen"], "a1a8", worst["best_chance"], worst["after"])


def test_the_answer_never_leaks_before_it_is_earned(monkeypatch):
    moment = {"best": "Nxe5+", "best_uci": "f3e5", "status": "open", "facts": "", "history": "", "played": "g4"}
    monkeypatch.setattr(tutor, "ask_stream", coach_says("Try Nxe5!", "Look at the e-file, then Nxe5."))
    text = tutor.reply({"color": "white", "rating": 1500}, moment, [], "hint", hint=1)
    assert "Nxe5" not in text and "a stronger move" in text
    assert not tutor.leaks("The knight on e5 is strong, and Nxe6 fails.", moment)
    monkeypatch.setattr(tutor, "ask_stream", coach_says("Nxe5 was the move."))
    assert tutor.reply({"color": "white", "rating": None}, moment, [], "reveal") == "Nxe5 was the move."


def test_stockfish_tool_speaks_mcp():
    proc = subprocess.Popen([sys.executable, "-m", "coach.engine_mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    def send(message):
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())
    assert send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})["result"]["serverInfo"]
    assert send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"][0]["name"] == "analyse"
    text = send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "analyse", "arguments": {
        "fen": chess.STARTING_FEN, "moves": ["e4", "e7e5"], "lines": 2}}})["result"]["content"][0]["text"]
    assert text.startswith("White to move") and "2." in text
    proc.stdin.close()
    proc.wait()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("COACH_DB", str(tmp_path / "coach.db"))
    monkeypatch.setattr(chesscom, "fetch", archive({"m3": [game("https://chess.com/game/1", "mee", "them", 50, result=("checkmated", "win"))], "m2": []}))
    monkeypatch.setattr(tutor, "ask_stream", coach_says(*[lambda prompt: f"Coach says something about {prompt[-40:]!r}"] * 50,
                                                      checks=[{"fen": "x", "moves": ["Qe7"]}]))
    with TestClient(app) as client:
        yield client


def test_a_lesson_from_list_to_summary(client):
    listed = client.get("/api/coach/players/mee/games").json()
    assert [(g["opponent"], g["analysed"]) for g in listed] == [("them", 0)]
    lesson = client.get("/api/coach/games", params={"id": "https://chess.com/game/1"}).json()
    moment = lesson["moments"][0]
    assert "best" not in moment and "facts" not in moment  # the page can't peek
    assert client.post("/api/coach/games/summary", params={"id": lesson["id"]}).status_code == 409

    with db.connect() as con:
        best = con.execute("SELECT played_uci, best_uci FROM moments WHERE id = ?", (moment["id"],)).fetchone()
    tried = client.post(f"/api/coach/moments/{moment['id']}/attempt", json={"move": best["played_uci"], "reason": "space"}).json()
    after = next(m for m in tried["moments"] if m["id"] == moment["id"])
    assert after["status"] == "open" and [m["verdict"] for m in after["messages"]] == ["no"]  # checked at once; no coach reply
    assert client.post(f"/api/coach/moments/{moment['id']}/attempt", json={"move": "a1a8"}).status_code == 422

    solved = client.post(f"/api/coach/moments/{moment['id']}/attempt", json={"move": best["best_uci"]}).json()
    after = next(m for m in solved["moments"] if m["id"] == moment["id"])
    assert after["status"] == "solved" and after["best_uci"] == best["best_uci"]
    assert client.post(f"/api/coach/moments/{moment['id']}/attempt", json={"move": best["best_uci"]}).status_code == 409

    for m in solved["moments"]:
        if m["status"] == "open":
            client.post(f"/api/coach/moments/{m['id']}/reveal").raise_for_status()
    assert client.post("/api/coach/games/summary", params={"id": lesson["id"]}).json()["summary"].startswith("Coach says")


def test_unknown_players_and_hosts(client, monkeypatch):
    def missing(url):
        raise LookupError("No chess.com player has that username.")
    monkeypatch.setattr(chesscom, "fetch", missing)
    assert client.get("/api/coach/players/nobody_here/games").status_code == 404
    assert client.get("/api/coach/games", params={"id": "nope"}).status_code == 404


def test_saved_games_come_back_without_asking_chess_com(client, monkeypatch):
    client.get("/api/coach/players/mee/games").raise_for_status()  # stores the game

    def down(url):
        raise RuntimeError("chess.com is having trouble (error 525). Try again in a few minutes.")
    monkeypatch.setattr(chesscom, "fetch", down)
    assert client.get("/api/coach/players/mee/games").status_code == 502
    assert [g["opponent"] for g in client.get("/api/coach/players/mee/games", params={"saved": True}).json()] == ["them"]
    assert client.get("/api/coach/players/nobody/games", params={"saved": True}).json() == []


def test_chess_com_is_asked_rarely_politely_and_one_at_a_time(monkeypatch):
    import io
    import threading
    import time
    import urllib.error

    db.init()
    asked, busy = [], threading.Lock()

    def server(status=200, body=b'{"games": []}'):
        def urlopen(request, timeout):
            assert busy.acquire(blocking=False), "two requests at once"
            try:
                asked.append(dict(request.header_items()))
                if status != 200:
                    raise urllib.error.HTTPError(request.full_url, status, "", {}, None)
                response = io.BytesIO(body)
                response.headers = {"ETag": '"v1"', "Last-Modified": "Wed, 16 Dec 2026 10:00:00 GMT"}
                return response
            finally:
                busy.release()
        monkeypatch.setattr(chesscom.urllib.request, "urlopen", server_fn := urlopen)
        return server_fn

    url = "https://api.chess.com/pub/player/mee/games/archives"
    server(body=b'{"archives": []}')
    assert chesscom.fetch(url) == {"archives": []} and len(asked) == 1
    assert "chess-lab" in asked[0]["User-agent"]
    assert chesscom.fetch(url) == {"archives": []} and len(asked) == 1  # fresh: not asked again

    with db.connect() as con:  # ten minutes later, it only asks whether anything changed
        con.execute("UPDATE chesscom_cache SET fetched = fetched - 3600")
    server(status=304)
    assert chesscom.fetch(url) == {"archives": []} and len(asked) == 2
    assert asked[1]["If-none-match"] == '"v1"' and asked[1]["If-modified-since"]

    with db.connect() as con:  # chess.com failing later: the last good answer is used
        con.execute("UPDATE chesscom_cache SET fetched = fetched - 3600")
    server(status=525)
    assert chesscom.fetch(url) == {"archives": []}
    with pytest.raises(RuntimeError):
        chesscom.fetch("https://api.chess.com/pub/player/someone/games/archives")  # nothing saved to fall back on

    november = "https://api.chess.com/pub/player/mee/games/2026/11"
    server()
    chesscom.fetch(november)
    with db.connect() as con:  # read well after November ended: November never changes again
        con.execute("UPDATE chesscom_cache SET fetched = ? WHERE url = ?", (time.time() - 3600, november))
    before = len(asked)
    assert chesscom.fetch(november) == {"games": []} and len(asked) == before
    assert chesscom.month_end(november) == chesscom.datetime(2026, 12, 1, tzinfo=chesscom.timezone.utc).timestamp()
    assert chesscom.month_end("https://api.chess.com/pub/player/mee/games/2026/12") == \
        chesscom.datetime(2027, 1, 1, tzinfo=chesscom.timezone.utc).timestamp()


def test_games_say_how_fast_how_long_and_which_opening():
    pgn = ('[Event "Live Chess"]\n[TimeControl "180+2"]\n[ECOUrl "https://www.chess.com/openings/Queens-Pawn-Opening-'
           'Zukertort-Chigorin-Variation-3.Bf4-Nf6-4.e3"]\n\n1. d4 {[%clk 0:02:58.3]} 1... d5 {[%clk 0:02:57]} 2. Nf3 '
           '{[%clk 0:02:55]} 2... Nc6 3. Bf4 1-0\n')
    assert chesscom.describe(pgn) == {"time_control": "3 | 2", "moves": 3,
                                      "opening": "Queen's Pawn Opening: Zukertort Chigorin Variation"}
    assert [chesscom.control_text(t) for t in ["60", "300", "600", "30", "1/86400"]] == \
        ["1 min", "5 min", "10 min", "30 sec", "1 day"]
    assert chesscom.opening_name("https://www.chess.com/openings/Caro-Kann-Defense") == "Caro-Kann Defense"
    assert chesscom.opening_name("https://www.chess.com/openings/Indian-Game...3.e3-d5") == "Indian Game"
    assert chesscom.opening_name("https://www.chess.com/openings/Undefined") == ""


def test_the_games_list_has_every_game_with_its_details(client):
    listed = client.get("/api/coach/players/mee/games").json()
    assert {"time_control", "moves", "opening"} <= listed[0].keys() and "pgn" not in listed[0]
    assert listed[0]["moves"] == 7


def test_a_streamed_reply_never_shows_the_answer_even_halfway(monkeypatch):
    moment = {"best": "Qe7", "best_uci": "d8e7", "status": "open", "facts": "", "history": "", "played": "g4"}
    monkeypatch.setattr(tutor, "ask_stream", coach_says(
        "Good thinking, but look again: your queen could go to e7 and defend everything.", "What guards your king?"))
    events = list(tutor.reply_stream({"color": "white", "rating": 1500}, moment, [], "hint", hint=1))
    shown = "".join(v for what, v in events if what == "text")
    assert "e7" not in shown and "queen" not in shown.lower()
    assert ("replace", "What guards your king?") in events and events[-1][0] == "final"
    assert tutor.leaks("Bring the Queen over to e7.", moment) and not tutor.leaks("Your queen guards d7.", moment)


def test_lessons_stream_and_keep_the_coachs_work_secret_until_done(client):
    import json as j
    client.get("/api/coach/players/mee/games")
    lesson = client.get("/api/coach/games", params={"id": "https://chess.com/game/1"}).json()
    moment = lesson["moments"][0]
    with db.connect() as con:
        played = con.execute("SELECT played_uci FROM moments WHERE id = ?", (moment["id"],)).fetchone()[0]
    lines = client.post(f"/api/coach/moments/{moment['id']}/attempt", params={"stream": True},
                        json={"move": played}).text.strip().split("\n")
    events = [j.loads(line) for line in lines]
    assert events[0] == {"type": "student", "text": f"I'd play {events[0]['move']}.", "move": events[0]["move"], "verdict": "no"}
    assert [e["type"] for e in events] == ["student", "done"]  # a move: Stockfish's verdict, no coach
    asked = [j.loads(line) for line in client.post(f"/api/coach/moments/{moment['id']}/ask", params={"stream": True},
                                                   json={"text": "Why?"}).text.strip().split("\n")]
    assert "".join(e["text"] for e in asked if e["type"] == "text").startswith("Coach says")
    assert asked[-1]["type"] == "done"
    coach = [m for m in asked[-1]["lesson"]["moments"][0]["messages"] if m["role"] == "coach"]
    assert coach[-1]["work"] == []  # still open: the lines checked stay hidden
    after = client.post(f"/api/coach/moments/{moment['id']}/reveal").json()
    revealed = next(m for m in after["moments"] if m["id"] == moment["id"])
    first_reply = next(m for m in revealed["messages"] if m["role"] == "coach")
    assert first_reply["work"][0]["check"] == {"fen": "x", "moves": ["Qe7"]}


def test_good_moves_are_found_once_and_explained_once(client, monkeypatch):
    import json as j
    client.get("/api/coach/players/mee/games")
    found = [{"ply": 8, "fen": chess.STARTING_FEN, "history": "1. e4", "last_move": None, "played": "Nf3", "played_uci": "g1f3",
              "kind": "prevented", "threat": "Qh4", "threat_uci": "d8h4", "alternative": "a3", "alternative_uci": "a2a3", "facts": "secret"}]
    calls = []
    monkeypatch.setattr(analysis, "highlights", lambda engine, pgn, color: calls.append(1) or found)
    first = client.get("/api/coach/games/highlights", params={"id": "https://chess.com/game/1"}).json()
    again = client.get("/api/coach/games/highlights", params={"id": "https://chess.com/game/1"}).json()
    assert len(calls) == 1 and first == again and first[0]["threat"] == "Qh4" and "facts" not in first[0]
    events = [j.loads(line) for line in client.post(f"/api/coach/highlights/{first[0]['id']}/explain").text.strip().split("\n")]
    assert events[-1]["type"] == "done" and events[-1]["highlight"]["explanation"].startswith("Coach says")
    monkeypatch.setattr(tutor, "ask_stream", lambda prompt: (_ for _ in ()).throw(AssertionError("asked twice")))
    events = [j.loads(line) for line in client.post(f"/api/coach/highlights/{first[0]['id']}/explain").text.strip().split("\n")]
    assert events[0]["text"].startswith("Coach says")  # kept, not asked again
    assert "took away the opponent's plan Qh4" in tutor.praise_prompt({"color": "white", "rating": 900}, dict(found[0], id=1))


def test_practice_puzzles_become_moments_outside_the_lesson(client):
    client.get("/api/coach/players/mee/games")
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                    " best_uci, best_chance, facts, peak, low) VALUES ('https://chess.com/game/1', 6, 'closing', ?, '1. e4 e5 2. Nf3 Nc6"
                    " 3. Bc4', 'f1c4', 'Nd4', 'c6d4', 80, 40, 'Nf6', 'g8f6', 80, 'facts', 90, 10)",
                    ("r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3",))
    got = client.get("/api/coach/players/mee/practice").json()
    puzzle = got["puzzles"][0]["moment"]
    assert puzzle["played"] == "Nd4" and puzzle["in_lesson"] == 0 and "best" not in puzzle and got["games"] == 1
    assert client.get("/api/coach/players/mee/practice").json()["puzzles"][0]["moment"]["id"] == puzzle["id"]  # made once


def test_any_position_can_be_evaluated(client):
    start = client.get("/api/coach/eval", params={"fen": chess.STARTING_FEN}).json()
    assert start["mate"] is None and abs(start["pawns"]) < 1 and start["best_uci"]
    mated = client.get("/api/coach/eval", params={"fen": "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3"}).json()
    assert mated["mate"] == 0 and mated["winner"] == "0-1"
    assert client.get("/api/coach/eval", params={"fen": "not a position"}).status_code == 422


def test_the_coach_sees_the_board_and_can_draw_but_never_the_answer(monkeypatch):
    moment = {"best": "Qe7", "best_uci": "d8e7", "status": "open", "facts": "", "history": "1. e4", "played": "g4", "fen": chess.STARTING_FEN}
    board = {"fen": chess.STARTING_FEN, "view": "explored", "from": "6... g6", "explored": ["7. d4"], "eval": "+1.3"}
    seen = []

    def coach(prompt):
        seen.append(prompt)
        yield "turn", None
        yield "draw", {"arrows": [{"from": "d8", "to": "e7"}, {"from": "c3", "to": "d5"}]}  # the answer, and a hint
        yield "text", "Watch d5."
        yield "result", "Watch d5."
    monkeypatch.setattr(tutor, "ask_stream", coach)
    events = list(tutor.reply_stream({"color": "black", "rating": 900}, moment, [], "question", board=board, text="why?", hint=1))
    assert ("arrows", {"fen": chess.STARTING_FEN, "arrows": ["c3d5"]}) in events  # the answer's arrow never reaches the page
    assert "exploring" in seen[0] and "7. d4" in seen[0] and "+1.3" in seen[0]
    assert tutor.seen({"fen": "not a fen"}, moment) == "the lesson position."


def test_the_tool_server_offers_a_drawing_tool():
    from coach import engine_mcp
    tools = engine_mcp.reply({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, None)["result"]["tools"]
    assert [t["name"] for t in tools] == ["analyse", "draw", "walk"]
    drawn = engine_mcp.reply({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "draw", "arguments": {"arrows": []}}}, None)
    assert "Drawn" in drawn["result"]["content"][0]["text"]


def test_a_good_move_puzzle_hides_the_students_own_move_until_found(client):
    client.get("/api/coach/players/mee/games")
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                    " best_uci, best_chance, facts, peak, low, source) VALUES ('https://chess.com/game/1', 4, 'good', ?, '1. e4 e5',"
                    " 'e7e5', 'Nf3', 'g1f3', 55, 40, 'Nf3', 'g1f3', 55, 'facts', 0, 0, 'find')",
                    ("rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2",))
    moment = client.get("/api/coach/players/mee/practice").json()["puzzles"][0]["moment"]
    assert moment["puzzle_kind"] == "good" and "played" not in moment and "best" not in moment
    shown = client.post(f"/api/coach/moments/{moment['id']}/reveal").json()
    revealed = next(m for m in shown["moments"] if m["id"] == moment["id"])
    assert revealed["played"] == "Nf3" and revealed["best"] == "Nf3"
    assert "trying to find it again" in tutor.situation({"puzzle_kind": "good", "best": "Nf3"})


def test_opening_a_puzzle_again_starts_a_new_chat(client):
    client.get("/api/coach/players/mee/games")
    lesson = client.get("/api/coach/games", params={"id": "https://chess.com/game/1"}).json()
    moment = lesson["moments"][0]
    client.post(f"/api/coach/moments/{moment['id']}/ask", json={"text": "Why?"}).raise_for_status()
    cleared = client.post(f"/api/coach/moments/{moment['id']}/fresh").json()
    assert cleared["messages"] == [] and cleared["status"] == "open"


def test_old_good_move_puzzles_are_hidden_and_finds_show(client):
    client.get("/api/coach/players/mee/games")
    fen = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3"
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        for ply, source in ((6, None), (8, "find")):
            con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                        " best_uci, best_chance, facts, peak, low, source) VALUES ('https://chess.com/game/1', ?, 'good', ?, '1. e4',"
                        " 'f1c4', 'Nf6', 'g8f6', 60, 40, 'Nf6', 'g8f6', 60, 'facts', 0, 0, ?)", (ply, fen, source))
    got = client.get("/api/coach/players/mee/practice").json()["puzzles"]
    assert [p["moment"]["ply"] for p in got] == [8]


def test_finds_drop_obvious_moves_and_ask_claude_about_the_rest(monkeypatch):
    from coach import finds
    recapture = chess.Board("rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2")
    recapture.push_san("exd5"); recapture.push_san("Qxd5"); recapture.push_san("Nc3"); recapture.push_san("Qe5+"); recapture.push_san("Qe2"); recapture.push_san("Qxe2+")
    assert finds.obvious_by_rule(recapture, recapture.parse_san("Bxe2")) == "take-back"
    quiet = {"rule": None, "board": chess.Board(), "best": "e4", "best_tags": ["quiet move"], "best_eval": 0.3,
             "best_line": "1. e4", "others": [{"move": "d4", "tags": ["quiet move"], "eval": 0.2, "line": "1. d4"}]}
    asked = []
    monkeypatch.setattr(finds, "ask", lambda batch: asked.append(batch) or {n: {"id": n, "obvious": False, "why": "quiet"} for n, _ in batch})
    found = finds.judge([dict(quiet), {"rule": "take-back"}, dict(quiet)])
    assert [c["obvious"] for c in found] == [False, True, False] and len(asked) == 1 and [n for n, _ in asked[0]] == [0, 2]


def test_puzzles_come_in_game_order_with_the_done_ones_last(client):
    client.get("/api/coach/players/mee/games")
    fen = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3"
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        for ply in (8, 4, 6):
            con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                        " best_uci, best_chance, facts, peak, low, featured, score) VALUES ('https://chess.com/game/1', ?, 'subtle', ?,"
                        " '1. e4', 'f1c4', 'Nd4', 'c6d4', 60, 40, 'Nf6', ?, 60, 'facts', 0, 0, ?, ?)", (ply, fen, f"g8f{ply}", ply == 8, ply))
    got = client.get("/api/coach/players/mee/practice").json()["puzzles"]
    assert [p["moment"]["ply"] for p in got] == [4, 6, 8]  # game order, whatever was featured or scored
    with db.connect() as con:
        complete(con, con.execute("SELECT id FROM moments WHERE ply = 4").fetchone()[0], "solved")
    got = client.get("/api/coach/players/mee/practice").json()["puzzles"]
    assert [p["moment"]["ply"] for p in got] == [6, 8, 4]


def test_once_done_a_puzzle_shows_what_happened_next_up_to_the_next_puzzle(client):
    client.get("/api/coach/players/mee/games")
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        for ply, played, best in ((5, "Nd4", "Nf6"), (9, "Qxg2", "Qxf7")):
            con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                        " best_uci, best_chance, facts, peak, low) VALUES ('https://chess.com/game/1', ?, 'subtle', ?, '', NULL, ?, '',"
                        " 60, 40, ?, ?, 60, 'facts', 0, 0)", (ply, chess.STARTING_FEN, played, best, best))
    first = client.get("/api/coach/players/mee/practice").json()["puzzles"][0]["moment"]
    assert first["ply"] == 5 and "next" not in first  # nothing ahead is shown while it's open
    with db.connect() as con:
        con.execute("UPDATE moments SET status = 'solved' WHERE id = ?", (first["id"],))
    done = next(p for p in client.get("/api/coach/players/mee/practice").json()["puzzles"] if p["moment"]["ply"] == 5)
    assert done["moment"]["next"] == ["Nxe5", "Qg5", "Nxf7"]  # stops before the next puzzle, 5... Qxg2
    assert done["moment"]["more"] is True


def test_a_puzzle_repeating_the_answer_of_the_one_just_before_is_left_out():
    from coach.app import repeats_dropped
    found = [{"game_id": "g", "ply": ply, "best_uci": best} for ply, best in ((20, "d1d5"), (22, "d1d5"), (24, "d1d5"), (30, "d1d5"), (32, "a2a3"))]
    assert [p["ply"] for p in repeats_dropped(found)] == [20, 30, 32]


def test_more_lines_follow_the_best_three_without_repeating_them(client):
    fen = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R b KQkq - 3 3"
    best = client.get("/api/coach/lines", params={"fen": fen}).json()
    more = client.get("/api/coach/lines/more", params={"fen": fen}).json()
    firsts = [line["moves"][0] for line in best + more]
    assert len(best) == 3 and len(more) == 5 and len(set(firsts)) == 8
    only_two = "7k/8/6K1/8/8/8/8/R7 b - - 0 1"  # one legal move: nothing more to show
    assert client.get("/api/coach/lines/more", params={"fen": only_two}).json() == []


def test_a_newer_request_for_background_lines_stops_the_one_before():
    import threading
    import time

    from coach.engine import background_lines
    got = {}
    slow = threading.Thread(target=lambda: got.update(old=background_lines(chess.Board(), [], 5, chess.engine.Limit(time=20))))
    slow.start()
    time.sleep(0.5)
    started = time.time()
    assert background_lines(chess.Board(), [], 2, chess.engine.Limit(depth=6))
    slow.join(5)
    assert got["old"] is None and time.time() - started < 5


def test_what_happened_next_runs_on_past_puzzles_already_done(client):
    client.get("/api/coach/players/mee/games")
    with db.connect() as con:
        con.executescript(db.PRACTICE)
        db.practice_columns(con)
        for ply, best in ((5, "g8f6"), (9, "g5f6")):
            con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                        " best_uci, best_chance, facts, peak, low) VALUES ('https://chess.com/game/1', ?, 'subtle', ?, '', NULL, 'Nd4', '',"
                        " 60, 40, 'Nf6', ?, 60, 'facts', 0, 0)", (ply, chess.STARTING_FEN, best))
    client.get("/api/coach/players/mee/practice")
    with db.connect() as con:
        for row in con.execute("SELECT id FROM moments").fetchall():
            complete(con, row["id"], "solved")
    first = next(p["moment"] for p in client.get("/api/coach/players/mee/practice").json()["puzzles"] if p["moment"]["ply"] == 5)
    assert first["next"][-1] == "Nf3#" and first["more"] is False  # the later puzzle is done: nothing left to give away


def test_a_completed_puzzle_stays_done_when_started_over(client):
    client.get("/api/coach/players/mee/games")
    with db.connect() as con:
        con.execute("INSERT INTO puzzles (game_id, ply, kind, fen, history, last_move, played, played_uci, before, after, best,"
                    " best_uci, best_chance, facts, peak, low) VALUES ('https://chess.com/game/1', 6, 'closing', ?, '1. e4 e5 2. Nf3 Nc6"
                    " 3. Bc4 Nd4', 'c6d4', 'Nxe5', 'f3e5', 80, 40, 'O-O', 'e1g1', 80, 'facts', 90, 10)",
                    ("r1bqkbnr/pppp1ppp/8/4p3/2BnP3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4",))
    feed = lambda: client.get("/api/coach/players/mee/practice").json()["puzzles"][0]
    assert feed()["done"] is None
    moment = feed()["moment"]["id"]
    client.post(f"/api/coach/moments/{moment}/attempt", json={"move": "f3e5"})
    client.post(f"/api/coach/moments/{moment}/attempt", json={"move": "e1g1"})
    client.post(f"/api/coach/moments/{moment}/fresh")
    again = feed()
    assert again["moment"]["status"] == "open" and "best" not in again["moment"]  # ready to play again...
    assert again["done"]["result"] == "solved" and again["done"]["times"] == 1     # ...and still done
    with db.connect() as con:
        row = con.execute("SELECT * FROM completions").fetchone()
    assert (row["answer"], row["tries"], row["source"]) == ("O-O", 2, "app") and row["at"].startswith("20")


def test_the_coach_can_walk_a_line_on_the_board_but_never_the_answer(monkeypatch):
    from coach import engine_mcp
    start = chess.STARTING_FEN
    ok = engine_mcp.reply({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "walk", "arguments": {
        "fen": start, "steps": [{"move": "e4", "say": "Takes the centre"}, {"move": "e5", "say": "Answers"}]}}}, None)
    assert "Playing 2 moves" in ok["result"]["content"][0]["text"]
    bad = engine_mcp.reply({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "walk", "arguments": {
        "fen": start, "steps": [{"move": "e5", "say": "Not legal for White"}]}}}, None)
    assert "not a legal move" in bad["result"]["content"][0]["text"]

    def coach(walk):
        def run(prompt):
            yield "turn", None
            yield "walk", walk
            yield "text", "Watch this."
            yield "result", "Watch this."
        return run
    line = {"fen": start, "steps": [{"move": "e4", "say": "Takes the centre"}, {"move": "e5", "say": "Black answers"}]}
    moment = {"best": "e4", "best_uci": "e2e4", "status": "open", "facts": "", "history": "", "played": "a3", "fen": start}
    monkeypatch.setattr(tutor, "ask_stream", coach(line))
    events = list(tutor.reply_stream({"color": "white", "rating": 900}, moment, [], "question", text="show me", hint=1))
    assert not any(e[0] == "walk" for e in events)  # it starts with the answer: kept off the board while the puzzle is open
    done = dict(moment, status="solved")
    events = list(tutor.reply_stream({"color": "white", "rating": 900}, done, [], "question", text="show me", hint=1))
    walk = next(v for k, v in events if k == "walk")
    assert [s["uci"] for s in walk["steps"]] == ["e2e4", "e7e5"] and walk["steps"][0]["say"] == "Takes the centre"


def test_review_accuracy_and_grades():
    from coach import review
    assert review.move_accuracy(60, 60) == 100 and review.move_accuracy(60, 70) == 100
    assert review.move_accuracy(80, 20) < 15 < review.move_accuracy(60, 50) < 100
    # nobody gives anything away: both sides perfect
    assert review.accuracies([50, 50, 50, 50, 50]) == (100.0, 100.0)
    # White blunders on its second move (55 -> 20), Black never gives anything away
    white, black = review.accuracies([55, 55, 55, 20, 20, 20])
    assert white < 80 and black == 100.0
    assert review.grade(chess.Move.from_uci("e2e4"), chess.Move.from_uci("e2e4"), 9) == "best"
    assert [review.grade(None, chess.Move.from_uci("e2e4"), x) for x in (1, 4, 8, 15, 30)] == \
        ["excellent", "good", "inaccuracy", "mistake", "blunder"]


def test_insights_find_sacrifices_clocks_and_thrown_games():
    from coach import insights
    # Bxf7+ gives the bishop for a pawn: a real sacrifice. Nxf7 (defended by the bishop, so the king can't take) and a
    # castling give nothing.
    italian = chess.Board("r1bqk1nr/pppp1ppp/2n5/2b1p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4")
    assert insights.sacrifice(italian, chess.Move.from_uci("c4f7")) == 2
    board = chess.Board("r1bqk2r/pppp1ppp/2n2n2/2b1p1N1/2B1P3/8/PPPP1PPP/RNBQK2R w KQkq - 6 5")
    assert insights.sacrifice(board, chess.Move.from_uci("g5f7")) == 0
    assert insights.sacrifice(board, chess.Move.from_uci("e1g1")) == 0
    assert insights.sacrifice(board, chess.Move.from_uci("g5f3")) == 1  # the knight stops guarding e4: a pawn, not a sacrifice
    # a piece already hanging before the move isn't the move's sacrifice
    hanging = chess.Board("rnbqkbnr/ppp2ppp/8/3pp3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 0 3")
    assert insights.sacrifice(hanging, chess.Move.from_uci("b1c3")) == 0
    pgn = ('[TimeControl "600+2"]\n\n1. e4 {[%clk 0:09:58]} 1... e5 {[%clk 0:09:50]} 2. Nf3 {[%clk 0:09:40]} '
           '2... Nc6 {[%clk 0:09:45]} 1-0')
    moves = [{"grade": "best", "white": w} for w in (55, 52, 90, 92)]
    e = insights.extras(pgn, "black", moves, 50)
    assert [m["clock"] for m in e["moves"]] == [598, 590, 580, 585]
    assert [m["spent"] for m in e["moves"]] == [2, 10, 20, 7]   # 598 - 580 + 2, and 590 - 585 + 2
    assert e["game"]["low"] == 8 and e["game"]["peak"] == 50
    assert insights.outcome({"result": "loss"}, {"peak": 90, "low": 5}) == "thrown"
    assert insights.outcome({"result": "win"}, {"peak": 99, "low": 10}) == "comeback"
    assert insights.outcome({"result": "win"}, {"peak": 99, "low": 40}) is None
