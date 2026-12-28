% regression.pl - Empirical Symbolic Regression using data from CSV
:- use_module(library(csv)).

% Manually evaluate an AST by substituting variables (m1, m2, r)
eval_with_context(m1, M1, _, _, M1) :- !.
eval_with_context(m2, _, M2, _, M2) :- !.
eval_with_context(r, _, _, R_val, R_val) :- !.
eval_with_context(Num, _, _, _, Num) :- number(Num), !.
eval_with_context(Atom, _, _, _, Atom) :- atom(Atom), Atom \= m1, Atom \= m2, Atom \= r, !.

eval_with_context(add(A, B), M1, M2, R_val, R) :-
    eval_with_context(A, M1, M2, R_val, RA),
    eval_with_context(B, M1, M2, R_val, RB),
    number(RA), number(RB),
    R is RA + RB.
eval_with_context(sub(A, B), M1, M2, R_val, R) :-
    eval_with_context(A, M1, M2, R_val, RA),
    eval_with_context(B, M1, M2, R_val, RB),
    number(RA), number(RB),
    R is RA - RB.
eval_with_context(mul(A, B), M1, M2, R_val, R) :-
    eval_with_context(A, M1, M2, R_val, RA),
    eval_with_context(B, M1, M2, R_val, RB),
    number(RA), number(RB),
    R is RA * RB.
eval_with_context(div(A, B), M1, M2, R_val, R) :-
    eval_with_context(A, M1, M2, R_val, RA),
    eval_with_context(B, M1, M2, R_val, RB),
    number(RA), number(RB),
    RB =\= 0.0,
    R is RA / RB.

% Calculate sum of squared errors against CSV rows
calculate_error(_, [], 0.0).
calculate_error(AST, [row(M1, M2, R_val, TargetF)|T], Error) :-
    (   catch(eval_with_context(AST, M1, M2, R_val, PredF), _, fail)
    ->  Diff is PredF - TargetF,
        SqErr is Diff * Diff,
        calculate_error(AST, T, RestError),
        Error is SqErr + RestError
    ;   % Evaluation failed (e.g. division by zero), return high penalty
        Error = 1000.0
    ).

:- dynamic cached_gravity_data/2.

% Cache CSV rows in memory keyed by file modification time so repeated
% evaluations avoid re-reading gravity_data.csv from disk on every AST.
load_gravity_rows(Path, Rows) :-
    time_file(Path, MTime),
    (   cached_gravity_data(MTime, Rows)
    ->  true
    ;   csv_read_file(Path, Rows, [functor(row), arity(4)]),
        Rows = [_|_],
        retractall(cached_gravity_data(_, _)),
        assertz(cached_gravity_data(MTime, Rows))
    ).

% Entry point for regression domain censor
regression_censor(AST, Penalty) :-
    % Use the same complexity cost across the entire SSE range as the Lisp backend.
    (   catch(load_gravity_rows('v7/engine/gravity_data.csv', Rows), _, fail),
        calculate_error(AST, Rows, TotalError)
    ->  ast_size(AST, Size),
        Penalty is min(1000.0, TotalError + Size * 0.01)
    ;   Penalty = 1000.0
    ).

% Simple AST node counter
ast_size(AST, Size) :-
    (   atomic(AST)
    ->  Size = 1
    ;   compound(AST)
    ->  AST =.. [_|Args],
        map_ast_size(Args, ArgSizes),
        sum_list(ArgSizes, Sum),
        Size is Sum + 1
    ).

map_ast_size([], []).
map_ast_size([H|T], [S|ST]) :-
    ast_size(H, S),
    map_ast_size(T, ST).
