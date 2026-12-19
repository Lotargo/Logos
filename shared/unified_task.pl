% Goal verification is independent of the extensible structural grammar.
% A goal comes from the caller, never from the proposed solution.
:- module(unified_task, [score_unified/3]).

score_unified(Goal, Candidate, Penalty) :-
    (   ground(Goal-Candidate), acyclic_term(Goal-Candidate),
        catch(once(task_error(Goal, Candidate, Error)), _, fail)
    ->  Penalty is 1000.0 * Error
    ;   Penalty = 1000.0
    ).

% Composite tasks keep the operator and both roles. Invalid or missing
% components cannot be offset by unrelated cheap terms. A partial score
% is useful to search but only zero certifies all obligations.
task_error(add(A,B), Candidate, E) :- !,
    Candidate = add(X,Y),
    pair_error(A,B,X,Y,Direct),
    pair_error(A,B,Y,X,Swapped),
    E is min(Direct,Swapped).
task_error(sub(A,B), Candidate, E) :- !,
    Candidate = sub(X,Y), pair_error(A,B,X,Y,E).
task_error(carnot(H,C), Candidate, E) :- !,
    hot_target(H,Hot), temperature(C,Cold), Hot > Cold,
    (   Candidate = carnot(X,Y),
        temperature(X,H1), temperature(Y,C1),
        H1 =:= Hot, C1 =:= Cold
    ->  E = 0
    ;   E = 1
    ).
task_error(Goal, Candidate, E) :-
    state(Goal, Reference), !,
    (state(Candidate, Actual), same_ray(Reference,Actual) -> E = 0 ; E = 1).
task_error(Goal, Candidate, E) :-
    truth_table(Goal, Table), !,
    (truth_table(Candidate, Table) -> E = 0 ; E = 1).
task_error(Goal, Candidate, E) :-
    finite_number(Goal),
    (finite_number(Candidate), Goal =:= Candidate -> E = 0 ; E = 1).

pair_error(A,B,X,Y,E) :-
    component(A,X,Left), component(B,Y,Right),
    E is (Left+Right) rdiv 2.

component(Goal, Candidate, E) :-
    (task_error(Goal,Candidate,Score) -> E = Score ; E = 1).

finite_number(X) :-
    number(X), (float(X) -> float_class(X,C), memberchk(C,[zero,normal,subnormal]) ; true).

% The original thermo model binds these reservoirs at 500 K and 300 K.
% A zero hot input in the repair task denotes the broken hot slot only.
temperature(t_hot, 500).
temperature(t_cold, 300).
temperature(X, X) :- finite_number(X), X > 0.
hot_target(X, H) :-
    (finite_number(X), X =:= 0 -> temperature(t_hot,H) ; temperature(X,H)).

% Four rows for p,q encoded in the low four bits.
truth_table(p, 12).
truth_table(q, 10).
truth_table(true, 15).
truth_table(false, 0).
truth_table(not(A), T) :- truth_table(A,X), T is 15-X.
truth_table(and(A,B), T) :- truth_table(A,X), truth_table(B,Y), T is X /\ Y.
truth_table(or(A,B), T) :- truth_table(A,X), truth_table(B,Y), T is X \/ Y.
truth_table(xor(A,B), T) :- truth_table(A,X), truth_table(B,Y), T is xor(X,Y).
truth_table(implies(A,B), T) :- truth_table(A,X), truth_table(B,Y), T is (15-X) \/ Y.

% Exact action on |00>, ordered 00,01,10,11. H omits a common sqrt(2)
% normalization. Y is XZ up to global phase. Compare rays by cross products,
% so even a relative sign change is detected without floating-point tolerances.
state(Circuit, V) :- apply_gate(Circuit,[1,0,0,0],V).
same_ray(A,B) :-
    nth0(I,A,X), X =\= 0, !,
    nth0(I,B,Y), Y =\= 0, maplist(proportional(X,Y),A,B).
proportional(X,Y,A,B) :- A*Y =:= B*X.

apply_gate(seq(A,B), V, W) :- apply_gate(A,V,T), apply_gate(B,T,W).
apply_gate(cnot(q1,q2), [A,B,C,D], [A,B,D,C]).
apply_gate(cnot(q2,q1), [A,B,C,D], [A,D,C,B]).
apply_gate(oracle(q1,q2), [A,B,C,D], [A,B,C,N]) :- N is -D.
apply_gate(oracle(q2,q1), [A,B,C,D], [A,B,C,N]) :- N is -D.
apply_gate(Gate, [A,B,C,D], [W,X,Y,Z]) :-
    compound(Gate), Gate =.. [Op,Q],
    (   Q == q1
    ->  one_gate(Op,A,C,W,Y), one_gate(Op,B,D,X,Z)
    ;   Q == q2, one_gate(Op,A,B,W,X), one_gate(Op,C,D,Y,Z)
    ).

one_gate(h,A,B,X,Y) :- X is A+B, Y is A-B.
one_gate(x_gate,A,B,B,A).
one_gate(z_gate,A,B,A,N) :- N is -B.
one_gate(y_gate,A,B,N,A) :- N is -B.
