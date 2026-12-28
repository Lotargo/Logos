# Logos v7: Neuro-Symbolic Synthesis Engine

Status: **Primary scientific work**  
Documentation index: [`docs/00.INDEX.md`](docs/00.INDEX.md) | Formal proofs: [`../proofs/README.md`](../proofs/README.md) | Scoring audit: [`../tests/SCORING.md`](../tests/SCORING.md)

Logos `v7` is a native neuro-symbolic synthesis engine combining **Common Lisp (`SBCL`)** AST evolution, **SWI-Prolog** constraint verification, **C/AVX2 and CUDA** numerical evaluation (`cuda/`), and **Lean 4** formal verification (`../proofs/`).

---

## Architecture

```mermaid
flowchart TD
    subgraph Lisp["Common Lisp Generator (SBCL)"]
        Seed["Seed / Grammar AST"] --> Islands["Evolutionary Islands (sb-thread)"]
        Islands --> Cand["Candidate AST (S-expression)"]
    end

    subgraph Prolog["Universal Constraint Censor (SWI-Prolog)"]
        Cand -->|"Persistent IPC pipe (1.0s timeout)"| Daemon["daemon.pl"]
        Daemon --> Rules["Domain & Invariant Rules (rules.pl / dp_axioms.pl)"]
        Rules --> Verdict["ACCEPT / REJECT + Penalty"]
    end

    subgraph Native["Numerical Accelerator (C/AVX2 & CUDA)"]
        Cand -->|"CFFI / sb-alien"| RPN["RPN / 3-address reg3 bytecode"]
        RPN --> Eval["SoA Masked AVX2 (sonata_cuda.dll) or SM75 CUDA Batch DP"]
        Eval --> Score["Exact SSE / Binary Homology AUC"]
    end

    Verdict --> Islands
    Score --> Islands
    Islands --> Winner["Discovered Program / Recurrence"]
    Winner --> Lean["Machine-Checked Proof (Lean 4.22.0)"]
```

### Core Components

1. **Common Lisp AST generator (`engine/engine.lisp`):** represents candidate programs directly as S-expressions, avoiding parse/unparse overhead during mutation, arity-aware tree growth, subtree crossover, and multi-threaded island search.
2. **SWI-Prolog constraint censor (`engine/daemon.pl`, `engine/rules.pl`, `experiments/protein_dp_discovery/dp_axioms.pl`):** validates structural and mathematical invariants over persistent `stdin`/`stdout` pipes with a 1.0-second Lisp-side timeout (`sb-ext:with-timeout`) and automatic daemon recovery.
3. **Native SIMD/CUDA numerical evaluator (`../cuda/sonata_cpu_avx2.c`, `../cuda/sonata_cpu_dispatch.c`, `experiments/protein_dp_discovery/dp_gpu_eval.cu`):**
   - For `:regression`: column-major SoA AVX2 3-address register bytecode (`T = 128` L1 tiles, dual SSE accumulators, register reuse, `SQR`/`FMA`/`FMS` fusion, adaptive OpenMP, optional two-stage prefix pre-filtering) with exact invalid masking (`div/0`, `sqrt<0`, `log<=0`, `NaN`, non-finite values, and forbidden target indices return `1000.0`). Falls back cleanly to `engine/regression.pl` (mtime-keyed CSV cache) when the native DLL is unavailable.
   - For 2D sequence DP discovery: batched SM75 CUDA evaluator (`dp_gpu_eval.cu`) scoring candidate DP recurrences on binary homology labels.
4. **Formal verification (`../proofs/`):** standalone `Lean 4.22.0` (`import Std`, zero `sorry`, zero `Classical.choice`) proofs verifying key discovered theorems and specifications independently of the search engine.

---

## Verified Studies and Curated Documentation

All scientific reports, engineering benchmarks, audits, negative results, and withdrawn historical demos are cataloged in [`docs/00.INDEX.md`](docs/00.INDEX.md):

| Document | Status | Highlight |
| --- | --- | --- |
| [`docs/01.PROTEIN_DP_DISCOVERY_REPORT.md`](docs/01.PROTEIN_DP_DISCOVERY_REPORT.md) | **Verified** | Autonomous discovery of gapped local protein alignment DP from binary `{0, 1}` labels alone (`0.9992` mean OOD AUC across 3 seeds vs `0.8994` for equal-wall-clock unconstrained evolution and `0.9366` for Prolog-only random search; zero-shot check on 24 real Swiss-Prot proteins; Lean 4 proof in [`../proofs/SmithWaterman.lean`](../proofs/SmithWaterman.lean)). |
| [`docs/02.CPU_INTERPRETER_OPTIMIZATION_REPORT.md`](docs/02.CPU_INTERPRETER_OPTIMIZATION_REPORT.md) | **Engineering Benchmark** | `4.42x - 5.98x` SWI-Prolog CSV caching speedup, `12.5x - 14.5x` masked SoA `reg3` AVX2 speedup over legacy AoS AVX2, and `40.9x - 43.4x` two-stage prefix pre-filtering (`100%` top-1 recall). |
| [`docs/03.INTEGRITY_REPORT.md`](docs/03.INTEGRITY_REPORT.md) | **Audit** | Post-audit record of removed scoring overrides, template-leakage fixes, and remaining domain limitations. |
| [`docs/04.TOFFOLI_EXPERIMENT.md`](docs/04.TOFFOLI_EXPERIMENT.md) | **Negative Result (Historical)** | 3-qubit Toffoli evolutionary plateau at `F = 0.75` plus independent Python verification of 6-CNOT decompositions. |

Historical pre-audit diagnostic charts (`docs/assets/throughput.png`, `docs/assets/latency.png`, `docs/assets/convergence.png`) remain archived under `docs/assets/`; see [`../tests/SCORING.md`](../tests/SCORING.md) and [`docs/00.INDEX.md`](docs/00.INDEX.md) for historical provenance caveats.

---

## Directory Layout

| Path | Contents |
| --- | --- |
| [`engine/engine.lisp`](engine/engine.lisp) | Multi-island evolutionary AST mutator, crossover, ADF library, and Prolog/Sonata dispatch. |
| [`engine/daemon.pl`](engine/daemon.pl), [`engine/rules.pl`](engine/rules.pl) | Persistent SWI-Prolog worker and domain rule dispatcher (`arithmetic.pl`, `calculus.pl`, `quantum.pl`, `multidim.pl`, `relativity.pl`, `thermo.pl`, `holography.pl`, `logic.pl`, `regression.pl`, `hardware.pl`). |
| [`engine/curry_howard.lisp`](engine/curry_howard.lisp), [`engine/curry_howard.pl`](engine/curry_howard.pl) | Dependent-type proof-wrapper prototype in Lisp and Prolog. |
| [`engine/verilog_emitter.lisp`](engine/verilog_emitter.lisp), [`hardware/`](hardware/) | Boolean-to-Verilog lowering prototype (`synth_logic.v`, `synth_hardware.v`). |
| [`experiments/protein_dp_discovery/`](experiments/protein_dp_discovery/) | Reproducible 3-seed, 5-arm protein alignment DP discovery suite (`run_experiment.ps1`). |
| [`tests/domain_smoke.lisp`](tests/domain_smoke.lisp) | Fast domain acceptance and negative-control smoke checks. |
| [`docs/`](docs/00.INDEX.md) | Curated English scientific documentation (`00.INDEX.md` through `09.WARP_DRIVE_EXPERIMENT.md`). |

---

## Local Setup and Verification

Prerequisites: `sbcl`, `swipl` (SWI-Prolog), Python 3.11+ (`numpy` for discovery scripts), and optionally `Lean 4.22.0` (`elan`) and CUDA (`nvcc`) for GPU builds. Run all commands from the repository root:

```sh
# 1. Domain smoke checks (SBCL + SWI-Prolog)
sbcl --noinform --no-sysinit --no-userinit --script v7/tests/domain_smoke.lisp

# 2. Scoring, regression and unified integrity suites
python tests/test_scoring.py -v
python tests/test_regression.py -v
python tests/test_unified.py -v

# 3. Machine-checked Lean 4.22.0 proofs
cd proofs
lean -DwarningAsError=true Boolean.lean
lean -DwarningAsError=true SmithWaterman.lean
```

To run the standalone CLI search on an example AST:

```sh
sbcl --script v7/engine/engine.lisp --base "(matmul m2x3 m3x2)" --iterations 500
```

To verify the protein DP discovery experiment (saved 3-seed results, Prolog axiom self-test, 23 461-pair isomorphism check, 400-aa phase audit, 24-protein Swiss-Prot zero-shot check, and Lean 4 proof):

```powershell
powershell -ExecutionPolicy Bypass -File v7/experiments/protein_dp_discovery/run_experiment.ps1 -VerifyOnly
```
