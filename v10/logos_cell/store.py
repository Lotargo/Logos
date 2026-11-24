import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from .contract import Result, Task, TaskError, TaskView

QUEUE_CAPACITY = 32
LEASE_SECONDS = 20
RESULT_ADAPTER = TypeAdapter(Result)


class TaskConflict(Exception):
    pass


class QueueFull(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    task_id: str
    request_json: str
    token: str


class TaskStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    request_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error_json TEXT,
                    lease_token TEXT,
                    lease_until REAL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS tasks_status ON tasks (status)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _view(row: sqlite3.Row) -> TaskView:
        return TaskView(
            task_id=row["task_id"],
            operation=json.loads(row["request_json"])["operation"],
            status=row["status"],
            result=RESULT_ADAPTER.validate_json(row["result_json"]) if row["result_json"] else None,
            error=TaskError.model_validate_json(row["error_json"]) if row["error_json"] else None,
        )

    def submit(self, task: Task) -> TaskView:
        task_id = task.task_id or uuid4().hex
        request_json = json.dumps(task.model_dump(mode="json", exclude={"task_id"}), sort_keys=True)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            if existing is not None:
                if existing["request_json"] != request_json:
                    raise TaskConflict
                return self._view(existing)
            pending, = db.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('queued', 'running')").fetchone()
            if pending >= QUEUE_CAPACITY:
                raise QueueFull
            db.execute(
                "INSERT INTO tasks (task_id, request_json, status) VALUES (?, ?, 'queued')",
                (task_id, request_json),
            )
        return TaskView(task_id=task_id, operation=task.operation, status="queued")

    def get(self, task_id: str) -> TaskView | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._view(row) if row is not None else None

    def claim(self) -> Claim | None:
        token = uuid4().hex
        now = time.time()
        with closing(self._connect()) as db, db:
            row = db.execute("""
                UPDATE tasks SET status = 'running', lease_token = ?, lease_until = ?
                WHERE rowid = (
                    SELECT rowid FROM tasks
                    WHERE status = 'queued' OR (status = 'running' AND lease_until <= ?)
                    ORDER BY rowid LIMIT 1
                )
                RETURNING task_id, request_json
            """, (token, now + LEASE_SECONDS, now)).fetchone()
        return Claim(row["task_id"], row["request_json"], token) if row is not None else None

    def finish(self, claim: Claim, outcome: Result | TaskError) -> None:
        succeeded = not isinstance(outcome, TaskError)
        payload = outcome.model_dump_json()
        with closing(self._connect()) as db, db:
            db.execute("""
                UPDATE tasks
                SET status = ?, result_json = ?, error_json = ?, lease_token = NULL, lease_until = NULL
                WHERE task_id = ? AND lease_token = ?
            """, (
                "succeeded" if succeeded else "failed",
                payload if succeeded else None,
                None if succeeded else payload,
                claim.task_id,
                claim.token,
            ))
