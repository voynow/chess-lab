"""Recent games from chess.com's public API, asked for the way chess.com asks clients to.

- One request at a time, never in parallel (parallel requests are what chess.com rate-limits).
- A User-Agent naming this app, with a contact if CHESSCOM_CONTACT is set.
- Every answer is cached in coach.db. A cached answer is reused for 10 minutes without asking; after that the request
  only asks whether it changed (ETag / Last-Modified, answered by a tiny 304). A month that is over never changes, so
  once it has been read after it ended, it is never asked for again.
- If chess.com fails, the last good answer is used, and a month whose JSON fails comes from its PGN download instead.
"""
import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import db

CONTACT = os.environ.get("CHESSCOM_CONTACT", "").strip()
HEADERS = {"User-Agent": "chess-lab/0.1 (local chess study app" + (f"; contact: {CONTACT}" if CONTACT else "") + ")"}
FRESH = 10 * 60   # seconds a cached answer is reused without asking chess.com
SETTLED = 86_400  # a month counts as final once it was read this long after it ended (chess.com caches up to a day)
RESULTS = {"win": "win", "checkmated": "loss", "resigned": "loss", "timeout": "loss", "abandoned": "loss",
           "lose": "loss", "agreed": "draw", "repetition": "draw", "stalemate": "draw", "insufficient": "draw",
           "50move": "draw", "timevsinsufficient": "draw"}
one_at_a_time = threading.Lock()


def month_end(url):
    """When a monthly archive (…/games/2026/11) stops changing, as unix time. None for any other URL."""
    found = re.search(r"/games/(\d{4})/(\d{2})$", url)
    if not found:
        return None
    year, month = int(found[1]), int(found[2])
    return datetime(year + month // 12, month % 12 + 1, 1, tzinfo=timezone.utc).timestamp()


DEADLINE = 15   # seconds for one whole download: chess.com sometimes trickles data forever
failed = {}     # url -> when it last failed, so a broken endpoint isn't asked again for a while


def read_json(body, complete):
    if not complete:
        raise ValueError("cut off")
    return json.loads(body)


def read_pgn(body, complete):
    """chess.com's PGN download as the same game records its JSON has. A cut-off download keeps its complete games."""
    blocks = re.split(r"\n\s*\n(?=\[Event )", body.strip())
    if not complete:
        blocks = blocks[:-1]  # the last one may be missing moves
    games = []
    for block in blocks:
        tags = dict(re.findall(r'^\[(\w+) "(.*)"\]\s*$', block, re.M))
        if not {"Link", "White", "Black", "Result", "EndDate", "EndTime"} <= tags.keys() or tags["Result"] == "*":
            continue
        white, black = {"1-0": ("win", "lose"), "0-1": ("lose", "win")}.get(tags["Result"], ("agreed", "agreed"))
        elo = lambda key: int(tags[key]) if tags.get(key, "").isdigit() else None
        ended = datetime.strptime(f"{tags['EndDate']} {tags['EndTime']}", "%Y.%m.%d %H:%M:%S").replace(tzinfo=timezone.utc)
        games.append({"url": tags["Link"], "pgn": block, "end_time": int(ended.timestamp()),
                      "rules": tags.get("Variant", "chess").lower(), "time_class": time_class(tags.get("TimeControl", "")),
                      "white": {"username": tags["White"], "rating": elo("WhiteElo"), "result": white},
                      "black": {"username": tags["Black"], "rating": elo("BlackElo"), "result": black}})
    if not games and blocks:
        raise ValueError("no games in that PGN")
    return {"games": games}


def time_class(control):
    """chess.com's classes: by expected length, base + 40 increments. "1/86400" is daily."""
    if "/" in control:
        return "daily"
    base, _, increment = control.partition("+")
    try:
        length = int(base) + 40 * int(increment or 0)
    except ValueError:
        return ""
    return "bullet" if length < 180 else "blitz" if length < 600 else "rapid"


def download(url, headers):
    """Body, ETag, Last-Modified and whether it all arrived, within DEADLINE."""
    start = time.monotonic()
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as response:
        etag, modified = response.headers.get("ETag"), response.headers.get("Last-Modified")
        chunks, complete = [], True
        try:
            while chunk := response.read1(65536):
                chunks.append(chunk)
                if time.monotonic() - start > DEADLINE:
                    complete = False
                    break
        except (http.client.IncompleteRead, ConnectionError, TimeoutError, OSError) as e:
            chunks.append(getattr(e, "partial", b"") or b"")
            complete = False
    return b"".join(chunks).decode("utf-8", "replace"), etag, modified, complete


def fetch(url, read=read_json):
    """chess.com's answer for `url`, read by `read`, asking chess.com as little as possible."""
    with db.connect() as con:
        hit = con.execute("SELECT * FROM chesscom_cache WHERE url = ?", (url,)).fetchone()
    if hit:
        ended = month_end(url)
        if time.time() - hit["fetched"] < FRESH or (hit["complete"] and ended and hit["fetched"] > ended + SETTLED):
            return read(hit["body"], bool(hit["complete"]))
    if time.time() - failed.get(url, 0) < FRESH:
        if hit:
            return read(hit["body"], bool(hit["complete"]))
        raise RuntimeError("chess.com didn't answer just now. Try again in a few minutes.")
    headers = dict(HEADERS)
    if hit and hit["complete"] and hit["etag"]:
        headers["If-None-Match"] = hit["etag"]
    if hit and hit["complete"] and hit["last_modified"]:
        headers["If-Modified-Since"] = hit["last_modified"]
    try:
        with one_at_a_time:
            body, etag, modified, complete = download(url, headers)
        answer = read(body, complete)  # only a usable answer gets cached
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise LookupError("No chess.com player has that username.") from None
        if e.code == 304 and hit:
            body, etag, modified, complete = hit["body"], hit["etag"], hit["last_modified"], True
            answer = read(body, True)
        else:
            failed[url] = time.time()
            if hit:
                return read(hit["body"], bool(hit["complete"]))  # the last good answer will do
            raise RuntimeError(f"chess.com didn't answer (error {e.code}). Try again in a few minutes.") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        failed[url] = time.time()
        if hit:
            return read(hit["body"], bool(hit["complete"]))
        raise RuntimeError("Couldn't reach chess.com. Check your connection, or try again in a few minutes.") from None
    with db.connect() as con:
        con.execute("INSERT OR REPLACE INTO chesscom_cache (url, body, etag, last_modified, fetched, complete)"
                    " VALUES (?,?,?,?,?,?)", (url, body, etag if complete else None, modified if complete else None,
                                              time.time(), int(complete)))
    failed.pop(url, None)
    return answer


def recent_games(username, months=2, fetch=None):
    """The player's standard chess games from the last `months` monthly archives, newest first.

    Each month comes from chess.com's JSON; if that fails, from the same month's PGN download.
    """
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{3,25}", username):
        raise LookupError("A chess.com username has 3 to 25 letters, numbers, - or _.")
    get = fetch or globals()["fetch"]
    archives = get(f"https://api.chess.com/pub/player/{username}/games/archives")["archives"]
    games, problem = [], None
    for url in archives[-months:]:  # one after another, as chess.com asks
        try:
            month = get(url)["games"]
        except RuntimeError:
            try:
                month = get(url + "/pgn", read=read_pgn)["games"]
            except RuntimeError as e:
                problem, month = e, []
        # standard chess only, and no bullet: too fast to learn from, so the app leaves those games out entirely
        games += [g for g in month if g.get("rules") == "chess" and g.get("pgn") and g.get("time_class") != "bullet"]
    if problem and not games:
        raise problem
    return [shape(g, username) for g in sorted(games, key=lambda g: g["end_time"], reverse=True)]


def shape(game, username):
    me, them = ("white", "black") if game["white"]["username"].lower() == username else ("black", "white")
    return {
        "id": game["url"], "username": username, "color": me, "opponent": game[them]["username"],
        "rating": game[me].get("rating"), "opponent_rating": game[them].get("rating"),
        "result": RESULTS.get(game[me]["result"], "draw"), "time_class": game.get("time_class", ""),
        "played": datetime.fromtimestamp(game["end_time"], timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "pgn": game["pgn"],
    }


FIXES = {"Queens": "Queen's", "Kings": "King's", "Bishops": "Bishop's", "Lions": "Lion's", "Caro Kann": "Caro-Kann",
         "Nimzo Indian": "Nimzo-Indian", "Bogo Indian": "Bogo-Indian", "Van t ": "Van 't ", "Grunfeld": "Grünfeld"}
FAMILY = re.compile(r"^(.*?\b(?:Defense|Opening|Gambit|Game|System|Attack))\b\s*(.*)$")


def describe(pgn):
    """What the games list shows about a game: its time control, length in moves, and opening."""
    tags = dict(re.findall(r'^\[(\w+) "(.*)"\]\s*$', pgn, re.M))
    movetext = re.split(r"\n\s*\n", pgn.strip(), maxsplit=1)[-1]  # after the blank line that ends the headers
    moves = re.sub(r"\{[^}]*\}|\([^)]*\)", " ", movetext)  # no clocks, no comments
    numbers = [int(n) for n in re.findall(r"(?<![\w.])(\d+)\.", moves)]
    return {"time_control": control_text(tags.get("TimeControl", "")), "moves": max(numbers, default=0),
            "opening": opening_name(tags.get("ECOUrl", ""))}


def control_text(control):
    """300 -> 5 min, 180+2 -> 3 | 2, 1/86400 -> 1 day."""
    if "/" in control:
        days = int(control.split("/")[1]) // 86400 if control.split("/")[1].isdigit() else 1
        return f"{days} day{'s' if days != 1 else ''}"
    base, _, increment = control.partition("+")
    if not base.isdigit():
        return ""
    minutes = int(base) / 60
    text = f"{minutes:g} min" if minutes >= 1 else f"{int(base)} sec"
    return f"{minutes:g} | {increment}" if increment and increment != "0" else text


def opening_name(url):
    """chess.com's opening link as a name: .../Queens-Pawn-Opening-Zukertort-Variation-2...d5 ->
    Queen's Pawn Opening: Zukertort Variation. Empty when chess.com doesn't know it."""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    words = []
    for word in slug.split("-"):
        if re.match(r"^\d+\.", word):  # the moves start here
            break
        stop = "..." in word
        word = word.split("...")[0]
        if word:
            words.append(word)
        if stop:
            break
    name = " ".join(words)
    if not name or name == "Undefined":
        return ""
    name = re.sub(r"\bwith 1 (\w+)$", r"with 1.\1", name)
    for wrong, right in FIXES.items():
        name = re.sub(rf"\b{re.escape(wrong)}", right, name)
    found = FAMILY.match(name)
    return f"{found[1]}: {found[2]}" if found and found[2] else name
