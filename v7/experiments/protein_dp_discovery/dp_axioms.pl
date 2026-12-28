% dp_axioms.pl - Universal Algorithm-Agnostic Prolog Axiom Censor for 2D Sequence DP
%
% Enforces ONLY general mathematical/physical sanity invariants that ANY valid
% symmetric sequence similarity / distance DP algorithm satisfies:
%   1. Valid syntax & arity over the unbiased operator vocabulary (with distractors).
%   2. Symmetry under swapping sequences (A, B) <-> (B, A):
%        swap(up <-> left, i_pos <-> j_pos) must be algebraically equivalent
%        up to commutativity/associativity of add/mul/max/min.
%   3. Non-degeneracy: must depend on BOTH residue comparison (if_eq or eq)
%        AND prior DP state (diag, up, left, or diag2).
%   4. Stability: no multiplicative feedback loop where both factors of mul/2
%        depend on DP state (prevents exponential blowup like mul(diag, up)).
%   5. Zero trivial tautologies / Occam's razor bloat rejection.
%
% Critically: Smith-Waterman, Needleman-Wunsch, LCS, Longest Common Substring,
% Ungapped Local Alignment, and Levenshtein Edit Distance ALL PASS equally!

valid_readout(grid_max).
valid_readout(bottom_right).
valid_readout(grid_sum).

dp_state_leaf(diag).
dp_state_leaf(up).
dp_state_leaf(left).
dp_state_leaf(diag2).

valid_leaf(diag).
valid_leaf(up).
valid_leaf(left).
valid_leaf(diag2).
valid_leaf(i_pos).
valid_leaf(j_pos).
valid_leaf(eq).
valid_leaf(N) :- integer(N), N >= -4, N =< 4.

valid_expr(X) :- valid_leaf(X), !.
valid_expr(neg(A)) :- !, valid_expr(A).
valid_expr(add(A, B)) :- !, valid_expr(A), valid_expr(B).
valid_expr(sub(A, B)) :- !, valid_expr(A), valid_expr(B).
valid_expr(mul(A, B)) :- !, valid_expr(A), valid_expr(B).
valid_expr(min(A, B)) :- !, valid_expr(A), valid_expr(B).
valid_expr(max(A, B)) :- !, valid_expr(A), valid_expr(B).
valid_expr(if_eq(A, B)) :- !, valid_expr(A), valid_expr(B).

% Check dependency on DP state and on sequence comparison
uses_state(X) :- dp_state_leaf(X), !.
uses_state(Expr) :- compound(Expr), Expr =.. [_|Args], member(A, Args), uses_state(A), !.

uses_seq(eq) :- !.
uses_seq(if_eq(_, _)) :- !.
uses_seq(Expr) :- compound(Expr), Expr =.. [_|Args], member(A, Args), uses_seq(A), !.

% Reject super-linear / exponential state feedback (universal Lipschitz / tropical DP stability):
%   - mul(S1, S2), add(S1, S2), sub(S1, S2) where both operands depend on DP state
%     (e.g. Fibonacci diag+diag2, Pascal up+left, quadratic diag*up -> O(phi^N) / O(2^N) blowup)
%   - mul(K, S) / mul(S, K) where K is an integer with |K| >= 2 and S depends on DP state
%     (e.g. 2*diag -> O(2^N) blowup). Note: mul(eq, diag+1) is linear (|eq|<=1) and PASSES!
has_explosive_feedback(mul(A, B)) :- uses_state(A), uses_state(B), !.
has_explosive_feedback(add(A, B)) :- uses_state(A), uses_state(B), !.
has_explosive_feedback(sub(A, B)) :- uses_state(A), uses_state(B), !.
has_explosive_feedback(mul(K, B)) :- integer(K), abs(K) >= 2, uses_state(B), !.
has_explosive_feedback(mul(A, K)) :- integer(K), abs(K) >= 2, uses_state(A), !.
has_explosive_feedback(Expr) :- compound(Expr), Expr =.. [_|Args], member(A, Args), has_explosive_feedback(A), !.

% Reject trivial tautologies / dead branches
has_tautology(add(0, _)) :- !.
has_tautology(add(_, 0)) :- !.
has_tautology(sub(_, 0)) :- !.
has_tautology(sub(X, X)) :- !.
has_tautology(mul(0, _)) :- !.
has_tautology(mul(_, 0)) :- !.
has_tautology(mul(1, _)) :- !.
has_tautology(mul(_, 1)) :- !.
has_tautology(max(X, X)) :- !.
has_tautology(min(X, X)) :- !.
has_tautology(if_eq(X, X)) :- !.
has_tautology(neg(0)) :- !.
has_tautology(neg(neg(_))) :- !.
has_tautology(Expr) :- compound(Expr), Expr =.. [_|Args], member(A, Args), has_tautology(A), !.

% Swap sequence A <-> B: up <-> left, i_pos <-> j_pos
swap_seq(up, left) :- !.
swap_seq(left, up) :- !.
swap_seq(i_pos, j_pos) :- !.
swap_seq(j_pos, i_pos) :- !.
swap_seq(X, X) :- atomic(X), !.
swap_seq(Expr, Swapped) :-
    Expr =.. [Op|Args],
    maplist(swap_seq, Args, SArgs),
    Swapped =.. [Op|SArgs].

% Canonicalize associative + commutative operators (add, mul, max, min)
% so max(A, max(B, C)) and max(max(C, A), B) unify to the exact same normal form!
ac_op(add).
ac_op(mul).
ac_op(max).
ac_op(min).

flatten_ac(Op, Expr, Flat) :-
    compound(Expr), Expr =.. [Op, A, B], !,
    flatten_ac(Op, A, FA),
    flatten_ac(Op, B, FB),
    append(FA, FB, Flat).
flatten_ac(_, Expr, [CE]) :-
    canonical(Expr, CE).

canonical(X, X) :- atomic(X), !.
canonical(Expr, Canon) :-
    Expr =.. [Op, _, _],
    ac_op(Op), !,
    flatten_ac(Op, Expr, Flat),
    msort(Flat, Sorted),
    Canon =.. [Op|Sorted].
canonical(Expr, Canon) :-
    Expr =.. [Op|Args],
    maplist(canonical, Args, CArgs),
    Canon =.. [Op|CArgs].

is_symmetric(Expr) :-
    swap_seq(Expr, Swapped),
    canonical(Expr, C1),
    canonical(Swapped, C2),
    C1 == C2.

ast_size(X, 1) :- atomic(X), !.
ast_size(Expr, Size) :-
    Expr =.. [_|Args],
    maplist(ast_size, Args, Sizes),
    sum_list(Sizes, Sum),
    Size is Sum + 1.

% Main censor predicate: returns accept(Sz) or reject
dp_censor(prog(Readout, Expr), Status) :-
    (   valid_readout(Readout),
        valid_expr(Expr),
        uses_state(Expr),
        uses_seq(Expr),
        \+ has_explosive_feedback(Expr),
        \+ has_tautology(Expr),
        is_symmetric(Expr),
        ast_size(Expr, Sz),
        Sz =< 25
    ->  Status = accept(Sz)
    ;   Status = reject
    ).

% Self-test proving ALL 6 classic DP algorithms pass equally (no SW favoritism!)
self_test :-
    MustPass = [
        prog(grid_max,     max(0, max(add(diag, if_eq(2, -1)), max(sub(up, 2), sub(left, 2))))),
        prog(bottom_right, max(add(diag, if_eq(2, -1)), max(sub(up, 2), sub(left, 2)))),
        prog(bottom_right, if_eq(add(diag, 1), max(up, left))),
        prog(grid_max,     if_eq(add(diag, 1), 0)),
        prog(grid_max,     max(0, add(diag, if_eq(2, -1)))),
        prog(bottom_right, min(add(diag, if_eq(0, 1)), min(add(up, 1), add(left, 1))))
    ],
    MustFail = [
        prog(grid_max,     max(0, add(up, eq))),                  % asymmetric!
        prog(grid_max,     add(i_pos, j_pos)),                    % no seq, no state!
        prog(grid_max,     max(0, add(diag, 1))),                 % input-blind!
        prog(grid_max,     mul(diag, add(up, eq))),               % explosive mul!
        prog(grid_max,     if_eq(add(diag, diag2), 0)),           % Fibonacci exponential blowup!
        prog(grid_max,     add(up, left)),                        % Pascal 2^N blowup!
        prog(grid_max,     max(add(diag, eq), add(diag, eq)))     % tautology!
    ],
    forall(member(P, MustPass), (dp_censor(P, accept(_)) -> true ; format(user_error, 'FAIL MustPass: ~w~n', [P]), halt(1))),
    forall(member(F, MustFail), (dp_censor(F, reject)    -> true ; format(user_error, 'FAIL MustFail: ~w~n', [F]), halt(2))),
    write('AXIOM_SELF_TEST_PASSED\n'),
    flush_output(user_output).

daemon :-
    read_line_to_string(user_input, Line),
    (   (Line == end_of_file ; Line == "quit")
    ->  halt
    ;   (   catch(term_string(Query, Line), _, fail),
            Query = dp_censor(Prog, Status),
            dp_censor(Prog, Status)
        ->  (Status = accept(Sz) -> format('ACCEPT ~w~n', [Sz]) ; write('REJECT\n'))
        ;   write('REJECT\n')
        ),
        flush_output(user_output),
        daemon
    ).
