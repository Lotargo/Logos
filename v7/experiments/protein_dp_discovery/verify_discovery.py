"""Independent post-hoc verifier for the Anti-Tomato Protein DP Discovery experiment.

Evaluates:
  - All 3 ablation arms from results_discovery.json (random_no_prolog, evo_no_prolog, logos_full)
  - 5 unseen canonical reference DP algorithms (SW, NW, Ungapped-Local, LCS, LCSubstring)
Across all 5 splits:
  - train, test_indist, test_ood_flanks, test_adversarial, test_high_indel
Plus:
  - Empirical symmetry check: eval(A, B) == eval(B, A) across all test_ood_flanks pairs
  - Rank correlation (Spearman rho, Kendall tau) against canonical Smith-Waterman
  - Structural/algebraic checklist (gapped? local reset? symmetric? linear vs exponential?)
"""

import ctypes
import json
import math
import pathlib
import struct
import numpy as np

BASE = pathlib.Path(__file__).resolve().parent
DLL = ctypes.CDLL(str(BASE / "dp_gpu_eval.dll"))

DLL.dp_gpu_load_dataset.argtypes = [ctypes.c_char_p]
DLL.dp_gpu_load_dataset.restype = ctypes.c_int

DLL.dp_gpu_eval_batch.argtypes = [
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_int),
    ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
]
DLL.dp_gpu_eval_batch.restype = ctypes.c_int

DLL.dp_gpu_eval_pair_scores.argtypes = [
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
    ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(ctypes.c_int),
]
DLL.dp_gpu_eval_pair_scores.restype = ctypes.c_int

OP = {
    "add": 1, "sub": 2, "mul": 3, "min": 4, "max": 5, "if_eq": 6, "neg": 7,
    "diag": 8, "up": 9, "left": 10, "diag2": 11, "i_pos": 12, "j_pos": 13, "eq": 14,
}
RO = {"grid_max": 0, "bottom_right": 1, "grid_sum": 2}


def parse_prolog_expr(s: str):
    """Recursive-descent parser for Prolog-style expressions produced by logos_dp_search.lisp."""
    s = s.strip()
    i = 0
    n = len(s)

    def skip_ws():
        nonlocal i
        while i < n and s[i].isspace():
            i += 1

    def parse():
        nonlocal i
        skip_ws()
        if i < n and (s[i] == "-" or s[i].isdigit()):
            j = i + 1
            while j < n and s[j].isdigit():
                j += 1
            val = int(s[i:j])
            i = j
            return val
        j = i
        while j < n and (s[j].isalnum() or s[j] == "_"):
            j += 1
        name = s[i:j]
        i = j
        skip_ws()
        if i < n and s[i] == "(":
            i += 1
            args = []
            while True:
                args.append(parse())
                skip_ws()
                if i < n and s[i] == ",":
                    i += 1
                elif i < n and s[i] == ")":
                    i += 1
                    break
                else:
                    raise ValueError(f"Parse error at {i}: {s[i:]}")
            return (name, *args)
        return name

    return parse()


def swap_ast(expr):
    if expr == "up":
        return "left"
    if expr == "left":
        return "up"
    if expr == "i_pos":
        return "j_pos"
    if expr == "j_pos":
        return "i_pos"
    if isinstance(expr, tuple):
        return (expr[0], *(swap_ast(x) for x in expr[1:]))
    return expr


def flatten_rpn(expr):
    ops, args = [], []

    def walk(e):
        if isinstance(e, int):
            ops.append(15)
            args.append(e)
        elif isinstance(e, str):
            ops.append(OP[e])
            args.append(0)
        else:
            for ch in e[1:]:
                walk(ch)
            ops.append(OP[e[0]])
            args.append(0)

    walk(expr)
    return ops, args


def eval_split_auc(slot_id, readout, expr):
    ops, args = flatten_rpn(expr)
    c_ops = (ctypes.c_int * len(ops))(*ops)
    c_args = (ctypes.c_int * len(args))(*args)
    c_offs = (ctypes.c_int * 1)(0)
    c_lens = (ctypes.c_int * 1)(len(ops))
    c_ros = (ctypes.c_int * 1)(RO[readout])
    c_auc = (ctypes.c_float * 1)()
    c_m = (ctypes.c_float * 1)()
    rc = DLL.dp_gpu_eval_batch(slot_id, c_ops, c_args, c_offs, c_lens, c_ros, 1, 0, c_auc, c_m)
    assert rc == 0
    return float(c_auc[0]), float(c_m[0])


def eval_pair_scores(slot_id, readout, expr, n_pairs):
    ops, args = flatten_rpn(expr)
    c_ops = (ctypes.c_int * len(ops))(*ops)
    c_args = (ctypes.c_int * len(args))(*args)
    out = (ctypes.c_int * n_pairs)()
    got = DLL.dp_gpu_eval_pair_scores(slot_id, c_ops, c_args, len(ops), RO[readout], out)
    assert got == n_pairs
    return np.array([out[i] for i in range(n_pairs)], dtype=np.int64)


def rankdata(x):
    order = np.argsort(x, kind="mergesort")
    ranks = np.empty(len(x), dtype=np.float64)
    i = 0
    n = len(x)
    while i < n:
        j = i
        while j + 1 < n and x[order[j + 1]] == x[order[i]]:
            j += 1
        avg_r = 0.5 * (i + j) + 1.0
        ranks[order[i : j + 1]] = avg_r
        i = j + 1
    return ranks


def spearman_rho(x, y):
    rx, ry = rankdata(x), rankdata(y)
    rx -= rx.mean()
    ry -= ry.mean()
    denom = math.sqrt(float((rx * rx).sum() * (ry * ry).sum()))
    return 0.0 if denom == 0 else float((rx * ry).sum() / denom)


def kendall_tau(x, y):
    n = len(x)
    c = d = tx = ty = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx = x[i] - x[j]
            dy = y[i] - y[j]
            if dx == 0 and dy == 0:
                continue
            if dx == 0:
                tx += 1
            elif dy == 0:
                ty += 1
            elif (dx > 0 and dy > 0) or (dx < 0 and dy < 0):
                c += 1
            else:
                d += 1
    denom = math.sqrt((c + d + tx) * (c + d + ty))
    return 0.0 if denom == 0 else (c - d) / denom


def eval_cpu_pair(readout, expr, sa, sb):
    """Pure Python reference evaluator for a single pair (sanity & growth-rate check)."""
    la, lb = len(sa), len(sb)
    prev2 = [0] * (lb + 1)
    prev = [0] * (lb + 1)
    gmax = 0
    gsum = 0
    last = 0
    LIMIT = 1_000_000_000

    def ev(e, diag, up, left, diag2, i, j, eq):
        if isinstance(e, int):
            return e
        if e == "diag": return diag
        if e == "up": return up
        if e == "left": return left
        if e == "diag2": return diag2
        if e == "i_pos": return i
        if e == "j_pos": return j
        if e == "eq": return eq
        op = e[0]
        if op == "neg": return -ev(e[1], diag, up, left, diag2, i, j, eq)
        a = ev(e[1], diag, up, left, diag2, i, j, eq)
        b = ev(e[2], diag, up, left, diag2, i, j, eq)
        if op == "add": return a + b
        if op == "sub": return a - b
        if op == "mul": return a * b
        if op == "min": return a if a < b else b
        if op == "max": return a if a > b else b
        if op == "if_eq": return a if eq else b
        raise ValueError(op)

    for i in range(1, la + 1):
        curr = [0] * (lb + 1)
        for j in range(1, lb + 1):
            eq = 1 if sa[i - 1] == sb[j - 1] else 0
            v = ev(expr, prev[j - 1], prev[j], curr[j - 1], prev2[j - 2] if j >= 2 else 0, i, j, eq)
            if abs(v) > LIMIT:
                return None
            curr[j] = v
            if v > gmax: gmax = v
            gsum += v
            last = v
        prev2 = prev
        prev = curr
    if readout == "grid_max": return gmax
    if readout == "bottom_right": return last
    return gsum


def check_linear_growth(readout, expr):
    """Check H(A^40, A^40) / H(A^20, A^20): linear DP has ratio <= 2.5; exponential blows up or overflows."""
    s20 = eval_cpu_pair(readout, expr, [0] * 20, [0] * 20)
    s40 = eval_cpu_pair(readout, expr, [0] * 40, [0] * 40)
    if s20 is None or s40 is None:
        return False, "OVERFLOW"
    if s20 == 0:
        return (s40 == 0), f"{s20}->{s40}"
    ratio = abs(s40 / s20)
    return (ratio <= 2.5), f"{s20}->{s40} ({ratio:.2f}x)"


def collect_tokens(expr):
    out = set()
    if isinstance(expr, tuple):
        out.add(expr[0])
        for ch in expr[1:]:
            out |= collect_tokens(ch)
    else:
        out.add(expr)
    return out


def load_n_pairs(path):
    with open(path, "rb") as f:
        return struct.unpack("<i", f.read(4))[0]


def main():
    splits = ["train", "test_indist", "test_ood_flanks", "test_adversarial", "test_high_indel"]
    slots = {}
    npairs = {}
    for sp in splits:
        p = BASE / "data" / f"{sp}.bin"
        slots[sp] = DLL.dp_gpu_load_dataset(str(p).encode("utf-8"))
        npairs[sp] = load_n_pairs(p)

    # 5 unseen canonical reference DP algorithms
    refs = [
        ("REF:Smith-Waterman", "grid_max",
         ("max", 0, ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2))))),
        ("REF:Ungapped-Local", "grid_max",
         ("max", 0, ("add", "diag", ("if_eq", 2, -1)))),
        ("REF:LCSubstring", "grid_max",
         ("if_eq", ("add", "diag", 1), 0)),
        ("REF:LCS", "bottom_right",
         ("if_eq", ("add", "diag", 1), ("max", "up", "left"))),
        ("REF:Needleman-Wunsch", "bottom_right",
         ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2)))),
    ]

    discovered = json.loads((BASE / "results_discovery.json").read_text(), strict=False)
    entries = []
    for d in discovered:
        entries.append((f"ARM:{d['arm']}", d["readout"], parse_prolog_expr(d["expr_prolog"]), d))
    for name, ro, expr in refs:
        entries.append((name, ro, expr, None))

    # Reference SW scores for rank correlation
    sw_scores = {}
    for sp in ["test_ood_flanks", "test_high_indel", "test_adversarial"]:
        sw_scores[sp] = eval_pair_scores(slots[sp], refs[0][1], refs[0][2], npairs[sp])

    print("=" * 112)
    print("INDEPENDENT POST-HOC VERIFICATION (AUC across Train + 4 Unseen Held-Out Splits)")
    print("=" * 112)
    hdr = f"{'Model / Arm':22s} | {'train':7s} | {'indist':7s} | {'ood_flk':7s} | {'advers':7s} | {'hi_indl':7s} | {'sym?':5s} | {'rho_ood':7s} | {'tau_ood':7s} | {'rho_ind':7s}"
    print(hdr)
    print("-" * len(hdr))

    summary_out = []
    for name, ro, expr, meta in entries:
        aucs = {}
        for sp in splits:
            auc, _ = eval_split_auc(slots[sp], ro, expr)
            aucs[sp] = auc
        sc_ood = eval_pair_scores(slots["test_ood_flanks"], ro, expr, npairs["test_ood_flanks"])
        sc_ood_swapped = eval_pair_scores(slots["test_ood_flanks"], ro, swap_ast(expr), npairs["test_ood_flanks"])
        sym_ok = bool(np.array_equal(sc_ood, sc_ood_swapped))
        sc_ind = eval_pair_scores(slots["test_high_indel"], ro, expr, npairs["test_high_indel"])
        rho_ood = spearman_rho(sc_ood, sw_scores["test_ood_flanks"])
        tau_ood = kendall_tau(sc_ood, sw_scores["test_ood_flanks"])
        rho_ind = spearman_rho(sc_ind, sw_scores["test_high_indel"])

        print(
            f"{name:22s} | {aucs['train']:7.4f} | {aucs['test_indist']:7.4f} | "
            f"{aucs['test_ood_flanks']:7.4f} | {aucs['test_adversarial']:7.4f} | "
            f"{aucs['test_high_indel']:7.4f} | {'YES' if sym_ok else 'NO ':5s} | "
            f"{rho_ood:7.4f} | {tau_ood:7.4f} | {rho_ind:7.4f}"
        )
        toks = collect_tokens(expr)
        lin_ok, lin_info = check_linear_growth(ro, expr)
        summary_out.append({
            "name": name,
            "readout": ro,
            "expr": meta["expr_prolog"] if meta else str(expr),
            "aucs": aucs,
            "symmetric_empirical": sym_ok,
            "linear_growth_ok": lin_ok,
            "linear_growth_info": lin_info,
            "spearman_ood_vs_sw": rho_ood,
            "kendall_ood_vs_sw": tau_ood,
            "spearman_high_indel_vs_sw": rho_ind,
            "uses_gaps_up_and_left": ("up" in toks and "left" in toks),
            "uses_diag2_shortcut": ("diag2" in toks),
            "uses_pos_distractor": ("i_pos" in toks or "j_pos" in toks),
            "meta": meta,
        })

    print("\n--- Structural Inspection of Discovered ASTs ---")
    for row in summary_out:
        if row["name"].startswith("ARM:"):
            print(
                f"  {row['name']:22s}: readout={row['readout']:12s} | sym={row['symmetric_empirical']} "
                f"| linear={row['linear_growth_ok']} ({row['linear_growth_info']}) "
                f"| gaps={row['uses_gaps_up_and_left']} | diag2={row['uses_diag2_shortcut']} | pos={row['uses_pos_distractor']}"
            )
            print(f"    AST: {row['expr']}")

    (BASE / "verification_summary.json").write_text(json.dumps(summary_out, indent=2))


if __name__ == "__main__":
    main()
