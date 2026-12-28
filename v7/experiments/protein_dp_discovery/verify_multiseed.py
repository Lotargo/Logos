"""Multi-seed independent post-hoc verifier (seeds 42, 137, 2026) + SW(+2,-1,-1) correlation."""

import ctypes
import json
import math
import pathlib
import struct
import numpy as np

from verify_discovery import (
    BASE, DLL, eval_split_auc, eval_pair_scores, parse_prolog_expr,
    swap_ast, spearman_rho, kendall_tau, collect_tokens, check_linear_growth, load_n_pairs,
)


def main():
    splits = ["train", "test_indist", "test_ood_flanks", "test_adversarial", "test_high_indel"]
    slots, npairs = {}, {}
    for sp in splits:
        p = BASE / "data" / f"{sp}.bin"
        slots[sp] = DLL.dp_gpu_load_dataset(str(p).encode("utf-8"))
        npairs[sp] = load_n_pairs(p)

    refs = [
        ("REF:SW(+2,-1,-2)", "grid_max",
         ("max", 0, ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2))))),
        ("REF:SW(+2,-1,-1)", "grid_max",
         ("max", 0, ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 1), ("sub", "left", 1))))),
        ("REF:Ungapped-Loc", "grid_max",
         ("max", 0, ("add", "diag", ("if_eq", 2, -1)))),
        ("REF:LCSubstring", "grid_max",
         ("if_eq", ("add", "diag", 1), 0)),
        ("REF:LCS", "bottom_right",
         ("if_eq", ("add", "diag", 1), ("max", "up", "left"))),
        ("REF:Needleman-W", "bottom_right",
         ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2)))),
    ]

    sw2_ood = eval_pair_scores(slots["test_ood_flanks"], refs[0][1], refs[0][2], npairs["test_ood_flanks"])
    sw1_ood = eval_pair_scores(slots["test_ood_flanks"], refs[1][1], refs[1][2], npairs["test_ood_flanks"])
    sw1_ind = eval_pair_scores(slots["test_high_indel"], refs[1][1], refs[1][2], npairs["test_high_indel"])

    seed_files = [
        (42, BASE / "results_discovery.json"),
        (42, BASE / "results_extra_s42.json"),
        (137, BASE / "results_discovery_s137.json"),
        (137, BASE / "results_extra_s137.json"),
        (2026, BASE / "results_discovery_s2026.json"),
        (2026, BASE / "results_extra_s2026.json"),
    ]

    print("=" * 124)
    print("MULTI-SEED INDEPENDENT VERIFICATION (3 seeds x 5 arms incl. equal-time & random+prolog) vs 6 UNSEEN BASELINES")
    print("=" * 124)
    hdr = f"{'Seed / Model':26s} | {'train':6s} | {'indist':6s} | {'ood_fl':6s} | {'advers':6s} | {'hi_ind':6s} | {'sym':3s} | {'lin':3s} | {'gap':3s} | {'rho_sw1':7s} | {'tau_sw1':7s} | {'rho_sw2':7s}"
    print(hdr)
    print("-" * len(hdr))

    agg = {
        "random_no_prolog": [],
        "random_with_prolog": [],
        "evo_no_prolog": [],
        "evo_no_prolog_65k": [],
        "logos_full": [],
    }
    for seed, path in seed_files:
        if not path.exists():
            continue
        rows = json.loads(path.read_text(), strict=False)
        for d in rows:
            ro = d["readout"]
            expr = parse_prolog_expr(d["expr_prolog"])
            aucs = {sp: eval_split_auc(slots[sp], ro, expr)[0] for sp in splits}
            sc_ood = eval_pair_scores(slots["test_ood_flanks"], ro, expr, npairs["test_ood_flanks"])
            sc_ood_sw = eval_pair_scores(slots["test_ood_flanks"], ro, swap_ast(expr), npairs["test_ood_flanks"])
            sym_ok = bool(np.array_equal(sc_ood, sc_ood_sw))
            lin_ok, lin_info = check_linear_growth(ro, expr)
            toks = collect_tokens(expr)
            gap_ok = ("up" in toks and "left" in toks)
            rho1 = spearman_rho(sc_ood, sw1_ood)
            tau1 = kendall_tau(sc_ood, sw1_ood)
            rho2 = spearman_rho(sc_ood, sw2_ood)
            label = f"s{seed}:{d['arm']}"
            print(
                f"{label:26s} | {aucs['train']:6.4f} | {aucs['test_indist']:6.4f} | "
                f"{aucs['test_ood_flanks']:6.4f} | {aucs['test_adversarial']:6.4f} | "
                f"{aucs['test_high_indel']:6.4f} | {'Y' if sym_ok else 'N':3s} | "
                f"{'Y' if lin_ok else 'N':3s} | {'Y' if gap_ok else 'N':3s} | "
                f"{rho1:7.4f} | {tau1:7.4f} | {rho2:7.4f}"
            )
            agg[d["arm"]].append({
                "seed": seed, "aucs": aucs, "sym": sym_ok, "lin": lin_ok, "gap": gap_ok,
                "rho_sw1": rho1, "tau_sw1": tau1, "rho_sw2": rho2,
                "readout": ro, "expr": d["expr_prolog"], "size": d["size"],
                "elapsed_s": d["elapsed_s"], "prolog_checked": d["prolog_checked"],
            })

    print("-" * len(hdr))
    for name, ro, expr in refs:
        aucs = {sp: eval_split_auc(slots[sp], ro, expr)[0] for sp in splits}
        sc_ood = eval_pair_scores(slots["test_ood_flanks"], ro, expr, npairs["test_ood_flanks"])
        rho1 = spearman_rho(sc_ood, sw1_ood)
        tau1 = kendall_tau(sc_ood, sw1_ood)
        rho2 = spearman_rho(sc_ood, sw2_ood)
        toks = collect_tokens(expr)
        gap_ok = ("up" in toks and "left" in toks)
        print(
            f"{name:26s} | {aucs['train']:6.4f} | {aucs['test_indist']:6.4f} | "
            f"{aucs['test_ood_flanks']:6.4f} | {aucs['test_adversarial']:6.4f} | "
            f"{aucs['test_high_indel']:6.4f} | {'Y':3s} | {'Y':3s} | {'Y' if gap_ok else 'N':3s} | "
            f"{rho1:7.4f} | {tau1:7.4f} | {rho2:7.4f}"
        )

    print("\n=== 3-SEED MEAN SUMMARY ===")
    for arm, items in agg.items():
        if not items:
            continue
        m_ind = np.mean([x["aucs"]["test_indist"] for x in items])
        m_ood = np.mean([x["aucs"]["test_ood_flanks"] for x in items])
        m_adv = np.mean([x["aucs"]["test_adversarial"] for x in items])
        m_hi  = np.mean([x["aucs"]["test_high_indel"] for x in items])
        m_t   = np.mean([x["elapsed_s"] for x in items])
        n_sym = sum(x["sym"] for x in items)
        n_lin = sum(x["lin"] for x in items)
        n_gap = sum(x["gap"] for x in items)
        m_rho1 = np.mean([x["rho_sw1"] for x in items])
        print(
            f"  {arm:19s} ({m_t:4.1f}s): indist={m_ind:.4f} | ood_flanks={m_ood:.4f} | advers={m_adv:.4f} | "
            f"hi_indel={m_hi:.4f} | sym={n_sym}/{len(items)} | lin={n_lin}/{len(items)} | "
            f"gaps={n_gap}/{len(items)} | rho_sw1={m_rho1:.4f}"
        )

    print("\n=== DISCOVERED LOGOS_FULL FORMULAS (ALL SEEDS) ===")
    for x in agg["logos_full"]:
        print(f"  seed={x['seed']:4d} ({x['elapsed_s']:.1f}s, sz={x['size']:2d}): {x['readout']} {x['expr']}")

    (BASE / "multiseed_verification.json").write_text(json.dumps(agg, indent=2))


if __name__ == "__main__":
    main()
