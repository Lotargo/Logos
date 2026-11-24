import argparse
import json
import platform
from pathlib import Path
from statistics import median
from time import monotonic

import numpy as np

from .model import CASE_DIR, CoverageModel, load_case
from .search import evolutionary, greedy

TOWERS = 4
ROOF_POOLS = (24, 60)
INSTALL_BUDGETS = (76, 84, 100)
SEEDS = (0, 1, 2, 3, 4, 5, 6, 7, 42)
QUICK_EVALUATIONS = 1200


def summarize(samples: list[dict], baseline: dict) -> dict:
    worst = [sample["coverage"][0] for sample in samples]
    elapsed = [sample["ms"] for sample in samples]
    matched_time = [sample["worst_at_greedy_ms"] for sample in samples]
    target = baseline["coverage"][0]
    return {
        "worst_buildings_median": median(worst), "worst_buildings_range": [min(worst), max(worst)],
        "ms_median": round(median(elapsed), 2),
        "better_coverage_runs": sum(value > target for value in worst),
        "better_and_faster_runs": sum(value > target and ms < baseline["ms_median"]
                                      for value, ms in zip(worst, elapsed, strict=True)),
        "worst_at_greedy_ms_median": median(matched_time),
        "better_by_greedy_ms_runs": sum(value > target for value in matched_time),
    }


def compare(model: CoverageModel, install_budget: int) -> dict:
    greedy_runs = [greedy(model, TOWERS, install_budget) for _ in range(5)]
    first = greedy_runs[0]
    baseline = {
        "coverage": list(first.score[:2]), "cost": -first.score[2], "evaluations": first.evaluations,
        "ms_median": round(median(run.duration_ms for run in greedy_runs), 2),
        "samples_ms": [round(run.duration_ms, 3) for run in greedy_runs],
    }
    groups = []
    for budget in sorted({QUICK_EVALUATIONS, first.evaluations}):
        samples = []
        for seed in SEEDS:
            result = evolutionary(model, TOWERS, install_budget, budget, seed)
            cutoff_us = baseline["ms_median"] * 1000
            at_cutoff = max((coverage for _, coverage, us in result.trace if us <= cutoff_us), default=0)
            samples.append({"seed": seed, "coverage": list(result.score[:2]), "cost": -result.score[2],
                            "evaluations": result.evaluations, "ms": round(result.duration_ms, 3),
                            "worst_at_greedy_ms": at_cutoff})
        groups.append({"evaluation_budget": budget, "samples": samples, **summarize(samples, baseline)})
    return {"install_budget": install_budget, "greedy": baseline, "evolution": groups}


def run_study(case: dict) -> dict:
    groups = []
    for count in ROOF_POOLS:
        started = monotonic()
        model = CoverageModel({**case, "candidate_indices": case["candidate_indices"][:count]})
        prep_ms = round((monotonic() - started) * 1000, 2)
        groups.append({"roofs": len(model.site_ids), "prep_ms": prep_ms,
                       "minimum_install_budget": sum(sorted(model.roof_costs)[:TOWERS]),
                       "comparisons": [compare(model, budget) for budget in INSTALL_BUDGETS]})
    return {
        "case_revision": case["revision"], "buildings": len(case["buildings"]),
        "towers": TOWERS, "seeds": SEEDS, "pools": groups, "platform": platform.system(),
        "python": platform.python_version(), "numpy": np.__version__,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare greedy and seeded mutation on the same coverage model.")
    parser.add_argument("--case", type=Path, default=CASE_DIR)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run_study(load_case(args.case))
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for pool in report["pools"]:
        for row in pool["comparisons"]:
            baseline = row["greedy"]
            print(f"{pool['roofs']} roofs / limit {row['install_budget']}: greedy "
                  f"{baseline['coverage'][0]} in {baseline['ms_median']} ms "
                  f"({baseline['evaluations']} evals)")
            for group in row["evolution"]:
                print(f"  mutation {group['evaluation_budget']}: {group['worst_buildings_median']} "
                      f"{group['worst_buildings_range']} in {group['ms_median']} ms, "
                      f"joint wins {group['better_and_faster_runs']}/{len(SEEDS)}, "
                      f"at greedy time {group['worst_at_greedy_ms_median']} "
                      f"(wins {group['better_by_greedy_ms_runs']}/{len(SEEDS)})")


if __name__ == "__main__":
    main()
