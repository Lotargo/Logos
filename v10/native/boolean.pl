:- use_module('../../v7/engine/logic.pl', [eval_bool/4]).

% Private pipe. Terms are evaluated as Boolean ASTs by the v7 predicate.
main :-
    read_term(user_input, AST, [syntax_errors(error)]),
    ( AST == end_of_file
    -> true
    ; ( ground(AST), once(truth_mask(AST, Mask))
      -> format('~d~n', [Mask])
      ; writeln(invalid)
      ),
      flush_output(user_output),
      main
    ).

truth_mask(AST, Mask) :-
    boolean_bit(AST, true,  true,  TT),
    boolean_bit(AST, true,  false, TF),
    boolean_bit(AST, false, true,  FT),
    boolean_bit(AST, false, false, FF),
    Mask is TT * 8 + TF * 4 + FT * 2 + FF.

boolean_bit(AST, P, Q, Bit) :-
    eval_bool(AST, P, Q, Value),
    ( Value == true -> Bit = 1 ; Bit = 0 ).

:- initialization(main, main).
