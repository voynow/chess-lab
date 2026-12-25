"""The coach's tools, as a tiny MCP server over stdin and stdout: Stockfish (analyse), arrows on the board (draw), and
taking over the board to play a line move by move with a note for each (walk).

The coach (Claude) can analyse any position or line. The student never sees this.
"""
import json
import sys

import chess
import chess.engine

from .engine import ROOT, describe

TOOL = {
    "name": "analyse",
    "description": "Ask Stockfish about a chess position. Give a FEN and, optionally, moves to play from it first "
                   "(SAN like Nf3, or UCI like g1f3). Returns the best lines with scores in pawns (positive favors White). "
                   "To weigh candidate moves against each other, list them in `compare`: each gets its own line from one "
                   "search, so the scores are directly comparable. Search deeper (`depth` up to 22) when moves are close.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "fen": {"type": "string", "description": "The starting position"},
            "moves": {"type": "array", "items": {"type": "string"}, "description": "Moves to play first, in order"},
            "lines": {"type": "integer", "minimum": 1, "maximum": 5, "description": "How many best lines (default 3)"},
            "compare": {"type": "array", "items": {"type": "string"}, "description": "Candidate moves to score side by side"},
            "depth": {"type": "integer", "minimum": 10, "maximum": 22, "description": "Search depth (default 18)"},
        },
        "required": ["fen"],
    },
}


DRAW = {
    "name": "draw",
    "description": "Draw arrows on the student's board, on the position they are looking at, to point at something: a threat, "
                   "a weak square, a plan, a piece that can get in. Squares like e4. Never the answer before they have found it.",
    "inputSchema": {
        "type": "object",
        "properties": {"arrows": {"type": "array", "items": {"type": "object", "properties": {
            "from": {"type": "string"}, "to": {"type": "string"}}, "required": ["from", "to"]}}},
        "required": ["arrows"],
    },
}


WALK = {
    "name": "walk",
    "description": "Take over the student's board and play a line for them, one move at a time, with a short note on each "
                   "move explaining why it's played (at most 20 words: what it does, threatens or prepares). Use it when they ask to be shown how something works "
                   "or how the position could transform. Start from the position they are looking at (give its FEN) and "
                   "check the line with analyse first. 2 to 10 moves. Never the answer before they have found it.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "fen": {"type": "string", "description": "The position the line starts from: the one on the student's board"},
            "steps": {"type": "array", "minItems": 1, "maxItems": 12, "items": {"type": "object", "properties": {
                "move": {"type": "string", "description": "The move, SAN like Nf3"},
                "say": {"type": "string", "description": "Why this move is played, at most 20 words"}}, "required": ["move", "say"]}},
        },
        "required": ["fen", "steps"],
    },
}


def walk(fen, steps):
    """The line as (uci, san, note), checking every move is legal; a ValueError names the first that isn't."""
    board, out = chess.Board(fen), []
    for step in steps:
        try:
            move = board.parse_san(step["move"])
        except (ValueError, KeyError):
            raise ValueError(f"{step.get('move')} is not a legal move in {board.fen()}; nothing was played.") from None
        out.append({"uci": move.uci(), "san": board.san(move), "say": str(step.get("say", "")).strip()[:200]})
        board.push(move)
    return out


def analyse(engine, fen, moves=(), lines=3, compare=(), depth=18):
    board = chess.Board(fen)
    for move in moves:
        try:
            board.push_san(move)
        except ValueError:
            try:
                board.push_uci(move)
            except ValueError:
                return f"{move} is not a legal move in {board.fen()}."
    depth = max(10, min(22, int(depth)))
    if compare:
        candidates = []
        for move in compare:
            try:
                candidates.append(board.parse_san(move))
            except ValueError:
                try:
                    candidates.append(board.parse_uci(move))
                except ValueError:
                    return f"{move} is not a legal move in {board.fen()}."
        return describe(engine, board, lines=len(candidates), depth=depth, only=candidates)
    return describe(engine, board, lines=max(1, min(5, int(lines))), depth=depth)


def reply(message, engine):
    method, id = message.get("method"), message.get("id")
    if id is None:  # a notification
        return None
    if method == "initialize":
        result = {"protocolVersion": message["params"].get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "stockfish", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [TOOL, DRAW, WALK]}
    elif method == "tools/call":
        args = message["params"].get("arguments", {})
        if message["params"].get("name") == "draw":  # the page draws them; here they're just acknowledged
            text = "Drawn on the student's board."
        elif message["params"].get("name") == "walk":  # the page plays it; here it's only checked
            try:
                played = walk(args["fen"], args.get("steps", []))
                text = f"Playing {len(played)} moves on the student's board, one at a time with your notes."
            except Exception as e:
                text = f"Could not play that: {e}"
        else:
            try:
                text = analyse(engine, args["fen"], args.get("moves", []), args.get("lines", 3), args.get("compare", []),
                               args.get("depth", 18))
            except Exception as e:
                text = f"Could not analyse that: {e}"
        result = {"content": [{"type": "text", "text": text}]}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": id, "error": {"code": -32601, "message": f"Unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": id, "result": result}


def main():
    with chess.engine.SimpleEngine.popen_uci(str(ROOT / "bin" / "stockfish")) as engine:
        for line in sys.stdin:
            if line.strip():
                answer = reply(json.loads(line), engine)
                if answer:
                    sys.stdout.write(json.dumps(answer) + "\n")
                    sys.stdout.flush()


if __name__ == "__main__":
    main()
