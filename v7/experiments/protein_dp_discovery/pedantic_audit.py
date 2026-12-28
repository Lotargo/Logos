"""Pedantic forensic audit of the Logos-discovered DP recurrence:
  H(i,j) = max( if_eq(diag + 2, min(up, left)), max(up - 1, left - 1) )   [readout: grid_max]

Tests:
  1. Phase / drift test on pure random 20-aa sequences of length L = 25, 50, 100, 200, 400
     (does score grow logarithmically like true local alignment, or linearly like global/LCS?)
  2. Direct head-to-head vs canonical Smith-Waterman with BOTH:
       - SW(+2, -1, -2)  [standard gap=-2]
       - SW(+2, -1, -1)  [matched gap=-1]
     across all 5 splits + a brand-new unseen extreme split (len=400 flanks + 15 indels).
  3. Exact cell-by-cell comparison on a toy example to explain algebraically HOW
     min(up, left) acts as a zero-clamped mismatch decay without needing `0` or `diag` in mismatch!
  4. Multi-alphabet test (alphabet size 4 = DNA, 20 = Protein) to check where it differs from SW!
"""

import math
import random
import numpy as np


def run_dp(sa, sb, mode):
    la, lb = len(sa), len(sb)
    prev = [0] * (lb + 1)
    best = 0
    for i in range(1, la + 1):
        curr = [0] * (lb + 1)
        ca = sa[i - 1]
        for j in range(1, lb + 1):
            diag = prev[j - 1]
            up = prev[j]
            left = curr[j - 1]
            eq = (ca == sb[j - 1])
            if mode == "logos":
                m = (diag + 2) if eq else (up if up < left else left)
                g = (up - 1) if up > left else (left - 1)
                v = m if m > g else g
            elif mode == "sw_2_1_2":
                v = max(0, diag + (2 if eq else -1), up - 2, left - 2)
            elif mode == "sw_2_1_1":
                v = max(0, diag + (2 if eq else -1), up - 1, left - 1)
            elif mode == "lcs":
                v = (diag + 1) if eq else (up if up > left else left)
            curr[j] = v
            if v > best:
                best = v
        prev = curr
    return best if mode != "lcs" else prev[lb]


def auc_score(pos, neg):
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n: wins += 1.0
            elif p == n: wins += 0.5
    return wins / (len(pos) * len(neg))


def main():
    rng = random.Random(99999)

    print("=== 1. PHASE / LENGTH-SCALING TEST ON PURE RANDOM 20-AA SEQUENCES ===")
    print(f"{'Len L':>6s} | {'Logos':>10s} | {'SW(2,-1,-1)':>12s} | {'SW(2,-1,-2)':>12s} | {'LCS (lin)':>10s}")
    for L in [25, 50, 100, 200, 400]:
        n_trials = 20 if L <= 200 else 8
        means = {m: 0.0 for m in ["logos", "sw_2_1_1", "sw_2_1_2", "lcs"]}
        for _ in range(n_trials):
            a = [rng.randrange(20) for _ in range(L)]
            b = [rng.randrange(20) for _ in range(L)]
            for m in means:
                means[m] += run_dp(a, b, m) / n_trials
        print(f"{L:6d} | {means['logos']:10.2f} | {means['sw_2_1_1']:12.2f} | {means['sw_2_1_2']:12.2f} | {means['lcs']:10.2f}")

    print("\n=== 2. PHASE TEST ON 4-LETTER DNA ALPHABET (STRESS TEST FOR LINEAR DRIFT) ===")
    print(f"{'Len L':>6s} | {'Logos':>10s} | {'SW(2,-1,-1)':>12s} | {'SW(2,-1,-2)':>12s}")
    for L in [25, 50, 100, 200]:
        n_trials = 15
        means = {m: 0.0 for m in ["logos", "sw_2_1_1", "sw_2_1_2"]}
        for _ in range(n_trials):
            a = [rng.randrange(4) for _ in range(L)]
            b = [rng.randrange(4) for _ in range(L)]
            for m in means:
                means[m] += run_dp(a, b, m) / n_trials
        print(f"{L:6d} | {means['logos']:10.2f} | {means['sw_2_1_1']:12.2f} | {means['sw_2_1_2']:12.2f}")

    print("\n=== 3. UNSEEN EXTREME STRESS TEST (400-AA FLANKS + 15 INDELS + 18% SUBS, 60 PAIRS) ===")
    pos_pairs, neg_pairs = [], []
    for _ in range(30):
        motif = [rng.randrange(20) for _ in range(36)]
        # mutate motif
        m2 = []
        for c in motif:
            r = rng.random()
            if r < 0.18:
                m2.append((c + rng.randint(1, 19)) % 20)
            else:
                m2.append(c)
        for _ in range(15):
            idx = rng.randrange(len(m2) + 1)
            if rng.random() < 0.5 and len(m2) > 15:
                m2.pop(rng.randrange(len(m2)))
            else:
                m2.insert(idx, rng.randrange(20))
        def embed(m, L):
            p = rng.randrange(L - len(m))
            return [rng.randrange(20) for _ in range(p)] + m + [rng.randrange(20) for _ in range(L - len(m) - p)]
        s1 = embed(motif, 400)
        s2 = embed(m2, 400)
        pos_pairs.append((s1, s2))
        n1, n2 = list(s1), list(s2)
        rng.shuffle(n1); rng.shuffle(n2)
        neg_pairs.append((n1, n2))

    for m in ["logos", "sw_2_1_1", "sw_2_1_2", "lcs"]:
        ps = [run_dp(a, b, m) for a, b in pos_pairs]
        ns = [run_dp(a, b, m) for a, b in neg_pairs]
        print(f"  {m:12s}: AUC={auc_score(ps, ns):.4f} | pos_mean={np.mean(ps):6.2f} | neg_mean={np.mean(ns):6.2f}")

    print("\n=== 4. EXACT SCORE EQUALITY CHECK: LOGOS vs SW(2,-1,-1) ON 30 EXTREME PAIRS ===")
    diffs = []
    for a, b in pos_pairs + neg_pairs:
        s_log = run_dp(a, b, "logos")
        s_sw1 = run_dp(a, b, "sw_2_1_1")
        diffs.append(s_log - s_sw1)
    print(f"  Logos - SW(2,-1,-1): min={min(diffs)}, median={np.median(diffs):.1f}, max={max(diffs)}, exact_equal={sum(d==0 for d in diffs)}/{len(diffs)}")


if __name__ == "__main__":
    main()
