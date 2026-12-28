#include "sonata_cpu_ast.h"
#include "sonata_cpu_ast_internal.h"
#include <math.h>

// =========================================================================
// Runtime SIMD level detection
// =========================================================================
#if defined(_MSC_VER)
#include <intrin.h>
#endif

static int g_forced_level = -1;  // -1 = auto
static int g_max_level = 0;      // detected at first call

static int cpu_has_feature(int leaf, int reg, int bit) {
    int info[4] = {0};
#if defined(_MSC_VER)
    __cpuidex(info, leaf, 0);
#else
    __cpuid_count(leaf, 0, info[0], info[1], info[2], info[3]);
#endif
    switch (reg) {
        case 0: return (info[0] >> bit) & 1; // EAX
        case 1: return (info[1] >> bit) & 1; // EBX
        case 2: return (info[2] >> bit) & 1; // ECX
        case 3: return (info[3] >> bit) & 1; // EDX
        default: return 0;
    }
}

static int cpu_has_osxsave(void) {
    return cpu_has_feature(1, 2, 27);
}

static int cpu_xsave_ymm_enabled(void) {
    if (!cpu_has_osxsave()) return 0;
    unsigned long long xcr0 = _xgetbv(0);
    return ((xcr0 >> 1) & 1) && ((xcr0 >> 2) & 1);
}

static void detect_max_level(void) {
    if (g_max_level > 0) return;

    // Level 3: AVX2 (leaf 7, EBX bit 5) + OS XSAVE YMM
    if (cpu_has_feature(7, 1, 5) && cpu_xsave_ymm_enabled()) {
        g_max_level = 3;
        return;
    }

    // Level 2: AVX (leaf 1, ECX bit 28) + OS XSAVE YMM
    if (cpu_has_feature(1, 2, 28) && cpu_xsave_ymm_enabled()) {
        g_max_level = 2;
        return;
    }

    // Level 1: SSE2 (always on x64)
    g_max_level = 1;
}

int select_level(void) {
    if (g_forced_level >= 0)
        return g_forced_level;
    if (g_max_level == 0)
        detect_max_level();
    return g_max_level;
}

// =========================================================================
// Scalar implementation (level 0, always available)
// =========================================================================
void sonata_eval_scalar(
    const float* data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error)
{
    double sse = 0.0;

    for (int row = 0; row < n_rows; row++) {
        float stack[64];
        int sp = 0;

        for (int i = 0; i < ast_len; i++) {
            int op = opcodes[i];
            switch (op) {
                case AST_OP_ADD: { float b = stack[--sp]; float a = stack[--sp]; stack[sp++] = a + b; break; }
                case AST_OP_SUB: { float b = stack[--sp]; float a = stack[--sp]; stack[sp++] = a - b; break; }
                case AST_OP_MUL: { float b = stack[--sp]; float a = stack[--sp]; stack[sp++] = a * b; break; }
                case AST_OP_DIV: { float b = stack[--sp]; float a = stack[--sp]; stack[sp++] = (b != 0.0f) ? a / b : 0.0f; break; }
                case AST_OP_SIN: { stack[sp - 1] = sinf(stack[sp - 1]); break; }
                case AST_OP_COS: { stack[sp - 1] = cosf(stack[sp - 1]); break; }
                case AST_OP_EXP: { stack[sp - 1] = expf(stack[sp - 1]); break; }
                case AST_OP_LOG: { float v = stack[sp - 1]; stack[sp - 1] = (v > 0.0f) ? logf(v) : 0.0f; break; }
                case AST_OP_SQRT: { float v = stack[sp - 1]; stack[sp - 1] = (v >= 0.0f) ? sqrtf(v) : 0.0f; break; }
                case AST_OP_NEG: { stack[sp - 1] = -stack[sp - 1]; break; }
                case AST_OP_VAR: { stack[sp++] = data[row * n_vars + (int)args[i]]; break; }
                case AST_OP_CONST: { stack[sp++] = args[i]; break; }
            }
        }

        float target = data[row * n_vars + (n_vars - 1)];
        float diff = stack[0] - target;
        sse += (double)diff * (double)diff;
    }

    *out_error = (float)sse;
}

// =========================================================================
// Public API
// =========================================================================
int sonata_cpu_eval_ast_sse(
    const float* data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error)
{
    if (!data || !opcodes || !args || !out_error || n_rows <= 0 || n_vars <= 1 || ast_len <= 0)
        return -1;

    int level = select_level();

    switch (level) {
        case 3: sonata_eval_avx2(data, n_rows, n_vars, opcodes, args, ast_len, out_error); break;
        case 2: sonata_eval_avx(data, n_rows, n_vars, opcodes, args, ast_len, out_error); break;
        case 1: sonata_eval_sse2(data, n_rows, n_vars, opcodes, args, ast_len, out_error); break;
        default: sonata_eval_scalar(data, n_rows, n_vars, opcodes, args, ast_len, out_error); break;
    }
    return 0;
}

int sonata_cpu_eval_ast_sse_batch(
    const float* data, int n_datasets, int n_rows_per_ds, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_errors)
{
    if (!data || !opcodes || !args || !out_errors ||
        n_datasets <= 0 || n_rows_per_ds <= 0 || n_vars <= 1 || ast_len <= 0)
        return -1;

    for (int ds = 0; ds < n_datasets; ds++) {
        int ret = sonata_cpu_eval_ast_sse(
            data + ds * n_rows_per_ds * n_vars,
            n_rows_per_ds, n_vars,
            opcodes, args, ast_len, &out_errors[ds]);
        if (ret != 0) return ret;
    }
    return 0;
}

int sonata_cpu_simd_level(void) {
    detect_max_level();
    return select_level();
}

int sonata_cpu_force_simd_level(int level) {
    if (level < -1 || level > 3)
        return -1;
    g_forced_level = level;
    return 0;
}

// =========================================================================
// SoA masked evaluation (exact invalid handling -> 1000.0f)
// =========================================================================
void sonata_eval_soa_masked_scalar(
    const float* soa_data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error)
{
    const float* target_col = soa_data + (n_vars - 1) * n_rows;
    double sse = 0.0;

    for (int row = 0; row < n_rows; row++) {
        float stack[64];
        int sp = 0;

        for (int i = 0; i < ast_len; i++) {
            int op = opcodes[i];
            switch (op) {
                case AST_OP_ADD: {
                    if (sp < 2) { *out_error = 1000.0f; return; }
                    float b = stack[--sp]; float a = stack[--sp];
                    stack[sp++] = a + b; break;
                }
                case AST_OP_SUB: {
                    if (sp < 2) { *out_error = 1000.0f; return; }
                    float b = stack[--sp]; float a = stack[--sp];
                    stack[sp++] = a - b; break;
                }
                case AST_OP_MUL: {
                    if (sp < 2) { *out_error = 1000.0f; return; }
                    float b = stack[--sp]; float a = stack[--sp];
                    stack[sp++] = a * b; break;
                }
                case AST_OP_DIV: {
                    if (sp < 2) { *out_error = 1000.0f; return; }
                    float b = stack[--sp]; float a = stack[--sp];
                    if (b == 0.0f) { *out_error = 1000.0f; return; }
                    stack[sp++] = a / b; break;
                }
                case AST_OP_SIN: {
                    if (sp < 1) { *out_error = 1000.0f; return; }
                    stack[sp - 1] = sinf(stack[sp - 1]); break;
                }
                case AST_OP_COS: {
                    if (sp < 1) { *out_error = 1000.0f; return; }
                    stack[sp - 1] = cosf(stack[sp - 1]); break;
                }
                case AST_OP_EXP: {
                    if (sp < 1) { *out_error = 1000.0f; return; }
                    stack[sp - 1] = expf(stack[sp - 1]); break;
                }
                case AST_OP_LOG: {
                    if (sp < 1) { *out_error = 1000.0f; return; }
                    float v = stack[sp - 1];
                    if (!(v > 0.0f)) { *out_error = 1000.0f; return; }
                    stack[sp - 1] = logf(v); break;
                }
                case AST_OP_SQRT: {
                    if (sp < 1) { *out_error = 1000.0f; return; }
                    float v = stack[sp - 1];
                    if (!(v >= 0.0f)) { *out_error = 1000.0f; return; }
                    stack[sp - 1] = sqrtf(v); break;
                }
                case AST_OP_NEG: {
                    if (sp < 1) { *out_error = 1000.0f; return; }
                    stack[sp - 1] = -stack[sp - 1]; break;
                }
                case AST_OP_VAR: {
                    if (sp >= 64) { *out_error = 1000.0f; return; }
                    int vi = (int)args[i];
                    if (vi < 0 || vi >= n_vars - 1) { *out_error = 1000.0f; return; }
                    stack[sp++] = soa_data[vi * n_rows + row]; break;
                }
                case AST_OP_CONST: {
                    if (sp >= 64 || !isfinite(args[i])) { *out_error = 1000.0f; return; }
                    stack[sp++] = args[i]; break;
                }
                default:
                    *out_error = 1000.0f;
                    return;
            }
        }
        if (sp != 1 || !isfinite(stack[0])) { *out_error = 1000.0f; return; }
        float diff = stack[0] - target_col[row];
        sse += (double)diff * (double)diff;
    }

    *out_error = isfinite(sse) ? (float)sse : 1000.0f;
}

int sonata_cpu_eval_ast_soa_masked(
    const float* soa_data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error)
{
    if (!soa_data || !opcodes || !args || !out_error ||
        n_rows <= 0 || n_vars <= 1 || ast_len <= 0)
        return -1;

    int level = select_level();
    if (level == 3) {
        sonata_eval_soa_masked_avx2(soa_data, n_rows, n_vars, opcodes, args, ast_len, out_error);
    } else {
        sonata_eval_soa_masked_scalar(soa_data, n_rows, n_vars, opcodes, args, ast_len, out_error);
    }
    return 0;
}

int sonata_cpu_eval_ast_soa_batch(
    const float* soa_data, int n_rows, int n_vars,
    const int* opcodes_all, const float* args_all,
    const int* offsets, const int* lens,
    int n_asts, float* out_errors)
{
    if (!soa_data || !opcodes_all || !args_all || !offsets || !lens || !out_errors ||
        n_rows <= 0 || n_vars <= 1 || n_asts <= 0)
        return -1;

    int level = select_level();
#ifdef _OPENMP
    int use_omp = ((int64_t)n_rows * (int64_t)n_asts >= 200000LL);
    #pragma omp parallel for schedule(static) if(use_omp)
#endif
    for (int k = 0; k < n_asts; k++) {
        int off = offsets[k];
        int len = lens[k];
        if (off < 0 || len <= 0) {
            out_errors[k] = 1000.0f;
            continue;
        }
        if (level == 3) {
            sonata_eval_soa_masked_avx2(
                soa_data, n_rows, n_vars,
                opcodes_all + off, args_all + off, len, &out_errors[k]);
        } else {
            sonata_eval_soa_masked_scalar(
                soa_data, n_rows, n_vars,
                opcodes_all + off, args_all + off, len, &out_errors[k]);
        }
    }
    return 0;
}
