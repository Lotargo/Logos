import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import DataReceived, ResponseReceived, StreamEnded

from v10.logos_cell.contract import EvaluationInput, EvaluationTask, TaskError
from v10.logos_cell.engine import ROOT
from v10.logos_cell.store import TaskStore


def request(base_url, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = Request(base_url + path, data=data, headers={"Content-Type": "application/json"})
    try:
        response = urlopen(req, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.headers, json.load(response)


@contextmanager
def serve(database):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "v10.logos_cell", "--port", str(port), "--database", str(database)],
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    if request(url, "/healthz")[0] == 200:
                        break
                except (URLError, TimeoutError):
                    pass
                time.sleep(0.05)
            else:
                log.seek(0)
                raise AssertionError(log.read().decode("utf-8", errors="replace"))
            yield url
        finally:
            process.terminate()
            process.wait(timeout=10)


def wait_for_result(base_url, task_id):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        code, _, task = request(base_url, f"/v1/tasks/{task_id}")
        if code != 200:
            raise AssertionError(task)
        if task["status"] in ("succeeded", "failed"):
            assert task["status"] == "succeeded", task
            return task["result"]
        time.sleep(0.05)
    raise AssertionError(f"Task did not finish: {task_id}")


def exchange_http2(sock, url):
    peer = urlsplit(url)
    connection = H2Connection(H2Configuration(header_encoding="utf-8"))
    connection.initiate_connection()
    authority = [(":scheme", peer.scheme), (":authority", peer.netloc)]
    connection.send_headers(1, [(":method", "GET"), (":path", "/v1/capabilities"), *authority], end_stream=True)
    connection.send_headers(3, [
        (":method", "POST"), (":path", "/v1/tasks"), *authority, ("content-type", "application/json"),
    ])
    payload = {"operation": "boolean.evaluate", "task_id": "over-h2", "input": {"ast": ["xor", "p", "q"]}}
    connection.send_data(3, json.dumps(payload).encode("utf-8"), end_stream=True)
    sock.sendall(connection.data_to_send())

    statuses = {}
    bodies = {1: bytearray(), 3: bytearray()}
    completed = set()
    while completed != {1, 3}:
        data = sock.recv(65536)
        if not data:
            raise AssertionError("Connection closed before both HTTP/2 streams completed")
        for event in connection.receive_data(data):
            if isinstance(event, ResponseReceived):
                statuses[event.stream_id] = int(dict(event.headers)[":status"])
            elif isinstance(event, DataReceived):
                bodies[event.stream_id].extend(event.data)
                connection.acknowledge_received_data(event.flow_controlled_length, event.stream_id)
            elif isinstance(event, StreamEnded):
                completed.add(event.stream_id)
        pending = connection.data_to_send()
        if pending:
            sock.sendall(pending)
    return {stream: (statuses[stream], json.loads(body)) for stream, body in bodies.items()}


class LogosCellTest(unittest.TestCase):
    def test_http2_multiplexes_requests_over_one_connection(self):
        with tempfile.TemporaryDirectory() as directory, serve(Path(directory) / "h2.sqlite3") as url:
            peer = urlsplit(url)
            with socket.create_connection((peer.hostname, peer.port), timeout=3) as sock:
                responses = exchange_http2(sock, url)
            code, capabilities = responses[1]
            self.assertEqual(code, 200)
            self.assertIn("boolean.evaluate", capabilities["operations"])
            code, task = responses[3]
            self.assertEqual(code, 202)
            self.assertEqual(task["task_id"], "over-h2")
            self.assertEqual(wait_for_result(url, "over-h2")["truth_table"], [False, True, True, False])

    def test_two_cells_can_compose_and_first_retains_result(self):
        with tempfile.TemporaryDirectory() as directory:
            first_db = Path(directory) / "synth.sqlite3"
            second_db = Path(directory) / "verify.sqlite3"
            goal = [False, True, True, False]
            task = {
                "task_id": "xor-demo",
                "operation": "boolean.synthesize",
                "input": {"seed_ast": ["or", "p", "q"], "truth_table": goal},
                "max_evaluations": 128,
                "seed": 42,
            }
            with serve(first_db) as first, serve(second_db) as second:
                code, _, capabilities = request(first, "/v1/capabilities")
                self.assertEqual(code, 200)
                self.assertEqual(capabilities["boolean_ast"]["truth_table_order"], ["TT", "TF", "FT", "FF"])
                self.assertIn("boolean.synthesize", capabilities["operations"])
                self.assertIn("/v1/tasks", request(first, "/openapi.json")[2]["paths"])

                code, headers, submitted = request(first, "/v1/tasks", task)
                self.assertEqual(code, 202)
                self.assertEqual(headers["Location"], "/v1/tasks/xor-demo")
                self.assertEqual(submitted["status"], "queued")
                result = wait_for_result(first, "xor-demo")
                self.assertEqual(result["outcome"], "match")
                self.assertEqual(result["truth_table"], goal)
                self.assertEqual(result["verification"]["mismatches"], 0)
                self.assertGreater(result["evaluations"], 1)
                self.assertLessEqual(result["evaluations"], task["max_evaluations"])
                self.assertEqual(request(first, "/v1/tasks", task)[0], 200)
                self.assertEqual(request(first, "/v1/tasks", {**task, "seed": 43})[0], 409)

                self.assertEqual(request(second, "/v1/tasks/xor-demo")[0], 404)
                evaluate = {"operation": "boolean.evaluate", "input": {"ast": result["ast"]}}
                code, _, submitted = request(second, "/v1/tasks", evaluate)
                self.assertEqual(code, 202)
                checked = wait_for_result(second, submitted["task_id"])
                self.assertEqual(checked["truth_table"], goal)
                self.assertEqual(checked["verification"]["rows_checked"], 4)

            with serve(first_db) as first:
                self.assertEqual(wait_for_result(first, "xor-demo"), result)

    def test_budget_validation_and_recovery_after_expired_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "tasks.sqlite3"
            store = TaskStore(database)
            store.submit(EvaluationTask(
                operation="boolean.evaluate", task_id="recover-me", input=EvaluationInput(ast=["not", "q"]),
            ))
            with patch("v10.logos_cell.store.time.time", return_value=1):
                old_claim = store.claim()
            self.assertIsNotNone(old_claim)
            self.assertEqual(store.get("recover-me").status, "running")

            with serve(database) as cell:
                recovered = wait_for_result(cell, "recover-me")
                self.assertEqual(recovered["truth_table"], [False, True, False, True])
                store.finish(old_claim, TaskError(code="stale_worker", message="Lease lost."))
                self.assertEqual(wait_for_result(cell, "recover-me"), recovered)

                task = {
                    "operation": "boolean.synthesize",
                    "input": {"truth_table": [False, False, False, False]},
                    "max_evaluations": 1,
                }
                code, _, submitted = request(cell, "/v1/tasks", task)
                self.assertEqual(code, 202)
                result = wait_for_result(cell, submitted["task_id"])
                self.assertEqual(result["outcome"], "best_effort")
                self.assertEqual(result["evaluations"], 1)
                self.assertEqual(result["verification"]["mismatches"], 2)

                self.assertEqual(request(cell, "/v1/tasks", {**task, "max_evaluations": 0})[0], 422)
                bad_ast = {"operation": "boolean.evaluate", "input": {"ast": ["not", "p", "q"]}}
                self.assertEqual(request(cell, "/v1/tasks", bad_ast)[0], 422)
                nonfinite_ast = {"operation": "boolean.evaluate", "input": {"ast": float("nan")}}
                self.assertEqual(request(cell, "/v1/tasks", nonfinite_ast)[0], 422)
                oversized = {**task, "extra": "x" * 17_000}
                self.assertEqual(request(cell, "/v1/tasks", oversized)[0], 413)


if __name__ == "__main__":
    unittest.main()
