import json
from hashlib import sha256
from pathlib import Path
from time import monotonic
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

from ..contract import QuarryResult, QuarryTask, TaskId
from ..engine import TASK_TIMEOUT_SECONDS, EngineFailure
from ..store import TaskStore
from .export import field_package
from .model import DEFAULT_ROCK_BUDGET_M3, QuarryModel, load_case
from .search import plan

WEB_DIR = Path(__file__).resolve().parent / "web"


class QuarryPlanner:
    def __init__(self, directory: Path):
        self.model = QuarryModel(load_case(directory))
        if not self.model.candidates:
            raise ValueError("The quarry snapshot has no eligible blocks")
        self.minimum_rock_m3 = min(max(volumes) for volumes in self.model.rock.values())
        self.reference = None
        reference_path = directory / "reference.json"
        if reference_path.is_file():
            item = json.loads(reference_path.read_bytes())
            if item["case_revision"] == self.revision:
                self.reference = QuarryResult.model_validate(item)
        self.imagery = {}
        sentinel = self.model.case["sources"].get("sentinel")
        if sentinel is not None:
            for name in ("sentinel.jpg", "sentinel.tif"):
                meta = sentinel["files"][name]
                data = (directory / meta["file"]).read_bytes()
                if sha256(data).hexdigest() != meta["sha256"]:
                    raise ValueError(f"Quarry snapshot checksum mismatch for {name}")
                self.imagery[name] = data

    @property
    def revision(self) -> str:
        return self.model.case["revision"]

    def run(self, task: QuarryTask) -> QuarryResult:
        if task.input.case_revision != self.revision:
            raise EngineFailure("case_revision_changed", "The selected quarry snapshot is unavailable.")
        deadline = monotonic() + TASK_TIMEOUT_SECONDS
        try:
            result = plan(self.model, task.input.max_blocks, task.input.rock_budget_m3,
                          task.max_evaluations, task.seed, deadline)
        except ValueError as error:
            raise EngineFailure("infeasible_budget", str(error)) from error
        except TimeoutError as error:
            raise EngineFailure("timeout", str(error)) from error
        return QuarryResult.model_validate(result)

    def routes(self, store: TaskStore) -> APIRouter:
        router = APIRouter()

        @router.get("/quarry", include_in_schema=False)
        def page():
            return FileResponse(WEB_DIR / "index.html")

        @router.get("/v1/quarry/case")
        def case():
            return {**self.model.case, "minimum_rock_m3": self.minimum_rock_m3,
                    "default_rock_budget_m3": DEFAULT_ROCK_BUDGET_M3,
                    "eligible_blocks": len(self.model.candidates), "field_export": "grid_wgs84" in self.model.case}

        @router.get("/v1/quarry/reference", response_model=QuarryResult)
        def reference():
            if self.reference is None:
                raise HTTPException(404, "This quarry snapshot has no saved comparison.")
            return self.reference

        @router.get("/v1/quarry/imagery/{case_revision}", response_class=Response)
        def imagery(case_revision: str):
            if case_revision != self.revision or "sentinel.jpg" not in self.imagery:
                raise HTTPException(404, "This quarry snapshot has no available Sentinel image.")
            return Response(self.imagery["sentinel.jpg"], media_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=86400, immutable"})

        @router.get("/v1/quarry/export", response_class=Response,
                    responses={200: {"content": {"application/zip": {}}}})
        def export(case_revision: str, method: Literal["greedy", "mutation", "exact"] = "exact",
                   task_id: TaskId | None = None):
            if case_revision != self.revision:
                raise HTTPException(409, "This quarry snapshot is unavailable. Reload /v1/quarry/case.")
            if "grid_wgs84" not in self.model.case:
                raise HTTPException(404, "This quarry snapshot does not include field export data.")
            result = self.reference
            if task_id is not None:
                task = store.get(task_id)
                if task is None or task.operation != "quarry.plan":
                    raise HTTPException(404, "Quarry task not found.")
                if task.status != "succeeded" or not isinstance(task.result, QuarryResult):
                    raise HTTPException(409, "The quarry task has no successful result.")
                result = task.result
            if result is None:
                raise HTTPException(404, "This quarry snapshot has no saved comparison.")
            if result.case_revision != self.revision:
                raise HTTPException(409, "The result belongs to a different quarry snapshot.")
            data = field_package(self.model.case, result, method, task_id, self.imagery)
            return Response(data, media_type="application/zip", headers={
                "Content-Disposition": f'attachment; filename="logos-quarry-{self.revision}-{method}.zip"',
            })

        return router
