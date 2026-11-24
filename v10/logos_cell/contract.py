from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, JsonValue

PROTOCOL_VERSION = "1"
TRUTH_TABLE_ORDER = ("TT", "TF", "FT", "FF")
MAX_AST_DEPTH = 6
MAX_EVALUATIONS = 512
DEFAULT_EVALUATIONS = 128
OPERATOR_ARITY = {"and": 2, "or": 2, "xor": 2, "implies": 2, "not": 1}
TASK_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"


def validate_ast(value: JsonValue, depth: int = 1) -> JsonValue:
    if depth > MAX_AST_DEPTH:
        raise ValueError(f"AST depth exceeds {MAX_AST_DEPTH}")
    if isinstance(value, bool) or (isinstance(value, str) and value in ("p", "q")):
        return value
    if not isinstance(value, list) or not value or not isinstance(value[0], str):
        raise ValueError("Expected p, q, a Boolean, or an operator followed by its arguments")
    if OPERATOR_ARITY.get(value[0]) != len(value) - 1:
        raise ValueError("Unknown Boolean operator or incorrect number of arguments")
    for child in value[1:]:
        validate_ast(child, depth + 1)
    return value


Ast = Annotated[
    JsonValue,
    BeforeValidator(validate_ast),
    Field(description="Boolean AST with p, q, Boolean constants and prefix operator arrays."),
]
TruthTable = Annotated[list[bool], Field(min_length=4, max_length=4)]
TaskId = Annotated[str, Field(pattern=TASK_ID_PATTERN)]
Operation = Literal["boolean.evaluate", "boolean.synthesize"]
TaskStatus = Literal["queued", "running", "succeeded", "failed"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EvaluationInput(StrictModel):
    ast: Ast


class SynthesisInput(StrictModel):
    truth_table: TruthTable
    seed_ast: Ast = "p"


class EvaluationTask(StrictModel):
    task_id: TaskId | None = None
    operation: Literal["boolean.evaluate"]
    input: EvaluationInput


class SynthesisTask(StrictModel):
    task_id: TaskId | None = None
    operation: Literal["boolean.synthesize"]
    input: SynthesisInput
    max_evaluations: int = Field(default=DEFAULT_EVALUATIONS, ge=1, le=MAX_EVALUATIONS)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)


Task = Annotated[EvaluationTask | SynthesisTask, Field(discriminator="operation")]


class Verification(StrictModel):
    method: Literal["exhaustive_truth_table"] = "exhaustive_truth_table"
    rows_checked: Literal[4] = 4
    expected_truth_table: TruthTable | None = None
    mismatches: int | None = None


class BooleanResult(StrictModel):
    engine: Literal["logos-v7"] = "logos-v7"
    outcome: Literal["evaluated", "match", "best_effort"]
    ast: Ast
    truth_table: TruthTable
    evaluations: int
    duration_ms: int
    verification: Verification


class TaskError(StrictModel):
    code: str
    message: str


class TaskView(StrictModel):
    task_id: TaskId
    operation: Operation
    status: TaskStatus
    result: BooleanResult | None = None
    error: TaskError | None = None
