import io
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import DataReceived, ResponseReceived, StreamEnded

from v10.logos_cell.contract import EvaluationInput, EvaluationTask, TaskError
from v10.logos_cell.engine import ROOT
from v10.logos_cell.radio.search import SearchRun, evolutionary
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
    def test_quarry_snapshot_and_live_plan_reconcile_with_exact_reference(self):
        with tempfile.TemporaryDirectory() as directory, serve(Path(directory) / "quarry.sqlite3") as url:
            status, _, case = request(url, "/v1/quarry/case")
            self.assertEqual(status, 200)
            self.assertEqual(case["seam"], "ANDERSON")
            self.assertGreater(case["validation"]["samples"], 100)
            self.assertTrue(case["field_export"])
            self.assertEqual(len(case["observations"]) + len(case["unused_collars"]), case["collar_count"])
            self.assertGreater(case["validation"]["adverse_error_m"][0], case["validation"]["p80_error_m"][0])
            self.assertIn("ImageServer/exportImage", case["sources"]["terrain"]["url"])
            quarry_input = {"case_revision": case["revision"], "max_blocks": 4, "rock_budget_m3": 64_000_000}
            task = {"operation": "quarry.plan", "input": quarry_input}
            wrong_case = {**task, "input": {**quarry_input, "case_revision": "prb-0000000000000000"}}
            self.assertEqual(request(url, "/v1/tasks", wrong_case)[0], 409)
            insufficient = {**task, "input": {**quarry_input, "rock_budget_m3": 1}}
            self.assertEqual(request(url, "/v1/tasks", insufficient)[0], 422)
            payload_status, _, accepted = request(url, "/v1/tasks", task)
            self.assertEqual(payload_status, 202)
            result = wait_for_result(url, accepted["task_id"])
            reference = request(url, "/v1/quarry/reference")[2]
            self.assertEqual(result["case_revision"], reference["case_revision"])
            for method in ("greedy", "mutation", "exact"):
                layout = result[method]
                self.assertEqual(layout, reference[method])
                self.assertEqual(len(layout["blocks"]), len(set(layout["blocks"])))
                self.assertLessEqual(max(layout["rock_m3"]), quarry_input["rock_budget_m3"])
                for uid in layout["blocks"]:
                    self.assertEqual(case["blocks"][uid]["exclusions"], [])
                self.assertLessEqual(min(layout["coal_t"]), min(result["exact"]["coal_t"]))
            revision = case["revision"]
            self.assertEqual(request(url, "/v1/quarry/export?case_revision=stale")[0], 409)
            with urlopen(f"{url}/v1/quarry/imagery/{revision}", timeout=3) as image:
                self.assertEqual(image.headers.get_content_type(), "image/jpeg")
                self.assertEqual(sha256(image.read()).hexdigest(), case["sources"]["sentinel"]["files"]["sentinel.jpg"]["sha256"])
            task_id = accepted["task_id"]
            endpoint = f"/v1/quarry/export?case_revision={revision}&method=exact&task_id={task_id}"
            with urlopen(url + endpoint, timeout=3) as download:
                self.assertEqual(download.headers.get_content_type(), "application/zip")
                content = download.read()
            with ZipFile(io.BytesIO(content)) as bundle:
                self.assertIsNone(bundle.testzip())
                manifest = json.loads(bundle.read("manifest.json"))
                selected = json.loads(bundle.read("selected.geojson"))["features"]
                self.assertEqual(manifest["task_id"], task_id)
                self.assertEqual(manifest["result"]["exact"], result["exact"])
                self.assertEqual([item["properties"]["block_id"] for item in selected], result["exact"]["blocks"])
                self.assertTrue(all(item["geometry"]["coordinates"][0][0] == item["geometry"]["coordinates"][0][-1]
                                    for item in selected))
                self.assertEqual(sha256(bundle.read("sentinel.tif")).hexdigest(),
                                 manifest["sources"]["sentinel"]["files"]["sentinel.tif"]["sha256"])

    def test_adaptive_mutation_only_adopts_a_better_completed_seed(self):
        model = Mock(site_ids=[0, 1], cheapest_roofs=[0, 1], roof_costs=[15, 17])
        model.layout_cost.return_value = 15
        for score, expected in [((20, 30, -17), True), ((9, 30, -17), False)]:
            with self.subTest(expected=expected):
                model.score.reset_mock(side_effect=True)
                model.score.side_effect = [(10, 12, -15), (11, 13, -15)]
                offered = SearchRun((16,), score, 5, 1.0, [])
                poll = Mock(return_value=offered)
                with (
                    patch("v10.logos_cell.radio.search.monotonic", side_effect=(tick / 1000 for tick in range(100))),
                    patch("v10.logos_cell.radio.search.random_layout", return_value=(0,)),
                    patch("v10.logos_cell.radio.search.mutate", return_value=(1,)),
                ):
                    result = evolutionary(model, 1, 20, None, 42, 0.040, poll_seed=poll)
                poll.assert_called_once()
                self.assertEqual(result.adopted_seed, expected)
                self.assertEqual(result.layout, (16,) if expected else (1,))
                self.assertEqual(model.score.call_count, 2)

    def test_timed_mutation_keeps_greedy_seed_when_evaluation_finishes_late(self):
        model = Mock(site_ids=[0, 1], cheapest_roofs=[0, 1], roof_costs=[15, 17])
        model.layout_cost.return_value = 15
        model.score.return_value = (20, 30, -15)
        baseline = SearchRun((0,), (10, 25, -15), 5, 1.0, [])
        # The better mutation starts within the time window but completes after it.
        with patch("v10.logos_cell.radio.search.monotonic", side_effect=[0, 0, 0.001, 0.012, 0.013]), \
             patch("v10.logos_cell.radio.search.mutate", return_value=(1,)):
            result = evolutionary(model, 1, 20, None, 42, 0.01, initial_run=baseline)
        self.assertEqual(result.layout, baseline.layout)
        self.assertEqual(result.evaluations, 0)
        model.score.assert_called_once_with((1,))

    def test_radio_job_uses_versioned_case_and_returns_coverage(self):
        with tempfile.TemporaryDirectory() as directory, serve(Path(directory) / "radio.sqlite3") as url:
            status, _, case = request(url, "/v1/radio/case")
            self.assertEqual(status, 200)
            radio_input = {"case_revision": case["revision"], "towers": 4, "install_budget": 84}
            task = {"operation": "radio.plan", "input": radio_input, "max_evaluations": 1200, "seed": 42}
            mismatch = {**task, "input": {**radio_input, "case_revision": "helsinki-0000000000000000"}}
            self.assertEqual(request(url, "/v1/tasks", mismatch)[0], 409)
            infeasible = {**task, "input": {**radio_input, "install_budget": 1}}
            self.assertEqual(request(url, "/v1/tasks", infeasible)[0], 422)
            status, _, accepted = request(url, "/v1/tasks", task)
            self.assertEqual(status, 202)
            result = wait_for_result(url, accepted["task_id"])
            self.assertEqual(result["case_revision"], case["revision"])
            self.assertEqual(result["evaluations"], 1200)
            for layout in (result["plan"], result["baseline"]):
                sites = {site["building_index"] for site in layout["sites"]}
                self.assertEqual(len(sites), 4)
                self.assertTrue(sites.issubset(case["candidate_indices"]))
                self.assertTrue(all(site["azimuth_deg"] in case["azimuths_deg"] for site in layout["sites"]))
                self.assertEqual(layout["install_cost"], sum(site["install_cost"] for site in layout["sites"]))
                self.assertLessEqual(layout["install_cost"], 84)
            self.assertEqual(result["plan"]["coverage"], [
                sum(margin >= 0 for margin in scenario) for scenario in result["plan"]["margin_db"]
            ])
            self.assertTrue(all(len(row) == len(case["buildings"]) for row in result["plan"]["margin_db"]))
            self.assertEqual(result["trace"][-1][1], min(result["plan"]["coverage"]))
            reference = request(url, "/v1/radio/reference")[2]
            self.assertEqual(result["plan"], reference["result"]["plan"])
            study = request(url, "/v1/radio/study")[2]
            self.assertEqual(study["case_revision"], case["revision"])
            self.assertEqual([pool["roofs"] for pool in study["pools"]], [24, 60])
            status, _, timed = request(url, "/v1/radio/timed-study")
            self.assertEqual(status, 200)
            self.assertEqual(timed["case_revision"], case["revision"])
            self.assertEqual(len(timed["comparisons"]), 9)
            self.assertIn("adaptive", timed["comparisons"][0]["methods"])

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
