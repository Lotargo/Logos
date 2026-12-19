% daemon.pl - Persistent Prolog process for Logos worker threads
% One response per line. A score reply is distinct from a setup acknowledgement.

:- consult('rules.pl').
:- consult('nspl_invariants.pl').

daemon :-
    read_line_to_string(user_input, Line),
    (   Line == end_of_file
    ->  halt
    ;   Line == "quit"
    ->  halt
    ;   (catch(term_string(Query, Line), _, fail) -> true ; Query = fail),
        (   catch(Query, Error, (print_message(error, Error), write(user_error, 'Error executing query\n'), fail))
        ->  % Extract the Penalty value from the unified censor(Domain, AST, Penalty) query and print it
            (   Query = score_unified(_, _, Penalty)
            ->  format('task ~w~n', [Penalty])
            ;   Query = score_regression(_, _, _, Penalty)
            ->  format('score ~w~n', [Penalty])
            ;   Query = censor(_, _, _, Penalty)
            ->  format('~w~n', [Penalty])
            ;   Query = nspl_invariants:verify_nspl_packet(_, _, Penalty)
            ->  format('~w~n', [Penalty])
            ;   Query = nspl_invariants:find_singularity(_, Root)
            ->  format('~w~n', [Root])
            ;   write('0.0\n')
            )
        ;   write('1000.0\n')
        ),
        flush_output(user_output),
        daemon
    ).


:- initialization(daemon).
