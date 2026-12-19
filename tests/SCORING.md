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
python tests/test_regression.py -v
python tests/test_scoring.py -v
sbcl --noinform --no-sysinit --no-userinit --script v7/tests/domain_smoke.lisp
sbcl --noinform --no-sysinit --no-userinit --script tests/operator_smoke.lisp v8
sbcl --noinform --no-sysinit --no-userinit --script tests/operator_smoke.lisp v9
uv run --project v10 --locked python -m unittest discover -s v10/tests -v
```

The operator tests compare an alias to its expansion, remove the rule, and require rejection on the next query. Positive controls ensure a disconnected daemon cannot pass by returning 1000 for every request.
