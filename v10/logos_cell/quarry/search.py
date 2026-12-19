import argparse
import json
from pathlib import Path
from random import Random
from time import monotonic

from .model import (
    CASE_DIR,
    DEFAULT_EVALUATIONS,
    DEFAULT_ROCK_BUDGET_M3,
    MAX_BLOCKS,
    Cluster,
    QuarryModel,
    load_case,
    write_snapshot_file,
)


def greedy(model: QuarryModel, candidates: list[int], limit: int, cap: int) -> Cluster:
    cluster = ()
    pool = candidates
    for _ in range(limit):
        layouts = (tuple(sorted((*cluster, uid))) for uid in pool)
        moves = [(model.score(layout), layout) for layout in layouts]
        eligible = [(score, layout) for score, layout in moves if -score[2] <= cap]
        if not eligible:
            break
        _, cluster = max(eligible, key=lambda item: (item[0][0] / max(1, -item[0][2]), item[0], item[1]))
        pool = sorted(model.frontier(cluster))
    return cluster


def mutate(model: QuarryModel, cluster: Cluster, limit: int, rng: Random) -> Cluster:
    # Remove a block before growing if the cluster is full, or occasionally try a smaller cluster.
    if len(cluster) > 1 and (len(cluster) == limit or rng.random() < .35):
        removed = rng.choice(cluster)
        reduced = tuple(uid for uid in cluster if uid != removed)
        if not model.connected(reduced):
            return cluster
        cluster = reduced
    if len(cluster) < limit:
        frontier = sorted(model.frontier(cluster))
        if frontier:
            cluster = tuple(sorted((*cluster, rng.choice(frontier))))
    return cluster


def evolve(model: QuarryModel, candidates: list[int], limit: int, cap: int, budget: int,
           seed: int, deadline: float) -> dict:
    rng = Random(seed)
    initial = (rng.choice(candidates),)
    scores = {initial: model.score(initial)}
    elite = [initial]
    trace = [[1, scores[initial][0]]]
    for _ in range(budget * 20):
        if len(scores) >= budget:
            break
        if monotonic() >= deadline:
            raise TimeoutError("Quarry search exceeded the task deadline")
        layout = (rng.choice(candidates),) if rng.random() < .25 else mutate(model, rng.choice(elite), limit, rng)
        if layout in scores:
            continue
        score = model.score(layout)
        scores[layout] = score
        if -score[2] > cap:
            continue
        if score > scores[elite[0]]:
            trace.append([len(scores), score[0]])
        elite.append(layout)
        elite.sort(key=lambda item: (scores[item], item), reverse=True)
        del elite[16:]
    return {"layout": elite[0], "evaluations": len(scores), "trace": trace}


def exhaustive(model: QuarryModel, candidates: list[int], limit: int, cap: int, deadline: float) -> dict:
    frontier = {(uid,) for uid in candidates}
    best = ()
    best_score = (-1, -1, 0)
    evaluations = 0
    for _ in range(limit):
        extensions = set()
        for cluster in sorted(frontier):
            if monotonic() >= deadline:
                raise TimeoutError("Exact quarry comparison exceeded the task deadline")
            score = model.score(cluster)
            evaluations += 1
            if -score[2] > cap:
                continue
            if (score, cluster) > (best_score, best):
                best, best_score = cluster, score
            if len(cluster) < limit:
                extensions.update(tuple(sorted((*cluster, uid))) for uid in model.frontier(cluster))
        frontier = extensions
    return {"layout": best, "evaluations": evaluations}


def plan(model: QuarryModel, limit: int, cap: int, budget: int, seed: int, deadline: float = float("inf")) -> dict:
    started = monotonic()
    candidates = model.available(cap)
    if not candidates:
        raise ValueError("The rock budget is below the least expensive eligible block")
    baseline = greedy(model, candidates, limit, cap)
    proposed = evolve(model, candidates, limit, cap, budget, seed, deadline)
    reference = exhaustive(model, candidates, limit, cap, deadline)
    return {
        "engine": "logos-quarry-v1", "case_revision": model.case["revision"],
        "rock_budget_m3": cap, "max_blocks": limit, "seed": seed, "max_evaluations": budget,
        "greedy": model.describe(baseline), "mutation": model.describe(proposed["layout"]),
        "exact": model.describe(reference["layout"]), "evaluations": proposed["evaluations"],
        "exact_evaluations": reference["evaluations"], "trace": proposed["trace"],
        "duration_ms": round((monotonic() - started) * 1000, 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare quarry search strategies on an immutable geodata snapshot.")
    parser.add_argument("--case", type=Path, default=CASE_DIR)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--blocks", type=int, choices=range(1, MAX_BLOCKS + 1), default=4)
    parser.add_argument("--rock-budget", type=int, default=DEFAULT_ROCK_BUDGET_M3)
    parser.add_argument("--evaluations", type=int, default=DEFAULT_EVALUATIONS)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    result = plan(QuarryModel(load_case(args.case)), args.blocks, args.rock_budget, args.evaluations, args.seed)
    write_snapshot_file(args.output, (json.dumps(result, indent=2) + "\n").encode("utf-8"))
    print(*(f"{kind}={result[kind]['coal_t']} t" for kind in ("greedy", "mutation", "exact")))
    print(f"{result['evaluations']} mutations evaluated, {result['exact_evaluations']} reference candidates")


if __name__ == "__main__":
    main()
