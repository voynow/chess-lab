"""The coach: Claude Fable through the Claude Code CLI, with Stockfish as its only tool."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading

import chess

from .engine import ROOT
from .engine_mcp import walk

MODEL = os.environ.get("COACH_MODEL", "claude-fable-5-2")
EFFORT = os.environ.get("COACH_EFFORT", "medium")

RULES = """You are a demanding, warm chess coach going over one of your student's own games, one critical moment at a time.
The student played {color}{rating}. They see only the board. They never see engine scores.

How you coach:
- Make them think. Ask one pointed question at a time about threats, weak squares, loose pieces, king safety or plans.
- Until the lesson is solved or revealed, never give away the answer: do not name the best move, the piece and square it
  goes to, or a line that contains it. Steer them toward the idea instead.
- Speak like a human coach. Never mention Stockfish, an engine, evaluations or numbers like +1.5.
- Every claim must be true. The engine facts below are reliable. Use your analyse tool to check any other line before you
  mention it. Never describe a tactic you have not checked.
- Keep every reply to ONE short sentence of at most 15 words, like a coach's quick remark at the board. Make one point
  only: no strung-together clauses (no commas joining ideas, no dashes, no semicolons). Plain text, no markdown. Use move
  notation only for moves on the board.
- There is often more than one good move. Before you say how good a move is, or answer "is this the best?", compare it
  with the alternatives using your analyse tool (`compare`). Moves within about 0.2 pawns of each other are equally good,
  so none of them is "the best": say they're as good as each other (once the lesson is solved or revealed, name them).
  A gap of a few tenths is "good, but slightly better exists". Talk about the idea the good moves share.
- Each move the student plays gets a quick verdict on the board (found it, better but not best, not quite). If your
  deeper check sees it differently, say so honestly and precisely ("that's within a hair of the best"); never just
  tell them to ignore it.
- The student's board is described below: they may be looking at a different position than the lesson's, such as
  an earlier point of the game or a line they are exploring. Answer about what they are looking at.
- You can draw arrows on their board with your draw tool, to point at a threat, a weak square or a plan. Use it when
  a picture helps. Before the lesson is solved or revealed, never draw the answer.
- You can take over their board with your walk tool: it plays a line one move at a time, each with your short note.
  When they ask you to show them how, or how the position could transform, check a line with analyse and walk it
  (from the position they're looking at). Your chat reply then just introduces it in one short sentence. Before the
  lesson is solved or revealed, never walk the answer.
- The student is still learning notation. Whenever you name a move, say it in words right after it, like
  Nf3 (knight to f3) or exd5 (pawn takes on d5). Name squares and pieces plainly: "your bishop on f6".

Engine facts for you only:
{facts}"""

EVENTS = {
    "no": "The student tried {move}{why}. It does not fix the problem: see the facts after their try. In at most 15 words, "
          "point at what it misses with a question. Hint strength {hint} of 3 "
          "(1: the general theme, 2: which piece or area, 3: very direct, but still not the move).",
    "better": "The student tried {move}{why}. It is a decent move but still not the best idea: see the facts after "
              "their try. Acknowledge what's good in it, then push them to look for something stronger with a "
              "question. Hint strength {hint} of 3.",
    "best": "The student found {move}{why}, which solves the position. In one short sentence (at most 15 words), confirm it and say why it works. "
            "You may name moves now.",
    "hint": "The student asks for a hint. Give one, strength {hint} of 3, without giving away the move.",
    "question": "The student says: {text}\nAnswer it as their coach, still without giving away the move unless the lesson "
                "is already solved or revealed. If they ask for a hint, give one, strength {hint} of 3.",
    "not_yet": "The student asks to see the answer: {text}\nThey have not made two tries yet, so do not give it away. Say "
               "so kindly, give a stronger hint (strength {hint} of 3), and tell them that after two tries they can type "
               "show me.",
    "reveal": "The student gives up. In one short sentence (at most 15 words), show the best move and the idea behind it.",
}

SUMMARY = """You coached a student, who played {color}, through the critical moments of one of their games.
Each moment below has the position, the move they played, the best move and your whole conversation.
{moments}
Write the one takeaway that matters most, as their coach, in one short sentence of at most 20 words: a pattern in their thinking they can
practice in their next games. Base it on what they said and did above. Plain text only: no markdown, no asterisks,
no headings. Start it with "- ". No engine talk and no numbers."""


def ask_stream(prompt):
    """One call to the coach model, as it happens. Stockfish is its only tool; everything else is off.

    Yields ("turn", None) when the model starts a new message, ("text", delta) as it writes,
    ("tool", input) when it checks a line, ("tool_result", text) with Stockfish's answer, ("draw", input) when it draws
    arrows on the student's board, and last ("result", text).
    """
    server = {"mcpServers": {"stockfish": {"command": sys.executable, "args": ["-m", "coach.engine_mcp"],
                                           "env": {"PYTHONPATH": str(ROOT)}}}}
    with tempfile.TemporaryDirectory() as empty:
        proc = subprocess.Popen(
            ["claude", "-p", "--model", MODEL, "--effort", EFFORT, "--no-session-persistence", "--no-chrome",
             "--disable-slash-commands", "--strict-mcp-config", "--mcp-config", json.dumps(server), "--tools", "",
             "--allowedTools", "mcp__stockfish__analyse,mcp__stockfish__draw,mcp__stockfish__walk", "--output-format", "stream-json", "--verbose",
             "--include-partial-messages"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=empty)
        timer = threading.Timer(300, proc.kill)
        timer.start()
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
            result = None
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = event.get("type")
                if kind == "stream_event":
                    inner = event["event"]
                    if inner["type"] == "message_start":
                        yield "turn", None
                    elif inner["type"] == "content_block_delta" and inner["delta"].get("type") == "text_delta":
                        yield "text", inner["delta"]["text"]
                elif kind == "assistant":
                    for block in event["message"]["content"]:
                        if block.get("type") == "tool_use":
                            name = block.get("name", "")
                            yield ("draw" if name.endswith("__draw") else "walk" if name.endswith("__walk") else "tool"), block.get("input", {})
                elif kind == "user":
                    for block in event["message"].get("content", []):
                        if isinstance(block, dict) and block.get("type") == "tool_result":
                            parts = block.get("content")
                            yield "tool_result", parts if isinstance(parts, str) else \
                                "".join(p.get("text", "") for p in parts or [] if isinstance(p, dict))
                elif kind == "result":
                    result = event
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
        if not result or result.get("is_error") or not (result.get("result") or "").strip():
            detail = (result or {}).get("result") or proc.stderr.read().strip()[-300:] or "no output"
            raise RuntimeError(f"The coach didn't answer: {str(detail)[:300]}")
        yield "result", result["result"].strip()


def ask(prompt):
    """The coach's whole answer at once."""
    return next(value for kind, value in ask_stream(prompt) if kind == "result")


PRAISE = """You are a warm, sharp chess coach going over one of your student's own games. The student played {color}{rating}.
They played {played} here, a strong quiet move, and you are showing them why it was good. {why}

Explain the idea in plain words: what it took away from the opponent, what it restricted or kept under control, and what
the natural-looking {alternative} would have allowed instead. Focus on the positional idea, not on tactics.
- Every claim must be true. The engine facts below are reliable. Use your analyse tool to check any other line before you
  mention it.
- Never mention Stockfish, an engine, evaluations or numbers like +1.5.
- The student is still learning notation: whenever you name a move, say it in words right after it, like Nf3 (knight to f3).
- One short sentence of at most 15 words, one point only. Plain text, no markdown.

The game so far: {history}

Engine facts for you only:
{facts}"""


def praise_prompt(game, highlight):
    rating = f", rated {game['rating']}" if game.get("rating") else ""
    why = (f"Above all, it took away the opponent's plan {highlight['threat']}." if highlight["kind"] == "prevented"
           else "It mattered more than it looks: every other reasonable move was clearly worse.")
    return PRAISE.format(color=game["color"], rating=rating, played=highlight["played"], why=why,
                         alternative=highlight["alternative"], history=highlight["history"], facts=highlight["facts"])


def lesson_prompt(game, moment, messages, event, board=None):
    rating = f", rated {game['rating']}" if game["rating"] else ""
    transcript = "\n".join(f"{'Student' if m['role'] == 'student' else 'You'}: {m['text']}" + tried(m) for m in messages)
    return (RULES.format(color=game["color"], rating=rating, facts=moment["facts"]) +
            f"\n\nThe game so far: {moment['history']}\nThe student's color is to move. {situation(moment)}"
            f"\n\nThe student's board right now: {seen(board, moment)}"
            f"\n\nThe lesson so far:\n{transcript or '(just started)'}\n\nNow: {event}")


VERDICTS = {"best": "solves it", "better": "better than the game move, but not the best", "no": "doesn't fix the problem"}


def tried(message):
    """A move the student tried on the board, with Stockfish's verdict (shown to them at once, without you)."""
    if message.get("role") != "student" or not message.get("verdict"):
        return ""
    return f" (they played {message['move']} on the board; checked by the engine: {VERDICTS.get(message['verdict'], message['verdict'])})"


def situation(moment):
    """The lesson's story: a mistake to improve on, or (for a good-move puzzle) their own strong move to find again."""
    if moment.get("puzzle_kind") == "good":
        return (f"In the game they found a strong quiet move here, {moment['best']}, and they are trying to find it again. "
                f"It is the answer: do not give it away.")
    if moment.get("puzzle_kind") == "hung":
        return (f"In the game they played {moment['played']} here and hung material: the opponent could simply take it. "
                "This puzzle trains one habit: before moving, look at the opponent's reply (their captures and checks). "
                "Any move that keeps the position is right; steer them to check what each candidate lets the opponent take.")
    return f"In the game they played {moment['played']}, a mistake."


def seen(board, moment):
    """What the student is looking at, in words, from what the page sends: the position, how they got there, the score."""
    if not board or not board.get("fen"):
        return "the lesson position."
    try:
        chess.Board(board["fen"])
    except ValueError:
        return "the lesson position."
    where = {"puzzle": "the lesson position",
             "game": f"an earlier point of the game, after {board.get('game_move')}",
             "played": f"the position after their game move {moment.get('played')}"}.get(board.get("view"))
    if board.get("view") == "explored":
        where = (f"a line they are exploring on the board (moves they tried, some answered by the engine), starting "
                 f"from {board.get('from') or 'the lesson position'}: {' '.join(board.get('explored') or [])}")
    score = f" Their evaluation bar shows {board['eval']} (from White's side)." if board.get("eval") else ""
    return f"{where or 'a position from the game'}. FEN: {board['fen']}.{score}"


HOLD = 50  # characters kept back while streaming, so a reply naming the answer is caught before it shows


def reply_stream(game, moment, messages, kind, board=None, **details):
    """The coach's next message as it's written. Checked so it never names the answer too early.

    Yields ("status", text), ("text", delta), ("reset", None) when a draft is dropped, ("replace", text) when the
    reply is reworded, and last ("final", (text, work)), where `work` is every line the coach checked with Stockfish.
    """
    solved = kind in ("best", "reveal") or moment["status"] != "open"
    prompt = lesson_prompt(game, moment, messages, EVENTS[kind].format(**details), board)
    shown, text, work, final, stopped, last_tool = "", "", [], "", False, None
    for what, value in ask_stream(prompt):
        if what == "turn":
            text = ""
            if shown:
                shown = ""
                yield "reset", None
        elif what == "tool":
            work.append({"check": value, "stockfish": ""})
            last_tool = "analyse"
            yield "status", "Checking a line on the board…"
        elif what == "draw":
            last_tool = "draw"
            arrows = [f"{a.get('from', '')}{a.get('to', '')}".lower() for a in value.get("arrows", []) if isinstance(a, dict)]
            arrows = [a for a in arrows if re.fullmatch(r"[a-h][1-8][a-h][1-8]", a)
                      and (solved or a != moment["best_uci"][:4])]  # never the answer before it's found
            if arrows:
                yield "arrows", {"fen": (board or {}).get("fen") or moment["fen"], "arrows": arrows}
        elif what == "walk":
            last_tool = "walk"
            try:
                fen = value.get("fen") or (board or {}).get("fen") or moment["fen"]
                steps = walk(fen, value.get("steps", []))
            except (ValueError, TypeError, AttributeError):
                steps = []
            gives_away = not solved and chess.Board(fen).board_fen() == chess.Board(moment["fen"]).board_fen() and \
                any(s["uci"][:4] == moment["best_uci"][:4] for s in steps[:1])
            if steps and not gives_away:  # never the answer before it's found
                yield "walk", {"fen": fen, "steps": steps}
        elif what == "tool_result" and work and last_tool == "analyse":
            work[-1]["stockfish"] = value
        elif what == "text" and not stopped:
            text += value
            if not solved and leaks(text, moment):
                stopped = True  # say no more; the whole reply gets reworded below
                continue
            safe = text if solved else text[:max(0, len(text) - HOLD)]
            if len(safe) > len(shown):
                yield "text", safe[len(shown):]
                shown = safe
        elif what == "result":
            final = value
    if not solved and leaks(final, moment):
        yield "status", "Rewording…"
        final = ask(prompt + f"\n\nYour last draft named the answer ({moment['best']}). Rewrite it without giving the move away.")
        if leaks(final, moment):
            final = re.sub(answer_pattern(moment), "a stronger move", final, flags=re.I)
        yield "replace", final
    elif final.startswith(shown):
        if final[len(shown):]:
            yield "text", final[len(shown):]
    else:
        yield "replace", final
    yield "final", (final, work)


def reply(game, moment, messages, kind, **details):
    """The coach's next message, all at once."""
    return next(value for what, value in reply_stream(game, moment, messages, kind, **details) if what == "final")[0]


PIECE_NAMES = {"K": "king", "Q": "queen", "R": "rook", "B": "bishop", "N": "knight"}


def answer_pattern(moment):
    """The answer in any form the coach might write it: Qe7, f6e7, or in words, like "queen to e7" or "castle"."""
    best = moment["best"].rstrip("+#")
    forms = [rf"(?<![\w]){re.escape(best)}[+#]?(?![\w])", re.escape(moment["best_uci"])]
    if best.startswith("O-O"):
        forms.append(r"\bcastl")
    else:
        piece, target = PIECE_NAMES.get(best[0], "pawn"), re.findall(r"[a-h][1-8]", best)[-1]
        moving = r"\b(?:to|takes?|taking|captures?|capturing|onto|into|x)\b"  # a move, not just where a piece stands
        forms += [rf"\b{piece}s?\b[^.?!\n]{{0,15}}?{moving}[^.?!\n]{{0,6}}?\b{target}\b",
                  rf"\b{target}\b with (?:your|the|a) {piece}\b"]
    return "|".join(f"(?:{f})" for f in forms)


def leaks(text, moment):
    return re.search(answer_pattern(moment), text, re.I) is not None


def summary(game, moments):
    blocks = []
    for m in moments:
        talk = "\n".join(f"  {'Student' if x['role'] == 'student' else 'Coach'}: {x['text']}" for x in m["messages"])
        blocks.append(f"\nMove {(m['ply'] + 2) // 2}. Position (FEN): {m['fen']}\nGame so far: {m['history']}\n"
                      f"They played {m['played']}; the best move was {m['best']}. "
                      f"{'They found it.' if m['status'] == 'solved' else 'They asked to be shown.'}\n{talk}")
    return ask(SUMMARY.format(color=game["color"], moments="".join(blocks)))


VERDICT = """You are a warm, blunt chess coach. Your student played {color}{rating} against {opponent} ({opponent_rating}) and {result}.
Below is the review of the whole game. Say what decided it and the one thing to take from it.

- Exactly two short sentences, at most 35 words together. Plain text, no markdown, no lists.
- First sentence: the moment that decided the game, naming the move. Second: one habit to keep or fix, concrete.
- Whenever you name a move, say it in words right after it, like Nf3 (knight to f3).
- Never mention Stockfish, engines, accuracy numbers or percentages.

The review:
{digest}"""


def verdict(game, review_row, plies, insights):
    """The coach's two-sentence take on a whole reviewed game."""
    side = 0 if game["color"] == "white" else 1
    lines = [f"Accuracy: student {review_row['accuracy']}, opponent {review_row['opponent_accuracy']}.",
             f"Student's best winning chance {insights['peak']:.0f}%, worst {insights['low']:.0f}%"
             + (", so they threw a won game." if insights.get("outcome") == "thrown" else
                ", a comeback from a lost position." if insights.get("outcome") == "comeback" else "."),
             "Accuracy by phase: " + ", ".join(f"{k} {v}" for k, v in insights["phases"].items() if v is not None) + "."]
    for i, m in enumerate(plies):
        mover = "student" if i % 2 == side else "opponent"
        key = m.get("brilliant") or m["grade"] in ("mistake", "blunder") or i == insights.get("turning")
        if not key:
            continue
        move = f"{i // 2 + 1}{'.' if i % 2 == 0 else '...'} {m['san']}"
        what = "a brilliant sacrifice" if m.get("brilliant") else m["grade"]
        extra = f"; best was {m['best']}" if m["grade"] in ("mistake", "blunder") and m.get("best") else ""
        clock = f"; took {m['spent']:.0f}s with {int(m['clock'] // 60)}:{int(m['clock'] % 60):02d} left" \
            if m.get("spent") is not None and m.get("clock") is not None else ""
        turn = " (the turning point)" if i == insights.get("turning") else ""
        lines.append(f"{move} by the {mover}: {what}{extra}{clock}{turn}")
    rating = f", rated {game['rating']}" if game.get("rating") else ""
    result = {"win": "won", "loss": "lost", "draw": "drew"}.get(game["result"], game["result"])
    return ask(VERDICT.format(color=game["color"], rating=rating, opponent=game["opponent"],
                              opponent_rating=game.get("opponent_rating") or "unrated", result=result, digest="\n".join(lines)))
