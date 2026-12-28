import Std

/-!
# Exact Smith-Waterman Isomorphism for the Logos 11-Node Discovery Family

Specification: v7/docs/01.PROTEIN_DP_DISCOVERY_REPORT.md (seed 2026 discovery).

Logos (Common Lisp AST synthesis + SWI-Prolog universal axioms + SM75 CUDA)
autonomously discovered the 11-node DP recurrence:

  grid_max: add(max(diag, if_eq(3, max(up, left))), if_eq(4, -2))

from binary homology labels `{0, 1}` alone, with zero Smith-Waterman scores in
training.

That discovery is the `(k = 2, c = 3)` instance of a two-parameter family of
exact 11-node Smith-Waterman recurrences (`k ≥ 1`, `c ≥ 0`):

  F_{k,c}(i, j) = max(diag, if eq then c else max(up, left)) + (if eq then 2*k else -k)

including the shift-free, scale-free `(k = 1, c = 0)` instance:

  add(max(diag, if_eq(0, max(up, left))), if_eq(2, -1))

This file formally proves (using only the Lean 4 standard library, zero `sorry`,
zero `Classical.choice`) that for ANY residue-equality predicate
`eq : Nat → Nat → Bool`, any matrix dimensions `m, n : Nat`, and any integers
`k ≥ 1`, `c ≥ 0`:

1. `Logos.sw_step_left`, `Logos.sw_step_up`:
   Canonical `SW(+2, -1, -1)` satisfies the exact tight step bound
   `sw eq i (j + 1) ≤ sw eq i j + 3` and `sw eq (i + 1) j ≤ sw eq i j + 3`.
2. `Logos.sw_match_dominance`:
   At every match cell, `diag + 2` dominates both `up - 1` and `left - 1`.
3. `Logos.logosParam_cell_invariant`:
   At every cell `(i, j)`, `max (logosParam k c eq i j) c = k * sw eq i j + c`.
4. `Logos.logosParam_gridMax_total`:
   Unconditional total theorem for any `eq, m, n` (no global disjointness assumption):
     `gridMax (logosParam k c eq) m n =`
       `if gridMax (sw eq) m n = 0 then 0 else k * gridMax (sw eq) m n + c`.
5. `Logos.logos_gridMax_total` (`k = 2, c = 3`):
   Total theorem for the exact seed-2026 AST discovered by Logos.
6. `Logos.logos10_gridMax_eq` (`k = 1, c = 0`):
   Unconditional equality `gridMax (logos10 eq) m n = gridMax (sw eq) m n`
   with zero affine shift, zero scaling, and zero branch on empty matches.
7. `Logos.logosParam_gridMax_symm`:
   Full matrix-level sequence symmetry `(A, B) <-> (B, A)` for the entire family.
8. `Logos.evo_no_prolog_asymmetric`:
   Decidable negative control showing an asymmetric `left`-only recurrence fails
   `(A, B) <-> (B, A)` symmetry.

Assumptions outside Lean: correspondence between the CUDA/Lisp RPN evaluator in
`v7/experiments/protein_dp_discovery/` and the recurrence definitions below.
-/

namespace Logos

/-- Canonical Smith-Waterman(+2, -1, -1) DP cell value (15 AST nodes in Logos grammar). -/
def sw (eq : Nat → Nat → Bool) : Nat → Nat → Int
  | 0, _ => 0
  | _, 0 => 0
  | i + 1, j + 1 =>
      let d := sw eq i j
      let u := sw eq i (j + 1)
      let l := sw eq (i + 1) j
      let s : Int := if eq (i + 1) (j + 1) then 2 else -1
      max 0 (max (d + s) (max (u - 1) (l - 1)))

/-- Parametric 11-node Logos DP family (`k ≥ 1`, `c ≥ 0`):
    `add(max(diag, if_eq(c, max(up, left))), if_eq(2*k, -k))`. -/
def logosParam (k c : Int) (eq : Nat → Nat → Bool) : Nat → Nat → Int
  | 0, _ => 0
  | _, 0 => 0
  | i + 1, j + 1 =>
      let d := logosParam k c eq i j
      let u := logosParam k c eq i (j + 1)
      let l := logosParam k c eq (i + 1) j
      if eq (i + 1) (j + 1) then
        max d c + 2 * k
      else
        max d (max u l) - k

/-- Exact seed-2026 discovered 11-node recurrence (`k = 2, c = 3`). -/
abbrev logos (eq : Nat → Nat → Bool) : Nat → Nat → Int :=
  logosParam 2 3 eq

/-- Shift-free, scale-free 11-node instance (`k = 1, c = 0`):
    `add(max(diag, if_eq(0, max(up, left))), if_eq(2, -1))`. -/
abbrev logos10 (eq : Nat → Nat → Bool) : Nat → Nat → Int :=
  logosParam 1 0 eq

/-- Maximum of a 2D DP table over `0 ≤ j ≤ n` in row `i`, initialized at `0`. -/
def rowMax (f : Nat → Nat → Int) (i : Nat) : Nat → Int
  | 0 => max 0 (f i 0)
  | j + 1 => max (rowMax f i j) (f i (j + 1))

/-- Maximum of a 2D DP table over `0 ≤ i ≤ m, 0 ≤ j ≤ n`, initialized at `0`. -/
def gridMax (f : Nat → Nat → Int) : Nat → Nat → Int
  | 0, n => rowMax f 0 n
  | m + 1, n => max (gridMax f m n) (rowMax f (m + 1) n)

theorem sw_nonneg (eq : Nat → Nat → Bool) : ∀ i j, 0 ≤ sw eq i j
  | 0, _ => by simp [sw]
  | _ + 1, 0 => by simp [sw]
  | i + 1, j + 1 => by
      simp only [sw]
      omega

private theorem sw_ge_up_sub_one (eq : Nat → Nat → Bool) :
    ∀ i j, sw eq i j - 1 ≤ sw eq (i + 1) j
  | i, 0 => by cases i <;> simp [sw]
  | i, j + 1 => by simp only [sw]; omega

private theorem sw_ge_left_sub_one (eq : Nat → Nat → Bool) :
    ∀ i j, sw eq i j - 1 ≤ sw eq i (j + 1)
  | 0, j => by cases j <;> simp [sw]
  | i + 1, j => by simp only [sw]; omega

/-- Exact tight horizontal step bound: `sw eq i (j + 1) ≤ sw eq i j + 3`. -/
theorem sw_step_left (eq : Nat → Nat → Bool) :
    ∀ i j, sw eq i (j + 1) ≤ sw eq i j + 3
  | 0, j => by simp [sw]
  | i + 1, j => by
      have ih : sw eq i (j + 1) ≤ sw eq i j + 3 := sw_step_left eq i j
      have hup : sw eq i j - 1 ≤ sw eq (i + 1) j := sw_ge_up_sub_one eq i j
      have hnn : 0 ≤ sw eq (i + 1) j := sw_nonneg eq (i + 1) j
      simp only [sw]
      split <;> omega

/-- Exact tight vertical step bound: `sw eq (i + 1) j ≤ sw eq i j + 3`. -/
theorem sw_step_up (eq : Nat → Nat → Bool) :
    ∀ i j, sw eq (i + 1) j ≤ sw eq i j + 3
  | i, 0 => by cases i <;> simp [sw]
  | i, j + 1 => by
      have ih : sw eq (i + 1) j ≤ sw eq i j + 3 := sw_step_up eq i j
      have hleft : sw eq i j - 1 ≤ sw eq i (j + 1) := sw_ge_left_sub_one eq i j
      have hnn : 0 ≤ sw eq i (j + 1) := sw_nonneg eq i (j + 1)
      simp only [sw]
      split <;> omega

/-- Dominance Lemma: on every match cell, `diag + 2` dominates both `up - 1`
    and `left - 1`, so `sw eq (i + 1) (j + 1) = sw eq i j + 2`. -/
theorem sw_match_dominance (eq : Nat → Nat → Bool) (i j : Nat)
    (heq : eq (i + 1) (j + 1) = true) :
    sw eq (i + 1) (j + 1) = sw eq i j + 2 := by
  have hL := sw_step_left eq i j
  have hU := sw_step_up eq i j
  have hnn := sw_nonneg eq i j
  simp only [sw, heq, ↓reduceIte]
  omega

private theorem mul_max_of_pos (k a b : Int) (hk : 1 ≤ k) :
    k * max a b = max (k * a) (k * b) := by
  by_cases h : a ≤ b
  · have hm : k * a ≤ k * b := Int.mul_le_mul_of_nonneg_left h (by omega)
    have h1 : max a b = b := by omega
    have h2 : max (k * a) (k * b) = k * b := by omega
    rw [h1, h2]
  · have h' : b ≤ a := by omega
    have hm : k * b ≤ k * a := Int.mul_le_mul_of_nonneg_left h' (by omega)
    have h1 : max a b = a := by omega
    have h2 : max (k * a) (k * b) = k * a := by omega
    rw [h1, h2]

private theorem max_sub_shift (k c a b d : Int) (hk : 1 ≤ k) :
    max (max a (max b d) - k) c =
      max (max (max a c) (max (max b c) (max d c)) - k) c := by
  omega

private theorem affine_max_step (k c d u l : Int) (hk : 1 ≤ k) :
    max (max (k * d + c) (max (k * u + c) (k * l + c)) - k) c =
      k * max 0 (max (d - 1) (max (u - 1) (l - 1))) + c := by
  have h1 : k * max (u - 1) (l - 1) = max (k * (u - 1)) (k * (l - 1)) :=
    mul_max_of_pos k (u - 1) (l - 1) hk
  have h2 : k * max (d - 1) (max (u - 1) (l - 1)) =
      max (k * (d - 1)) (k * max (u - 1) (l - 1)) :=
    mul_max_of_pos k (d - 1) (max (u - 1) (l - 1)) hk
  have h3 : k * max 0 (max (d - 1) (max (u - 1) (l - 1))) =
      max (k * 0) (k * max (d - 1) (max (u - 1) (l - 1))) :=
    mul_max_of_pos k 0 (max (d - 1) (max (u - 1) (l - 1))) hk
  rw [h3, h2, h1, Int.mul_zero, Int.mul_sub, Int.mul_sub, Int.mul_sub, Int.mul_one]
  omega

/-- Fundamental cellwise invariant for the entire `(k ≥ 1, c ≥ 0)` family:
    `max (logosParam k c eq i j) c = k * sw eq i j + c` at every cell `(i, j)`. -/
theorem logosParam_cell_invariant (k c : Int) (hk : 1 ≤ k) (hc : 0 ≤ c)
    (eq : Nat → Nat → Bool) :
    ∀ i j, max (logosParam k c eq i j) c = k * sw eq i j + c
  | 0, j => by simp [logosParam, sw]; omega
  | i + 1, 0 => by simp [logosParam, sw]; omega
  | i + 1, j + 1 => by
      have ihD := logosParam_cell_invariant k c hk hc eq i j
      have ihU := logosParam_cell_invariant k c hk hc eq i (j + 1)
      have ihL := logosParam_cell_invariant k c hk hc eq (i + 1) j
      have hnnD := sw_nonneg eq i j
      cases heq : eq (i + 1) (j + 1) with
      | true =>
          have hdom := sw_match_dominance eq i j heq
          have hprod : 0 ≤ k * sw eq i j := Int.mul_nonneg (by omega) hnnD
          simp only [logosParam, heq, ↓reduceIte]
          rw [hdom, ihD, Int.mul_add]
          omega
      | false =>
          have hstep := affine_max_step k c (sw eq i j) (sw eq i (j + 1)) (sw eq (i + 1) j) hk
          have hmax := max_sub_shift k c
            (logosParam k c eq i j)
            (logosParam k c eq i (j + 1))
            (logosParam k c eq (i + 1) j) hk
          simp only [logosParam, sw, heq, Bool.false_eq_true, ↓reduceIte]
          rw [hmax, ihD, ihU, ihL]
          have hsub : ∀ x : Int, x + (-1 : Int) = x - 1 := fun _ => by omega
          rw [hsub (sw eq i j)]
          exact hstep

/-- Specialization of the cellwise invariant to the seed-2026 discovery (`k = 2, c = 3`). -/
theorem logos_cell_invariant (eq : Nat → Nat → Bool) (i j : Nat) :
    max (logos eq i j) 3 = 2 * sw eq i j + 3 :=
  logosParam_cell_invariant 2 3 (by omega) (by omega) eq i j

private theorem rowMax_nonneg (f : Nat → Nat → Int) (i : Nat) :
    ∀ n, 0 ≤ rowMax f i n
  | 0 => by simp [rowMax]; omega
  | n + 1 => by
      have ih := rowMax_nonneg f i n
      simp only [rowMax]; omega

private theorem gridMax_nonneg (f : Nat → Nat → Int) :
    ∀ m n, 0 ≤ gridMax f m n
  | 0, n => rowMax_nonneg f 0 n
  | m + 1, n => by
      have ih := gridMax_nonneg f m n
      simp only [gridMax]; omega

private theorem rowMax_ge_cell (f : Nat → Nat → Int) (i : Nat) :
    ∀ {j n}, j ≤ n → f i j ≤ rowMax f i n
  | j, 0, hj => by
      have : j = 0 := by omega
      subst this
      simp only [rowMax]; omega
  | j, n + 1, hj => by
      simp only [rowMax]
      by_cases h : j = n + 1
      · subst h; omega
      · have ih := rowMax_ge_cell f i (j := j) (n := n) (by omega)
        omega

private theorem gridMax_ge_cell (f : Nat → Nat → Int) :
    ∀ {i j m n}, i ≤ m → j ≤ n → f i j ≤ gridMax f m n
  | i, j, 0, n, hi, hj => by
      have : i = 0 := by omega
      subst this
      simp only [gridMax]
      exact rowMax_ge_cell f 0 hj
  | i, j, m + 1, n, hi, hj => by
      simp only [gridMax]
      by_cases h : i = m + 1
      · subst h
        have hr := rowMax_ge_cell f (m + 1) hj
        omega
      · have ih := gridMax_ge_cell f (i := i) (j := j) (m := m) (n := n) (by omega) hj
        omega

private theorem rowMax_max_c (k c : Int) (hk : 1 ≤ k) (hc : 0 ≤ c)
    (eq : Nat → Nat → Bool) (i : Nat) :
    ∀ n, max (rowMax (logosParam k c eq) i n) c = k * rowMax (sw eq) i n + c
  | 0 => by
      have hc0 := logosParam_cell_invariant k c hk hc eq i 0
      have hnn := sw_nonneg eq i 0
      have hsw0 : max 0 (sw eq i 0) = sw eq i 0 := by omega
      simp only [rowMax, hsw0]
      omega
  | n + 1 => by
      have ih := rowMax_max_c k c hk hc eq i n
      have hcell := logosParam_cell_invariant k c hk hc eq i (n + 1)
      have hm := mul_max_of_pos k (rowMax (sw eq) i n) (sw eq i (n + 1)) hk
      simp only [rowMax]
      rw [hm]
      omega

private theorem gridMax_max_c (k c : Int) (hk : 1 ≤ k) (hc : 0 ≤ c)
    (eq : Nat → Nat → Bool) :
    ∀ m n, max (gridMax (logosParam k c eq) m n) c = k * gridMax (sw eq) m n + c
  | 0, n => by
      simp only [gridMax]
      exact rowMax_max_c k c hk hc eq 0 n
  | m + 1, n => by
      have ih := gridMax_max_c k c hk hc eq m n
      have hr := rowMax_max_c k c hk hc eq (m + 1) n
      have hm := mul_max_of_pos k (gridMax (sw eq) m n) (rowMax (sw eq) (m + 1) n) hk
      simp only [gridMax]
      rw [hm]
      omega

/-- Bounded zero-match lemma: if `gridMax (sw eq) m n = 0`, then no cell inside
    the `m × n` rectangle matches, so `logosParam k c eq i j ≤ 0` everywhere inside. -/
private theorem no_match_in_rect_of_sw_zero (eq : Nat → Nat → Bool) (m n : Nat)
    (hz : gridMax (sw eq) m n = 0) :
    ∀ i j, i + 1 ≤ m → j + 1 ≤ n → eq (i + 1) (j + 1) = false := by
  intro i j hi hj
  cases heq : eq (i + 1) (j + 1) with
  | false => rfl
  | true =>
      have hdom := sw_match_dominance eq i j heq
      have hnn := sw_nonneg eq i j
      have hle := gridMax_ge_cell (sw eq) hi hj
      omega

private theorem logosParam_nonpos_in_rect (k c : Int) (hk : 1 ≤ k)
    (eq : Nat → Nat → Bool) (m n : Nat)
    (hnone : ∀ i j, i + 1 ≤ m → j + 1 ≤ n → eq (i + 1) (j + 1) = false) :
    ∀ i j, i ≤ m → j ≤ n → logosParam k c eq i j ≤ 0
  | 0, _, _, _ => by simp [logosParam]
  | _ + 1, 0, _, _ => by simp [logosParam]
  | i + 1, j + 1, hi, hj => by
      have ihD := logosParam_nonpos_in_rect k c hk eq m n hnone i j (by omega) (by omega)
      have ihU := logosParam_nonpos_in_rect k c hk eq m n hnone i (j + 1) (by omega) (by omega)
      have ihL := logosParam_nonpos_in_rect k c hk eq m n hnone (i + 1) j (by omega) (by omega)
      simp only [logosParam, hnone i j hi hj, Bool.false_eq_true, ↓reduceIte]
      omega

private theorem rowMax_zero_of_nonpos_in_rect (f : Nat → Nat → Int) (i n : Nat)
    (hle : ∀ j, j ≤ n → f i j ≤ 0) : rowMax f i n = 0 := by
  induction n with
  | zero =>
      have h0 := hle 0 (by omega)
      simp only [rowMax]; omega
  | succ n ih =>
      have hprev := ih (fun j hj => hle j (by omega))
      have hcur := hle (n + 1) (by omega)
      simp only [rowMax]; omega

private theorem gridMax_zero_of_nonpos_in_rect (f : Nat → Nat → Int) (m n : Nat)
    (hle : ∀ i j, i ≤ m → j ≤ n → f i j ≤ 0) : gridMax f m n = 0 := by
  induction m with
  | zero =>
      simp only [gridMax]
      exact rowMax_zero_of_nonpos_in_rect f 0 n (fun j hj => hle 0 j (by omega) hj)
  | succ m ih =>
      have hprev := ih (fun i j hi hj => hle i j (by omega) hj)
      have hrow := rowMax_zero_of_nonpos_in_rect f (m + 1) n (fun j hj => hle (m + 1) j (by omega) hj)
      simp only [gridMax]; omega

/-- Unified Total Isomorphism Theorem for the entire `(k ≥ 1, c ≥ 0)` 11-node
    family over ANY `eq : Nat → Nat → Bool` and ANY dimensions `m, n : Nat`. -/
theorem logosParam_gridMax_total (k c : Int) (hk : 1 ≤ k) (hc : 0 ≤ c)
    (eq : Nat → Nat → Bool) (m n : Nat) :
    gridMax (logosParam k c eq) m n =
      if gridMax (sw eq) m n = 0 then 0 else k * gridMax (sw eq) m n + c := by
  have hnn := gridMax_nonneg (sw eq) m n
  by_cases hz : gridMax (sw eq) m n = 0
  · simp only [hz, ↓reduceIte]
    have hnone := no_match_in_rect_of_sw_zero eq m n hz
    exact gridMax_zero_of_nonpos_in_rect (logosParam k c eq) m n
      (logosParam_nonpos_in_rect k c hk eq m n hnone)
  · simp only [hz, ↓reduceIte]
    have hpos : 1 ≤ gridMax (sw eq) m n := by omega
    have hmul : k * 1 ≤ k * gridMax (sw eq) m n :=
      Int.mul_le_mul_of_nonneg_left hpos (by omega)
    have hmax := gridMax_max_c k c hk hc eq m n
    omega

/-- Total theorem for the exact seed-2026 discovery (`k = 2, c = 3`). -/
theorem logos_gridMax_total (eq : Nat → Nat → Bool) (m n : Nat) :
    gridMax (logos eq) m n =
      if gridMax (sw eq) m n = 0 then 0 else 2 * gridMax (sw eq) m n + 3 :=
  logosParam_gridMax_total 2 3 (by omega) (by omega) eq m n

/-- Direct positive-match corollary for the seed-2026 discovery. -/
theorem logos_gridMax_eq (eq : Nat → Nat → Bool) (m n : Nat)
    (hpos : 0 < gridMax (sw eq) m n) :
    gridMax (logos eq) m n = 2 * gridMax (sw eq) m n + 3 := by
  have ht := logos_gridMax_total eq m n
  have hne : gridMax (sw eq) m n ≠ 0 := by omega
  simp only [hne, ↓reduceIte] at ht
  exact ht

/-- Unconditional shift-free, scale-free 11-node identity (`k = 1, c = 0`):
    `add(max(diag, if_eq(0, max(up, left))), if_eq(2, -1))` equals
    canonical `SW(+2, -1, -1)` on every input without any branch. -/
theorem logos10_gridMax_eq (eq : Nat → Nat → Bool) (m n : Nat) :
    gridMax (logos10 eq) m n = gridMax (sw eq) m n := by
  have ht := logosParam_gridMax_total 1 0 (by omega) (by omega) eq m n
  change gridMax (logosParam 1 0 eq) m n = gridMax (sw eq) m n
  by_cases hz : gridMax (sw eq) m n = 0
  · simp only [hz, ↓reduceIte] at ht
    rw [hz]
    exact ht
  · simp only [hz, ↓reduceIte] at ht
    omega

/-- Cell-level sequence symmetry for the entire `(k, c)` family. -/
theorem logosParam_cell_symm (k c : Int) (eq : Nat → Nat → Bool) :
    ∀ i j, logosParam k c (fun a b => eq b a) i j = logosParam k c eq j i
  | 0, j => by cases j <;> simp [logosParam]
  | i + 1, 0 => by simp [logosParam]
  | i + 1, j + 1 => by
      have ihD := logosParam_cell_symm k c eq i j
      have ihU := logosParam_cell_symm k c eq i (j + 1)
      have ihL := logosParam_cell_symm k c eq (i + 1) j
      simp only [logosParam]
      cases eq (j + 1) (i + 1) with
      | true => simp only [↓reduceIte]; omega
      | false => simp only [Bool.false_eq_true, ↓reduceIte]; omega

private theorem gridMax_transpose (f : Nat → Nat → Int) :
    ∀ m n, gridMax (fun i j => f j i) m n = gridMax f n m := by
  intro m
  induction m with
  | zero =>
      intro n
      induction n with
      | zero => simp [gridMax, rowMax]
      | succ n ih =>
          have hnn := gridMax_nonneg f n 0
          simp only [gridMax, rowMax] at ih hnn ⊢
          omega
  | succ m ihm =>
      intro n
      induction n with
      | zero =>
          have h0 := ihm 0
          have hnn := rowMax_nonneg f 0 m
          simp only [gridMax, rowMax] at h0 hnn ⊢
          omega
      | succ n ihn =>
          have h1 := ihm (n + 1)
          have h2 := ihm n
          simp only [gridMax, rowMax] at ihn h1 h2 ⊢
          omega

/-- Full matrix-level sequence symmetry `(A, B) <-> (B, A)` for the entire family. -/
theorem logosParam_gridMax_symm (k c : Int) (eq : Nat → Nat → Bool) (m n : Nat) :
    gridMax (logosParam k c (fun a b => eq b a)) m n =
      gridMax (logosParam k c eq) n m := by
  have hfun : logosParam k c (fun a b => eq b a) = fun i j => logosParam k c eq j i := by
    funext i j
    exact logosParam_cell_symm k c eq i j
  rw [hfun]
  exact gridMax_transpose (logosParam k c eq) m n

/-- Matrix-level sequence symmetry for the seed-2026 discovery. -/
theorem logos_gridMax_symm (eq : Nat → Nat → Bool) (m n : Nat) :
    gridMax (logos (fun a b => eq b a)) m n = gridMax (logos eq) n m :=
  logosParam_gridMax_symm 2 3 eq m n

/-- Negative control: an asymmetric `left`-only recurrence (representative of
    `evo_no_prolog` without Prolog's symmetry axiom) gives different scores on
    `(A, B)` vs `(B, A)` for `A = "AA"`, `B = "ABA"` (`4 ≠ 2`). -/
def asymLeft (eq : Nat → Nat → Bool) : Nat → Nat → Int
  | 0, _ => 0
  | _, 0 => 0
  | i + 1, j + 1 =>
      if eq (i + 1) (j + 1) then asymLeft eq i j + 2 else asymLeft eq (i + 1) j

theorem evo_no_prolog_asymmetric :
    let eqAB : Nat → Nat → Bool := fun i j =>
      match i, j with
      | 1, 1 => true
      | 1, 3 => true
      | 2, 1 => true
      | 2, 3 => true
      | _, _ => false
    gridMax (asymLeft eqAB) 2 3 ≠ gridMax (asymLeft (fun a b => eqAB b a)) 3 2 := by
  decide

end Logos

#print axioms Logos.sw_step_left
#print axioms Logos.sw_step_up
#print axioms Logos.sw_match_dominance
#print axioms Logos.logosParam_cell_invariant
#print axioms Logos.logosParam_gridMax_total
#print axioms Logos.logos_gridMax_total
#print axioms Logos.logos_gridMax_eq
#print axioms Logos.logos10_gridMax_eq
#print axioms Logos.logosParam_gridMax_symm
#print axioms Logos.logos_gridMax_symm
#print axioms Logos.evo_no_prolog_asymmetric
