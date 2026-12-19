# How Logos scores candidates

A score of zero means the selected evaluator found no penalty under its own rules. A dimensionally valid expression may still miss the requested target. For a discovery claim, keep the original task, candidate, allowed operators, seed, budget and an independent check against the task.

## What changed

| Path | Previous behavior | Current check |
| --- | --- | --- |
| v7 multidimensional and relativity workers | Special mutations could replace the evaluator's score with zero. Templates could also change the rules during the search. | Fixed rules score each candidate. The five historical operators fail both their domain checks and the unified checks. |
| v7 and v8 warp demonstrations | The scripts replaced the Lisp checker and ignored its result. | Retired. Use the negative controls in [domain_smoke.lisp](../v7/tests/domain_smoke.lisp) and [test_scoring.py](test_scoring.py). |
| v7 circuit synthesis | Bulk mutation could draw a complete Toffoli decomposition. | Each replacement sequence samples two to five gates. Earlier runs cannot establish independent discovery. |
| v7 regression | The size cost disappeared above an SSE threshold. Native division could silently turn undefined results into zero. | Both paths charge 0.01 per node up to a total of 1000. Prolog checks variable and zero divisors. This can reduce throughput. |
| v7 through v9 unified evaluation | Unknown compound operators inherited their arguments' scores. Integer and floating-point literals could get different penalties. | Require a matching rule and handle numeric zero and one consistently. Atoms remain valid symbolic leaves. The [numeric checks](../shared/score_checks.pl) handle literal and closed arithmetic denominators and direct self-subtraction. General symbolic nonzero proofs are outside this check. |
| v7 through v9 quantum evaluation | Unknown matrices or dimension mismatches could become identities. v7 had a separate structural filter. | v7 checks local gates under composition. v8 and v9 require supported numeric matrices or sequences and check unitarity at the existing rounding precision. Unitarity alone says nothing about the intended algorithm. |
| v8 and v9 generated operators | A rule could be credited for an unrelated mutation. The generic fallback could shadow the registered rule. | Only unified target search can register an alias. Its expansion must improve the score and the alias must reproduce that score. The rule is local to the worker. |
| v9 NSPL | The first token alone could earn zero. Some demonstrations announced a solution without checking the task. | Parse the full prefix stream for supported arithmetic, logic and quantum packets. Other domains fail closed. The cooperative demo reports packet validity, the cross-domain demo counts pattern matches, and the singularity demo reports inconclusive searches. |

## Scope and evidence

- **v1 through v6** received a static review of the Ruby scoring and success paths in [archive.zip](../archive.zip). v1 counts matching test cases. Later versions separate fitness from passing the tests. No equivalent operator-name override surfaced in those paths. Archived programs were neither executed nor modified.
- **v7 through v9** received targeted source review and live SWI-Prolog and SBCL tests. The native Sonata DLL and GPU paths were not benchmarked. Tests exercise routing when the native backend is unavailable or unsuitable.
- **v10** uses the v7 worker for Boolean search. [Logos Cell](../v10/logos_cell/engine.py) counts differences between observed and requested truth tables. The [service tests](../v10/tests/test_cell.py) also cover radio and quarry examples. The [Lean examples](../proofs/README.md) cover specific Boolean statements.
- **Historical reports** have not been independently reproduced. The v8 and v9 chart generators for LENR, singularities, the Hamiltonian and entropy synthesize curves from formulas and noise. The plots illustrate scenarios. They cannot establish convergence. Existing image files remain unchanged.

## Unified search in v7, v8 and v9

The [task checker](../shared/unified_task.pl) receives the fixed starting
expression and the proposed solution on every evaluation. Its goal is to
preserve the specified behavior while repairing broken components.
The earlier extensible grammar remains available for diagnostics only.

| Call | Meaning |
| --- | --- |
| `censor(structure,unified,AST,P)` | Structural score, including registered aliases |
| `censor(target,unified,AST,P)` | Missing task, returns 1000 |
| `censor(target,unified(Goal),AST,P)` | Check AST against Goal |
| `score_unified(Goal,AST,P)` | Same check, with a tagged reply in the daemon |

The Lisp worker binds `*unified-goal*` to the serialized seed and retains its
best measured candidate independently of exploratory moves. The parent
checks candidates in a fresh daemon before collecting winners, creating ADFs
or reporting discoveries. Hybrid checks keep the same goal. For a standalone
call to `check-with-prolog`, bind `*unified-goal*` to `(lisp-to-prolog seed)`.
Use `:structure` for a standalone grammar check with no goal.

Supported obligations include the following.

- `add` represents two required components in either order. `sub` keeps
  their order. Both components must pass. Dropping the outer operation fails.
- A circuit must prepare the same two-qubit state from |00⟩ up to global
  phase. Supported gates are H, X, Y, Z, CNOT, oracle and sequential
  composition. The checker uses integer amplitudes and cross products.
  It does not certify equality of two unitaries on arbitrary inputs.
- A Carnot pair must preserve both reservoir values and have hot > cold > 0.
  Following [thermo.pl](../v7/engine/thermo.pl), t_hot and t_cold denote
  500 K and 300 K. Only the broken zero hot slot in a goal means repair to
  the defined hot reservoir. An explicitly positive hot value stays fixed.
- Logic over p and q is compared on all four truth assignments. Numeric
  literals compare by value. Unrecognized obligations cannot earn zero.

For example, the grand experiment provides a working Bell circuit and a
broken Carnot pair. Its input receives 500. Keeping the state and repairing
the hot reservoir earns zero. A lone sine, a cosine or an invented operator
with no verified expansion cannot replace the pair. A winning repair does
not constitute discovery of a Bell circuit. The score is a fraction of
failed obligations, scaled by 1000. A partial candidate is diagnostic only.
This interface does not infer a goal from free text or from an arbitrary
malformed seed. New task families require explicit semantics and tests.

## Regression in v8 and v9

The [shared evaluator](../shared/regression.pl) reads the last column as the
target. Numeric tables retain their first row. Inputs are available by position
(`v1`, `v2`, ...) and by CSV header or an optional adjacent `.columns` file
with a single row of input names. Explicit schemas must match in order.
Only the regression schema, never the mutation vocabulary, travels with the
candidate. The daemon prefixes each regression reply with `score `.

Use `regression_metrics(Path, Names, AST, SSE, Complexity, Penalty)` with an
atom path and a list of input names (or `[]` for automatic binding) to inspect
the sum of squared residuals and size charge separately. Each AST node costs
`0.01 * (1 + sigma)` in v8 and `0.01 * log(1 + sigma)` in v9, where sigma is
the population standard deviation of the target. Repeated subexpressions
pay for their nodes. They do not invalidate a fit.

For total cost C up to 500 the penalty is C. Above 500 the monotone transform
`1000 - 500 / (1 + log(C / 500))` leaves room for large finite costs below
the failure value 1000. Missing inputs, unsupported operations and undefined
values on any row fail the entire candidate. Workers retain the lowest
penalty seen, including the starting expression. Use independent RMSE and
compare with that start when measuring what the search actually learned.

## Reproduce the checks

Run from the repository root with Python, SWI-Prolog and SBCL on PATH. Keep the shared directory next to the version directories. The service tests also require uv.

```sh
python tests/test_unified.py -v
sbcl --noinform --no-sysinit --no-userinit --script tests/unified_smoke.lisp v7
sbcl --noinform --no-sysinit --no-userinit --script tests/unified_smoke.lisp v8
sbcl --noinform --no-sysinit --no-userinit --script tests/unified_smoke.lisp v9
python tests/test_regression.py -v
python tests/test_scoring.py -v
sbcl --noinform --no-sysinit --no-userinit --script v7/tests/domain_smoke.lisp
sbcl --noinform --no-sysinit --no-userinit --script tests/operator_smoke.lisp v8
sbcl --noinform --no-sysinit --no-userinit --script tests/operator_smoke.lisp v9
uv run --project v10 --locked python -m unittest discover -s v10/tests -v
```

The operator tests compare an alias to its expansion, remove the rule, and require rejection on the next query. Positive controls ensure a disconnected daemon cannot pass by returning 1000 for every request.
