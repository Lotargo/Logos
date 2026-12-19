:- module(nspl_invariants, [verify_nspl_packet/3, find_singularity/2]).
:- use_module(library(clpr)).

%% =======================================================================
%% NSPL Invariants Validation for Prolog
%% A zero here means a well-formed packet, never target convergence.
%% Parse the whole flat prefix stream produced by nspl-to-ast.
:- use_module('../../shared/score_checks.pl').

verify_nspl_packet(DomainID, Tokens, Penalty) :-
    (   ground(DomainID-Tokens), is_list(Tokens),
        phrase(packet(DomainID), Tokens)
    ->  Penalty = 0.0
    ;   Penalty = 1000.0
    ).

% Require an operation at the root and consume every argument exactly once.
packet(1) --> arithmetic_op(_).
packet(2) --> logic_op.
packet(3) --> gate.
% The codec has no defined argument grammar for the other domains.

arithmetic_arg(X) --> [X], { number(X) ; memberchk(X, [x,y,z,m,r,l_p]) }.
arithmetic_arg(X) --> arithmetic_op(X).
arithmetic_op(Expr) -->
    [Op], { memberchk(Op, [add,sub,mul,div]) },
    arithmetic_arg(A), arithmetic_arg(B),
    { (Op == div -> \+ zero_divisor(B) ; true), Expr =.. [Op,A,B] }.

logic_arg --> [X], { memberchk(X, [p,q]) }.
logic_arg --> logic_op.
logic_op --> [not], logic_arg.
logic_op --> [Op], { memberchk(Op, [and,or]) }, logic_arg, logic_arg.

qubit(Q) --> [Q], { memberchk(Q, [q,q1,q2]) }.
gate --> [Op], { memberchk(Op, [h,x_gate,y_gate,z_gate]) }, qubit(_).
gate --> [cnot], qubit(C), qubit(T), { C \== T }.
gate --> [seq], gate, gate.

%% =======================================================================
%% Adversarial CLP(R) Singularity Solver
%% =======================================================================

% Extracts the denominator from an arithmetic AST and uses CLP(R) to find a real root
find_singularity([div, _Numerator, DenominatorAST], RootValue) :-
    ast_to_clp(DenominatorAST, ClpExpr, RootVar),
    { ClpExpr = 0 },  % Constrain the denominator to equal 0
    RootValue = RootVar.

find_singularity(_, no_singularity).

% Helper to convert AST list format into Prolog arithmetic expression format.
% Also tracks the extracted variable for reporting.
ast_to_clp([add, A, B], ExprA + ExprB, Var) :- ast_to_clp(A, ExprA, Var1), ast_to_clp(B, ExprB, Var2), (var(Var1) -> Var = Var2 ; Var = Var1).
ast_to_clp([sub, A, B], ExprA - ExprB, Var) :- ast_to_clp(A, ExprA, Var1), ast_to_clp(B, ExprB, Var2), (var(Var1) -> Var = Var2 ; Var = Var1).
ast_to_clp([mul, A, B], ExprA * ExprB, Var) :- ast_to_clp(A, ExprA, Var1), ast_to_clp(B, ExprB, Var2), (var(Var1) -> Var = Var2 ; Var = Var1).
ast_to_clp([div, A, B], ExprA / ExprB, Var) :- ast_to_clp(A, ExprA, Var1), ast_to_clp(B, ExprB, Var2), (var(Var1) -> Var = Var2 ; Var = Var1).
ast_to_clp(r, Var, Var).     % Bind the actual variable
ast_to_clp(l_p, 1, _).       % Mock positive constant (L_p = 1)
ast_to_clp(Num, Num, _) :- number(Num).
