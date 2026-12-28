# Logos

Logos searches for programs, formulas and plans that satisfy a set of constraints. You define what a good answer looks like, which operations the search can use and how many candidates it can try.

In a Boolean synthesis task, the input is a truth table and the output is an expression. In a radio planning task, the input is a map and an installation budget. The output is a set of rooftop sites and antenna settings, with coverage estimates for three scenarios.

## Try Logos locally

The [v10 service](v10/README.md) includes two interactive maps and an HTTP API. The example datasets ship with the repository.

Install [uv](https://docs.astral.sh/uv/), Python 3.11 or later with SQLite 3.35 or later, [SBCL](https://www.sbcl.org/) and [SWI-Prolog](https://www.swi-prolog.org/). Make sure `sbcl` and `swipl` are on your `PATH`.

```sh
git clone https://github.com/Lotargo/Logos.git
cd Logos
uv run --project v10 --locked python -m v10.logos_cell
```

With the service running, open one of these pages on your machine.

| Local page | Experiment |
| --- | --- |
| [Radio coverage](http://127.0.0.1:8710/radio) | Choose a tower count and a budget. Compare antenna layouts on a map of Helsinki. |
| [Quarry planning](http://127.0.0.1:8710/quarry) | Select blocks in the Powder River Basin. Compare a greedy plan and a mutation search with an exact solution under the same rock limit. |
| [Interactive API](http://127.0.0.1:8710/docs) | Submit a task and inspect its inputs, result and verification data. |

## Find XOR starting from OR

In the interactive API, expand `POST /v1/tasks`, choose **Try it out**, paste the request below and select **Execute**.

```json
{
  "operation": "boolean.synthesize",
  "input": {
    "seed_ast": ["or", "p", "q"],
    "truth_table": [false, true, true, false]
  },
  "max_evaluations": 128,
  "seed": 42
}
```

Copy the returned `task_id` into `GET /v1/tasks/{task_id}` and run it until the task finishes. Look for `result.outcome` and `result.verification.mismatches`.

The starting expression gets one row wrong. When both inputs are true, OR returns true and the target requires false. The [Common Lisp worker](v10/native/worker.lisp) mutates expressions and [SWI-Prolog](v10/native/boolean.pl) evaluates each candidate on all four input pairs. XOR is one of the allowed operators.

Try the same request with `max_evaluations` set to 1. In a local run with seed 42, the two budgets produced these results.

| Budget | Evaluations used | Expression | Mismatches | Outcome |
| ---: | ---: | --- | ---: | --- |
| 1 | 1 | `["or", "p", "q"]` | 1 | `best_effort` |
| 128 | 27 | `["xor", "p", "q"]` | 0 | `match` |

The search stops on an exact match. If it runs out of evaluations first, it returns the closest candidate it found.

The [public Lean proofs](proofs/README.md) show why four rows cover every pair of Boolean inputs, check the XOR candidate and give a counterexample for OR.

## Autonomous algorithm discovery

Beyond truth-table synthesis, Logos pairs Common Lisp AST search with universal SWI-Prolog axioms, batched CUDA evaluation and Lean 4 verification to discover generalizable algorithms from coarse observable signals.

In the [v7 protein sequence alignment discovery study](v7/docs/PROTEIN_DP_DISCOVERY_REPORT.md), Logos receives only 160 short sequence pairs labeled `0` or `1` for homology (zero alignment scores, no algorithm templates) alongside algorithm-agnostic Prolog invariants (sequence symmetry and sub-exponential DP growth). Across three independent seeds, neither unconstrained evolution at equal wall-clock time (`0.8994` mean AUC on 3.5x longer flanks, `1/3` symmetric) nor Prolog-filtered random search (`0.9366` OOD AUC) solves the task. Full Logos reaches `0.9992` mean OOD AUC (`3/3` symmetric gapped local alignment), transfers zero-shot to 24 real Swiss-Prot proteins, and independently discovers an 11-node recurrence verified in [Lean 4](proofs/SmithWaterman.lean) as part of an exact parametric Smith-Waterman family (`max(F_{k,c}, c) = k * SW + c`).

Read the full report with methodology, negative-control logs, Lean 4 proof and reproduction scripts in [v7/docs/PROTEIN_DP_DISCOVERY_REPORT.md](v7/docs/PROTEIN_DP_DISCOVERY_REPORT.md).

## Explore the code

| Version | Where to start |
| --- | --- |
| [v10 · Logos Cell](v10/README.md) | [Task definitions](v10/logos_cell/contract.py), [HTTP routes](v10/logos_cell/service.py) and [integration tests](v10/tests/test_cell.py). The Boolean worker uses v7. |
| [v9 · Parallel search](v9/README.md) | [Search islands](v9/src/engine.lisp), [operator evolution](v9/src/meta_evolve.lisp) and [persistent memory](v9/src/lsma/). |
| [v8 · Symbolic regression](v8/README.md) | [Experiments](v8/experiments/) with [generated datasets](v8/data/) and [Prolog constraints](v8/prolog/). |
| [v7 · Synthesis engine](v7/README.md) | [Expression generation and mutation](v7/engine/engine.lisp) in Common Lisp and [Boolean evaluation](v7/engine/logic.pl) in Prolog. |

[Download the archive of versions 1 through 6](archive.zip).

## Reproduce a run

Record the commit, input data revision, allowed operators, seed and evaluation budget. Compare the candidate against the original task. A Boolean truth table covers every input for two variables. A formula fitted to a finite dataset still needs testing on new data.

See the [scoring audit and regression checks](tests/SCORING.md) for historical results that need rechecking and commands for v7 through v9. Keep [shared](shared/) alongside the version directories when running Prolog.

Run the service tests from the repository root.

```sh
uv run --project v10 --locked python -m unittest discover -s v10/tests -v
```

## Giving credit

If you use Logos in a project or publication, we’d appreciate a mention of [Logos by Lotargo](https://github.com/Lotargo/Logos). For research, please include the version or commit you used. This public credit is optional. [Citation details](CITATION.cff)

## License and data

Logos code and documentation are available under the [MIT License](LICENSE).

The example maps and datasets retain their source terms. The [radio example](v10/README.md#radio-coverage-in-helsinki) uses building, elevation and map data from the City of Helsinki under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The [quarry example](v10/README.md#anderson-seam-field-review-in-the-powder-river-basin) uses USGS geology and elevation data, Wyoming DEQ permit boundaries and a cropped satellite scene. Contains modified Copernicus Sentinel data (2026).
