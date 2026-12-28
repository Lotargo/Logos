# Formal Proofs (`proofs/`)

Date: 2026-12-28  
Toolchain: `leanprover/lean4:v4.22.0` ([`lean-toolchain`](lean-toolchain))  
Cross-references: [v7 Scientific Documentation Index](../v7/docs/00.INDEX.md) | [Protein DP Discovery Report](../v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md) | [Scoring Audit](../tests/SCORING.md)

Every Lean 4 file in this directory compiles standalone with `import Std` only (zero Mathlib, zero `sorry`, zero `Classical.choice`) under `-DwarningAsError=true`. Each module states its claim independently of the candidate implementation, prints exact axioms via `#print axioms`, and lists the assumptions that must be checked outside Lean.

---

## Proof Index

| File | Supporting Document | Core Claims | Axioms Used |
| --- | --- | --- | --- |
| [`Boolean.lean`](Boolean.lean) | [Root `README.md` XOR Example](../README.md#find-xor-starting-from-or) | Four-row completeness for 2-input Boolean functions, exact XOR specification match, and OR counterexample. | `propext` (none for `decide` theorems) |
| [`SmithWaterman.lean`](SmithWaterman.lean) | [`v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md`](../v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md) | Exact tight step bounds, match-cell dominance, two-parameter 11-node Smith-Waterman isomorphism (`k >= 1, c >= 0`), sequence symmetry, and asymmetric negative control. | `propext`, `Quot.sound` (none for `decide` negative control) |

---

## 1. Boolean Synthesis ([`Boolean.lean`](Boolean.lean))

Checks the [XOR example](../README.md#find-xor-starting-from-or). The [API contract](../v10/logos_cell/contract.py) specifies the four-row order (`TT, TF, FT, FF`), and the [worker](../v10/native/boolean.pl) evaluates each row via the [v7 predicate](../v7/engine/logic.pl).

| Theorem | Claim |
| --- | --- |
| `Logos.rows_complete` | Two total functions of two Boolean inputs agree on all inputs exactly when their four output rows match. |
| `Logos.xor_example` | The XOR candidate matches `[false, true, true, false]` and returns `true` exactly when its arguments differ. |
| `Logos.seed_wrong` | Negative control: the initial OR candidate fails the requested table. |

**Assumptions outside Lean:** correspondence between JSON operator names, the Prolog evaluator, and Lean's `Bool.xor` / `Bool.or`. The proof makes no claim about search runtime or convergence rate.

---

## 2. Protein Sequence Alignment DP Discovery ([`SmithWaterman.lean`](SmithWaterman.lean))

Verifies the 11-node DP recurrence autonomously discovered by Logos `v7` (`seed = 2026`) and its entire two-parameter generalization (`k >= 1, c >= 0`) documented in [`v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md`](../v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md).

| Theorem | Claim |
| --- | --- |
| `Logos.sw_step_left`, `Logos.sw_step_up` | Canonical `SW(+2, -1, -1)` satisfies the exact tight step bounds `H(i, j+1) <= H(i, j) + 3` and `H(i+1, j) <= H(i, j) + 3` for any `eq : Nat -> Nat -> Bool`. |
| `Logos.sw_match_dominance` | At every match cell, `diag + 2` dominates both gap branches `up - 1` and `left - 1`. |
| `Logos.logosParam_cell_invariant` | For all `k >= 1, c >= 0` and every cell `(i, j)`, `max (logosParam k c eq i j) c = k * sw eq i j + c`. |
| `Logos.logosParam_gridMax_total` | Unconditional total theorem for any `eq, m, n`: `gridMax (logosParam k c eq) m n = if gridMax (sw eq) m n = 0 then 0 else k * gridMax (sw eq) m n + c`. |
| `Logos.logos_gridMax_total`, `Logos.logos_gridMax_eq` | Specialization (`k = 2, c = 3`) for the exact seed-2026 AST discovered by Logos. |
| `Logos.logos10_gridMax_eq` | Shift-free, scale-free 11-node specialization (`k = 1, c = 0`): `gridMax (logos10 eq) m n = gridMax (sw eq) m n` unconditionally with no branch. |
| `Logos.logosParam_gridMax_symm`, `Logos.logos_gridMax_symm` | Swapping sequence order `(A, B) <-> (B, A)` preserves `gridMax` across the entire family. |
| `Logos.evo_no_prolog_asymmetric` | Negative control: an asymmetric `left`-only recurrence fails `(A, B) <-> (B, A)` symmetry (`4 != 2` on `A = "AA"`, `B = "ABA"`). |

**Assumptions outside Lean:** correspondence between the CUDA/Lisp RPN evaluator in [`v7/experiments/protein_dp_discovery/`](../v7/experiments/protein_dp_discovery/) and the Lean recurrence definitions. Empirical cross-checks across `23 461` pairs are documented in [`v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md`](../v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md#exhaustive-empirical-verification-verify_isomorphismpy).

---

## Verification Commands

Run from `proofs/` with Lean 4.22.0 or [Elan](https://lean-lang.org/install/manual/):

```sh
lean -DwarningAsError=true Boolean.lean
lean -DwarningAsError=true SmithWaterman.lean
```

Both commands must exit with status `0`, emit zero warnings, and report no `sorryAx` or `Classical.choice` in `#print axioms` output.

---

## Adding a Proof

1. Link to a reproducible public problem in [`v7/docs/00.INDEX.md`](../v7/docs/00.INDEX.md) (or the relevant version README) and reference the exact definitions used.
2. State the target specification independently of the candidate implementation.
3. Explicitly list assumptions, translations, and units checked outside Lean.
4. Include a failing negative-control theorem whenever practical, and verify with `lean -DwarningAsError=true`.
