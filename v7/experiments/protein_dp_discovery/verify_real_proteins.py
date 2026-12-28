"""Zero-shot evaluation on real biological protein superfamilies from UniProt/Swiss-Prot.

Evaluates the already-discovered Logos ASTs (trained ONLY on synthetic binary labels)
zero-shot on 24 real proteins spanning 5 classic remote-homology superfamilies
(Globin, Cytochrome c, Thioredoxin, Serine Protease, Lysozyme/Alpha-lactalbumin)
across mammals, plants, yeast, insects, bacteria, and phage.

Tests two negative controls:
  1. Cross-superfamily real non-homologous protein pairs (real biological decoys).
  2. 100% composition-matched shuffles of the positive homolog pairs.
"""

import json
import math
import pathlib
import random
import urllib.request
import numpy as np

from verify_discovery import (
    BASE, parse_prolog_expr, swap_ast, spearman_rho, kendall_tau
)

SUPERFAMILIES = {
    "globin": [
        "P69905",  # Human hemoglobin alpha
        "P68871",  # Human hemoglobin beta
        "P02185",  # Sperm whale myoglobin
        "P02232",  # Soybean leghemoglobin A (plant)
        "P02229",  # Chironomus insect globin CTT-III
        "P04252",  # Vitreoscilla bacterial globin
    ],
    "cytochrome_c": [
        "P99999",  # Human cytochrome c
        "P00044",  # Yeast iso-1-cytochrome c
        "P00059",  # Wheat cytochrome c
        "P00090",  # Pseudomonas cytochrome c-551 (bacterial)
        "P00081",  # Rhodospirillum cytochrome c2 (bacterial)
    ],
    "thioredoxin": [
        "P10599",  # Human thioredoxin
        "P0AA25",  # E. coli thioredoxin 1
        "P22217",  # Yeast thioredoxin 1
        "P29448",  # Arabidopsis thioredoxin H1
        "P14949",  # Bacillus subtilis thioredoxin (Gram-positive bacterial)
    ],
    "serine_protease": [
        "P00760",  # Bovine trypsin
        "P00766",  # Bovine chymotrypsinogen A
        "P00772",  # Pig pancreatic elastase
        "P00776",  # Streptomyces griseus protease A (bacterial)
    ],
    "lysozyme_lactalbumin": [
        "P00698",  # Hen egg-white lysozyme
        "P61626",  # Human lysozyme C
        "P00709",  # Human alpha-lactalbumin
        "P00711",  # Bovine alpha-lactalbumin
    ],
}

AA_MAP = {ch: i for i, ch in enumerate("ACDEFGHIKLMNPQRSTVWY")}
CACHE_PATH = BASE / "data" / "uniprot_real_proteins.json"


def fetch_uniprot():
    if CACHE_PATH.exists():
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    records = {}
    for fam, accs in SUPERFAMILIES.items():
        for acc in accs:
            url = f"https://rest.uniprot.org/uniprotkb/{acc}.fasta"
            txt = urllib.request.urlopen(url, timeout=15).read().decode("utf-8")
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            header = lines[0]
            seq = "".join(lines[1:])
            records[acc] = {"family": fam, "header": header, "seq": seq}
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    return records


def encode_seq(seq: str):
    return [AA_MAP[ch] for ch in seq if ch in AA_MAP]


def eval_ast_pair(readout, expr, sa, sb):
    la, lb = len(sa), len(sb)
    prev2 = [0] * (lb + 1)
    prev = [0] * (lb + 1)
    gmax = 0
    gsum = 0
    last = 0
    LIMIT = 1_000_000_000

    # Compile AST to a fast closure
    def compile_node(e):
        if isinstance(e, int):
            return lambda d, u, l, d2, i, j, eq, v=e: v
        if e == "diag": return lambda d, u, l, d2, i, j, eq: d
        if e == "up": return lambda d, u, l, d2, i, j, eq: u
        if e == "left": return lambda d, u, l, d2, i, j, eq: l
        if e == "diag2": return lambda d, u, l, d2, i, j, eq: d2
        if e == "i_pos": return lambda d, u, l, d2, i, j, eq: i
        if e == "j_pos": return lambda d, u, l, d2, i, j, eq: j
        if e == "eq": return lambda d, u, l, d2, i, j, eq: eq
        op = e[0]
        if op == "neg":
            f1 = compile_node(e[1])
            return lambda d, u, l, d2, i, j, eq: -f1(d, u, l, d2, i, j, eq)
        f1 = compile_node(e[1])
        f2 = compile_node(e[2])
        if op == "add": return lambda d, u, l, d2, i, j, eq: f1(d, u, l, d2, i, j, eq) + f2(d, u, l, d2, i, j, eq)
        if op == "sub": return lambda d, u, l, d2, i, j, eq: f1(d, u, l, d2, i, j, eq) - f2(d, u, l, d2, i, j, eq)
        if op == "mul": return lambda d, u, l, d2, i, j, eq: f1(d, u, l, d2, i, j, eq) * f2(d, u, l, d2, i, j, eq)
        if op == "min":
            def fn_min(d, u, l, d2, i, j, eq):
                a = f1(d, u, l, d2, i, j, eq); b = f2(d, u, l, d2, i, j, eq)
                return a if a < b else b
            return fn_min
        if op == "max":
            def fn_max(d, u, l, d2, i, j, eq):
                a = f1(d, u, l, d2, i, j, eq); b = f2(d, u, l, d2, i, j, eq)
                return a if a > b else b
            return fn_max
        if op == "if_eq":
            return lambda d, u, l, d2, i, j, eq: f1(d, u, l, d2, i, j, eq) if eq else f2(d, u, l, d2, i, j, eq)
        raise ValueError(op)

    fn = compile_node(expr)
    for i in range(1, la + 1):
        curr = [0] * (lb + 1)
        ca = sa[i - 1]
        for j in range(1, lb + 1):
            eq = 1 if ca == sb[j - 1] else 0
            v = fn(prev[j - 1], prev[j], curr[j - 1], prev2[j - 2] if j >= 2 else 0, i, j, eq)
            if v > LIMIT or v < -LIMIT:
                return -999999999
            curr[j] = v
            if v > gmax: gmax = v
            gsum += v
            last = v
        prev2 = prev
        prev = curr
    if readout == "grid_max": return gmax
    if readout == "bottom_right": return last
    return gsum


def auc_score(pos, neg):
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n: wins += 1.0
            elif p == n: wins += 0.5
    return wins / (len(pos) * len(neg))


def main():
    records = fetch_uniprot()
    accs = list(records.keys())
    encoded = {acc: encode_seq(records[acc]["seq"]) for acc in accs}
    lengths = [len(encoded[a]) for a in accs]
    print(f"Loaded {len(accs)} real Swiss-Prot/UniProt proteins across {len(SUPERFAMILIES)} superfamilies (len {min(lengths)}..{max(lengths)} aa)")

    pos_pairs = []
    cross_neg_pairs = []
    for i in range(len(accs)):
        for j in range(i + 1, len(accs)):
            a1, a2 = accs[i], accs[j]
            if records[a1]["family"] == records[a2]["family"]:
                pos_pairs.append((encoded[a1], encoded[a2], a1, a2))
            else:
                cross_neg_pairs.append((encoded[a1], encoded[a2], a1, a2))

    rng = random.Random(20261229)
    shuf_neg_pairs = []
    for sa, sb, a1, a2 in pos_pairs:
        s1, s2 = list(sa), list(sb)
        rng.shuffle(s1); rng.shuffle(s2)
        shuf_neg_pairs.append((s1, s2, a1 + "_shuf", a2 + "_shuf"))

    # Use all 47 pos pairs, 94 deterministic cross-family neg pairs, and 47 shuffled neg pairs
    rng.shuffle(cross_neg_pairs)
    cross_neg_sample = cross_neg_pairs[:94]
    print(f"Pairs: {len(pos_pairs)} real homologs | {len(cross_neg_sample)} cross-fold non-homologs | {len(shuf_neg_pairs)} composition-matched shuffles\n")

    models = []
    for seed, fname in [(42, "results_discovery.json"), (137, "results_discovery_s137.json"), (2026, "results_discovery_s2026.json")]:
        rows = json.loads((BASE / fname).read_text(encoding="utf-8"))
        for r in rows:
            if r["arm"] in ("logos_full", "evo_no_prolog"):
                models.append((f"s{seed}:{r['arm']}", r["readout"], parse_prolog_expr(r["expr_prolog"])))

    refs = [
        ("REF:SW(+2,-1,-1)", "grid_max",
         ("max", 0, ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 1), ("sub", "left", 1))))),
        ("REF:SW(+2,-1,-2)", "grid_max",
         ("max", 0, ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2))))),
        ("REF:Ungapped-Loc", "grid_max",
         ("max", 0, ("add", "diag", ("if_eq", 2, -1)))),
        ("REF:LCSubstring", "grid_max",
         ("if_eq", ("add", "diag", 1), 0)),
        ("REF:LCS", "bottom_right",
         ("if_eq", ("add", "diag", 1), ("max", "up", "left"))),
        ("REF:Needleman-W", "bottom_right",
         ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2)))),
    ]

    all_pairs = pos_pairs + cross_neg_sample
    sw1_all = np.array([eval_ast_pair(refs[0][1], refs[0][2], a, b) for a, b, _, _ in all_pairs], dtype=np.int64)

    hdr = f"{'Model':20s} | {'AUC_cross':9s} | {'AUC_shuf':8s} | {'sym?':4s} | {'rho_sw1':7s} | {'tau_sw1':7s}"
    print(hdr)
    print("-" * len(hdr))
    out_rows = []
    for name, ro, expr in models + refs:
        ps = [eval_ast_pair(ro, expr, a, b) for a, b, _, _ in pos_pairs]
        cn = [eval_ast_pair(ro, expr, a, b) for a, b, _, _ in cross_neg_sample]
        sn = [eval_ast_pair(ro, expr, a, b) for a, b, _, _ in shuf_neg_pairs]
        all_sc = np.array(ps + cn, dtype=np.int64)
        # Check symmetry on first 10 real pairs
        sw_expr = swap_ast(expr)
        sym_ok = all(eval_ast_pair(ro, expr, a, b) == eval_ast_pair(ro, sw_expr, a, b) for a, b, _, _ in pos_pairs[:10])
        auc_c = auc_score(ps, cn)
        auc_s = auc_score(ps, sn)
        rho = spearman_rho(all_sc, sw1_all)
        tau = kendall_tau(all_sc, sw1_all)
        print(f"{name:20s} | {auc_c:9.4f} | {auc_s:8.4f} | {'Y' if sym_ok else 'N':4s} | {rho:7.4f} | {tau:7.4f}")
        out_rows.append({
            "model": name, "auc_cross_fold": auc_c, "auc_shuffled": auc_s,
            "symmetric": sym_ok, "spearman_vs_sw1": rho, "kendall_vs_sw1": tau,
        })

    (BASE / "real_proteins_verification.json").write_text(json.dumps(out_rows, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
