"""Calibrate SM75 GCUPS and verify dataset separability across 5 classic DP baselines."""

import ctypes
from pathlib import Path

BASE = Path(__file__).resolve().parent
DLL = ctypes.CDLL(str(BASE / "dp_gpu_eval.dll"))

DLL.dp_gpu_load_dataset.argtypes = [ctypes.c_char_p]
DLL.dp_gpu_load_dataset.restype = ctypes.c_int

DLL.dp_gpu_eval_batch.argtypes = [
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
]
DLL.dp_gpu_eval_batch.restype = ctypes.c_int

DLL.dp_gpu_benchmark_gcups.argtypes = [ctypes.c_int]
DLL.dp_gpu_benchmark_gcups.restype = ctypes.c_double

OP = {
    "add": 1, "sub": 2, "mul": 3, "min": 4, "max": 5, "if_eq": 6, "neg": 7,
    "diag": 8, "up": 9, "left": 10, "diag2": 11, "i_pos": 12, "j_pos": 13, "eq": 14, "const": 15,
}
RO = {"grid_max": 0, "bottom_right": 1, "grid_sum": 2}


def compile_expr(expr):
    ops, args = [], []
    def walk(e):
        if isinstance(e, int):
            ops.append(OP["const"]); args.append(e)
        elif isinstance(e, str):
            ops.append(OP[e]); args.append(0)
        else:
            op = e[0]
            for child in e[1:]:
                walk(child)
            ops.append(OP[op]); args.append(0)
    walk(expr)
    return ops, args


# 5 classic reference DP algorithms (NEVER shown to search!)
REFS = [
    ("Smith-Waterman", "grid_max",
     ("max", 0, ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2))))),
    ("Needleman-Wunsch", "bottom_right",
     ("max", ("add", "diag", ("if_eq", 2, -1)), ("max", ("sub", "up", 2), ("sub", "left", 2)))),
    ("Ungapped-Local", "grid_max",
     ("max", 0, ("add", "diag", ("if_eq", 2, -1)))),
    ("LCS", "bottom_right",
     ("if_eq", ("add", "diag", 1), ("max", "up", "left"))),
    ("LCSubstring", "grid_max",
     ("if_eq", ("add", "diag", 1), 0)),
]

ops_all, args_all, offs, lens, ros = [], [], [], [], []
for name, ro, expr in REFS:
    o, a = compile_expr(expr)
    offs.append(len(ops_all))
    lens.append(len(o))
    ros.append(RO[ro])
    ops_all.extend(o)
    args_all.extend(a)

n = len(REFS)
c_ops = (ctypes.c_int * len(ops_all))(*ops_all)
c_args = (ctypes.c_int * len(args_all))(*args_all)
c_offs = (ctypes.c_int * n)(*offs)
c_lens = (ctypes.c_int * n)(*lens)
c_ros = (ctypes.c_int * n)(*ros)
c_aucs = (ctypes.c_float * n)()
c_margs = (ctypes.c_float * n)()

splits = ["train", "test_indist", "test_ood_flanks", "test_adversarial", "test_high_indel"]
slots = {s: DLL.dp_gpu_load_dataset(str(BASE / "data" / f"{s}.bin").encode()) for s in splits}

print(f"SM75 RTX 2070 Super SW Calibration (train ~80aa): {DLL.dp_gpu_benchmark_gcups(slots['train']):.2f} GCUPS")
print(f"SM75 RTX 2070 Super SW Calibration (ood ~210aa):  {DLL.dp_gpu_benchmark_gcups(slots['test_ood_flanks']):.2f} GCUPS\n")

header = f"{'Algorithm':18s} | " + " | ".join(f"{s:>16s}" for s in splits)
print(header)
print("-" * len(header))

table = {name: {} for name, _, _ in REFS}
for s in splits:
    rc = DLL.dp_gpu_eval_batch(slots[s], c_ops, c_args, c_offs, c_lens, c_ros, n, 0, c_aucs, c_margs)
    assert rc == 0, rc
    for i, (name, _, _) in enumerate(REFS):
        table[name][s] = (c_aucs[i], c_margs[i])

for name, _, _ in REFS:
    vals = " | ".join(f"{table[name][s][0]:.4f} ({table[name][s][1]:+.2f})" for s in splits)
    print(f"{name:18s} | {vals}")
