#include <cuda_runtime.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

// Unbiased DP cell expression opcodes (matches Prolog dp_axioms.pl & Lisp)
#define DP_OP_ADD    1
#define DP_OP_SUB    2
#define DP_OP_MUL    3
#define DP_OP_MIN    4
#define DP_OP_MAX    5
#define DP_OP_IF_EQ  6  // (then, else) -> (a[i]==b[j]) ? then : else
#define DP_OP_NEG    7
#define DP_OP_DIAG   8  // H[i-1, j-1]
#define DP_OP_UP     9  // H[i-1, j]
#define DP_OP_LEFT   10 // H[i, j-1]
#define DP_OP_DIAG2  11 // H[i-2, j-2] (distractor)
#define DP_OP_IPOS   12 // i (distractor)
#define DP_OP_JPOS   13 // j (distractor)
#define DP_OP_EQ     14 // (a[i]==b[j]) ? 1 : 0
#define DP_OP_CONST  15 // integer constant in args[]

#define READOUT_GRID_MAX     0
#define READOUT_BOTTOM_RIGHT 1
#define READOUT_GRID_SUM     2

#define MAX_SLOTS 8
#define OVERFLOW_LIMIT 50000000
#define INVALID_SCORE  -2000000000

typedef struct {
    int n_pairs;
    int max_len;
    int* h_len_a;
    int* h_len_b;
    int* h_off_a;
    int* h_off_b;
    int* h_label;
    uint8_t* h_seqs;
    int total_seq_bytes;

    int* d_len_a;
    int* d_len_b;
    int* d_off_a;
    int* d_off_b;
    uint8_t* d_seqs;
} DatasetSlot;

static DatasetSlot g_slots[MAX_SLOTS];
static int g_num_slots = 0;

// Reusable device batch buffers
static int* g_d_ops = NULL;
static int* g_d_args = NULL;
static int* g_d_offs = NULL;
static int* g_d_lens = NULL;
static int* g_d_readouts = NULL;
static int* g_d_scores = NULL;
static int g_cap_nodes = 0;
static int g_cap_asts = 0;
static int g_cap_scores = 0;

static void ensure_batch_buffers(int total_nodes, int n_asts, int n_scores) {
    if (total_nodes > g_cap_nodes) {
        if (g_d_ops) cudaFree(g_d_ops);
        if (g_d_args) cudaFree(g_d_args);
        g_cap_nodes = total_nodes + 4096;
        cudaMalloc(&g_d_ops, g_cap_nodes * sizeof(int));
        cudaMalloc(&g_d_args, g_cap_nodes * sizeof(int));
    }
    if (n_asts > g_cap_asts) {
        if (g_d_offs) cudaFree(g_d_offs);
        if (g_d_lens) cudaFree(g_d_lens);
        if (g_d_readouts) cudaFree(g_d_readouts);
        g_cap_asts = n_asts + 512;
        cudaMalloc(&g_d_offs, g_cap_asts * sizeof(int));
        cudaMalloc(&g_d_lens, g_cap_asts * sizeof(int));
        cudaMalloc(&g_d_readouts, g_cap_asts * sizeof(int));
    }
    if (n_scores > g_cap_scores) {
        if (g_d_scores) cudaFree(g_d_scores);
        g_cap_scores = n_scores + 16384;
        cudaMalloc(&g_d_scores, g_cap_scores * sizeof(int));
    }
}

template <int MAX_L>
__global__ void dp_eval_batch_kernel(
    const uint8_t* __restrict__ seqs,
    const int* __restrict__ off_a, const int* __restrict__ len_a,
    const int* __restrict__ off_b, const int* __restrict__ len_b,
    int n_pairs,
    const int* __restrict__ ops_all, const int* __restrict__ args_all,
    const int* __restrict__ ast_offs, const int* __restrict__ ast_lens,
    const int* __restrict__ readouts, int n_asts,
    int* __restrict__ out_scores)
{
    int tid = blockIdx.x * blockDim.x + threadIdx.x;
    int total = n_asts * n_pairs;
    if (tid >= total) return;

    int k = tid / n_pairs;
    int p = tid - k * n_pairs;

    int la = len_a[p];
    int lb = len_b[p];
    if (lb >= MAX_L) { out_scores[tid] = INVALID_SCORE; return; }

    const uint8_t* sa = seqs + off_a[p];
    const uint8_t* sb = seqs + off_b[p];

    int off = ast_offs[k];
    int alen = ast_lens[k];
    int readout = readouts[k];

    // Copy small AST bytecode into registers/L1 once per thread
    int ops[32];
    int args[32];
    if (alen <= 0 || alen > 32) { out_scores[tid] = INVALID_SCORE; return; }
    for (int u = 0; u < alen; u++) {
        ops[u] = ops_all[off + u];
        args[u] = args_all[off + u];
    }

    int prev2[MAX_L];
    int prev[MAX_L];
    int curr[MAX_L];
    for (int j = 0; j <= lb; j++) {
        prev2[j] = 0;
        prev[j] = 0;
        curr[j] = 0;
    }

    int grid_max = -2147483647;
    int64_t grid_sum = 0;
    int last_val = 0;
    int overflow = 0;

    for (int i = 1; i <= la && !overflow; i++) {
        uint8_t ca = sa[i - 1];
        curr[0] = 0;
        for (int j = 1; j <= lb; j++) {
            int eq = (ca == sb[j - 1]) ? 1 : 0;
            int diag = prev[j - 1];
            int up = prev[j];
            int left = curr[j - 1];
            int diag2 = (j >= 2) ? prev2[j - 2] : 0;

            int st[24];
            int sp = 0;
            for (int u = 0; u < alen; u++) {
                switch (ops[u]) {
                    case DP_OP_ADD: { int b = st[--sp]; int a = st[--sp]; st[sp++] = a + b; break; }
                    case DP_OP_SUB: { int b = st[--sp]; int a = st[--sp]; st[sp++] = a - b; break; }
                    case DP_OP_MUL: {
                        int b = st[--sp]; int a = st[--sp];
                        int64_t prod = (int64_t)a * (int64_t)b;
                        if (prod > OVERFLOW_LIMIT || prod < -OVERFLOW_LIMIT) { overflow = 1; prod = 0; }
                        st[sp++] = (int)prod; break;
                    }
                    case DP_OP_MIN: { int b = st[--sp]; int a = st[--sp]; st[sp++] = (a < b) ? a : b; break; }
                    case DP_OP_MAX: { int b = st[--sp]; int a = st[--sp]; st[sp++] = (a > b) ? a : b; break; }
                    case DP_OP_IF_EQ: { int eb = st[--sp]; int ta = st[--sp]; st[sp++] = eq ? ta : eb; break; }
                    case DP_OP_NEG: { st[sp - 1] = -st[sp - 1]; break; }
                    case DP_OP_DIAG:  st[sp++] = diag; break;
                    case DP_OP_UP:    st[sp++] = up; break;
                    case DP_OP_LEFT:  st[sp++] = left; break;
                    case DP_OP_DIAG2: st[sp++] = diag2; break;
                    case DP_OP_IPOS:  st[sp++] = i; break;
                    case DP_OP_JPOS:  st[sp++] = j; break;
                    case DP_OP_EQ:    st[sp++] = eq; break;
                    case DP_OP_CONST: st[sp++] = args[u]; break;
                }
            }
            int val = (sp == 1) ? st[0] : 0;
            if (val > OVERFLOW_LIMIT || val < -OVERFLOW_LIMIT) { overflow = 1; break; }
            curr[j] = val;
            if (val > grid_max) grid_max = val;
            grid_sum += val;
            last_val = val;
        }
        for (int j = 0; j <= lb; j++) {
            prev2[j] = prev[j];
            prev[j] = curr[j];
        }
    }

    if (overflow) {
        out_scores[tid] = INVALID_SCORE;
    } else if (readout == READOUT_GRID_MAX) {
        out_scores[tid] = grid_max;
    } else if (readout == READOUT_BOTTOM_RIGHT) {
        out_scores[tid] = last_val;
    } else {
        if (grid_sum > OVERFLOW_LIMIT) grid_sum = OVERFLOW_LIMIT;
        if (grid_sum < -OVERFLOW_LIMIT) grid_sum = -OVERFLOW_LIMIT;
        out_scores[tid] = (int)grid_sum;
    }
}

// Fixed Smith-Waterman GCUPS calibration kernel (1 thread = 1 pair, repeated for stable timing)
template <int MAX_L>
__global__ void sw_gcups_calib_kernel(
    const uint8_t* __restrict__ seqs,
    const int* __restrict__ off_a, const int* __restrict__ len_a,
    const int* __restrict__ off_b, const int* __restrict__ len_b,
    int n_pairs, int n_copies, int* __restrict__ out_scores)
{
    int tid = blockIdx.x * blockDim.x + threadIdx.x;
    int total = n_pairs * n_copies;
    if (tid >= total) return;
    int p = tid % n_pairs;
    int la = len_a[p], lb = len_b[p];
    const uint8_t* sa = seqs + off_a[p];
    const uint8_t* sb = seqs + off_b[p];

    int prev[MAX_L];
    for (int j = 0; j <= lb; j++) prev[j] = 0;
    int best = 0;
    for (int i = 1; i <= la; i++) {
        uint8_t ca = sa[i - 1];
        int diag = 0;
        int left = 0;
        for (int j = 1; j <= lb; j++) {
            int up = prev[j];
            int s = diag + ((ca == sb[j - 1]) ? 2 : -1);
            int g1 = up - 2;
            int g2 = left - 2;
            int v = s > g1 ? s : g1;
            v = v > g2 ? v : g2;
            v = v > 0 ? v : 0;
            diag = up;
            prev[j] = v;
            left = v;
            if (v > best) best = v;
        }
    }
    out_scores[tid] = best;
}

static void compute_auc_margin(const int* scores, const int* labels, int n_pairs, float* out_auc, float* out_margin) {
    int pos_s[256], neg_s[256];
    int np = 0, nn = 0;
    for (int i = 0; i < n_pairs; i++) {
        if (scores[i] == INVALID_SCORE) { *out_auc = 0.0f; *out_margin = -10.0f; return; }
        if (labels[i]) pos_s[np++] = scores[i];
        else neg_s[nn++] = scores[i];
    }
    if (np == 0 || nn == 0) { *out_auc = 0.0f; *out_margin = -10.0f; return; }

    double wins = 0.0;
    for (int i = 0; i < np; i++) {
        int ps = pos_s[i];
        for (int j = 0; j < nn; j++) {
            int ns = neg_s[j];
            if (ps > ns) wins += 1.0;
            else if (ps == ns) wins += 0.5;
        }
    }
    *out_auc = (float)(wins / ((double)np * (double)nn));

    // Normalized separation margin (helps break AUC=1.0 ties cleanly toward cleaner local scoring)
    double mp = 0.0, mn = 0.0;
    for (int i = 0; i < np; i++) mp += pos_s[i];
    for (int j = 0; j < nn; j++) mn += neg_s[j];
    mp /= np; mn /= nn;
    double vp = 0.0, vn = 0.0;
    for (int i = 0; i < np; i++) { double d = pos_s[i] - mp; vp += d * d; }
    for (int j = 0; j < nn; j++) { double d = neg_s[j] - mn; vn += d * d; }
    double denom = sqrt(vp / np) + sqrt(vn / nn) + 1.0;
    double m = (mp - mn) / denom;
    if (m > 20.0) m = 20.0;
    if (m < -20.0) m = -20.0;
    *out_margin = (float)m;
}

extern "C" {

EXPORT int dp_gpu_load_dataset(const char* path) {
    if (g_num_slots >= MAX_SLOTS) return -1;
    FILE* f = fopen(path, "rb");
    if (!f) return -2;
    int n_pairs = 0;
    if (fread(&n_pairs, sizeof(int), 1, f) != 1 || n_pairs <= 0 || n_pairs > 512) { fclose(f); return -3; }

    DatasetSlot* s = &g_slots[g_num_slots];
    memset(s, 0, sizeof(DatasetSlot));
    s->n_pairs = n_pairs;
    s->h_len_a = (int*)malloc(n_pairs * sizeof(int));
    s->h_len_b = (int*)malloc(n_pairs * sizeof(int));
    s->h_off_a = (int*)malloc(n_pairs * sizeof(int));
    s->h_off_b = (int*)malloc(n_pairs * sizeof(int));
    s->h_label = (int*)malloc(n_pairs * sizeof(int));

    int cap = n_pairs * 600;
    s->h_seqs = (uint8_t*)malloc(cap);
    int pos = 0;
    int max_len = 0;

    for (int i = 0; i < n_pairs; i++) {
        int hdr[3];
        if (fread(hdr, sizeof(int), 3, f) != 3) { fclose(f); return -4; }
        int la = hdr[0], lb = hdr[1], lbl = hdr[2];
        if (pos + la + lb > cap) {
            cap = (pos + la + lb) * 2;
            s->h_seqs = (uint8_t*)realloc(s->h_seqs, cap);
        }
        s->h_len_a[i] = la;
        s->h_len_b[i] = lb;
        s->h_label[i] = lbl;
        s->h_off_a[i] = pos;
        if (fread(s->h_seqs + pos, 1, la, f) != (size_t)la) { fclose(f); return -5; }
        pos += la;
        s->h_off_b[i] = pos;
        if (fread(s->h_seqs + pos, 1, lb, f) != (size_t)lb) { fclose(f); return -6; }
        pos += lb;
        if (la > max_len) max_len = la;
        if (lb > max_len) max_len = lb;
    }
    fclose(f);
    s->total_seq_bytes = pos;
    s->max_len = max_len;

    cudaMalloc(&s->d_len_a, n_pairs * sizeof(int));
    cudaMalloc(&s->d_len_b, n_pairs * sizeof(int));
    cudaMalloc(&s->d_off_a, n_pairs * sizeof(int));
    cudaMalloc(&s->d_off_b, n_pairs * sizeof(int));
    cudaMalloc(&s->d_seqs, pos);
    cudaMemcpy(s->d_len_a, s->h_len_a, n_pairs * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(s->d_len_b, s->h_len_b, n_pairs * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(s->d_off_a, s->h_off_a, n_pairs * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(s->d_off_b, s->h_off_b, n_pairs * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(s->d_seqs, s->h_seqs, pos, cudaMemcpyHostToDevice);

    return g_num_slots++;
}

EXPORT int dp_gpu_eval_batch(
    int slot_id,
    const int* ops_all, const int* args_all,
    const int* offs, const int* lens, const int* readouts,
    int n_asts, int pair_limit,
    float* out_aucs, float* out_margins)
{
    if (slot_id < 0 || slot_id >= g_num_slots || n_asts <= 0) return -1;
    DatasetSlot* s = &g_slots[slot_id];
    int np = (pair_limit > 0 && pair_limit < s->n_pairs) ? pair_limit : s->n_pairs;

    int total_nodes = 0;
    for (int k = 0; k < n_asts; k++) {
        int end = offs[k] + lens[k];
        if (end > total_nodes) total_nodes = end;
    }
    int n_scores = n_asts * np;
    ensure_batch_buffers(total_nodes, n_asts, n_scores);

    cudaMemcpy(g_d_ops, ops_all, total_nodes * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_args, args_all, total_nodes * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_offs, offs, n_asts * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_lens, lens, n_asts * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_readouts, readouts, n_asts * sizeof(int), cudaMemcpyHostToDevice);

    int block = 128;
    int grid = (n_scores + block - 1) / block;
    if (s->max_len < 128) {
        dp_eval_batch_kernel<128><<<grid, block>>>(
            s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, np,
            g_d_ops, g_d_args, g_d_offs, g_d_lens, g_d_readouts, n_asts, g_d_scores);
    } else {
        dp_eval_batch_kernel<288><<<grid, block>>>(
            s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, np,
            g_d_ops, g_d_args, g_d_offs, g_d_lens, g_d_readouts, n_asts, g_d_scores);
    }
    cudaError_t err = cudaDeviceSynchronize();
    if (err != cudaSuccess) return -2;

    int* h_scores = (int*)malloc(n_scores * sizeof(int));
    cudaMemcpy(h_scores, g_d_scores, n_scores * sizeof(int), cudaMemcpyDeviceToHost);

    for (int k = 0; k < n_asts; k++) {
        compute_auc_margin(h_scores + k * np, s->h_label, np, &out_aucs[k], &out_margins[k]);
    }
    free(h_scores);
    return 0;
}

EXPORT int dp_gpu_eval_pair_scores(
    int slot_id, const int* ops, const int* args, int ast_len, int readout, int* out_scores)
{
    if (slot_id < 0 || slot_id >= g_num_slots) return -1;
    DatasetSlot* s = &g_slots[slot_id];
    int off = 0;
    ensure_batch_buffers(ast_len, 1, s->n_pairs);
    cudaMemcpy(g_d_ops, ops, ast_len * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_args, args, ast_len * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_offs, &off, sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_lens, &ast_len, sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(g_d_readouts, &readout, sizeof(int), cudaMemcpyHostToDevice);

    int block = 128, grid = (s->n_pairs + block - 1) / block;
    if (s->max_len < 128) {
        dp_eval_batch_kernel<128><<<grid, block>>>(
            s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, s->n_pairs,
            g_d_ops, g_d_args, g_d_offs, g_d_lens, g_d_readouts, 1, g_d_scores);
    } else {
        dp_eval_batch_kernel<288><<<grid, block>>>(
            s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, s->n_pairs,
            g_d_ops, g_d_args, g_d_offs, g_d_lens, g_d_readouts, 1, g_d_scores);
    }
    cudaDeviceSynchronize();
    cudaMemcpy(out_scores, g_d_scores, s->n_pairs * sizeof(int), cudaMemcpyDeviceToHost);
    return s->n_pairs;
}

EXPORT double dp_gpu_benchmark_gcups(int slot_id) {
    if (slot_id < 0 || slot_id >= g_num_slots) return -1.0;
    DatasetSlot* s = &g_slots[slot_id];
    int n_copies = 128; // saturate all 40 SMs (25,600 concurrent SW matrices!)
    int total = s->n_pairs * n_copies;
    ensure_batch_buffers(32, 1, total);

    double cells_per_pass = 0.0;
    for (int i = 0; i < s->n_pairs; i++) cells_per_pass += (double)s->h_len_a[i] * (double)s->h_len_b[i];
    cells_per_pass *= n_copies;

    int block = 128, grid = (total + block - 1) / block;
    // warmup
    if (s->max_len < 128) sw_gcups_calib_kernel<128><<<grid, block>>>(s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, s->n_pairs, n_copies, g_d_scores);
    else sw_gcups_calib_kernel<288><<<grid, block>>>(s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, s->n_pairs, n_copies, g_d_scores);
    cudaDeviceSynchronize();

    cudaEvent_t e0, e1;
    cudaEventCreate(&e0); cudaEventCreate(&e1);
    int reps = 10;
    cudaEventRecord(e0);
    for (int r = 0; r < reps; r++) {
        if (s->max_len < 128) sw_gcups_calib_kernel<128><<<grid, block>>>(s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, s->n_pairs, n_copies, g_d_scores);
        else sw_gcups_calib_kernel<288><<<grid, block>>>(s->d_seqs, s->d_off_a, s->d_len_a, s->d_off_b, s->d_len_b, s->n_pairs, n_copies, g_d_scores);
    }
    cudaEventRecord(e1);
    cudaEventSynchronize(e1);
    float ms = 0.0f;
    cudaEventElapsedTime(&ms, e0, e1);
    cudaEventDestroy(e0); cudaEventDestroy(e1);
    return (cells_per_pass * reps) / ((double)ms * 1e6); // GCUPS = 1e9 cells/s = cells / (ms * 1e6)
}

}
