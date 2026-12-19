% Shared by the v7, v8 and v9 Prolog scorers.
:- module(score_checks, [same_value/2, zero_divisor/1]).

% Numeric literals such as 0 and 0.0 represent the same value.
same_value(A, B) :- A == B, !.
same_value(A, B) :- number(A), number(B), A =:= B.

% Evaluate only closed arithmetic subtrees in the candidate grammar.
% A symbolic denominator remains admissible unless it is visibly zero.
zero_divisor(sub(A, B)) :- same_value(A, B), !.
zero_divisor(AST) :- constant_value(AST, Value), Value =:= 0.

constant_value(X, X) :- number(X).
constant_value(neg(X), V) :- constant_value(X, A), V is -A.
constant_value(add(X,Y), V) :- constant_value(X,A), constant_value(Y,B), V is A + B.
constant_value(sub(X,Y), V) :- constant_value(X,A), constant_value(Y,B), V is A - B.
constant_value(mul(X,Y), V) :- constant_value(X,A), constant_value(Y,B), V is A * B.
constant_value(div(X,Y), V) :- constant_value(X,A), constant_value(Y,B), B =\= 0, V is A / B.
