import argparse
import json
from collections.abc import Callable, Generator
from dataclasses import dataclass
from itertools import combinations, islice, product
from math import isfinite
from pathlib import Path
from random import Random
from time import monotonic

from .model import (
    AZIMUTHS,
    CASE_DIR,
    DEFAULT_INSTALL_BUDGET,
    MASTS,
    MAX_EVALUATIONS,
    MAX_TOWERS,
    OPTIONS_PER_SITE,
    CoverageModel,
    load_case,
)

MUTATION_ATTEMPTS_PER_BATCH = 24


@dataclass(frozen=True)
class SearchRun:
    layout: tuple[int, ...]
    score: tuple[int, int, int]
    evaluations: int
    duration_ms: float
    trace: list[list[int]]
    adopted_seed: bool = False


class GreedyDeadline(TimeoutError):
    def __init__(self, evaluations: int):
        super().__init__("Greedy radio search exceeded the task deadline")
        self.evaluations = evaluations


def roof(option: int) -> int:
    return option // OPTIONS_PER_SITE


def remaining_cost(model: CoverageModel, occupied: set[int], count: int) -> int:
    available = (model.roof_costs[site] for site in model.cheapest_roofs if site not in occupied)
    return sum(islice(available, count))


def check_budget(model: CoverageModel, towers: int, install_budget: int) -> None:
    if towers > len(model.site_ids) or remaining_cost(model, set(), towers) > install_budget:
        raise ValueError("The installation budget cannot fund the requested number of roofs")


def greedy_steps(model: CoverageModel, towers: int, install_budget: int, deadline: float,
                 batch_size: int | None = None) -> Generator[int, None, SearchRun]:
    started = monotonic()
    check_budget(model, towers, install_budget)
    layout = ()
    evaluations = 0
    for step in range(towers):
        used = {roof(option) for option in layout}
        budget_left = install_budget - model.layout_cost(layout)
        remaining = {site: remaining_cost(model, used | {site}, towers - step - 1)
                     for site in range(len(model.site_ids)) if site not in used}
        best_score = None
        for option, cost in enumerate(model.costs):
            site = roof(option)
            if site not in remaining or cost + remaining[site] > budget_left:
                continue
            if monotonic() >= deadline:
                raise GreedyDeadline(evaluations)
            candidate = tuple(sorted((*layout, option)))
            score = model.score(candidate)
            evaluations += 1
            if best_score is None or score > best_score:
                best, best_score = candidate, score
            if batch_size is not None and evaluations % batch_size == 0:
                yield evaluations
        layout = best
    completed = monotonic()
    if completed > deadline:
        raise GreedyDeadline(evaluations)
    return SearchRun(layout, best_score, evaluations, (completed - started) * 1000, [])


def greedy(model: CoverageModel, towers: int, install_budget: int, deadline: float = float("inf")) -> SearchRun:
    steps = greedy_steps(model, towers, install_budget, deadline)
    try:
        next(steps)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Unbatched greedy search unexpectedly yielded")


def mutate(layout: tuple[int, ...], sites: int, rng: Random) -> tuple[int, ...]:
    changed = list(layout)
    position = rng.randrange(len(layout))
    site, option = divmod(layout[position], OPTIONS_PER_SITE)
    mast, direction = divmod(option, len(AZIMUTHS))
    choice = rng.random()
    if choice < 0.37:
        direction = (direction + rng.choice((-1, 1))) % len(AZIMUTHS)
    elif choice < 0.57:
        mast = 1 - mast
    else:
        occupied = {roof(value) for value in layout}
        if len(occupied) < sites:
            site = rng.choice([idx for idx in range(sites) if idx not in occupied])
        mast = rng.randrange(len(MASTS))
        direction = rng.randrange(len(AZIMUTHS))
    changed[position] = site * OPTIONS_PER_SITE + mast * len(AZIMUTHS) + direction
    return tuple(sorted(changed))


def random_layout(model: CoverageModel, towers: int, install_budget: int, rng: Random) -> tuple[int, ...]:
    for _ in range(6):
        sites = sorted(rng.sample(range(len(model.site_ids)), towers))
        layout = tuple(site * OPTIONS_PER_SITE + rng.randrange(OPTIONS_PER_SITE) for site in sites)
        if model.layout_cost(layout) <= install_budget:
            return layout
    # The cheapest roofs with short masts are feasible by construction.
    return tuple(site * OPTIONS_PER_SITE + rng.randrange(len(AZIMUTHS))
                 for site in sorted(model.cheapest_roofs[:towers]))


def evolutionary(model: CoverageModel, towers: int, install_budget: int, budget: int | None, seed: int,
                 deadline: float = float("inf"), *, initial_run: SearchRun | None = None,
                 poll_seed: Callable[[], SearchRun | None] | None = None) -> SearchRun:
    started = monotonic()
    check_budget(model, towers, install_budget)
    if budget is None and not isfinite(deadline):
        raise ValueError("An unbounded evaluation count requires a finite deadline")
    rng = Random(seed)
    if initial_run is None:
        initial = random_layout(model, towers, install_budget, rng)
        initial_score = model.score(initial)
        evaluations = 1
        if monotonic() > deadline:
            raise TimeoutError("Initial radio layout exceeded the task deadline")
    else:
        initial, initial_score = initial_run.layout, initial_run.score
        evaluations = 0
    scores = {initial: initial_score}
    elite = [initial]
    trace = [[evaluations, initial_score[0], round((monotonic() - started) * 1_000_000)]]
    attempts = 0
    adopted_seed = False
    while budget is None or (evaluations < budget and attempts < budget * 15):
        if monotonic() >= deadline:
            if budget is not None:
                raise TimeoutError("Evolutionary radio search exceeded the task deadline")
            break
        attempts += 1
        if poll_seed is not None and attempts % MUTATION_ATTEMPTS_PER_BATCH == 0:
            offered = poll_seed()
            now = monotonic()
            if now >= deadline:
                break
            if offered is not None and offered.score > scores[elite[0]]:
                scores[offered.layout] = offered.score
                elite.insert(0, offered.layout)
                del elite[16:]
                trace.append([evaluations, offered.score[0], round((now - started) * 1_000_000)])
                adopted_seed = True
        if rng.random() < 0.12:
            layout = random_layout(model, towers, install_budget, rng)
        else:
            parent = rng.choice(elite)
            layout = mutate(parent, len(model.site_ids), rng)
            if rng.random() < 0.25:
                layout = mutate(layout, len(model.site_ids), rng)
        if layout in scores or model.layout_cost(layout) > install_budget:
            continue
        score = model.score(layout)
        timestamp = monotonic()
        if timestamp > deadline:
            if budget is not None:
                raise TimeoutError("Evolutionary radio search exceeded the task deadline")
            break
        evaluations += 1
        if score > scores[elite[0]]:
            trace.append([evaluations, score[0], round((timestamp - started) * 1_000_000)])
        scores[layout] = score
        elite.append(layout)
        elite.sort(key=scores.__getitem__, reverse=True)
        del elite[16:]
    return SearchRun(elite[0], scores[elite[0]], evaluations, (monotonic() - started) * 1000, trace, adopted_seed)


def plan_radio(model: CoverageModel, towers: int, install_budget: int, budget: int, seed: int,
               deadline: float = float("inf")) -> dict:
    baseline = greedy(model, towers, install_budget, deadline)
    result = evolutionary(model, towers, install_budget, budget, seed, deadline)
    return {
        "engine": "logos-radio-v2", "case_revision": model.case["revision"], "install_budget": install_budget,
        "plan": model.describe(result.layout), "baseline": model.describe(baseline.layout),
        "evaluations": result.evaluations, "baseline_evaluations": baseline.evaluations, "trace": result.trace,
        "duration_ms": round(result.duration_ms, 2), "baseline_duration_ms": round(baseline.duration_ms, 2),
    }


def exhaustive(model: CoverageModel, towers: int, install_budget: int) -> dict:
    check_budget(model, towers, install_budget)
    best_score = None
    count = 0
    for sites in combinations(range(len(model.site_ids)), towers):
        if sum(model.roof_costs[site] for site in sites) > install_budget:
            continue
        for settings in product(range(OPTIONS_PER_SITE), repeat=towers):
            layout = tuple(site * OPTIONS_PER_SITE + option for site, option in zip(sites, settings, strict=True))
            if model.layout_cost(layout) > install_budget:
                continue
            score = model.score(layout)
            count += 1
            if best_score is None or score > best_score:
                best, best_score = layout, score
    return {"plan": model.describe(best), "evaluations": count}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a reproducible radio planning comparison.")
    parser.add_argument("--case", type=Path, default=CASE_DIR)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--towers", type=int, choices=range(1, MAX_TOWERS + 1), default=4)
    parser.add_argument("--budget", type=int, choices=range(1, MAX_EVALUATIONS + 1), default=1200, metavar="EVALUATIONS")
    parser.add_argument("--install-budget", type=int, default=DEFAULT_INSTALL_BUDGET, metavar="UNITS")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--exact", action="store_true", help="Enumerate feasible layouts, suited to a reduced case.")
    args = parser.parse_args()
    started = monotonic()
    model = CoverageModel(load_case(args.case))
    prep_ms = round((monotonic() - started) * 1000, 2)
    result = plan_radio(model, args.towers, args.install_budget, args.budget, args.seed)
    report = {"towers": args.towers, "seed": args.seed, "budget": args.budget, "prep_ms": prep_ms, "result": result}
    if args.exact:
        report["exact"] = exhaustive(model, args.towers, args.install_budget)
    report["elapsed_ms"] = round((monotonic() - started) * 1000)
    args.output.write_text(json.dumps(report, separators=(",", ":")), encoding="utf-8")
    print(f"{model.case['revision']}: {len(model.buildings)} buildings, {result['plan']['coverage']} covered by scenario")


if __name__ == "__main__":
    main()
