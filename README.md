# Logos

Logos is a neuro-symbolic synthesis engine that searches for programs, recurrences and formulas under explicit mathematical constraints. It combines Common Lisp (`SBCL`) AST evolution, `SWI-Prolog` universal constraint verification, SIMD/CUDA numerical evaluation (`C/AVX2`, `CUDA`) and machine-checked `Lean 4` proofs.

**Repository scope:** **`v7` is the primary scientific work** in this repository and holds the verified benchmarks, curated documentation ([`v7/docs/00.INDEX.md`](v7/docs/00.INDEX.md)) and formal proofs ([`proofs/README.md`](proofs/README.md)). All other versions (`v8`, `v9`, `v10`, and `archive.zip` for `v1-v6`) are **exploratory experimental branches and interactive sandboxes** retained for engineering iteration and transparency; they are not presented as validated scientific benchmarks or proof-bearing results.

---

## Primary work: Logos v7

Logos `v7` investigates whether pairing evolutionary AST synthesis with universal, algorithm-agnostic symbolic axioms produces generalizable algorithms from coarse observable signals where unconstrained search overfits.

- **Autonomous algorithm discovery ([`v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md`](v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md)):** Given only 160 short synthetic protein pairs labeled `0` or `1` for homology (zero alignment scores, no algorithm templates) and algorithm-agnostic Prolog invariants (sequence symmetry and sub-exponential DP growth, passing all six classic DP algorithms equally), Logos `v7` autonomously discovers gapped local sequence alignment across three independent seeds (`0.9992` mean AUC on 3.5x longer out-of-distribution flanks, `3/3` symmetric, `1.0000` high-indel AUC). Under the same conditions, unconstrained evolution at equal wall-clock time (`2x` GPU evaluations) degrades to `0.8994` OOD AUC (`1/3` symmetric), and Prolog-filtered random search plateaus at `0.9366`. The discovered recurrences transfer zero-shot to 24 real Swiss-Prot/UniProt proteins, and seed `2026` discovers an 11-node recurrence verified in [`proofs/SmithWaterman.lean`](proofs/SmithWaterman.lean) (`Lean 4.22.0`, zero `sorry`, zero `Classical.choice`) as part of an exact two-parameter Smith-Waterman family (`max(F_{k,c}, c) = k * SW + c`).
- **CPU regression & AST interpreter optimization ([`v7/docs/02.CPU_INTERPRETER_OPTIMIZATION_REPORT.md`](v7/docs/02.CPU_INTERPRETER_OPTIMIZATION_REPORT.md)):** Mtime-keyed Prolog CSV caching (`4.42x - 5.98x`), column-major SoA AVX2 evaluation with exact domain-violation masking (`div/0`, `sqrt<0`, `log<=0`, non-finite, `NaN`, and forbidden target indices returning `1000.0`), zero-copy 3-address `reg3` L1-tiled bytecode (`12.5x - 14.5x` vs legacy AoS AVX2), and two-stage speculative prefix pre-filtering (`40.9x - 43.4x` with `100%` top-1 recall).
- **Curated scientific documentation ([`v7/docs/00.INDEX.md`](v7/docs/00.INDEX.md)):** Unified English index covering verified studies, engineering benchmarks, scoring integrity audits, negative results and explicitly withdrawn historical demos.
- **Machine-checked formal proofs ([`proofs/README.md`](proofs/README.md)):** Standalone `Lean 4.22.0` (`import Std`) proofs for the parametric Smith-Waterman family ([`proofs/SmithWaterman.lean`](proofs/SmithWaterman.lean)) and the Boolean XOR synthesis specification ([`proofs/Boolean.lean`](proofs/Boolean.lean)).

---

## Repository map: core work vs experimental branches

| Version | Status | Scope and starting points |
| --- | --- | --- |
| [**v7 · Synthesis engine**](v7/README.md) | **Primary work** | Core neuro-symbolic engine ([`v7/engine/engine.lisp`](v7/engine/engine.lisp), [`v7/engine/logic.pl`](v7/engine/logic.pl), [`cuda/`](cuda/)), curated scientific reports ([`v7/docs/00.INDEX.md`](v7/docs/00.INDEX.md)), reproducible studies and [Lean 4 proofs](proofs/README.md). |
| [v10 · Logos Cell](v10/README.md) | *Experimental sandbox* | Interactive HTTP/UI playground wrapping v7's Boolean worker plus illustrative geospatial demo maps (`/radio`, `/quarry`). Exploratory service prototype only; not a scientific benchmark. |
| [v9 · Parallel search](v9/README.md) | *Experimental branch* | Exploratory prototypes for search islands ([`v9/src/engine.lisp`](v9/src/engine.lisp)), operator evolution ([`v9/src/meta_evolve.lisp`](v9/src/meta_evolve.lisp)) and persistent memory ([`v9/src/lsma/`](v9/src/lsma/)). |
| [v8 · Symbolic regression](v8/README.md) | *Experimental branch* | Exploratory symbolic-regression scripts ([`v8/experiments/`](v8/experiments/)), generated datasets ([`v8/data/`](v8/data/)) and Prolog constraints ([`v8/prolog/`](v8/prolog/)). |
| [Research notes](notes/00.INDEX.md) | *Design proposals* | Forward-looking architecture notes and open research directions (not implemented benchmarks), including the [Dory 2.0 4B + Logos neuro-symbolic proposal](notes/01.NEURO_SYMBOLIC_DORY_LOGOS_ARCHITECTURE.md). |

[Download the historical archive of versions 1 through 6](archive.zip). See [`tests/SCORING.md`](tests/SCORING.md) for the scoring audit and historical caveats across `v7` through `v9`.

---

## Verify and reproduce (v7 core)

Prerequisites: [SBCL](https://www.sbcl.org/), [SWI-Prolog](https://www.swi-prolog.org/), Python 3.11+ (`numpy` for discovery verification), and optionally [Lean 4.22.0 / Elan](https://lean-lang.org/install/manual/) and CUDA (`nvcc`) for GPU runs. Keep [`shared/`](shared/) alongside the version directories when running Prolog.

```sh
# Scoring, regression and unified integrity checks (v7 core)
python tests/test_scoring.py -v
python tests/test_regression.py -v
python tests/test_unified.py -v
sbcl --noinform --no-sysinit --no-userinit --script v7/tests/domain_smoke.lisp

# Machine-checked Lean 4.22.0 proofs (zero warnings, zero sorry)
cd proofs
lean -DwarningAsError=true Boolean.lean
lean -DwarningAsError=true SmithWaterman.lean
```

To verify or re-run the `v7` protein sequence alignment discovery study end-to-end on CUDA, see [`v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md`](v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md#reproduction-commands).

---

## Optional: try the v10 interactive sandbox locally

The experimental [v10 service](v10/README.md) provides a local HTTP API and illustrative browser playgrounds (`/radio`, `/quarry`, `/docs`) for hands-on exploration of bounded search. It requires [uv](https://docs.astral.sh/uv/), Python 3.11+ (SQLite 3.35+), `sbcl` and `swipl` on `PATH`.

```sh
git clone https://github.com/Lotargo/Logos.git
cd Logos
uv run --project v10 --locked python -m v10.logos_cell
```

With the service running on `http://127.0.0.1:8710`, open:

| Local page | Illustrative sandbox |
| --- | --- |
| [Interactive API](http://127.0.0.1:8710/docs) | Submit a bounded search task (e.g., `boolean.synthesize`) and inspect its inputs, result and verification data. |
| [Radio coverage](http://127.0.0.1:8710/radio) | Exploratory toy siting playground comparing heuristic antenna layouts on Helsinki map data. |
| [Quarry planning](http://127.0.0.1:8710/quarry) | Exploratory block-selection playground in the Powder River Basin under a rock limit. |

### Minimal API example: find XOR starting from OR

In `POST /v1/tasks` on `/docs`, submit:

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

Inspect the result via `GET /v1/tasks/{task_id}`. The [Common Lisp worker](v10/native/worker.lisp) mutates expressions and [SWI-Prolog](v10/native/boolean.pl) evaluates each candidate on all four input pairs (`v7` predicate). With seed `42`, a budget of `1` stops at `["or", "p", "q"]` (`1` mismatch, `best_effort`), while a budget of `128` finds `["xor", "p", "q"]` in `27` evaluations (`0` mismatches, `match`). See [`proofs/Boolean.lean`](proofs/Boolean.lean) for the formal Lean 4 check of this specification.

Run the optional `v10` service tests from the repository root:

```sh
uv run --project v10 --locked python -m unittest discover -s v10/tests -v
```

---

## Giving credit

If you use Logos in a project or publication, we appreciate a mention of [Logos by Lotargo](https://github.com/Lotargo/Logos). For research, please include the version or commit you used. This public credit is optional. [Citation details](CITATION.cff)

## License and data

Logos code and documentation are available under the [MIT License](LICENSE).

The illustrative `v10` sandbox maps and datasets retain their source terms. The [radio sandbox](v10/README.md#radio-coverage-in-helsinki) uses building, elevation and map data from the City of Helsinki under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The [quarry sandbox](v10/README.md#anderson-seam-field-review-in-the-powder-river-basin) uses USGS geology and elevation data, Wyoming DEQ permit boundaries and a cropped satellite scene. Contains modified Copernicus Sentinel data (2026).
