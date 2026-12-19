import Std

/-!
# Boolean synthesis from the public README

Specification: README.md, “Find XOR starting from OR”.
The target is true exactly when the two Boolean inputs differ.
The task gives the outputs [false, true, true, false] in TT, TF, FT, FF order.
Compare TRUTH_TABLE_ORDER in v10/logos_cell/contract.py and truth_mask/2
in v10/native/boolean.pl. The argument order matters even for symmetric tasks.

The first theorem applies to any total function on two Booleans. The second
checks the meaning of the candidate ["xor", "p", "q"] in the example.
The Lisp search, Prolog interpreter and JSON conversion are outside this model.
-/

namespace Logos

/-- Each position is an output for one specific ordered input pair. -/
def rows (f : Bool → Bool → Bool) : List Bool :=
  [f true true, f true false, f false true, f false false]

/-- Equality of the four observed rows is equivalent to agreement on every
input. No assumption about how the two functions were obtained is needed. -/
theorem rows_complete (f g : Bool → Bool → Bool) :
    rows f = rows g ↔ ∀ p q, f p q = g p q := by
  constructor
  · intro h p q
    simp only [rows, List.cons.injEq, and_true] at h
    -- The four cases exhaust Bool × Bool, including both mixed pairs.
    cases p <;> cases q
    · exact h.2.2.2
    · exact h.2.2.1
    · exact h.2.1
    · exact h.1
  · intro h
    simp only [rows, h]

/-- Model the successful candidate with Lean's Boolean XOR. The independent
specification uses inequality. The literal list fixes the README target. -/
theorem xor_example :
    rows Bool.xor = [false, true, true, false] ∧
    ∀ p q : Bool, Bool.xor p q = decide (p ≠ q) := by
  constructor
  · decide
  · apply (rows_complete Bool.xor (fun p q => decide (p ≠ q))).mp
    decide

/-- Negative control from the same example. OR fails on the first row. -/
theorem seed_wrong : rows Bool.or ≠ [false, true, true, false] := by decide

end Logos

#print axioms Logos.rows_complete
#print axioms Logos.xor_example
#print axioms Logos.seed_wrong
