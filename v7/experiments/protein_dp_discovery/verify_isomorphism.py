"""Verify the 11-node Smith-Waterman isomorphism discovered by Logos (seed 2026).

Discovered recurrence (11 AST nodes, readout = grid_max):
  F(i, j) = max(diag, if_eq(3, max(up, left))) + if_eq(4, -2)

Canonical Smith-Waterman(+2, -1, -1) (15 AST nodes, readout = grid_max):
  H(i, j) = max(0, diag + if_eq(2, -1), up - 1, left - 1)

Theorem checked:
  1. For all pairs with at least one matching character (H_max > 0):
       max_{i,j} F(i, j) == 2 * max_{i,j} H(i, j) + 3
  2. For disjoint pairs with zero matching characters (H_max == 0):
       max_{i,j} F(i, j) == 0 == max_{i,j} H(i, j)
  3. Exact step-difference dominance check on every cell (i, j):
       H(i-1, j) <= H(i-1, j-1) + 3  and  H(i, j-1) <= H(i-1, j-1) + 3
     (hence up - 1 <= diag + 2 and left - 1 <= diag + 2, proving gap branches
     are dominated by diag + 2 on every match cell).
"""

import random
import numpy as np
from verify_discovery import BASE, DLL, eval_pair_scores, parse_prolog_expr, load_n_pairs


def run_cpu(sa, sb, mode):
    la, lb = len(sa), len(sb)
    prev = [0] * (lb + 1)
    best = 0
    max_step_diff = -999
    for i in range(1, la + 1):
        curr = [0] * (lb + 1)
        ca = sa[i - 1]
        for j in range(1, lb + 1):
            d, u, l = prev[j - 1], prev[j], curr[j - 1]
            eq = (ca == sb[j - 1])
            if mode == "s2026":
                v = max(d, 3 if eq else max(u, l)) + (4 if eq else -2)
            else:
                if u - d > max_step_diff:
                    max_step_diff = u - d
                if l - d > max_step_diff:
                    max_step_diff = l - d
                if eq:
                    assert max(u - 1, l - 1) <= d + 2, f"Dominance violated at ({i},{j}): d={d}, u={u}, l={l}"
                v = max(0, d + (2 if eq else -1), u - 1, l - 1)
            curr[j] = v
            if v > best:
                best = v
        prev = curr
    return best, max_step_diff


def main():
    print("=== 1. EXACT GPU CHECK ON ALL 5 BENCHMARK SPLITS (960 PAIRS) ===")
    e_s2026 = parse_prolog_expr("add(max(diag, if_eq(3, max(up, left))), if_eq(4, -2))")
    e_sw1 = ("max", 0, ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 1), ("sub", "left", 1))))
    total_ok = 0
    total_n = 0
    for sp in ["train", "test_indist", "test_ood_flanks", "test_adversarial", "test_high_indel"]:
        p = BASE / "data" / f"{sp}.bin"
        sl = DLL.dp_gpu_load_dataset(str(p).encode("utf-8"))
        n = load_n_pairs(p)
        a = eval_pair_scores(sl, "grid_max", e_s2026, n)
        b = eval_pair_scores(sl, "grid_max", e_sw1, n)
        diff = a - (2 * b + 3)
        ok = int(np.sum(diff == 0))
        total_ok += ok
        total_n += n
        print(f"  {sp:18s}: exact_match = {ok:3d}/{n:3d} | min_diff={int(diff.min())} max_diff={int(diff.max())}")
    assert total_ok == total_n, f"Mismatch on benchmark splits: {total_ok}/{total_n}"

    print("\n=== 2. ZERO-MATCH EDGE CASE CHECK ===")
    f_disjoint, _ = run_cpu([0, 0, 0, 0], [1, 1, 1, 1], "s2026")
    h_disjoint, _ = run_cpu([0, 0, 0, 0], [1, 1, 1, 1], "sw")
    print(f"  A='0000', B='1111': F={f_disjoint}, SW={h_disjoint} (both 0)")
    assert f_disjoint == 0 and h_disjoint == 0

    print("\n=== 3. MULTI-ALPHABET FUZZ CHECK + DOMINANCE LEMMA VERIFICATION ===")
    rng = random.Random(12345)
    global_max_step = -999
    suites = [
        ("Random 20-aa protein (len 15..40)", 20, 15, 40, 2000),
        ("Random 4-nt DNA     (len 20..40)", 4, 20, 40, 500),
        ("Adversarial binary  (len  2..14)", 2, 2, 14, 20000),
    ]
    for label, alpha, lo, hi, count in suites:
        eq_cnt = 0
        nz_cnt = 0
        zero_ok = 0
        zero_cnt = 0
        for _ in range(count):
            la, lb = rng.randint(lo, hi), rng.randint(lo, hi)
            a = [rng.randrange(alpha) for _ in range(la)]
            b = [rng.randrange(alpha) for _ in range(lb)]
            s_f, _ = run_cpu(a, b, "s2026")
            s_h, msd = run_cpu(a, b, "sw")
            if msd > global_max_step:
                global_max_step = msd
            if s_h > 0:
                nz_cnt += 1
                assert s_f == 2 * s_h + 3, f"Counterexample: {a}, {b}, F={s_f}, SW={s_h}"
                eq_cnt += 1
            else:
                zero_cnt += 1
                assert s_f == 0, f"Zero-match counterexample: {a}, {b}, F={s_f}, SW={s_h}"
                zero_ok += 1
        print(f"  {label}: {eq_cnt}/{nz_cnt} exact (2*SW+3), {zero_ok}/{zero_cnt} exact zero-match")

    print(f"\n  Max observed max(H(i-1,j)-H(i-1,j-1), H(i,j-1)-H(i-1,j-1)) = {global_max_step} (exact tight lemma bound <= 3)")
    assert global_max_step <= 3
    print("ISOMORPHISM_VERIFICATION_PASSED")


if __name__ == "__main__":
    main()
