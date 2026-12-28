// bench_sw_ptx.cu
// Honest SM75 RTX 2070 Super GCUPS & PTX comparison across 4 exact SW(+2,-1,-1) forms:
//   1. sw_15node:   max(0, max(diag + (eq ? 2 : -1), max(up - 1, left - 1)))
//   2. sw_13node:   max(0, max(diag + (eq ? 2 : -1), max(up, left) - 1))
//   3. logos_s2026: max(diag, eq ? 3 : max(up, left)) + (eq ? 4 : -2)   [11 AST nodes]
//   4. logos_k1c0:  max(diag, eq ? 0 : max(up, left)) + (eq ? 2 : -1)   [11 AST nodes]

#include <cuda_runtime.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

template <int MODE, int MAX_L>
__global__ void sw_variant_kernel(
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
            int eq = (ca == sb[j - 1]);
            int v;
            if constexpr (MODE == 0) {
                // Canonical 15-node SW(+2, -1, -1)
                int s = diag + (eq ? 2 : -1);
                int g1 = up - 1;
                int g2 = left - 1;
                v = s > g1 ? s : g1;
                v = v > g2 ? v : g2;
                v = v > 0 ? v : 0;
            } else if constexpr (MODE == 1) {
                // Factored 13-node SW(+2, -1, -1): max(0, max(diag + s, max(up, left) - 1))
                int s = diag + (eq ? 2 : -1);
                int g = (up > left ? up : left) - 1;
                v = s > g ? s : g;
                v = v > 0 ? v : 0;
            } else if constexpr (MODE == 2) {
                // Logos seed-2026 11-node form (k=2, c=3)
                int rhs = eq ? 3 : (up > left ? up : left);
                int m = diag > rhs ? diag : rhs;
                v = m + (eq ? 4 : -2);
            } else {
                // Shift-free 11-node form (k=1, c=0)
                int rhs = eq ? 0 : (up > left ? up : left);
                int m = diag > rhs ? diag : rhs;
                v = m + (eq ? 2 : -1);
            }
            diag = up;
            prev[j] = v;
            left = v;
            if (v > best) best = v;
        }
    }
    out_scores[tid] = best;
}

template <int MODE>
static double run_bench(
    const uint8_t* d_seqs, const int* d_off_a, const int* d_len_a,
    const int* d_off_b, const int* d_len_b, int n_pairs, int n_copies,
    double cells_per_pass, int* d_scores, int* h_scores_out)
{
    int total = n_pairs * n_copies;
    int block = 128, grid = (total + block - 1) / block;
    // warmup
    sw_variant_kernel<MODE, 288><<<grid, block>>>(d_seqs, d_off_a, d_len_a, d_off_b, d_len_b, n_pairs, n_copies, d_scores);
    cudaDeviceSynchronize();

    cudaEvent_t e0, e1;
    cudaEventCreate(&e0); cudaEventCreate(&e1);
    int reps = 15;
    cudaEventRecord(e0);
    for (int r = 0; r < reps; r++) {
        sw_variant_kernel<MODE, 288><<<grid, block>>>(d_seqs, d_off_a, d_len_a, d_off_b, d_len_b, n_pairs, n_copies, d_scores);
    }
    cudaEventRecord(e1);
    cudaEventSynchronize(e1);
    float ms = 0.0f;
    cudaEventElapsedTime(&ms, e0, e1);
    cudaEventDestroy(e0); cudaEventDestroy(e1);
    cudaMemcpy(h_scores_out, d_scores, n_pairs * sizeof(int), cudaMemcpyDeviceToHost);
    return (cells_per_pass * reps) / ((double)ms * 1e6);
}

int main(int argc, char** argv) {
    const char* path = (argc > 1) ? argv[1] : "data/test_ood_flanks.bin";
    FILE* f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "Cannot open %s\n", path); return 1; }
    int n_pairs = 0;
    fread(&n_pairs, sizeof(int), 1, f);
    int* len_a = (int*)malloc(n_pairs * sizeof(int));
    int* len_b = (int*)malloc(n_pairs * sizeof(int));
    int* off_a = (int*)malloc(n_pairs * sizeof(int));
    int* off_b = (int*)malloc(n_pairs * sizeof(int));
    int cap = n_pairs * 600, pos = 0;
    uint8_t* seqs = (uint8_t*)malloc(cap);
    double cells = 0.0;
    for (int i = 0; i < n_pairs; i++) {
        int hdr[3]; fread(hdr, sizeof(int), 3, f);
        int la = hdr[0], lb = hdr[1];
        if (pos + la + lb > cap) { cap = (pos + la + lb) * 2; seqs = (uint8_t*)realloc(seqs, cap); }
        len_a[i] = la; len_b[i] = lb;
        off_a[i] = pos; fread(seqs + pos, 1, la, f); pos += la;
        off_b[i] = pos; fread(seqs + pos, 1, lb, f); pos += lb;
        cells += (double)la * (double)lb;
    }
    fclose(f);

    int n_copies = 128;
    double cells_per_pass = cells * n_copies;
    uint8_t* d_seqs; int *d_off_a, *d_len_a, *d_off_b, *d_len_b, *d_scores;
    cudaMalloc(&d_seqs, pos);
    cudaMalloc(&d_off_a, n_pairs * sizeof(int));
    cudaMalloc(&d_len_a, n_pairs * sizeof(int));
    cudaMalloc(&d_off_b, n_pairs * sizeof(int));
    cudaMalloc(&d_len_b, n_pairs * sizeof(int));
    cudaMalloc(&d_scores, n_pairs * n_copies * sizeof(int));
    cudaMemcpy(d_seqs, seqs, pos, cudaMemcpyHostToDevice);
    cudaMemcpy(d_off_a, off_a, n_pairs * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(d_len_a, len_a, n_pairs * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(d_off_b, off_b, n_pairs * sizeof(int), cudaMemcpyHostToDevice);
    cudaMemcpy(d_len_b, len_b, n_pairs * sizeof(int), cudaMemcpyHostToDevice);

    int* s0 = (int*)malloc(n_pairs * sizeof(int));
    int* s1 = (int*)malloc(n_pairs * sizeof(int));
    int* s2 = (int*)malloc(n_pairs * sizeof(int));
    int* s3 = (int*)malloc(n_pairs * sizeof(int));

    double g0 = run_bench<0>(d_seqs, d_off_a, d_len_a, d_off_b, d_len_b, n_pairs, n_copies, cells_per_pass, d_scores, s0);
    double g1 = run_bench<1>(d_seqs, d_off_a, d_len_a, d_off_b, d_len_b, n_pairs, n_copies, cells_per_pass, d_scores, s1);
    double g2 = run_bench<2>(d_seqs, d_off_a, d_len_a, d_off_b, d_len_b, n_pairs, n_copies, cells_per_pass, d_scores, s2);
    double g3 = run_bench<3>(d_seqs, d_off_a, d_len_a, d_off_b, d_len_b, n_pairs, n_copies, cells_per_pass, d_scores, s3);

    int ok1 = 1, ok2 = 1, ok3 = 1;
    for (int i = 0; i < n_pairs; i++) {
        if (s1[i] != s0[i]) ok1 = 0;
        if (s2[i] != 2 * s0[i] + 3) ok2 = 0;
        if (s3[i] != s0[i]) ok3 = 0;
    }

    printf("Dataset: %s (%d pairs x %d copies = %d matrices)\n", path, n_pairs, n_copies, n_pairs * n_copies);
    printf("  sw_15node   (canonical): %.2f GCUPS (1.000x) [ref]\n", g0);
    printf("  sw_13node   (factored) : %.2f GCUPS (%.3fx) [exact=%d]\n", g1, g1 / g0, ok1);
    printf("  logos_s2026 (11-node)  : %.2f GCUPS (%.3fx) [exact_2sw+3=%d]\n", g2, g2 / g0, ok2);
    printf("  logos_k1c0  (11-node)  : %.2f GCUPS (%.3fx) [exact_sw=%d]\n", g3, g3 / g0, ok3);
    return (ok1 && ok2 && ok3) ? 0 : 2;
}
