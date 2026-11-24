import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

from pydantic import Field, ValidationError

from .contract import (
    Ast,
    BooleanResult,
    BooleanTask,
    StrictModel,
    SynthesisTask,
    Verification,
)

ROOT = Path(__file__).resolve().parents[2]
TASK_TIMEOUT_SECONDS = 10
LOG = logging.getLogger(__name__)


class EngineFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class NativeResult(StrictModel):
    ast: Ast
    truth_mask: int = Field(ge=0, le=15)
    evaluations: int = Field(ge=1)


def _to_lisp(ast: Ast) -> str:
    if isinstance(ast, bool):
        return "true" if ast else "false"
    if isinstance(ast, str):
        return ast
    operator, *children = ast
    return "(" + " ".join([operator, *map(_to_lisp, children)]) + ")"


class V7BooleanEngine:
    def __init__(self) -> None:
        self.sbcl = self._executable("LOGOS_SBCL", "sbcl")
        self.swipl = self._executable("LOGOS_SWIPL", "swipl")

    @staticmethod
    def _executable(setting: str, name: str) -> str:
        executable = shutil.which(os.environ.get(setting, name))
        if executable is None:
            raise RuntimeError(f"{name} is required. Add it to PATH or set {setting}.")
        return str(Path(executable).resolve())

    def run(self, task: BooleanTask) -> BooleanResult:
        started = time.monotonic()
        expected = None
        budget = 1
        if isinstance(task, SynthesisTask):
            expected = task.input.truth_table
            mask = sum(int(bit) << (3 - index) for index, bit in enumerate(expected))
            budget = task.max_evaluations
            request = f"(synthesize {_to_lisp(task.input.seed_ast)} {mask} {budget} {task.seed})"
        else:
            request = f"(evaluate {_to_lisp(task.input.ast)})"

        try:
            native = subprocess.run(
                [self.sbcl, "--noinform", "--no-sysinit", "--no-userinit", "--script",
                 "v10/native/worker.lisp", self.swipl],
                input=request + "\n",
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=True,
                cwd=ROOT,
                timeout=TASK_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as error:
            raise EngineFailure("timeout", "The evaluator exceeded its time limit.") from error
        except subprocess.CalledProcessError as error:
            if error.returncode == 2:
                raise EngineFailure("timeout", "The evaluator exceeded its time limit.") from error
            LOG.error("Logos v7 worker exited with code %s: %s", error.returncode, error.stderr.strip())
            raise EngineFailure("worker_failed", "The native worker failed.") from error
        except OSError as error:
            LOG.exception("Could not start the Logos v7 worker")
            raise EngineFailure("worker_unavailable", "The native worker could not start.") from error

        try:
            result = NativeResult.model_validate_json(native.stdout)
        except ValidationError as error:
            LOG.error("Logos v7 worker returned an invalid response: %s", error)
            raise EngineFailure("invalid_worker_result", "The native worker returned an invalid result.") from error
        if result.evaluations > budget:
            raise EngineFailure("invalid_worker_result", "The native worker exceeded the evaluation budget.")

        observed = [bool(result.truth_mask & bit) for bit in (8, 4, 2, 1)]
        outcome = "evaluated"
        mismatches = None
        if expected is not None:
            mismatches = sum(actual != target for actual, target in zip(observed, expected, strict=True))
            outcome = "best_effort" if mismatches else "match"

        return BooleanResult(
            outcome=outcome,
            ast=result.ast,
            truth_table=observed,
            evaluations=result.evaluations,
            duration_ms=round((time.monotonic() - started) * 1000),
            verification=Verification(expected_truth_table=expected, mismatches=mismatches),
        )
