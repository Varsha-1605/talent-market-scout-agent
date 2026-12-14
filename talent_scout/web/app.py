import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from talent_scout.brief.markdown import write_brief_markdown
from talent_scout.database import get_preferences, open_storage, save_preferences
from talent_scout.graph import build_graph
from talent_scout.models import Currency, HiringRequest, PlanReview, WorkMode
from talent_scout.planning.plan_edits import apply_plan_edits
from talent_scout.settings import USE_CACHE
from talent_scout.web.background_runs import BackgroundRuns, RunError
from talent_scout.web.rate_limit import RunLimiter

STATIC_FOLDER = Path(__file__).parent / "static"

# The browser's id, used to keep preferences apart (there are no logins).
UserId = Annotated[str, Query(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
ShortText = Annotated[str, Field(max_length=100)]


# Lengths are capped because the page is public.
class StartRun(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    role: ShortText = Field(min_length=1)
    location: ShortText | None = None  # left empty: the saved location is used
    seniority: ShortText | None = None
    work_mode: WorkMode | None = None
    currency: Currency | None = None
    use_cache: bool = USE_CACHE


class Answers(BaseModel):
    answers: list[Annotated[str, Field(max_length=500)]] = Field(max_length=3)


# Only the fields sent are changed; null or "" removes one.
class PreferencesUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    currency: Currency | None = None
    location: ShortText | None = None
    seniority: ShortText | None = None


def create_app(storage=open_storage, make_graph=build_graph, make_limiter=RunLimiter) -> FastAPI:
    """Build the web app.

    Args:
        storage: opens the checkpointer and store.
        make_graph: builds the graph.
        make_limiter: builds the run limiter.

    Returns:
        The app.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with storage() as (checkpointer, store, mode):
            app.state.store = store
            app.state.mode = mode
            app.state.runs = BackgroundRuns(make_graph(checkpointer, store))
            app.state.limiter = make_limiter(store)
            try:
                yield
            finally:
                await app.state.runs.cancel_all()

    app = FastAPI(title="Talent Market Scout", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC_FOLDER), name="static")

    @app.exception_handler(RunError)
    async def run_error(request: Request, error: RunError):
        return JSONResponse({"detail": str(error)}, status_code=error.status_code)

    @app.get("/")
    async def index():
        return FileResponse(STATIC_FOLDER / "index.html")

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "storage": app.state.mode}

    @app.post("/api/runs", status_code=202)
    async def start_run(body: StartRun, request: Request, user_id: UserId):
        saved = await get_preferences(app.state.store, user_id)
        location = body.location or saved.get("location")
        if not location:
            raise HTTPException(422, "Give a location, or save a default location in your preferences.")
        hiring_request = HiringRequest(**(body.model_dump() | {"location": location}))
        client_ip = request.client.host if request.client else "unknown"
        refusal = await app.state.limiter.count_run(client_ip)
        if refusal:
            raise HTTPException(429, refusal)
        thread_id = str(uuid.uuid4())
        app.state.runs.start(thread_id, {"request": hiring_request.model_dump(), "user_id": user_id})
        return {"thread_id": thread_id, "status": "running"}

    @app.get("/api/runs/{thread_id}")
    async def run_status(thread_id: str):
        return await app.state.runs.status(thread_id)

    @app.post("/api/runs/{thread_id}/answers", status_code=202)
    async def send_answers(thread_id: str, body: Answers):
        await app.state.runs.resume(thread_id, "waiting_for_answers", body.answers)
        return {"thread_id": thread_id, "status": "running"}

    @app.post("/api/runs/{thread_id}/plan", status_code=202)
    async def send_plan_review(thread_id: str, review: PlanReview):
        status = await app.state.runs.status(thread_id)
        await app.state.runs.resume(thread_id, "waiting_for_plan", review.model_dump())
        # The graph applies the edits; this tells the page at once which ones it will keep.
        _, accepted, rejected = apply_plan_edits(status["plan"], review.edits if review.approved else {})
        return {"thread_id": thread_id, "status": "running", "accepted": accepted, "rejected": rejected}

    @app.get("/api/runs/{thread_id}/brief.json")
    async def brief_json(thread_id: str):
        brief = await app.state.runs.brief(thread_id)
        return PlainTextResponse(
            json.dumps(brief, indent=2, ensure_ascii=False),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="brief.json"'},
        )

    @app.get("/api/runs/{thread_id}/brief.md")
    async def brief_markdown(thread_id: str):
        brief = await app.state.runs.brief(thread_id)
        return PlainTextResponse(
            write_brief_markdown(brief),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="brief.md"'},
        )

    @app.get("/api/preferences")
    async def load_saved_preferences(user_id: UserId):
        return await get_preferences(app.state.store, user_id)

    @app.put("/api/preferences")
    async def update_preferences(body: PreferencesUpdate, user_id: UserId):
        return await save_preferences(app.state.store, user_id, body.model_dump(exclude_unset=True))

    return app
