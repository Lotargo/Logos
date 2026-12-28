#pragma once
#include "sonata_cpu_ast.h"
// Internal: each SIMD level implements this eval function.
// Compiled separately with the appropriate arch flag.
// All: data[n_rows * n_vars] row-major, last column = target.
void sonata_eval_scalar(const float* data, int n_rows, int n_vars,
                        const int* opcodes, const float* args, int ast_len,
                        float* out_error);

void sonata_eval_sse2(const float* data, int n_rows, int n_vars,
                      const int* opcodes, const float* args, int ast_len,
                      float* out_error);

void sonata_eval_avx(const float* data, int n_rows, int n_vars,
                     const int* opcodes, const float* args, int ast_len,
                     float* out_error);

void sonata_eval_avx2(const float* data, int n_rows, int n_vars,
                      const int* opcodes, const float* args, int ast_len,
                      float* out_error);

// SoA masked evaluation helpers (data[var_idx * stride_rows + row], last col = target).
// When out_valid != NULL, sets *out_valid = 1 for finite domain-valid SSE, 0 on error.
void sonata_eval_soa_masked_scalar(const float* soa_data, int n_rows, int n_vars,
                                   const int* opcodes, const float* args, int ast_len,
                                   float* out_error);

void sonata_eval_soa_masked_scalar_prefix(const float* soa_data, int eval_rows, int stride_rows, int n_vars,
                                          const int* opcodes, const float* args, int ast_len,
                                          float* out_error, int* out_valid);

void sonata_eval_soa_masked_avx2(const float* soa_data, int n_rows, int n_vars,
                                 const int* opcodes, const float* args, int ast_len,
                                 float* out_error);

void sonata_eval_soa_masked_avx2_prefix(const float* soa_data, int eval_rows, int stride_rows, int n_vars,
                                        const int* opcodes, const float* args, int ast_len,
                                        float* out_error, int* out_valid);
