# Public proofs

Each example states a claim about a public task, identifies the input and the reference specification, and names the assumptions a reader must check outside Lean. Keep private research inputs and local run reports out of this directory.

## Boolean synthesis

[Boolean.lean](Boolean.lean) checks the [XOR example](../README.md#find-xor-starting-from-or) using only the Lean standard library. The [API contract](../v10/logos_cell/contract.py) specifies the order of the four rows. The [worker](../v10/native/boolean.pl) evaluates each row with the [v7 predicate](../v7/engine/logic.pl).

| Theorem | Claim |
| --- | --- |
| `Logos.rows_complete` | Two total functions of two Boolean inputs agree on all inputs exactly when their four output rows match. |
| `Logos.xor_example` | The XOR candidate matches the requested list and returns true exactly when its arguments differ. |
| `Logos.seed_wrong` | The initial OR candidate fails the requested table. |

Run from the repository root with Lean 4.22.0 or [Elan](https://lean-lang.org/install/manual/).

```sh
cd proofs
lean -DwarningAsError=true Boolean.lean
```

The final commands print the axioms used by each theorem. The correspondence between JSON operators, the evaluator and Lean functions is a separate implementation check. The proof makes no claim about how quickly the search finds a candidate.

## Protein sequence alignment DP discovery

[SmithWaterman.lean](SmithWaterman.lean) verifies the 11-node DP recurrence autonomously discovered by Logos `v7` (`seed = 2026`) and its entire two-parameter generalization `(k >= 1, c >= 0)` in the [protein sequence alignment discovery study](../v7/docs/PROTEIN_DP_DISCOVERY_REPORT.md), using only the Lean standard library.

| Theorem | Claim |
| --- | --- |
| `Logos.sw_step_left`, `Logos.sw_step_up` | Canonical `SW(+2, -1, -1)` satisfies the exact tight step bound `H(i, j+1) <= H(i, j) + 3` and `H(i+1, j) <= H(i, j) + 3` for any residue-equality predicate `eq : Nat -> Nat -> Bool`. |
| `Logos.sw_match_dominance` | At every match cell, `diag + 2` dominates both gap branches `up - 1` and `left - 1`. |
| `Logos.logosParam_cell_invariant` | For all `k >= 1, c >= 0` and every cell `(i, j)`, `max (logosParam k c eq i j) c = k * sw eq i j + c`. |
| `Logos.logosParam_gridMax_total` | Unconditional total theorem for any `eq, m, n`: `gridMax (logosParam k c eq) m n = if gridMax (sw eq) m n = 0 then 0 else k * gridMax (sw eq) m n + c`. |
| `Logos.logos_gridMax_total` | Specialization (`k = 2, c = 3`) for the exact seed-2026 AST discovered by Logos. |
| `Logos.logos10_gridMax_eq` | Shift-free, scale-free 11-node specialization (`k = 1, c = 0`): `gridMax (logos10 eq) m n = gridMax (sw eq) m n` unconditionally with no branch. |
| `Logos.logosParam_gridMax_symm` | Swapping sequence order `(A, B) <-> (B, A)` preserves `gridMax (logosParam k c eq)` for the entire family. |
| `Logos.evo_no_prolog_asymmetric` | Negative control showing an asymmetric `left`-only recurrence fails `(A, B) <-> (B, A)` symmetry. |

Run from the repository root with Lean 4.22.0 or [Elan](https://lean-lang.org/install/manual/).

```sh
cd proofs
lean -DwarningAsError=true SmithWaterman.lean
```

## Adding an example

Link to a reproducible public problem and the exact definitions used. State the target independently of the candidate. Describe any translation of units, types, inputs or assumptions next to the theorem. Include a failing candidate when practical and give the command to check the file.
