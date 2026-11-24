import argparse
import json
import platform
from pathlib import Path
from statistics import median
from time import monotonic
from typing import Literal

import numpy as np

from .model import CASE_DIR, CoverageModel, load_case
from .search import (
    MUTATION_ATTEMPTS_PER_BATCH,
    GreedyDeadline,
    SearchRun,
    evolutionary,
    greedy,
    greedy_steps,
)
from .study import INSTALL_BUDGETS, SEEDS, TOWERS

Method = Literal["greedy", "mutation", "hybrid", "adaptive"]
METHODS: tuple[Method, ...] = ("greedy", "mutation", "hybrid", "adaptive")
TIME_LIMITS_MS = (60, 100, 200)
GREEDY_BATCH_SIZE = 48


def adaptive_search(model: CoverageModel, install_budget: int, seed: int, started: float,
                    deadline: float) -> tuple[SearchRun, dict]:
    steps = greedy_steps(model, TOWERS, install_budget, deadline, GREEDY_BATCH_SIZE)
    done = False
    greedy_evaluations = 0
    greedy_seconds = 0.0
    greedy_ready_ms = None

    def advance_greedy() -> SearchRun | None:
        nonlocal done, greedy_evaluations, greedy_seconds, greedy_ready_ms
        if done:
            return None
        batch_started = monotonic()
        try:
            greedy_evaluations = next(steps)
        except StopIteration as completed:
            done = True
            greedy_evaluations = completed.value.evaluations
            greedy_ready_ms = (monotonic() - started) * 1000
            return completed.value
        except GreedyDeadline as error:
            done = True
            greedy_evaluations = error.evaluations
        finally:
            greedy_seconds += monotonic() - batch_started
        return None

    try:
        result = evolutionary(model, TOWERS, install_budget, None, seed, deadline, poll_seed=advance_greedy)
    finally:
        steps.close()
    return result, {
        "greedy_evaluations": greedy_evaluations,
        "greedy_ms": round(greedy_seconds * 1000, 3),
        "greedy_ready_ms": round(greedy_ready_ms, 3) if greedy_ready_ms is not None else None,
        "adopted_seed": result.adopted_seed,
    }


def timed_search(model: CoverageModel, method: Method, install_budget: int, time_ms: int, seed: int) -> dict:
    started = monotonic()
    deadline = started + time_ms / 1000
    baseline = None
    adaptive = {}
    try:
        if method == "adaptive":
            result, adaptive = adaptive_search(model, install_budget, seed, started, deadline)
        else:
            if method in ("greedy", "hybrid"):
                baseline = greedy(model, TOWERS, install_budget, deadline)
            result = baseline if method == "greedy" else evolutionary(
                model, TOWERS, install_budget, None, seed, deadline, initial_run=baseline,
            )
    except TimeoutError:
        return {"seed": seed, "elapsed_ms": round((monotonic() - started) * 1000, 3), "score": None}
    elapsed_ms = round((monotonic() - started) * 1000, 3)
    return {
        "seed": seed, "elapsed_ms": elapsed_ms, "score": list(result.score), "layout": list(result.layout),
        "evaluations": result.evaluations + (baseline.evaluations if method == "hybrid"
                                             else adaptive.get("greedy_evaluations", 0)),
        "greedy_ms": round(baseline.duration_ms, 3) if baseline else None,
        "mutation_evaluations": result.evaluations if method != "greedy" else 0,
        **adaptive,
    }


def summarize(runs: list[dict]) -> dict:
    valid = [run for run in runs if run["score"] is not None]
    scores = [run["score"][0] for run in valid]
    return {
        "completed": len(valid), "coverage_median": median(scores) if scores else None,
        "coverage_range": [min(scores), max(scores)] if scores else None,
        "elapsed_ms_median": round(median(run["elapsed_ms"] for run in runs), 2),
        "greedy_ms_median": round(median(run["greedy_ms"] for run in valid), 2)
        if valid and valid[0]["greedy_ms"] is not None else None,
        "greedy_ready": sum(run.get("greedy_ready_ms") is not None for run in valid),
        "seed_adoptions": sum(run.get("adopted_seed", False) for run in valid),
        "runs": runs,
    }


def wins(left: list[dict], right: list[dict]) -> dict:
    pairs = [(a["score"][0], b["score"][0]) for a, b in zip(left, right, strict=True)
             if a["score"] is not None and b["score"] is not None]
    return {"wins": sum(a > b for a, b in pairs), "ties": sum(a == b for a, b in pairs), "pairs": len(pairs)}


def run_study(case: dict) -> dict:
    started = monotonic()
    model = CoverageModel(case)
    prep_ms = round((monotonic() - started) * 1000, 2)
    comparisons = []
    for cap in INSTALL_BUDGETS:
        for time_ms in TIME_LIMITS_MS:
            samples = {method: [] for method in METHODS}
            for index, seed in enumerate(SEEDS):
                offset = index % len(METHODS)
                for method in METHODS[offset:] + METHODS[:offset]:
                    samples[method].append(timed_search(model, method, cap, time_ms, seed))
            comparisons.append({
                "install_budget": cap, "time_limit_ms": time_ms,
                "methods": {method: summarize(samples[method]) for method in METHODS},
                "hybrid_vs_greedy": wins(samples["hybrid"], samples["greedy"]),
                "hybrid_vs_mutation": wins(samples["hybrid"], samples["mutation"]),
                "adaptive_vs_greedy": wins(samples["adaptive"], samples["greedy"]),
                "adaptive_vs_mutation": wins(samples["adaptive"], samples["mutation"]),
                "adaptive_vs_hybrid": wins(samples["adaptive"], samples["hybrid"]),
            })
    return {
        "case_revision": case["revision"], "buildings": len(case["buildings"]), "roofs": len(model.site_ids),
        "towers": TOWERS, "seeds": SEEDS, "model_prep_ms": prep_ms, "comparisons": comparisons,
        "adaptive_schedule": {"mutation_attempts": MUTATION_ATTEMPTS_PER_BATCH, "greedy_evaluations": GREEDY_BATCH_SIZE},
        "platform": platform.system(), "python": platform.python_version(), "numpy": np.__version__,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare greedy, mutation and hybrids on one execution lane.")
    parser.add_argument("--case", type=Path, default=CASE_DIR)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    study = run_study(load_case(args.case))
    args.output.write_text(json.dumps(study, indent=2) + "\n", encoding="utf-8")
    for row in study["comparisons"]:
        result = ", ".join(f"{method}: {sample['coverage_median']} ({sample['completed']}/{len(SEEDS)})"
                           for method, sample in row["methods"].items())
        print(f"{row['install_budget']} units, {row['time_limit_ms']} ms - {result}")


if __name__ == "__main__":
    main()
