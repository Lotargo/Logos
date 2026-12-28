// CPU SIMD smoke test (standalone C, no CFFI needed)
#include <stdio.h>
#include <math.h>
#include <windows.h>

// Import from DLL
typedef int (*eval_fn)(const float*, int, int, const int*, const float*, int, float*);
typedef int (*batch_fn)(const float*, int, int, int, const int*, const float*, int, float*);
typedef int (*soa_batch_fn)(const float*, int, int, const int*, const float*, const int*, const int*, int, float*);
typedef int (*soa_prefilter_fn)(const float*, int, int, const int*, const float*, const int*, const int*, int, int, int, int*, float*);
typedef int (*simd_level_fn)();
typedef int (*force_simd_fn)(int);

int main() {
    HMODULE dll = LoadLibraryA("cuda/sonata_cuda.dll");
    if (!dll) {
        printf("FAIL: cannot load sonata_cuda.dll (error %lu)\n", GetLastError());
        return 1;
    }

    eval_fn eval   = (eval_fn)GetProcAddress(dll, "sonata_cpu_eval_ast_sse");
    batch_fn batch = (batch_fn)GetProcAddress(dll, "sonata_cpu_eval_ast_sse_batch");
    eval_fn eval_soa = (eval_fn)GetProcAddress(dll, "sonata_cpu_eval_ast_soa_masked");
    soa_batch_fn soa_batch = (soa_batch_fn)GetProcAddress(dll, "sonata_cpu_eval_ast_soa_batch");
    soa_prefilter_fn soa_prefilter = (soa_prefilter_fn)GetProcAddress(dll, "sonata_cpu_eval_ast_soa_prefilter");
    simd_level_fn simd_level = (simd_level_fn)GetProcAddress(dll, "sonata_cpu_simd_level");
    force_simd_fn force_simd = (force_simd_fn)GetProcAddress(dll, "sonata_cpu_force_simd_level");

    if (!eval || !batch || !eval_soa || !soa_batch || !soa_prefilter || !simd_level || !force_simd) {
        printf("FAIL: cannot find exports\n");
        FreeLibrary(dll);
        return 1;
    }

    printf("=== CPU SIMD Smoke Test ===\n");
    int auto_level = simd_level();
    printf("Auto SIMD level: %d (0=scalar,1=SSE2,2=AVX,3=AVX2)\n", auto_level);
    int pass = 1;

    // Reference data for all level tests
    int opcodes[] = {11, 12, 3, 11, 1};  // v0 2.0 * v1 +
    float args[]  = {0, 2.0f, 0, 1, 0};
    float data[]  = {1,2,4, 3,4,10, 5,6,16, 0,1,1};
    int n_rows = 4, n_vars = 3, ast_len = 5;

    // Sin test data
    int sopcodes[] = {11, 5, 12, 11, 3, 1};  // v0 sin 2.0 v1 * +
    float sargs[]  = {0, 0, 2.0f, 1, 0, 0};
    float sdata[]  = {0,0,0, 1.5707963f,0,1, 0,3,6};

    // Batch data
    int bopcodes[] = {11, 12, 3, 11, 1};  // v0 3.0 * v1 +
    float bargs[]  = {0, 3.0f, 0, 1, 0};
    float bdata[]  = {1,0,3, 2,1,7, 0,5,5, 4,0,12};
    float bresults[2];

    // Test with auto-detected level
    {
        float result = 0;
        int ret = eval(data, n_rows, n_vars, opcodes, args, ast_len, &result);
        printf("Auto:          SSE=%g %s\n", result,
               (ret==0 && fabs(result)<1e-5)?" PASS":" FAIL");
        if (ret!=0 || fabs(result)>=1e-5) pass = 0;
    }

    // Test each level explicitly
    const char* level_names[] = {"scalar", "SSE2", "AVX", "AVX2"};
    for (int level = 0; level <= 3; level++) {
        force_simd(level);
        float result = 0;
        int ret = eval(data, n_rows, n_vars, opcodes, args, ast_len, &result);
        printf("Level %d (%-6s): SSE=%g %s\n", level, level_names[level], result,
               (ret==0 && fabs(result)<1e-5)?" PASS":" FAIL");
        if (ret!=0 || fabs(result)>=1e-5) pass = 0;
    }

    // Test sin at each level (transcendental functions)
    for (int level = 0; level <= 3; level++) {
        force_simd(level);
        float result = 0;
        int ret = eval(sdata, 3, 3, sopcodes, sargs, 6, &result);
        printf("Sin L%d:         SSE=%g %s\n", level, result,
               (ret==0 && fabs(result)<1e-5)?" PASS":" FAIL");
        if (ret!=0 || fabs(result)>=1e-5) pass = 0;
    }

    // Batch test
    {
        force_simd(-1);
        memset(bresults, 0, sizeof(bresults));
        int ret = batch(bdata, 2, 2, 3, bopcodes, bargs, 5, bresults);
        printf("Batch:         SSEs=%g,%g %s\n", bresults[0], bresults[1],
               (ret==0 && fabs(bresults[0])<1e-5 && fabs(bresults[1])<1e-5)?" PASS":" FAIL");
        if (ret!=0 || fabs(bresults[0])>=1e-5 || fabs(bresults[1])>=1e-5) pass = 0;
    }

    // Wrong AST sanity check
    {
        int wopcodes[] = {11, 11, 1};
        float wargs[]  = {0, 1, 0};
        float result = 0;
        int ret = eval(data, 4, 3, wopcodes, wargs, 3, &result);
        printf("Wrong AST:     SSE=%g (expect >0) %s\n", result,
               (ret==0 && result>1e-5)?" PASS":" FAIL");
        if (ret!=0 || result<=1e-5) pass = 0;
    }

    // Large test: 1000 rows to verify no OOB issues with gather
    {
        int large_rows = 1000;
        int nv = 3;
        float* ldata = (float*)malloc(large_rows * nv * sizeof(float));
        for (int i = 0; i < large_rows; i++) {
            ldata[i * nv + 0] = (float)i;
            ldata[i * nv + 1] = (float)(i * 2);
            ldata[i * nv + 2] = (float)(i * 2 + i * 2);  // target = v0*2 + v1 = i*2 + i*2 = i*4
        }
        // AST: (+ (* v0 2.0) v1) -> pred = v0*2 + v1 = i*2 + i*2 = i*4
        // target = i*4 -> diff = 0
        {
            force_simd(-1);
            float result = 0;
            int ret = eval(ldata, large_rows, nv, opcodes, args, ast_len, &result);
            printf("Large %d:     SSE=%g %s\n", large_rows, result,
                   (ret==0 && fabs(result)<1e-3)?" PASS":" FAIL");
            if (ret!=0 || fabs(result)>=1e-3) pass = 0;
        }
        // Force each level
        for (int level = 0; level <= 3; level++) {
            force_simd(level);
            float result = 0;
            int ret = eval(ldata, large_rows, nv, opcodes, args, ast_len, &result);
            printf("Large L%d:     SSE=%g %s\n", level, result,
                   (ret==0 && fabs(result)<1e-3)?" PASS":" FAIL");
            if (ret!=0 || fabs(result)>=1e-3) pass = 0;
        }
        free(ldata);
    }

    // SoA masked tests: accuracy (tiled T=128 & tiny row8), batch, and honesty checks
    {
        int n_rows = 1000, nv = 4;
        float* soa = (float*)malloc(n_rows * nv * sizeof(float));
        for (int i = 0; i < n_rows; i++) {
            float m1 = 1.0f + (float)(i % 10);
            float m2 = 2.0f + (float)((i * 3) % 7);
            float r  = 1.0f + (float)(i % 5);
            soa[0 * n_rows + i] = m1;
            soa[1 * n_rows + i] = m2;
            soa[2 * n_rows + i] = r;
            soa[3 * n_rows + i] = (m1 * m2) / (r * r);
        }
        // gravity: ((v0 * v1) / (v2 * v2)) * 1.0
        int gops[] = {11, 11, 3, 11, 11, 3, 4, 12, 3};
        float gargs[] = {0, 1, 0, 2, 2, 0, 0, 1.0f, 0};
        for (int lvl = 0; lvl <= 3; lvl += 3) {
            force_simd(lvl);
            float res = -1.0f;
            int ret = eval_soa(soa, n_rows, nv, gops, gargs, 9, &res);
            printf("SoA gravity L%d: SSE=%g %s\n", lvl, res,
                   (ret==0 && fabs(res)<1e-4)?" PASS":" FAIL");
            if (ret!=0 || fabs(res)>=1e-4) pass = 0;
        }
        // SoA batch with 2 independent ASTs (exact + wrong)
        {
            force_simd(-1);
            int cops[] = {11, 11, 3, 11, 11, 3, 4, 12, 3,  11, 11, 1};
            float cargs[] = {0, 1, 0, 2, 2, 0, 0, 1.0f, 0,  0, 1, 0};
            int offs[] = {0, 9};
            int lens[] = {9, 3};
            float outs[2] = {-1.0f, -1.0f};
            int ret = soa_batch(soa, n_rows, nv, cops, cargs, offs, lens, 2, outs);
            printf("SoA batch:     SSEs=%g,%g %s\n", outs[0], outs[1],
                   (ret==0 && fabs(outs[0])<1e-4 && outs[1]>10.0f)?" PASS":" FAIL");
            if (ret!=0 || fabs(outs[0])>=1e-4 || outs[1]<=10.0f) pass = 0;
        }
        // Two-stage speculative pre-filter: winner hidden at index 2 among 4 ASTs (incl. bad div/0).
        {
            force_simd(-1);
            int pops[] = {
                11, 11, 1,                                 // 0: v0 + v1 (wrong)
                11, 12, 4,                                 // 1: v0 / 0.0 (invalid -> 1000)
                11, 11, 3, 11, 11, 3, 4, 12, 3,            // 2: exact gravity (SSE=0)
                11, 11, 3, 11, 11, 3, 4, 12, 3             // 3: gravity * 1.5 (near miss)
            };
            float pargs[] = {
                0, 1, 0,
                0, 0.0f, 0,
                0, 1, 0, 2, 2, 0, 0, 1.0f, 0,
                0, 1, 0, 2, 2, 0, 0, 1.5f, 0
            };
            int poffs[] = {0, 3, 6, 15};
            int plens[] = {3, 3, 9, 9};
            int idxs[2] = {-1, -1};
            float errs[2] = {-1.0f, -1.0f};
            int ret = soa_prefilter(soa, n_rows, nv, pops, pargs, poffs, plens, 4, 128, 2, idxs, errs);
            int ok = (ret == 0 && idxs[0] == 2 && fabs(errs[0]) < 1e-4 && idxs[1] == 3 && errs[1] > 1.0f);
            printf("SoA prefilter: top=%d(%g),%d(%g) %s\n", idxs[0], errs[0], idxs[1], errs[1], ok?" PASS":" FAIL");
            if (!ok) pass = 0;
        }
        // Honesty checks: div/0, sqrt(-1), log(0), target-column var index (OOB)
        float zsoa[16] = {1,4,7,9,  2,-1,8,10,  3,0,2,4,  1,1,1,1};
        int sq_ops[] = {11, 9}; float sq_args[] = {1, 0};
        int lg_ops[] = {11, 8}; float lg_args[] = {2, 0};
        int bv_ops[] = {11};    float bv_args[] = {3}; // target col = forbidden
        for (int lvl = 0; lvl <= 3; lvl += 3) {
            force_simd(lvl);
            float r1=0, r2=0, r3=0, r4=0;
            eval_soa(zsoa, 4, 4, gops, gargs, 9, &r1);
            eval_soa(zsoa, 4, 4, sq_ops, sq_args, 2, &r2);
            eval_soa(zsoa, 4, 4, lg_ops, lg_args, 2, &r3);
            eval_soa(zsoa, 4, 4, bv_ops, bv_args, 1, &r4);
            int ok = (r1==1000.0f && r2==1000.0f && r3==1000.0f && r4==1000.0f);
            printf("Honesty L%d:    div=%g sqrt=%g log=%g badvar=%g %s\n",
                   lvl, r1, r2, r3, r4, ok?" PASS":" FAIL");
            if (!ok) pass = 0;
        }
        // Audit regression #1: sqrt(sin(exp(100))) produces NaN -> must return 1000 on BOTH <32 and tiled AVX2
        {
            int nan_ops[] = {11, 12, 3, 7, 5, 9}; // sqrt(sin(exp(v0 * 100)))
            float nan_args[] = {0, 100.0f, 0, 0, 0, 0};
            for (int nr = 20; nr <= 128; nr += 108) {
                for (int lvl = 0; lvl <= 3; lvl += 3) {
                    force_simd(lvl);
                    float r = -1.0f;
                    eval_soa(soa, nr, nv, nan_ops, nan_args, 6, &r);
                    int ok = (r == 1000.0f);
                    printf("NaN sqrt L%d (%3d rows): %g %s\n", lvl, nr, r, ok ? " PASS" : " FAIL");
                    if (!ok) pass = 0;
                }
            }
        }
        // Audit regression #2: legacy AoS AVX2 tail (n_rows=20, 20%8=4) with y = x0 + 1.0 must give SSE=0
        {
            float aos20[40];
            for (int i = 0; i < 20; i++) {
                aos20[i * 2 + 0] = (float)i;
                aos20[i * 2 + 1] = (float)i + 1.0f;
            }
            int lops[] = {11, 12, 1};
            float largs[] = {0, 1.0f, 0};
            force_simd(3);
            float res = -1.0f;
            eval(aos20, 20, 2, lops, largs, 3, &res);
            int ok = (fabs(res) < 1e-4);
            printf("Legacy AoS tail (20): SSE=%g %s\n", res, ok ? " PASS" : " FAIL");
            if (!ok) pass = 0;
        }
        // Audit regression #3: SQR+ADD->FMA, commutative CONST*VAR, and deep register-reuse tree (>16 insns)
        {
            float* soa2 = (float*)malloc(256 * 2 * sizeof(float));
            for (int i = 0; i < 256; i++) {
                float x = 0.5f + 0.01f * (float)i;
                soa2[0 * 256 + i] = x;
                // (x*x + 2.5) + (2.0*x + 3.0)
                soa2[1 * 256 + i] = (x * x + 2.5f) + (2.0f * x + 3.0f);
            }
            // x*x + 2.5 + (2.0*x + 3.0) -> tests SQR->FMA and CONST*VAR canonicalization
            int fops[] = {11, 11, 3, 12, 1,  12, 11, 3, 12, 1,  1};
            float fargs[] = {0, 0, 0, 2.5f, 0,  2.0f, 0, 0, 3.0f, 0,  0};
            force_simd(3);
            float r_avx = -1.0f;
            eval_soa(soa2, 256, 2, fops, fargs, 11, &r_avx);
            int ok = (fabs(r_avx) < 1e-3);
            printf("SQR->FMA + canon: SSE=%g %s\n", r_avx, ok ? " PASS" : " FAIL");
            if (!ok) pass = 0;

            // Deep 20-op chain (20 instructions > 16 reg slots, needs dead-reg reuse): (((x+1)+1)... 20 times)
            int dops[41]; float dargs[41];
            dops[0] = 11; dargs[0] = 0;
            for (int k = 0; k < 20; k++) {
                dops[1 + 2 * k] = 12; dargs[1 + 2 * k] = 1.0f;
                dops[2 + 2 * k] = 1;  dargs[2 + 2 * k] = 0.0f;
            }
            for (int i = 0; i < 256; i++) soa2[1 * 256 + i] = soa2[0 * 256 + i] + 20.0f;
            force_simd(3);
            float r_deep = -1.0f;
            eval_soa(soa2, 256, 2, dops, dargs, 41, &r_deep);
            int ok_d = (fabs(r_deep) < 1e-3);
            printf("Reg-reuse 20-op:  SSE=%g %s\n", r_deep, ok_d ? " PASS" : " FAIL");
            if (!ok_d) pass = 0;
            free(soa2);
        }
        // Audit regression #4: prefilter late-singularity fallback (row 15 div/0 only after pre_rows=8)
        {
            float late[32]; // 16 rows x 2 cols
            for (int i = 0; i < 16; i++) {
                late[0 * 16 + i] = (i == 15) ? 0.0f : 1.0f;
                late[1 * 16 + i] = 1.0f;
            }
            // cand 0: 1.0 / v0 (SSE=0 on rows 0..7, div/0 on row 15!)
            // cand 1: v0 + 0.5 (SSE>0 on rows 0..7, valid everywhere!)
            int pops[] = {12, 11, 4,  11, 12, 1};
            float pargs[] = {1.0f, 0, 0,  0, 0.5f, 0};
            int poffs[] = {0, 3};
            int plens[] = {3, 3};
            int idx[1] = {-1}; float err[1] = {-1.0f};
            force_simd(3);
            int ret = soa_prefilter(late, 16, 2, pops, pargs, poffs, plens, 2, 8, 1, idx, err);
            int ok = (ret == 0 && idx[0] == 1 && err[0] < 100.0f);
            printf("Prefilter late0:  top=%d(%g) %s\n", idx[0], err[0], ok ? " PASS" : " FAIL");
            if (!ok) pass = 0;
        }
        free(soa);
    }

    force_simd(-1);
    FreeLibrary(dll);

    printf("\n=== %s ===\n", pass?"ALL TESTS PASSED":"SOME TESTS FAILED");
    return pass ? 0 : 1;
}
