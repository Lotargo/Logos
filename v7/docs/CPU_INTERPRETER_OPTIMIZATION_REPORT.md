# Logos v7: CPU Regression and AST Interpreter Optimization Report

Date: 2026-12-28  
Scope: `v7/engine/regression.pl`, `cuda/sonata_cpu_*.{h,c}`, `cuda/cffi.lisp`, `v7/engine/engine.lisp`.  
Status: CPU optimizations integrated and verified. GPU warp-level ablation (`1 warp = 1 AST`) is deferred.

## Context

Following an analysis of VectorWare's Rust/GPU case study (`hyalite` on Smith-Waterman and the step-by-step BLAKE3 GPU ablation), three engineering patterns mapped directly onto Logos `v7` symbolic regression:

- Eliminate repeated per-call disk I/O in SWI-Prolog (`csv_read_file` on every `regression_censor` call).
- Switch data layout from row-major AoS (strided `_mm256_i32gather_ps` loads) to column-major SoA (linear `_mm256_loadu_ps` loads).
- Keep variable-denominator and domain-error expressions on the fast SIMD path with an exact invalid mask (`div/0`, `sqrt(<0)`, `log(<=0)`, non-finite values, or out-of-range variable indices returning `1000.0`), instead of silently substituting `0.0`.
- Evaluate arbitrary ASTs via a zero-copy 3-address register bytecode with L1-tiled inner loops, reducing per-row interpreter dispatch overhead while parallelizing independent ASTs only above a work threshold.

## Test Environment

All benchmark measurements were executed on a Kaggle CPU worker (no local GPU load, no Colab allocation):

- CPU: Intel(R) Xeon(R) CPU @ 2.20 GHz (2 physical cores, 4 hardware threads, L1d 32 KiB/core, L2 256 KiB/core, L3 55 MiB)
- OS / Toolchain: Linux x86_64, GCC 13.3.0 (`-O3 -mavx2 -mfma -fopenmp`), SWI-Prolog
- Metric: latency in microseconds per AST (`us/AST`), throughput (`AST/s`), node-row evaluations per second (`GNRE/s`), relative error vs scalar `double` reference

## SWI-Prolog Baseline vs Cached CSV (`n_rows = 20`)

Caching `gravity_data.csv` rows in a dynamic Prolog fact keyed by file modification time (`time_file/2`) removes repeated disk parsing while reloading automatically if the dataset file changes.

From the initial CPU ablation run:

| AST | Baseline `v7` | Cached CSV | Speedup |
| --- | ---: | ---: | ---: |
| `gravity_div` | `447.54 us` (`2 234 AST/s`) | `101.23 us` (`9 878 AST/s`) | **4.42x** |
| `linear_nodiv` | `404.67 us` (`2 471 AST/s`) | `67.70 us` (`14 771 AST/s`) | **5.98x** |

From the final combined run (`gravity_div`):

| Label | Latency | Throughput | Penalty |
| --- | ---: | ---: | ---: |
| `prolog_base_gravity` | `423.73 us/AST` | `2 360.0 AST/s` | `0.09` |
| `prolog_cached_gravity` | `90.85 us/AST` | `11 006.8 AST/s` | `0.09` |

## Step-by-Step CPU Ablation (`gravity_div`, AoS to SoA)

| `n_rows` | `scalar` | `sse2_aos` | `avx2_aos` (`v7` base) | `avx2_soa` (linear load) | `avx2_soa_masked` (+ `/0` mask) | `avx2_soa_direct` (ceiling) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 20 | `0.542 us` | `0.332 us` | `0.312 us` | `0.173 us` (1.81x) | `0.152 us` (2.05x) | `0.020 us` (15.7x) |
| 1 000 | `26.22 us` | `16.01 us` | `12.05 us` | `3.18 us` (3.79x) | `2.74 us` (4.40x) | `0.338 us` (35.6x) |
| 10 000 | `262.69 us` | `161.14 us` | `120.46 us` | `31.56 us` (3.82x) | `29.75 us` (4.05x) | `3.37 us` (35.7x) |
| 100 000 | `2 613 us` | `1 614 us` | `1 199 us` | `325 us` (3.69x) | `288 us` (4.17x) | `45.4 us` (26.4x) |
| 1 000 000 | `26 173 us` | `16 220 us` | `12 139 us` | `3 233 us` (3.75x) | `3 009 us` (4.03x) | `633 us` (19.2x) |

Speedups in parentheses are relative to `avx2_aos`. Note that part of the small delta between `avx2_soa` and `avx2_soa_masked` in this ablation came from a narrower `switch` statement without transcendental cases.

For `transcendental` (`sin(m1) + cos(m2) - sqrt(r)`, `n_rows = 10 000`), switching to SoA and replacing the scalar `sqrtf` fallback with `_mm256_sqrt_ps` reduced latency from `348.37 us` (`avx2_aos`) to `191.94 us` (`avx2_soa`, **1.81x**), even while `sinf` and `cosf` remain scalar.

## Generic AST Interpreter Study (SoA + Masked)

To close the gap between the row-by-row RPN `switch` interpreter and hand-written AVX2 without hardcoding specific formulas, the study compared:

- `row8_rpn_switch`: dispatch every 8 rows with an `__m256` RPN stack
- `tiled_rpn_T{64,256,512}`: L1-tiled RPN (dispatch once per tile)
- `tiled_rpn_thr_T256`: direct-threaded computed `goto` dispatch
- `row8_reg3_switch`: 3-address zero-copy register bytecode (no stack pointer, no `OP_VAR` copy, constant folding)
- `tiled_reg3_T{64,128,256,512,1024}`: L1-tiled 3-address zero-copy bytecode
- `tiled_reg3_T256_d`: same with double-precision tile SSE reduction
- `direct_gravity`: hand-written formula ceiling (reference only, not generic)

### `gravity_9` (speedup relative to `row8_rpn_switch`)

| `n_rows` | `row8_rpn_switch` | `tiled_rpn_T256` | `tiled_rpn_thr_T256` | `row8_reg3` | `tiled_reg3_T128` | `direct_gravity` |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 20 | `0.146 us` (1.00x) | `0.144 us` (1.02x) | `0.180 us` (0.81x) | **`0.126 us` (1.16x)** | `0.132 us` (1.11x) | `0.0175 us` (8.35x) |
| 1 000 | `2.603 us` (1.00x) | `1.077 us` (2.42x) | `1.254 us` (2.08x) | `1.982 us` (1.31x) | **`0.630 us` (4.13x)** | `0.244 us` (10.66x) |
| 10 000 | `27.13 us` (1.00x) | `11.08 us` (2.45x) | `12.46 us` (2.18x) | `19.57 us` (1.39x) | **`6.457 us` (4.20x)** | `2.388 us` (11.36x) |
| 100 000 | `278.4 us` (1.00x) | `120.3 us` (2.32x) | `132.3 us` (2.10x) | `199.5 us` (1.40x) | **`66.73 us` (4.17x)** | `34.05 us` (8.18x) |
| 1 000 000 | `2 868 us` (1.00x) | `1 561 us` (1.84x) | `1 728 us` (1.66x) | `2 051 us` (1.40x) | **`796.8 us` (3.60x)** | `708.9 us` (4.05x) |

Key findings from the interpreter study:

- `T = 128` (16 AVX2 vectors per virtual register; 8 KiB for 16 registers) consistently wins across 1K to 1M rows.
- At `n_rows = 1 000 000`, generic `tiled_reg3_T128` reaches `796.8 us` (`11.30 GNRE/s`), which is **89%** of the hand-written `direct_gravity` ceiling (`708.9 us`, `12.70 GNRE/s`).
- Direct-threaded computed `goto` (`tiled_rpn_thr_T256`) was slower than plain `switch` across all tested sizes and was rejected.
- On `n_rows = 20`, tiling overhead gave no gain over `row8_reg3`, and OpenMP on 4 096 heterogeneous ASTs was slower (`2.94 ms` vs `1.01 ms` single-thread). Both tiling and OpenMP therefore use adaptive size thresholds.
- Summing each tile in `double` (`tiled_reg3_T256_d`) reduced `n_rows = 1 000 000` relative error from `1.43e-4` to `1.10e-7` on `gravity_9` and from `3.37e-5` to `2.02e-8` on `mixed_17`.

### Heterogeneous Batch (4 096 ASTs, 4 Distinct Tree Shapes)

| `n_rows` | `row8_rpn` (1T) | `tiled_rpn256` (1T) | `tiled_reg3` (1T) | `tiled_reg3` (OMP 4T) | `tiled_reg3_d` (OMP 4T) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 20 | **`1.01 ms`** | `1.03 ms` (0.99x) | `1.14 ms` (0.89x) | `2.94 ms` (0.34x) | `4.99 ms` (0.20x) |
| 1 000 | `14.71 ms` | `5.12 ms` (2.87x) | `3.24 ms` (4.55x) | `1.42 ms` (10.34x) | **`1.31 ms` (11.26x)** |
| 10 000 | `117.06 ms` | `46.77 ms` (2.50x) | `27.49 ms` (4.26x) | **`11.82 ms` (9.90x)** | `12.18 ms` (9.61x) |
| 100 000 | `1 205.8 ms` | `514.8 ms` (2.34x) | `315.4 ms` (3.82x) | `129.4 ms` (9.32x) | **`128.0 ms` (9.42x)** |

## Combined Final Run: Original `v7` Baseline vs Integrated Stack

The combined stack integrates: SoA linear loads, zero-copy 3-address bytecode with constant folding, algebraic identity folding, `SQR` (`x * x`) and `FMA`/`FMS` fusion, `T = 128` L1-tiled AVX2 loops (fast `row8` path for `n_rows < 32`), double-precision tile SSE reduction, exact invalid masking (`div/0`, `sqrt<0`, `log<=0`, non-finite, out-of-range variable index), vectorized `_mm256_sqrt_ps`, and adaptive OpenMP (`n_rows * n_asts >= 200 000` when compiled with OpenMP).

Compile-time and fusion statistics:

- `compile_rpn_to_reg3_opt` cost on `mixed_17`: **`82.75 ns`**
- `gravity_9`: 9 RPN nodes folded to **3 instructions, 3 registers**
- `mixed_17`: 17 RPN nodes folded to **7 instructions, 7 registers**
- `transcendental`: 8 RPN nodes folded to **5 instructions, 5 registers**

### Single AST Head-to-Head (`opt` = precompiled bytecode, `opt+cmp` = compile included every call)

| AST | `n_rows` | `v7_scalar` | `v7_avx2_aos` | `opt` | `opt+cmp` | `rel_err` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `gravity_9` | 20 | `0.426 us` | `0.251 us` | **`0.157 us` (1.60x)** | `0.218 us` (1.15x) | `1.96e-07` |
| `gravity_9` | 1 000 | `20.75 us` | `9.951 us` | **`0.685 us` (14.53x)** | `0.743 us` (13.39x) | `9.41e-08` |
| `gravity_9` | 10 000 | `205.0 us` | `99.33 us` | **`7.124 us` (13.94x)** | `7.026 us` (14.14x) | `6.31e-08` |
| `gravity_9` | 100 000 | `2 070 us` | `993.9 us` | **`77.25 us` (12.87x)** | `73.66 us` (13.49x) | `7.07e-08` |
| `gravity_9` | 1 000 000 | `22 517 us` | `10 145 us` | **`832.0 us` (12.19x)** | `811.2 us` (12.51x) | `1.10e-07` |
| `mixed_17` | 20 | `0.679 us` | `0.361 us` | **`0.288 us` (1.25x)** | `0.394 us` (0.92x) | `1.18e-08` |
| `mixed_17` | 1 000 | `35.67 us` | `14.62 us` | **`1.538 us` (9.51x)** | `1.665 us` (8.78x) | `9.67e-09` |
| `mixed_17` | 10 000 | `365.6 us` | `148.3 us` | **`15.15 us` (9.78x)** | `16.11 us` (9.20x) | `4.37e-08` |
| `mixed_17` | 100 000 | `3 477 us` | `1 487 us` | **`164.1 us` (9.06x)** | `162.6 us` (9.15x) | `3.45e-08` |
| `mixed_17` | 1 000 000 | `35 189 us` | `15 118 us` | **`1 737 us` (8.70x)** | `1 648 us` (9.17x) | `2.02e-08` |
| `transcendental` | 20 | `0.752 us` | `0.604 us` | **`0.403 us` (1.50x)** | `0.484 us` (1.25x) | `5.66e-08` |
| `transcendental` | 1 000 | `45.23 us` | `30.22 us` | **`14.08 us` (2.15x)** | `14.17 us` (2.13x) | `2.87e-08` |
| `transcendental` | 10 000 | `459.0 us` | `309.8 us` | **`157.8 us` (1.96x)** | `158.9 us` (1.95x) | `2.18e-08` |
| `transcendental` | 100 000 | `4 575 us` | `3 134 us` | **`1 635 us` (1.92x)** | `1 619 us` (1.94x) | `1.73e-08` |
| `transcendental` | 1 000 000 | `46 381 us` | `31 378 us` | **`16 866 us` (1.86x)** | `17 138 us` (1.83x) | `3.58e-08` |

On `gravity_9` (`n_rows = 20`), which previously fell back to Prolog (`423.73 us`) because of the variable denominator `r * r`, the masked SoA engine is **1 944x faster** with per-call compilation (`0.218 us`) and **2 699x faster** precompiled (`0.157 us`).

### Heterogeneous Batch (4 096 ASTs, Adaptive OpenMP)

| `n_rows` | OMP | `v7_avx2_aos` | `opt+cmp` | `opt` (precomp) |
| ---: | :---: | ---: | ---: | ---: |
| 20 | off | `1.11 ms` | **`1.03 ms` (1.08x)** | `1.10 ms` (1.01x) |
| 1 000 | on | `39.06 ms` | `2.40 ms` (16.29x) | **`1.79 ms` (21.83x)** |
| 10 000 | on | `396.94 ms` | `23.95 ms` (16.58x) | **`17.26 ms` (23.00x)** |
| 100 000 | on | `3 939.8 ms` | **`180.44 ms` (21.83x)** | `180.53 ms` (21.82x) |

### Honesty Verification (Domain Violations)

| Case | Legacy `v7_avx2_aos` | Masked SoA Engine |
| --- | ---: | ---: |
| Division by zero | `191.9956` (silent) | `1000.0` |
| `sqrt(-1)` | `9.1902` (silent) | `1000.0` |
| `log(0)` | `1.2531` (silent) | `1000.0` |
| Out-of-range variable index (target col) | unchecked | `1000.0` |

## Limitations and Open Items

- GPU kernel ablation (`1 warp = 1 AST`, warp shuffle reduction, `__any_sync` invalid mask) is deferred; the Kaggle GPU queue remained occupied during this session.
- On tiny datasets (`n_rows = 20`), recompiling the same 17-node AST on every call gives `0.92x` vs `v7_avx2_aos` because the ~83 ns compile pass is comparable to evaluating 20 rows. Reusing compiled bytecode or caching avoids that cost.
- `sin`, `cos`, `exp`, and `log` remain scalar inside the AVX2 kernel; only `sqrt` is vectorized (`_mm256_sqrt_ps`).
- MSVC builds of `sonata_cuda.dll` currently compile without `/openmp`; the batch OpenMP path activates automatically when compiled with OpenMP enabled (for example GCC `-fopenmp`).

## Integrated Files

- `v7/engine/regression.pl`: mtime-keyed CSV row caching (`cached_gravity_data/2`, `load_gravity_rows/2`).
- `cuda/sonata_cpu_ast.h`: added `sonata_cpu_eval_ast_soa_masked` and `sonata_cpu_eval_ast_soa_batch` while keeping existing AoS exports intact.
- `cuda/sonata_cpu_ast_internal.h`: internal declarations for SoA masked scalar and AVX2 kernels.
- `cuda/sonata_cpu_dispatch.c`: scalar masked SoA fallback, public SoA entry points, and adaptive OpenMP batch loop.
- `cuda/sonata_cpu_avx2.c`: `reg3` compiler (constant folding, identity folding, `SQR`/`FMA`/`FMS` fusion), `T = 128` L1-tiled AVX2 kernel, fast `row8` path for `n_rows < 32`, double-precision tile reduction, exact invalid masking, and `_mm256_sqrt_ps`.
- `cuda/cffi.lisp`: Lisp wrappers `aos-to-soa`, `eval-ast-soa-masked`, and `eval-ast-soa-batch`.
- `v7/engine/engine.lisp`: `*sonata-soa-available*`, `*gravity-data-soa*`, and `:regression`/`:target` dispatch to the masked SoA backend while preserving legacy `simd-regression-eligible-p` and `domain_smoke.lisp` behavior.
- `cuda/smoke_test_cpu.c`: added SoA accuracy, SoA batch, and honesty assertions (`div/0`, `sqrt(-1)`, `log(0)`, forbidden target column index).

## Follow-Up: Cross-Repo Universal CPU Optimizations (from `sm75-llm-lab`)

Three platform-independent patterns verified in `sm75-llm-lab` (Qwen4 MoE / Tekken 8) were benchmarked on the same Kaggle CPU worker (`Intel Xeon @ 2.20 GHz`, 2 physical cores / 4 hardware threads, GCC 13.3.0) on top of the `T = 128` SoA `reg3` AVX2 stack:

### Independent Accumulators (`A = 1, 2, 4`) and 2x Unroll

| AST | `n_rows` | `acc1_u1` | `acc2_u1` | `acc4_u1` | `acc4_u2` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `gravity_9` | 1 000 | `0.515 us` (1.00x) | **`0.464 us` (1.11x)** | `0.465 us` (1.11x) | `0.472 us` (1.09x) |
| `gravity_9` | 10 000 | `4.888 us` (1.00x) | **`4.640 us` (1.05x)** | `4.760 us` (1.03x) | `4.761 us` (1.03x) |
| `gravity_9` | 100 000 | `51.50 us` (1.00x) | **`50.10 us` (1.03x)** | `51.00 us` (1.01x) | `50.91 us` (1.01x) |
| `gravity_9` | 1 000 000 | `653.6 us` (1.00x) | **`619.8 us` (1.05x)** | `617.7 us` (1.06x) | `610.9 us` (1.07x) |
| `mixed_17` | 1 000 | `1.363 us` (1.00x) | `1.230 us` (1.11x) | **`1.143 us` (1.19x)** | `1.277 us` (1.07x) |
| `mixed_17` | 10 000 | `12.00 us` (1.00x) | **`11.38 us` (1.05x)** | `11.42 us` (1.05x) | `12.07 us` (0.99x) |
| `mixed_17` | 100 000 | `120.9 us` (1.00x) | **`114.3 us` (1.06x)** | `117.5 us` (1.03x) | `122.2 us` (0.99x) |
| `mixed_17` | 1 000 000 | `1 301 us` (1.00x) | **`1 224 us` (1.06x)** | `1 255 us` (1.04x) | `1 291 us` (1.01x) |

`acc2_u1` (two independent tile SSE accumulators `s0`, `s1`) beat `acc1_u1` across all 8 tested cases (+3% to +11%) and was integrated into `cuda/sonata_cpu_avx2.c`. Manual `2x` unrolling of inner `mul`/`sqr`/`div` loops (`acc4_u2`) regressed on `mixed_17` (`0.99x`) and was rejected.

### Physical Cores vs SMT/Hyper-Threading (`4 096` Heterogeneous ASTs)

| `n_rows` | `1T PASSIVE static` | Best `2T` (physical cores) | Best `4T` (HT/SMT) | Physical vs HT |
| ---: | ---: | ---: | ---: | ---: |
| 20 | `0.218 ms` | **`0.107 ms`** (`ACTIVE static`) | `0.138 ms` | **+29% faster** |
| 1 000 | `2.974 ms` | **`1.473 ms`** (`ACTIVE static`) | `1.997 ms` | **+36% faster** |
| 10 000 | `29.20 ms` | **`15.42 ms`** (`ACTIVE dyn32`) | `19.61 ms` | **+27% faster** |
| 100 000 | `289.9 ms` | **`149.8 ms`** (`PASSIVE dyn32`) | `191.6 ms` | **+28% faster** |

For dense AVX2 batch evaluation, setting `OMP_NUM_THREADS` to the physical core count (and `OMP_WAIT_POLICY=ACTIVE` for small/medium batches) consistently beats SMT/HT threads by 27-36%, matching the Qwen4 MoE finding in `sm75-llm-lab`. OpenMP batch loops now use `schedule(dynamic, 32)`.

### Two-Stage Speculative Pre-Filter (`100 000` rows, `4 096` Heterogeneous ASTs)

Mirrors the speculative-draft + strict-oracle pattern: screen all `n_asts` candidates on a zero-copy prefix (`pre_rows`, e.g. one L1 tile = `128` rows), sort ascending, then run exact full-dataset verification on the `top_k` survivors.

| Noise | `pre_rows` | `top_k` | Full exact | Pre-filter | Speedup | Exact top-1 recall | SSE (true / selected) |
| ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| `0.00` | 128 | 64 | `107.97 ms` | **`2.49 ms`** | **43.40x** | 1 (`2777/2777`) | `0.00 / 0.00` |
| `0.25` | 128 | 64 | `103.16 ms` | **`2.44 ms`** | **42.23x** | 1 (`1479/1479`) | `4176.12 / 4176.12` |
| `1.00` | 128 | 64 | `107.44 ms` | **`2.63 ms`** | **40.87x** | 1 (`2499/2499`) | `66817.97 / 66817.97` |
| `0.00` | 128 | 256 | `107.97 ms` | `7.41 ms` | 14.56x | 1 | `0.00 / 0.00` |
| `1.00` | 512 | 64 | `107.44 ms` | `2.96 ms` | 36.35x | 1 | `66817.97 / 66817.97` |

Caveats and invalid measurement note:

- All 12/12 tested configurations achieved exact top-1 recall on uniformly shuffled rows. If an input CSV is sorted by a feature, rows must be shuffled once on SoA load before applying a prefix pre-filter.
- The 128 B vs +4 B alignment microbenchmark in the same run was invalidated by dead-code elimination under `GCC -O3` (`0.000 us` readings) and is excluded from conclusions.
- Integrated via `sonata_cpu_eval_ast_soa_prefilter` (`cuda/sonata_cpu_ast.h`, `cuda/sonata_cpu_dispatch.c`), internal `*_prefix` helpers (`stride_rows` = full dataset row count, explicit `out_valid` flag so domain-invalid `1000.0` candidates never outrank valid ASTs with raw `SSE > 1000.0`), `eval-ast-soa-prefilter` (`cuda/cffi.lisp`), and regression checks in `cuda/smoke_test_cpu.c`.
