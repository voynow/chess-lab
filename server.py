"""Chess Lab on one local port: the coach's API under /api/coach, and the built page.

An app is a package whose `app` module has a `router` plus `startup()` and `shutdown()`. List it in APPS.
"""
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from coach import app as coach

APPS = [coach]
ROOT = Path(__file__).parent


@asynccontextmanager
async def lifespan(_):
    for each in APPS:
        each.startup()
    yield
    for each in APPS:
        each.shutdown()


app = FastAPI(title="Chess Lab", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.middleware("http")
async def stay_fresh(request, call_next):
    """Without this, browsers may keep showing an old page after an update."""
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"
    return response


for each in APPS:
    app.include_router(each.router)

PAGE = Path(os.environ.get("CHESSLAB_PAGE", ROOT / "web" / "dist"))  # the sandbox serves its own build
if PAGE.exists():
    app.mount("/assets", StaticFiles(directory=PAGE / "assets"))


@app.get("/{path:path}", include_in_schema=False)
def page(path: str):
    """Every address that isn't the API is the page, like /games/name or /coach/players/name. It reads the path itself."""
    if path == "api" or path.startswith("api/") or not (PAGE / "index.html").exists():
        raise HTTPException(404)
    return FileResponse(PAGE / "index.html")
