import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter

from .contract import (
    DEFAULT_EVALUATIONS,
    MAX_AST_DEPTH,
    MAX_EVALUATIONS,
    OPERATOR_ARITY,
    PROTOCOL_VERSION,
    TRUTH_TABLE_ORDER,
    EvaluationInput,
    EvaluationTask,
    QuarryTask,
    RadioTask,
    Task,
    TaskError,
    TaskId,
    TaskView,
)
from .engine import TASK_TIMEOUT_SECONDS, EngineFailure, V7BooleanEngine
from .quarry.runner import WEB_DIR as QUARRY_WEB_DIR
from .quarry.runner import QuarryPlanner
from .radio.runner import WEB_DIR, RadioPlanner
from .store import QUEUE_CAPACITY, QueueFull, TaskConflict, TaskStore

MAX_BODY_BYTES = 16_384
LOG = logging.getLogger(__name__)
TASK_ADAPTER = TypeAdapter(Task)


class TaskWorker:
    def __init__(self, store: TaskStore, engine: V7BooleanEngine, radio: RadioPlanner, quarry: QuarryPlanner):
        self.store = store
        self.engine = engine
        self.radio = radio
        self.quarry = quarry
        self.stopping = Event()
        self.thread = Thread(target=self._run, name="logos-cell-worker", daemon=True)

    def _run(self) -> None:
        while not self.stopping.is_set():
            try:
                claim = self.store.claim()
                if claim is not None:
                    try:
                        task = TASK_ADAPTER.validate_json(claim.request_json)
                        if isinstance(task, QuarryTask):
                            outcome = self.quarry.run(task)
                        elif isinstance(task, RadioTask):
                            outcome = self.radio.run(task)
                        else:
                            outcome = self.engine.run(task)
                    except EngineFailure as error:
                        outcome = TaskError(code=error.code, message=str(error))
                    except Exception:
                        LOG.exception("Unexpected error executing task %s", claim.task_id)
                        outcome = TaskError(code="internal_error", message="Task execution failed.")
                    self.store.finish(claim, outcome)
                    continue
            except sqlite3.Error:
                LOG.exception("Could not update the Logos cell task store")
            self.stopping.wait(0.1)

    def stop(self) -> None:
        self.stopping.set()
        self.thread.join()


class TaskBodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        remaining = MAX_BODY_BYTES

        async def bounded_receive():
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413, "Task request body exceeds 16 KiB.")
            return message

        await self.app(scope, bounded_receive, send)


def create_app(store: TaskStore, engine: V7BooleanEngine, radio: RadioPlanner, quarry: QuarryPlanner) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        probe = EvaluationTask(operation="boolean.evaluate", input=EvaluationInput(ast="p"))
        result = await asyncio.to_thread(engine.run, probe)
        if result.truth_table != [True, True, False, False]:
            raise RuntimeError("The native Logos engine failed its startup check.")
        worker = TaskWorker(store, engine, radio, quarry)
        worker.thread.start()
        try:
            yield
        finally:
            await asyncio.to_thread(worker.stop)

    app = FastAPI(title="Logos Cell", version="10.0.0a1", lifespan=lifespan)
    app.add_middleware(TaskBodyLimit)
    app.mount("/radio/assets", StaticFiles(directory=WEB_DIR), name="radio-assets")
    app.mount("/quarry/assets", StaticFiles(directory=QUARRY_WEB_DIR), name="quarry-assets")
    app.include_router(quarry.routes(store))

    @app.get("/radio", include_in_schema=False)
    def radio_page():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/v1/radio/case")
    def radio_case():
        return radio.metadata()

    @app.get("/v1/radio/basemap", include_in_schema=False)
    def radio_basemap():
        return Response(radio.basemap, media_type="image/png")

    @app.get("/v1/radio/reference", include_in_schema=False)
    def radio_reference():
        if radio.reference is None:
            raise HTTPException(404, "This case has no saved benchmark.")
        return radio.reference

    @app.get("/v1/radio/study", include_in_schema=False)
    def radio_study():
        if radio.study is None:
            raise HTTPException(404, "This case has no saved algorithm comparison.")
        return radio.study

    @app.get("/v1/radio/timed-study", include_in_schema=False)
    def radio_timed_study():
        if radio.timed_study is None:
            raise HTTPException(404, "This case has no saved timed comparison.")
        return radio.timed_study

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, error: RequestValidationError) -> JSONResponse:
        details = [{key: issue[key] for key in ("loc", "msg", "type")} for issue in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/v1/capabilities")
    def capabilities():
        return {
            "protocol_version": PROTOCOL_VERSION,
            "engine": "logos-v7",
            "operations": {
                "boolean.evaluate": {"description": "Evaluate each input row of a Boolean AST."},
                "boolean.synthesize": {
                    "description": "Search for a Boolean AST that matches the requested truth table.",
                    "max_evaluations": MAX_EVALUATIONS,
                    "default_evaluations": DEFAULT_EVALUATIONS,
                },
                "radio.plan": {
                    "description": "Search for a district radio layout across loss and interference scenarios.",
                    "case": "/v1/radio/case",
                    "case_revision": radio.case["revision"],
                },
                "quarry.plan": {
                    "description": "Choose a connected cluster of coal blocks under a rock-volume limit.",
                    "case": "/v1/quarry/case", "case_revision": quarry.revision,
                },
            },
            "boolean_ast": {
                "operators": OPERATOR_ARITY,
                "variables": ["p", "q"],
                "max_depth": MAX_AST_DEPTH,
                "truth_table_order": TRUTH_TABLE_ORDER,
            },
            "limits": {"in_flight": QUEUE_CAPACITY, "execution_seconds": TASK_TIMEOUT_SECONDS},
        }

    @app.post("/v1/tasks", response_model=TaskView, status_code=202, responses={
        200: {"model": TaskView, "description": "The submitted task ID already has a terminal result."},
        409: {"description": "The task ID was previously used for different input."},
        413: {"description": "The request body is too large."},
        503: {"description": "The task queue is full."},
    })
    def submit(task: Task, response: Response) -> TaskView:
        if isinstance(task, QuarryTask):
            if task.input.case_revision != quarry.revision:
                raise HTTPException(409, "This quarry snapshot is unavailable. Reload /v1/quarry/case.")
            if task.input.rock_budget_m3 < quarry.minimum_rock_m3:
                raise HTTPException(422, f"A feasible block needs at least {quarry.minimum_rock_m3} m³ of rock capacity.")
        if isinstance(task, RadioTask):
            if task.input.case_revision != radio.case["revision"]:
                raise HTTPException(409, "This geodata revision is unavailable. Reload /v1/radio/case.")
            try:
                radio.install_budget(task)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
        try:
            saved = store.submit(task)
        except TaskConflict as error:
            raise HTTPException(409, "This task ID already has different input.") from error
        except QueueFull as error:
            raise HTTPException(503, "The task queue is full.", headers={"Retry-After": "1"}) from error
        response.headers["Location"] = f"/v1/tasks/{saved.task_id}"
        if saved.status in ("succeeded", "failed"):
            response.status_code = 200
        return saved

    @app.get("/v1/tasks/{task_id}", response_model=TaskView)
    def get_task(task_id: TaskId, response: Response) -> TaskView:
        saved = store.get(task_id)
        if saved is None:
            raise HTTPException(404, "Task ID not found.")
        response.headers["Cache-Control"] = "no-store"
        return saved

    return app
