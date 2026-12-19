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

## Adding an example

Link to a reproducible public problem and the exact definitions used. State the target independently of the candidate. Describe any translation of units, types, inputs or assumptions next to the theorem. Include a failing candidate when practical and give the command to check the file.
