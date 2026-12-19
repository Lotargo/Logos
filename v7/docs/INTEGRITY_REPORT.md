# Integrity Report: v7 Cognitive Engine — Audit of Trustworthiness

## Philosophy

v7 is designed as a **LEGO constructor**: it receives domain-specific building blocks (operators, variables, constants, physical laws) and a concrete task, then searches for a valid combination. This is **not** first-principle emergence (v9 paradigm). Within this architecture, providing domain axioms is not cheating — it is specification.

The question is: **can the engine's outputs be trusted?** Does it honestly report only what it actually discovered through search, or does it fabricate results through hidden bypasses?

---

## Classification

| Label | Meaning |
|-------|---------|
| ✅ **OK for v7** | Part of legitimate domain specification. Engine works as designed. |
| ⚠️ **Limitation** | Known architectural weakness. Output may be suboptimal or unreliable in edge cases. Must be documented. |
| ❌ **INTEGRITY VIOLATION** | Active deception. Engine reports a "discovery" that was pre-loaded or that bypassed the censor. Data cannot be trusted. |

---

## Findings

### 1. Domain Sandboxes (`engine.lisp:362-394`)

Each domain gets restricted operators, variables, and constants.

```lisp
(:relativity (values '(gamma add_vel) '(v1 v2) '(0 0.1 0.5 0.8 0.9 1.2)))
(:thermo     (values '(carnot delta_s) '(t_hot t_cold) '(0 100 300 500)))
(:quantum    (values '(seq h x_gate y_gate z_gate cnot oracle) '(q1 q2) nil))
```

**Verdict: ✅ OK for v7**

This is the task specification — telling the engine which bricks it may use. Without sandboxes, v7 would search an astronomically large space and never converge. This is not cheating; it is the contract between the operator and the engine.

**Note:** The `:unified` domain (line 390-393) merges ALL operators/variables/constants. Results from `:unified` carry more weight because the search space is larger and less constrained.

---

### 2. Hardcoded Gate Matrices (`quantum.pl:423-428`, `521-540`)

Pre-defined quantum gate matrices (H, X, Y, Z, T, CNOT, etc.) used to verify unitarity and compute synthesis fidelity.

```prolog
gate_matrix(h(_), [[0.70710678, 0.70710678], [0.70710678, -0.70710678]]).
gate_matrix(x_gate(_), [[0.0, 1.0], [1.0, 0.0]]).
...
```

**Verdict: ✅ OK for v7**

These are the laws of quantum mechanics — the rules of the LEGO set. Without them, the engine cannot verify unitarity or compute gate fidelity. The engine does not claim to "discover" these matrices; it uses them as the yardstick for correctness.

---

### 3. Hardcoded Calculus Rules (`calculus.pl:31-65`)

Symbolic differentiation rules (product rule, chain rule, derivatives of sin/cos, etc.).

```prolog
diff(sin(U), X, mul(cos(U), DU)).
diff(cos(U), X, mul(neg(sin(U)), DU)).
```

**Verdict: ✅ OK for v7**

These are the laws of calculus — the LEGO instruction manual for differentiation. The engine uses them to verify that a candidate AST is mathematically sound, not to solve a specific problem.

---

### 4. Hardcoded CSV Variable Mapping (`regression.pl:35,48`)

The regression domain hardcodes both the CSV file path and the variable names:

```prolog
csv_read_file('v7/engine/gravity_data.csv', Rows, [functor(row), arity(4)])
...
calculate_error(AST, [row(M1, M2, R_val, TargetF)|T], Error)
```

And the AST evaluator maps hardcoded atoms `m1`, `m2`, `r` to those columns.

**Verdict: ⚠️ Limitation — acceptable WITH caveat**

The engine is honest about what it does: it searches for a formula in terms of `m1`, `m2`, `r` to fit `gravity_data.csv`. The limitation is:
- Only one dataset is supported (`gravity_data.csv`)
- Variable names are baked in (must be `m1`, `m2`, `r` in the AST)
- The engine cannot generalize to arbitrary CSV data

**Trust is NOT violated** as long as the output is clearly documented as "regression result for gravity_data.csv using variables m1, m2, r." If the engine were to claim "I discovered the law of universal gravitation" without specifying that the problem was pre-structured with exactly those variables, that would be deception — but at the code level, it is honest about its limits.

---

### 5. Regression cost

Both backends now charge 0.01 per node across the SSE range and cap the total at 1000. Previously the cost disappeared at SSE 0.1. Variable divisors go through Prolog because the native kernel maps division by zero to zero. A low in-sample error still requires a held-out test.

### 6. Manual overrides

The historical worker could replace the score with zero in four domains. The calculus and unified branches were removed first. The multidimensional and relativity branches and their rule templates are also gone. The five special operator names now fail the ordinary domain checks. The old warp demo replaced the evaluator and has been retired.

### 7. Structural templates

Bulk mutation now samples two to five gates. The old template pool contained a complete 15-gate Toffoli decomposition twice. That affected what the search could claim to discover even when the circuit itself was valid. See the [cross-version checks](../../tests/SCORING.md).

---

### 8. Binary Censors in Multiple Domains

| Domain | Censor | Type | Returns |
|--------|--------|------|---------|
| Calculus | `calculus_censor` | Binary | 0.0 or 1000.0 |
| Multidim | `multidim_censor` | Binary | 0.0 or 1000.0 |
| Relativity | `relativity_censor` | Binary | 0.0 or 1000.0 |
| Thermodynamics | `thermo_censor` | Binary | 0.0 or 1000.0 |
| Holography | `holography_censor` | Binary | 0.0 or 1000.0 |

These rely on `valid_X(AST)` predicates that return true/false. The engine cannot tell if an invalid AST is "close" to being valid or hopelessly wrong.

**Verdict: ⚠️ Limitation — acceptable but WEAK**

The engine's search efficiency is dramatically reduced. It may:
- Reject an AST that is 90% correct (one wrong operator) just as harshly as a completely random one
- Get stuck in local plateaus with no gradient to follow
- Require exponentially more iterations to converge

**Trust is NOT actively violated** — the engine will still find valid solutions when they exist, and will correctly reject invalid ones. But the user should expect slow or failed convergence, especially in complex domains. This is a performance limitation, not a deception.

---

### 9. Blind Random Search (`engine.lisp:70-117`)

All mutations are pure random walks with no directed evolution.

```lisp
(defun mutate (ast)
  (if (< (random 10) 4) ; 40% chance to mutate operator
      (random-element *current-operators*)
      ...))
```

**Verdict: ⚠️ Limitation — acceptable but WEAK**

The engine has no notion of "search direction." In shallow search spaces (arithmetic, simple logic), this converges quickly. In complex spaces (quantum synthesis, symbolic regression), it frequently gets stuck in local minima.

**Trust is NOT violated**, but convergence guarantees are absent. The engine may:
- Report "no solution found" after N iterations even though a solution exists
- Find a solution but not the optimal one
- Find different solutions on different runs (non-deterministic)

Users should: (a) run multiple times with different seeds, (b) increase iterations for complex domains, (c) not interpret failure to converge as proof that no solution exists.

---

## Summary

| # | Issue | Category | Verdict | Impact on Trust |
|---|-------|----------|---------|-----------------|
| 1 | Domain sandboxes | Design choice | ✅ OK | None |
| 2 | Hardcoded gate matrices | Domain axioms | ✅ OK | None |
| 3 | Hardcoded calculus rules | Domain axioms | ✅ OK | None |
| 4 | Hardcoded CSV mapping | Limitation | ⚠️ OK with caveat | None if documented |
| 5 | Regression cost | Fixed | Tested with Prolog | Validate generalization separately |
| 6 | Manual score overrides | Removed | Tested | Recheck historical candidates |
| 7 | Structural Toffoli templates | Removed | Tested | Rerun historical discovery benchmarks |
| 8 | Binary censors (5 domains) | Weakness | ⚠️ Acceptable | Slow/failed convergence, no active deception |
| 9 | Blind random search | Weakness | ⚠️ Acceptable | Non-deterministic, no convergence guarantee |

---

## Recommended Actions

- Add fitness gradients to binary censors.
- Expose a random seed for reproducible runs.
- Store the original task next to each candidate and its independently computed score.

### Interpreting results

A successful domain check establishes the constraints encoded by that domain. Recompute the requested outputs independently, especially for historical relativity and multidimensional examples. For synthesis, compare the whole circuit to the target matrix and record the search seed. For regression, report both fit and performance on unseen data.
