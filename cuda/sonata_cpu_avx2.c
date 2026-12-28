#include "sonata_cpu_ast_internal.h"
#include <immintrin.h>
#include <math.h>

void sonata_eval_avx2(
    const float* data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error)
{
    __m256 sse = _mm256_setzero_ps();
    int stride = n_vars;

    __m256i gather_base = _mm256_set_epi32(
        7 * stride, 6 * stride, 5 * stride, 4 * stride,
        3 * stride, 2 * stride, stride, 0);

    for (int row = 0; row < n_rows; row += 8) {
        int remaining = n_rows - row;
        int batch = remaining < 8 ? remaining : 8;
        int use_gather = (batch == 8);

        __m256 stack[64];
        int sp = 0;

        for (int i = 0; i < ast_len; i++) {
            int op = opcodes[i];
            switch (op) {
                case AST_OP_ADD: {
                    __m256 b = stack[--sp]; __m256 a = stack[--sp];
                    stack[sp++] = _mm256_add_ps(a, b); break;
                }
                case AST_OP_SUB: {
                    __m256 b = stack[--sp]; __m256 a = stack[--sp];
                    stack[sp++] = _mm256_sub_ps(a, b); break;
                }
                case AST_OP_MUL: {
                    __m256 b = stack[--sp]; __m256 a = stack[--sp];
                    stack[sp++] = _mm256_mul_ps(a, b); break;
                }
                case AST_OP_DIV: {
                    __m256 b = stack[--sp]; __m256 a = stack[--sp];
                    __m256 mask = _mm256_cmp_ps(b, _mm256_setzero_ps(), _CMP_NEQ_OQ);
                    stack[sp++] = _mm256_and_ps(_mm256_div_ps(a, b), mask); break;
                }
                case AST_OP_SIN:
                case AST_OP_COS:
                case AST_OP_EXP:
                case AST_OP_LOG:
                case AST_OP_SQRT: {
                    float vals[8];
                    _mm256_storeu_ps(vals, stack[sp - 1]);
                    for (int j = 0; j < batch; j++) {
                        float v = vals[j];
                        switch (op) {
                            case AST_OP_SIN:  v = sinf(v); break;
                            case AST_OP_COS:  v = cosf(v); break;
                            case AST_OP_EXP:  v = expf(v); break;
                            case AST_OP_LOG:  v = (v > 0.0f) ? logf(v) : 0.0f; break;
                            case AST_OP_SQRT: v = (v >= 0.0f) ? sqrtf(v) : 0.0f; break;
                        }
                        vals[j] = v;
                    }
                    stack[sp - 1] = _mm256_loadu_ps(vals); break;
                }
                case AST_OP_NEG: {
                    stack[sp - 1] = _mm256_sub_ps(_mm256_setzero_ps(), stack[sp - 1]); break;
                }
                case AST_OP_VAR: {
                    int vi = (int)args[i];
                    if (use_gather) {
                        __m256i idx = _mm256_add_epi32(gather_base,
                            _mm256_set1_epi32(row * stride + vi));
                        stack[sp++] = _mm256_i32gather_ps(data, idx, 4);
                    } else {
                        float v[8] = {0};
                        for (int j = 0; j < batch; j++)
                            v[j] = data[(row + j) * stride + vi];
                        stack[sp++] = _mm256_loadu_ps(v);
                    }
                    break;
                }
                case AST_OP_CONST: {
                    stack[sp++] = _mm256_set1_ps(args[i]); break;
                }
            }
        }

        __m256 target_v;
        if (use_gather) {
            __m256i target_idx = _mm256_add_epi32(gather_base,
                _mm256_set1_epi32(row * stride + n_vars - 1));
            target_v = _mm256_i32gather_ps(data, target_idx, 4);
        } else {
            float t[8] = {0};
            for (int j = 0; j < batch; j++)
                t[j] = data[(row + j) * stride + (n_vars - 1)];
            target_v = _mm256_loadu_ps(t);
        }

        __m256 diff = _mm256_sub_ps(stack[0], target_v);
        if (!use_gather) {
            float dtmp[8];
            _mm256_storeu_ps(dtmp, diff);
            for (int j = batch; j < 8; j++) dtmp[j] = 0.0f;
            diff = _mm256_loadu_ps(dtmp);
        }
        sse = _mm256_fmadd_ps(diff, diff, sse);
    }

    float tmp[8];
    _mm256_storeu_ps(tmp, sse);
    *out_error = tmp[0] + tmp[1] + tmp[2] + tmp[3]
               + tmp[4] + tmp[5] + tmp[6] + tmp[7];
}

// =========================================================================
// SoA Masked 3-address zero-copy register interpreter (L1-tiled T=128 AVX2)
// - Const folding, algebraic identity folding, SQR fusion, FMA/FMS fusion
// - Fast row8 path for tiny datasets (n_rows < 32)
// - Double-precision tile SSE reduction
// - Exact invalid mask: div/0, sqrt<0, log<=0, non-finite, bad var -> 1000.0f
// =========================================================================

#define REG_OP_SQR  20
#define REG_OP_FMA  21
#define REG_OP_FMS  22

#define SRC_REG     0
#define SRC_VAR     1
#define SRC_CONST   2

#define MAX_REG_INSNS 64
#define MAX_REG_SLOTS 16
#define TILE_VECS     16  // 16 * 8 = 128 floats per tile (8 KiB for 16 regs)

typedef struct {
    int op;
    int dst;
    int a_kind, b_kind, c_kind;
    int a_idx, b_idx, c_idx;
    float a_val, b_val, c_val;
} RegInsn;

typedef struct {
    RegInsn insns[MAX_REG_INSNS];
    int n_insns;
    int n_regs;
    int out_kind, out_idx;
    float out_val;
} RegProg;

typedef struct {
    int kind;
    int idx;
    float val;
    int from_insn;
} RegSlot;

static int same_reg_slot(RegSlot x, RegSlot y) {
    return x.kind == y.kind && x.idx == y.idx && (x.kind != SRC_CONST || x.val == y.val);
}

static int alloc_reg_slot(unsigned int* used_mask, int* max_regs) {
    for (int r = 0; r < MAX_REG_SLOTS; r++) {
        if (!(*used_mask & (1u << r))) {
            *used_mask |= (1u << r);
            if (r + 1 > *max_regs) *max_regs = r + 1;
            return r;
        }
    }
    return -1;
}

static void free_reg_slot(unsigned int* used_mask, RegSlot s) {
    if (s.kind == SRC_REG && s.idx >= 0 && s.idx < MAX_REG_SLOTS) {
        *used_mask &= ~(1u << s.idx);
    }
}

static int can_fuse_mul_or_sqr(const RegProg* prog, RegSlot s, int n_insns, const int* use_count) {
    if (s.kind != SRC_REG || s.from_insn != n_insns - 1 || use_count[s.idx] != 0) return 0;
    int mop = prog->insns[s.from_insn].op;
    return (mop == AST_OP_MUL || mop == REG_OP_SQR);
}

static void upgrade_to_fma_fms(RegInsn* m, int new_op, RegSlot c_slot) {
    if (m->op == REG_OP_SQR) {
        m->b_kind = m->a_kind;
        m->b_idx = m->a_idx;
        m->b_val = m->a_val;
    }
    m->op = new_op;
    m->c_kind = c_slot.kind;
    m->c_idx = c_slot.idx;
    m->c_val = c_slot.val;
}

// Returns: 0 = ok, 1 = invalid constant / malformed AST (-> 1000.0f), 2 = too large (fallback scalar)
static int compile_rpn_to_reg3(const int* ops, const float* args, int ast_len, int n_vars, RegProg* prog) {
    RegSlot st[64];
    int use_count[MAX_REG_SLOTS];
    unsigned int used_mask = 0u;
    int sp = 0, max_regs = 0, n_insns = 0;

    if (ast_len > MAX_REG_INSNS) return 2;
    for (int i = 0; i < MAX_REG_SLOTS; i++) use_count[i] = 0;

    for (int i = 0; i < ast_len; i++) {
        int op = ops[i];
        if (op == AST_OP_VAR) {
            if (sp >= 64 || !isfinite(args[i])) return 1;
            int vi = (int)args[i];
            if (vi < 0 || vi >= n_vars - 1) return 1;
            st[sp].kind = SRC_VAR;
            st[sp].idx = vi;
            st[sp].val = 0.0f;
            st[sp].from_insn = -1;
            sp++;
        } else if (op == AST_OP_CONST) {
            if (sp >= 64 || !isfinite(args[i])) return 1;
            st[sp].kind = SRC_CONST;
            st[sp].idx = 0;
            st[sp].val = args[i];
            st[sp].from_insn = -1;
            sp++;
        } else if (op == AST_OP_NEG || op == AST_OP_SIN || op == AST_OP_COS ||
                   op == AST_OP_EXP || op == AST_OP_LOG || op == AST_OP_SQRT) {
            if (sp < 1) return 1;
            RegSlot a = st[--sp];
            if (a.kind == SRC_CONST) {
                float v = a.val;
                if (op == AST_OP_NEG) v = -v;
                else if (op == AST_OP_SIN) v = sinf(v);
                else if (op == AST_OP_COS) v = cosf(v);
                else if (op == AST_OP_EXP) v = expf(v);
                else if (op == AST_OP_LOG) { if (!(v > 0.0f)) return 1; v = logf(v); }
                else if (op == AST_OP_SQRT) { if (!(v >= 0.0f)) return 1; v = sqrtf(v); }
                if (!isfinite(v)) return 1;
                st[sp].kind = SRC_CONST; st[sp].idx = 0; st[sp].val = v; st[sp].from_insn = -1;
                sp++;
            } else {
                if (n_insns >= MAX_REG_INSNS) return 2;
                free_reg_slot(&used_mask, a);
                int dst = alloc_reg_slot(&used_mask, &max_regs);
                if (dst < 0) return 2;
                use_count[dst] = 0;
                RegInsn* ins = &prog->insns[n_insns];
                ins->op = op; ins->dst = dst;
                ins->a_kind = a.kind; ins->a_idx = a.idx; ins->a_val = a.val;
                ins->b_kind = 0; ins->b_idx = 0; ins->b_val = 0.0f;
                ins->c_kind = 0; ins->c_idx = 0; ins->c_val = 0.0f;
                st[sp].kind = SRC_REG; st[sp].idx = dst; st[sp].val = 0.0f; st[sp].from_insn = n_insns;
                sp++;
                n_insns++;
            }
        } else if (op == AST_OP_ADD || op == AST_OP_SUB || op == AST_OP_MUL || op == AST_OP_DIV) {
            if (sp < 2) return 1;
            RegSlot b = st[--sp];
            RegSlot a = st[--sp];
            if (a.kind == SRC_CONST && b.kind == SRC_CONST) {
                float v = 0.0f;
                if (op == AST_OP_ADD) v = a.val + b.val;
                else if (op == AST_OP_SUB) v = a.val - b.val;
                else if (op == AST_OP_MUL) v = a.val * b.val;
                else { if (b.val == 0.0f) return 1; v = a.val / b.val; }
                if (!isfinite(v)) return 1;
                st[sp].kind = SRC_CONST; st[sp].idx = 0; st[sp].val = v; st[sp].from_insn = -1;
                sp++;
                continue;
            }
            if (op == AST_OP_MUL && b.kind == SRC_CONST && b.val == 1.0f) { st[sp++] = a; continue; }
            if (op == AST_OP_MUL && a.kind == SRC_CONST && a.val == 1.0f) { st[sp++] = b; continue; }
            if (op == AST_OP_ADD && b.kind == SRC_CONST && b.val == 0.0f) { st[sp++] = a; continue; }
            if (op == AST_OP_ADD && a.kind == SRC_CONST && a.val == 0.0f) { st[sp++] = b; continue; }
            if (op == AST_OP_SUB && b.kind == SRC_CONST && b.val == 0.0f) { st[sp++] = a; continue; }
            if (op == AST_OP_DIV && b.kind == SRC_CONST && b.val == 1.0f) { st[sp++] = a; continue; }

            // SQR fusion: x * x
            if (op == AST_OP_MUL && same_reg_slot(a, b)) {
                if (n_insns >= MAX_REG_INSNS) return 2;
                free_reg_slot(&used_mask, a);
                int dst = alloc_reg_slot(&used_mask, &max_regs);
                if (dst < 0) return 2;
                use_count[dst] = 0;
                RegInsn* ins = &prog->insns[n_insns];
                ins->op = REG_OP_SQR; ins->dst = dst;
                ins->a_kind = a.kind; ins->a_idx = a.idx; ins->a_val = a.val;
                ins->b_kind = 0; ins->b_idx = 0; ins->b_val = 0.0f;
                ins->c_kind = 0; ins->c_idx = 0; ins->c_val = 0.0f;
                st[sp].kind = SRC_REG; st[sp].idx = dst; st[sp].val = 0.0f; st[sp].from_insn = n_insns;
                sp++;
                n_insns++;
                continue;
            }
            // FMA / FMS fusion when child is a single-use MUL or SQR right before this instruction
            if (op == AST_OP_ADD && can_fuse_mul_or_sqr(prog, a, n_insns, use_count)) {
                upgrade_to_fma_fms(&prog->insns[a.from_insn], REG_OP_FMA, b);
                free_reg_slot(&used_mask, b);
                st[sp++] = a;
                continue;
            }
            if (op == AST_OP_ADD && can_fuse_mul_or_sqr(prog, b, n_insns, use_count)) {
                upgrade_to_fma_fms(&prog->insns[b.from_insn], REG_OP_FMA, a);
                free_reg_slot(&used_mask, a);
                st[sp++] = b;
                continue;
            }
            if (op == AST_OP_SUB && can_fuse_mul_or_sqr(prog, a, n_insns, use_count)) {
                upgrade_to_fma_fms(&prog->insns[a.from_insn], REG_OP_FMS, b);
                free_reg_slot(&used_mask, b);
                st[sp++] = a;
                continue;
            }

            // Canonicalize commutative ADD/MUL operand kinds (SRC_REG < SRC_VAR < SRC_CONST)
            if ((op == AST_OP_ADD || op == AST_OP_MUL) && a.kind > b.kind) {
                RegSlot tmp = a; a = b; b = tmp;
            }

            if (n_insns >= MAX_REG_INSNS) return 2;
            free_reg_slot(&used_mask, a);
            free_reg_slot(&used_mask, b);
            int dst = alloc_reg_slot(&used_mask, &max_regs);
            if (dst < 0) return 2;
            use_count[dst] = 0;
            RegInsn* ins = &prog->insns[n_insns];
            ins->op = op; ins->dst = dst;
            ins->a_kind = a.kind; ins->a_idx = a.idx; ins->a_val = a.val;
            ins->b_kind = b.kind; ins->b_idx = b.idx; ins->b_val = b.val;
            ins->c_kind = 0; ins->c_idx = 0; ins->c_val = 0.0f;
            st[sp].kind = SRC_REG; st[sp].idx = dst; st[sp].val = 0.0f; st[sp].from_insn = n_insns;
            sp++;
            n_insns++;
        } else {
            return 1;
        }
    }

    if (sp != 1) return 1;
    prog->n_insns = n_insns;
    prog->n_regs = max_regs;
    prog->out_kind = st[0].kind;
    prog->out_idx = st[0].idx;
    prog->out_val = st[0].val;
    return 0;
}

static __m256 load_tile_slot(const float* soa, int n_rows, int base, int v,
                             const __m256 regs[][TILE_VECS], int kind, int idx, __m256 cval) {
    if (kind == SRC_REG) return regs[idx][v];
    if (kind == SRC_VAR) return _mm256_loadu_ps(soa + (size_t)idx * (size_t)n_rows + (size_t)base + (size_t)(v << 3));
    return cval;
}

static double eval_soa_tail_scalar(
    const float* soa, int row0, int eval_rows, int stride_rows, int n_vars,
    const int* ops, const float* args, int ast_len, int* invalid)
{
    const float* target_col = soa + (size_t)(n_vars - 1) * (size_t)stride_rows;
    double total = 0.0;

    for (int row = row0; row < eval_rows; row++) {
        float st[64];
        int sp = 0;
        for (int i = 0; i < ast_len; i++) {
            int op = ops[i];
            switch (op) {
                case AST_OP_ADD: { float b = st[--sp]; float a = st[--sp]; st[sp++] = a + b; break; }
                case AST_OP_SUB: { float b = st[--sp]; float a = st[--sp]; st[sp++] = a - b; break; }
                case AST_OP_MUL: { float b = st[--sp]; float a = st[--sp]; st[sp++] = a * b; break; }
                case AST_OP_DIV: {
                    float b = st[--sp]; float a = st[--sp];
                    if (b == 0.0f) { *invalid = 1; return 1000.0; }
                    st[sp++] = a / b; break;
                }
                case AST_OP_SIN: { st[sp - 1] = sinf(st[sp - 1]); break; }
                case AST_OP_COS: { st[sp - 1] = cosf(st[sp - 1]); break; }
                case AST_OP_EXP: { st[sp - 1] = expf(st[sp - 1]); break; }
                case AST_OP_LOG: {
                    float v = st[sp - 1];
                    if (!(v > 0.0f)) { *invalid = 1; return 1000.0; }
                    st[sp - 1] = logf(v); break;
                }
                case AST_OP_SQRT: {
                    float v = st[sp - 1];
                    if (!(v >= 0.0f)) { *invalid = 1; return 1000.0; }
                    st[sp - 1] = sqrtf(v); break;
                }
                case AST_OP_NEG: { st[sp - 1] = -st[sp - 1]; break; }
                case AST_OP_VAR: { st[sp++] = soa[(size_t)(int)args[i] * (size_t)stride_rows + (size_t)row]; break; }
                case AST_OP_CONST: { st[sp++] = args[i]; break; }
            }
        }
        if (!isfinite(st[0])) { *invalid = 1; return 1000.0; }
        float diff = st[0] - target_col[row];
        total += (double)diff * (double)diff;
    }
    return total;
}

void sonata_eval_soa_masked_avx2_prefix(
    const float* soa_data, int eval_rows, int stride_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error, int* out_valid)
{
    RegProg prog;
    if (out_valid) *out_valid = 0;
    int status = compile_rpn_to_reg3(opcodes, args, ast_len, n_vars, &prog);
    if (status == 1) { *out_error = 1000.0f; return; }
    if (status == 2) {
        sonata_eval_soa_masked_scalar_prefix(soa_data, eval_rows, stride_rows, n_vars, opcodes, args, ast_len, out_error, out_valid);
        return;
    }

    const __m256 zero = _mm256_setzero_ps();
    const float* target_col = soa_data + (size_t)(n_vars - 1) * (size_t)stride_rows;
    const int n_insns = prog.n_insns;
    const int full_end = eval_rows & ~7;
    int invalid = 0;
    double sse_d = 0.0;

    if (eval_rows < 32) {
        // Fast tiny-dataset path: avoids L1 tile loop overhead.
        __m256 regs[MAX_REG_SLOTS];
        for (int row = 0; row < full_end; row += 8) {
            for (int i = 0; i < n_insns; i++) {
                const RegInsn* ins = &prog.insns[i];
                __m256 a = (ins->a_kind == SRC_REG) ? regs[ins->a_idx] :
                           (ins->a_kind == SRC_VAR) ? _mm256_loadu_ps(soa_data + (size_t)ins->a_idx * (size_t)stride_rows + (size_t)row) :
                           _mm256_set1_ps(ins->a_val);
                switch (ins->op) {
                    case REG_OP_SQR: regs[ins->dst] = _mm256_mul_ps(a, a); break;
                    case AST_OP_NEG: regs[ins->dst] = _mm256_sub_ps(zero, a); break;
                    case AST_OP_SQRT:
                        // _CMP_NGE_UQ catches both a < 0 and NaN (avoiding VMAXPS silently zeroing NaN).
                        invalid |= _mm256_movemask_ps(_mm256_cmp_ps(a, zero, _CMP_NGE_UQ));
                        regs[ins->dst] = _mm256_sqrt_ps(_mm256_max_ps(a, zero));
                        break;
                    case AST_OP_SIN: case AST_OP_COS: case AST_OP_EXP: case AST_OP_LOG: {
                        float vals[8];
                        _mm256_storeu_ps(vals, a);
                        for (int j = 0; j < 8; j++) {
                            float v = vals[j];
                            if (ins->op == AST_OP_SIN) v = sinf(v);
                            else if (ins->op == AST_OP_COS) v = cosf(v);
                            else if (ins->op == AST_OP_EXP) v = expf(v);
                            else { if (!(v > 0.0f)) { invalid = 1; v = 1.0f; } else v = logf(v); }
                            vals[j] = v;
                        }
                        regs[ins->dst] = _mm256_loadu_ps(vals);
                        break;
                    }
                    default: {
                        __m256 b = (ins->b_kind == SRC_REG) ? regs[ins->b_idx] :
                                   (ins->b_kind == SRC_VAR) ? _mm256_loadu_ps(soa_data + (size_t)ins->b_idx * (size_t)stride_rows + (size_t)row) :
                                   _mm256_set1_ps(ins->b_val);
                        if (ins->op == AST_OP_ADD) regs[ins->dst] = _mm256_add_ps(a, b);
                        else if (ins->op == AST_OP_SUB) regs[ins->dst] = _mm256_sub_ps(a, b);
                        else if (ins->op == AST_OP_MUL) regs[ins->dst] = _mm256_mul_ps(a, b);
                        else if (ins->op == AST_OP_DIV) {
                            invalid |= _mm256_movemask_ps(_mm256_cmp_ps(b, zero, _CMP_EQ_OQ));
                            regs[ins->dst] = _mm256_div_ps(a, b);
                        } else if (ins->op == REG_OP_FMA) {
                            __m256 c = (ins->c_kind == SRC_REG) ? regs[ins->c_idx] :
                                       (ins->c_kind == SRC_VAR) ? _mm256_loadu_ps(soa_data + (size_t)ins->c_idx * (size_t)stride_rows + (size_t)row) :
                                       _mm256_set1_ps(ins->c_val);
                            regs[ins->dst] = _mm256_fmadd_ps(a, b, c);
                        } else if (ins->op == REG_OP_FMS) {
                            __m256 c = (ins->c_kind == SRC_REG) ? regs[ins->c_idx] :
                                       (ins->c_kind == SRC_VAR) ? _mm256_loadu_ps(soa_data + (size_t)ins->c_idx * (size_t)stride_rows + (size_t)row) :
                                       _mm256_set1_ps(ins->c_val);
                            regs[ins->dst] = _mm256_fmsub_ps(a, b, c);
                        }
                        break;
                    }
                }
            }
            if (invalid) { *out_error = 1000.0f; return; }
            __m256 out = (prog.out_kind == SRC_REG) ? regs[prog.out_idx] :
                         (prog.out_kind == SRC_VAR) ? _mm256_loadu_ps(soa_data + (size_t)prog.out_idx * (size_t)stride_rows + (size_t)row) :
                         _mm256_set1_ps(prog.out_val);
            __m256 d = _mm256_sub_ps(out, _mm256_loadu_ps(target_col + row));
            __m256 sq = _mm256_mul_ps(d, d);
            float tt[8];
            _mm256_storeu_ps(tt, sq);
            sse_d += (double)tt[0] + tt[1] + tt[2] + tt[3] + tt[4] + tt[5] + tt[6] + tt[7];
        }
    } else {
        // L1-tiled T=128 (16 AVX2 vectors per virtual register).
        __m256 regs[MAX_REG_SLOTS][TILE_VECS];
        for (int base = 0; base < full_end; base += (TILE_VECS * 8)) {
            int count = full_end - base;
            if (count > TILE_VECS * 8) count = TILE_VECS * 8;
            int nv = count >> 3;

            for (int i = 0; i < n_insns; i++) {
                const RegInsn* ins = &prog.insns[i];
                const int dst = ins->dst, op = ins->op;
                const int ak = ins->a_kind, bk = ins->b_kind, ck = ins->c_kind;
                const int ai = ins->a_idx, bi = ins->b_idx, ci = ins->c_idx;
                const float* pa = (ak == SRC_VAR) ? (soa_data + (size_t)ai * (size_t)stride_rows + (size_t)base) : NULL;
                const float* pb = (bk == SRC_VAR) ? (soa_data + (size_t)bi * (size_t)stride_rows + (size_t)base) : NULL;
                const __m256 ca = _mm256_set1_ps(ins->a_val);
                const __m256 cb = _mm256_set1_ps(ins->b_val);
                const __m256 cc = _mm256_set1_ps(ins->c_val);

                if (op == REG_OP_SQR) {
                    if (ak == SRC_VAR) {
                        for (int v = 0; v < nv; v++) { __m256 x = _mm256_loadu_ps(pa + (v << 3)); regs[dst][v] = _mm256_mul_ps(x, x); }
                    } else {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_mul_ps(regs[ai][v], regs[ai][v]);
                    }
                } else if (op == AST_OP_MUL) {
                    if (ak == SRC_VAR && bk == SRC_VAR) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_mul_ps(_mm256_loadu_ps(pa + (v << 3)), _mm256_loadu_ps(pb + (v << 3)));
                    } else if (ak == SRC_REG && bk == SRC_CONST) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_mul_ps(regs[ai][v], cb);
                    } else if (ak == SRC_VAR && bk == SRC_CONST) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_mul_ps(_mm256_loadu_ps(pa + (v << 3)), cb);
                    } else if (ak == SRC_REG && bk == SRC_REG) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_mul_ps(regs[ai][v], regs[bi][v]);
                    } else if (ak == SRC_REG && bk == SRC_VAR) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_mul_ps(regs[ai][v], _mm256_loadu_ps(pb + (v << 3)));
                    } else {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_mul_ps(
                            load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca),
                            load_tile_slot(soa_data, stride_rows, base, v, regs, bk, bi, cb));
                    }
                } else if (op == AST_OP_ADD) {
                    if (ak == SRC_REG && bk == SRC_REG) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_add_ps(regs[ai][v], regs[bi][v]);
                    } else if (ak == SRC_REG && bk == SRC_VAR) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_add_ps(regs[ai][v], _mm256_loadu_ps(pb + (v << 3)));
                    } else if (ak == SRC_REG && bk == SRC_CONST) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_add_ps(regs[ai][v], cb);
                    } else if (ak == SRC_VAR && bk == SRC_VAR) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_add_ps(_mm256_loadu_ps(pa + (v << 3)), _mm256_loadu_ps(pb + (v << 3)));
                    } else if (ak == SRC_VAR && bk == SRC_CONST) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_add_ps(_mm256_loadu_ps(pa + (v << 3)), cb);
                    } else {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_add_ps(
                            load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca),
                            load_tile_slot(soa_data, stride_rows, base, v, regs, bk, bi, cb));
                    }
                } else if (op == AST_OP_SUB) {
                    if (ak == SRC_VAR && bk == SRC_VAR) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_sub_ps(_mm256_loadu_ps(pa + (v << 3)), _mm256_loadu_ps(pb + (v << 3)));
                    } else if (ak == SRC_REG && bk == SRC_REG) {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_sub_ps(regs[ai][v], regs[bi][v]);
                    } else {
                        for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_sub_ps(
                            load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca),
                            load_tile_slot(soa_data, stride_rows, base, v, regs, bk, bi, cb));
                    }
                } else if (op == AST_OP_DIV) {
                    if (ak == SRC_REG && bk == SRC_REG) {
                        for (int v = 0; v < nv; v++) {
                            invalid |= _mm256_movemask_ps(_mm256_cmp_ps(regs[bi][v], zero, _CMP_EQ_OQ));
                            regs[dst][v] = _mm256_div_ps(regs[ai][v], regs[bi][v]);
                        }
                    } else if (ak == SRC_REG && bk == SRC_VAR) {
                        for (int v = 0; v < nv; v++) {
                            __m256 vb = _mm256_loadu_ps(pb + (v << 3));
                            invalid |= _mm256_movemask_ps(_mm256_cmp_ps(vb, zero, _CMP_EQ_OQ));
                            regs[dst][v] = _mm256_div_ps(regs[ai][v], vb);
                        }
                    } else {
                        for (int v = 0; v < nv; v++) {
                            __m256 va = load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca);
                            __m256 vb = load_tile_slot(soa_data, stride_rows, base, v, regs, bk, bi, cb);
                            invalid |= _mm256_movemask_ps(_mm256_cmp_ps(vb, zero, _CMP_EQ_OQ));
                            regs[dst][v] = _mm256_div_ps(va, vb);
                        }
                    }
                } else if (op == REG_OP_FMA) {
                    for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_fmadd_ps(
                        load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca),
                        load_tile_slot(soa_data, stride_rows, base, v, regs, bk, bi, cb),
                        load_tile_slot(soa_data, stride_rows, base, v, regs, ck, ci, cc));
                } else if (op == REG_OP_FMS) {
                    for (int v = 0; v < nv; v++) regs[dst][v] = _mm256_fmsub_ps(
                        load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca),
                        load_tile_slot(soa_data, stride_rows, base, v, regs, bk, bi, cb),
                        load_tile_slot(soa_data, stride_rows, base, v, regs, ck, ci, cc));
                } else if (op == AST_OP_SQRT) {
                    for (int v = 0; v < nv; v++) {
                        __m256 va = load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca);
                        // _CMP_NGE_UQ catches both va < 0 and NaN (avoiding VMAXPS silently zeroing NaN).
                        invalid |= _mm256_movemask_ps(_mm256_cmp_ps(va, zero, _CMP_NGE_UQ));
                        regs[dst][v] = _mm256_sqrt_ps(_mm256_max_ps(va, zero));
                    }
                } else if (op == AST_OP_NEG) {
                    for (int v = 0; v < nv; v++)
                        regs[dst][v] = _mm256_sub_ps(zero, load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca));
                } else if (op == AST_OP_SIN || op == AST_OP_COS || op == AST_OP_EXP || op == AST_OP_LOG) {
                    for (int v = 0; v < nv; v++) {
                        float vals[8];
                        _mm256_storeu_ps(vals, load_tile_slot(soa_data, stride_rows, base, v, regs, ak, ai, ca));
                        for (int j = 0; j < 8; j++) {
                            float x = vals[j];
                            if (op == AST_OP_SIN) x = sinf(x);
                            else if (op == AST_OP_COS) x = cosf(x);
                            else if (op == AST_OP_EXP) x = expf(x);
                            else { if (!(x > 0.0f)) { invalid = 1; x = 1.0f; } else x = logf(x); }
                            vals[j] = x;
                        }
                        regs[dst][v] = _mm256_loadu_ps(vals);
                    }
                }
            }

            if (invalid) { *out_error = 1000.0f; return; }
            // Dual independent SSE accumulators cut the FMA dependency chain in half.
            const float* tcol = target_col + base;
            __m256 s0 = zero;
            __m256 s1 = zero;
            __m256 oc = _mm256_set1_ps(prog.out_val);
            int v = 0;
            for (; v + 1 < nv; v += 2) {
                __m256 d0 = _mm256_sub_ps(
                    load_tile_slot(soa_data, stride_rows, base, v, regs, prog.out_kind, prog.out_idx, oc),
                    _mm256_loadu_ps(tcol + (v << 3)));
                __m256 d1 = _mm256_sub_ps(
                    load_tile_slot(soa_data, stride_rows, base, v + 1, regs, prog.out_kind, prog.out_idx, oc),
                    _mm256_loadu_ps(tcol + ((v + 1) << 3)));
                s0 = _mm256_fmadd_ps(d0, d0, s0);
                s1 = _mm256_fmadd_ps(d1, d1, s1);
            }
            for (; v < nv; v++) {
                __m256 d = _mm256_sub_ps(
                    load_tile_slot(soa_data, stride_rows, base, v, regs, prog.out_kind, prog.out_idx, oc),
                    _mm256_loadu_ps(tcol + (v << 3)));
                s0 = _mm256_fmadd_ps(d, d, s0);
            }
            float tt[8];
            _mm256_storeu_ps(tt, _mm256_add_ps(s0, s1));
            sse_d += (double)tt[0] + tt[1] + tt[2] + tt[3] + tt[4] + tt[5] + tt[6] + tt[7];
        }
    }

    if (full_end < eval_rows) {
        sse_d += eval_soa_tail_scalar(soa_data, full_end, eval_rows, stride_rows, n_vars, opcodes, args, ast_len, &invalid);
        if (invalid) { *out_error = 1000.0f; return; }
    }
    if (isfinite(sse_d)) {
        *out_error = (float)sse_d;
        if (out_valid) *out_valid = 1;
    } else {
        *out_error = 1000.0f;
    }
}

void sonata_eval_soa_masked_avx2(
    const float* soa_data, int n_rows, int n_vars,
    const int* opcodes, const float* args, int ast_len,
    float* out_error)
{
    sonata_eval_soa_masked_avx2_prefix(soa_data, n_rows, n_rows, n_vars, opcodes, args, ast_len, out_error, NULL);
}
