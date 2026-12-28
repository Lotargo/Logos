#pragma once
#include <stdint.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

#define AST_OP_ADD    1
#define AST_OP_SUB    2
#define AST_OP_MUL    3
#define AST_OP_DIV    4
#define AST_OP_SIN    5
#define AST_OP_COS    6
#define AST_OP_EXP    7
#define AST_OP_LOG    8
#define AST_OP_SQRT   9
#define AST_OP_NEG    10
#define AST_OP_VAR    11
#define AST_OP_CONST  12

// CPU SIMD-accelerated AST eval. Selects best available SIMD (AVX2 > SSE2 > scalar).
// Returns 0 on success, -1 if SIMD feature unavailable at runtime.
EXPORT int sonata_cpu_eval_ast_sse(
    const float* data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error);

// Batch: same AST against multiple independent datasets (AoS).
EXPORT int sonata_cpu_eval_ast_sse_batch(
    const float* data, int n_datasets, int n_rows_per_ds, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_errors);

// SoA (column-major: soa_data[var_idx * n_rows + row], last column = target).
// Uses zero-copy 3-address register bytecode (const fold, SQR/FMA/FMS fusion),
// L1-tiled T=128 AVX2 loops (fast row8 path for n_rows < 32), double-precision
// tile SSE reduction, and exact invalid masking (div/0, sqrt<0, log<=0,
// non-finite intermediates/output, or out-of-range var index -> 1000.0f).
EXPORT int sonata_cpu_eval_ast_soa_masked(
    const float* soa_data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error);

// Batch: evaluate n_asts independent ASTs against one SoA dataset.
// opcodes_all / args_all hold concatenated RPN arrays indexed by offsets[k], lens[k].
// out_errors[k] receives SSE or 1000.0f if invalid.
EXPORT int sonata_cpu_eval_ast_soa_batch(
    const float* soa_data, int n_rows, int n_vars,
    const int* opcodes_all, const float* args_all,
    const int* offsets, const int* lens,
    int n_asts, float* out_errors);

// Two-stage speculative pre-filter over a population of independent ASTs.
// Stage 1 evaluates all n_asts on the first pre_rows (zero-copy prefix of SoA).
// Stage 2 runs exact full n_rows evaluation on the top_k survivors.
// Writes up to top_k (min(top_k, n_asts)) pairs sorted ascending by exact full SSE
// into out_indices / out_errors. Shuffle dataset rows once on load if input is sorted.
EXPORT int sonata_cpu_eval_ast_soa_prefilter(
    const float* soa_data, int n_rows, int n_vars,
    const int* opcodes_all, const float* args_all,
    const int* offsets, const int* lens,
    int n_asts, int pre_rows, int top_k,
    int* out_indices, float* out_errors);

// SIMD level constants
#define SIMD_LEVEL_SCALAR  0
#define SIMD_LEVEL_SSE2    1
#define SIMD_LEVEL_AVX     2
#define SIMD_LEVEL_AVX2    3

// Query available SIMD level: 0=scalar, 1=SSE2, 2=AVX, 3=AVX2
EXPORT int sonata_cpu_simd_level(void);

// Force SIMD level (0=scalar, 1=SSE2, 2=AVX, 3=AVX2). -1 = auto. Returns 0 on success.
EXPORT int sonata_cpu_force_simd_level(int level);
