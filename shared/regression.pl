% Shared evaluator included by v8 and v9. Each version supplies its own
% regression_lambda/2 and default dataset. Only the last column is a label.
:- use_module(library(csv)).
:- dynamic regression_vars/1.
:- dynamic regression_cache/6.

finite_value(X) :- number(X), (float(X) -> float_class(X, C), memberchk(C,[zero,subnormal,normal]) ; true).

column_name(Raw, Name) :-
    atom(Raw), normalize_space(atom(Trimmed), Raw),
    downcase_atom(Trimmed, Name), atom_codes(Name, [C|Rest]),
    code_type(C, alpha), maplist(column_char, Rest).
column_char(C) :- code_type(C, alnum) ; C =:= 95.

unique_names(Names) :- sort(Names, Set), same_length(Names, Set).
numeric_row(Width, Row) :-
    functor(Row, row, Width), Row =.. [row|Values], maplist(finite_value, Values).

% Headerless tables may carry a one-row schema with the input names only.
input_names(Path, First, Rows, Header, Data) :-
    First =.. [row|Cells],
    (   maplist(finite_value, Cells)
    ->  Data = [First|Rows], atom_concat(Path, '.columns', Schema),
        (   exists_file(Schema)
        ->  csv_read_file(Schema, [Names], [functor(row)]),
            Names =.. [row|Raw], maplist(column_name, Raw, Header),
            unique_names(Header), append(Header, [_], Columns), same_length(Columns, Cells)
        ;   Header = []
        )
    ;   maplist(column_name, Cells, Names), unique_names(Names),
        append(Header, [_], Names), Data = Rows
    ).

% A daemon owns one cache. Invalidate when the source or its schema changes.
file_stamp(File, stamp(MTime,Bytes)) :- time_file(File,MTime), size_file(File,Bytes).
dataset(Path, Header, Rows, Width, Lambda) :-
    file_stamp(Path, CsvStamp), atom_concat(Path,'.columns',Schema),
    (exists_file(Schema) -> file_stamp(Schema,SchemaStamp) ; SchemaStamp = none),
    Stamp = CsvStamp-SchemaStamp,
    (   regression_cache(Path,Stamp,Header,Rows,Width,Lambda)
    ->  true
    ;   csv_read_file(Path, [First|Rest], [functor(row),strip(true)]),
        functor(First,row,Width), Width >= 2,
        input_names(Path,First,Rest,Header,Rows), Rows = [_|_],
        maplist(numeric_row(Width),Rows),
        maplist(arg(Width),Rows,Targets),
        sum_list(Targets,Sum), length(Targets,N), Mean is Sum/N,
        maplist(squared_deviation(Mean),Targets,Deviations),
        sum_list(Deviations,Total), Sigma is sqrt(Total/N),
        regression_lambda(Sigma,Lambda), finite_value(Lambda),
        retractall(regression_cache(_,_,_,_,_,_)),
        assertz(regression_cache(Path,Stamp,Header,Rows,Width,Lambda))
    ).
squared_deviation(Mean, X, D) :- D is (X-Mean)*(X-Mean).

position_name(I,Name) :- atom_concat(v,I,Name).

% Bind by position and, if available, by an unambiguous column name.
% Never infer names from the much larger mutation vocabulary.
column_map(Width, Header, Requested, Map) :-
    Count is Width-1, numlist(1,Count,Indices),
    maplist(position_name,Indices,Positional),
    (   Requested == []
    ->  Names = Header
    ;   same_length(Requested,Indices), maplist(column_name,Requested,Names),
        unique_names(Names),
        (Header == [] ; Names == Header ; Names == Positional)
    ),
    pairs_keys_values(Generic,Positional,Indices),
    (Names == [] -> Map = Generic
    ; pairs_keys_values(Named,Names,Indices), append(Generic,Named,Map),
      forall(member(K-I,Named),(memberchk(K-J,Generic) -> I == J ; true))
    ).

% Compile names to indices once per candidate. Reject unsupported terms and
% invalid rows instead of folding a sentinel into a legitimate squared error.
compile_regression(X, _, X) :- finite_value(X), !.
compile_regression(X, Vars, col(I)) :- atom(X), !, memberchk(X-I, Vars).
compile_regression(AST,Vars,Expr) :-
    compound(AST), AST =.. [Op|Args],
    (Args = [_] -> memberchk(Op,[sin,cos,sqrt])
    ; Args = [_,_], memberchk(Op,[add,sub,mul,div])),
    maplist(compile_operand(Vars),Args,Children), Expr =.. [Op|Children].
compile_operand(Vars,AST,Expr) :- compile_regression(AST,Vars,Expr).

predict(X, _, X) :- number(X), !.
predict(col(I), R, V) :- arg(I,R,V).
predict(add(A,B), R, V) :- predict(A,R,X), predict(B,R,Y), V is X+Y.
predict(sub(A,B), R, V) :- predict(A,R,X), predict(B,R,Y), V is X-Y.
predict(mul(A,B), R, V) :- predict(A,R,X), predict(B,R,Y), V is X*Y.
predict(div(A,B), R, V) :- predict(A,R,X), predict(B,R,Y), Y =\= 0, V is X/Y.
predict(sin(A), R, V) :- predict(A,R,X), V is sin(X).
predict(cos(A), R, V) :- predict(A,R,X), V is cos(X).
predict(sqrt(A), R, V) :- predict(A,R,X), X >= 0, V is sqrt(X).

row_error(Expr,Width,Row,Acc,Next) :-
    predict(Expr,Row,Pred), finite_value(Pred), arg(Width,Row,Target),
    Next is Acc+(Pred-Target)*(Pred-Target).

calculate_error(AST, Rows, Vars, SSE) :-
    Rows = [Row|_], functor(Row,row,Width),
    column_map(Width,[],Vars,Bindings), compile_regression(AST,Bindings,Expr),
    foldl(row_error(Expr,Width),Rows,0.0,SSE), finite_value(SSE).

% Keep the historical scale for small errors. Reserve 1000 for failure,
% preserving the order of finite costs even above the previous cutoff.
regression_penalty(Cost, P) :-
    finite_value(Cost), Cost >= 0,
    (Cost =< 500 -> P is float(Cost)
    ; L is log(1+(Cost-500)/500), P is 1000 - 500/(1+L)).

regression_metrics(Path,Requested,AST,SSE,Complexity,Penalty) :-
    ground(AST-Requested), dataset(Path,Header,Rows,Width,Lambda),
    column_map(Width,Header,Requested,Bindings), !,
    compile_regression(AST,Bindings,Expr),
    foldl(row_error(Expr,Width),Rows,0.0,SSE),
    regression_ast_size(AST,Size), Complexity is Size*Lambda,
    Cost is SSE+Complexity, regression_penalty(Cost,Penalty).

score_regression(Path,Requested,AST,Penalty) :-
    (   catch((atom_string(File, Path), once(regression_metrics(File,Requested,AST,_,_,Score))),_,fail)
    ->  Penalty = Score
    ;   Penalty = 1000.0
    ).

regression_censor(AST,Penalty) :-
    active_dataset(Path), (regression_vars(Names) -> true ; Names = []),
    score_regression(Path,Names,AST,Penalty).

% Simple AST node counter
regression_ast_size(AST, Size) :-
    (   atomic(AST)
    ->  Size = 1
    ;   compound(AST)
    ->  AST =.. [_|Args],
        regression_map_ast_size(Args, ArgSizes),
        sum_list(ArgSizes, Sum),
        Size is Sum + 1
    ).

regression_map_ast_size([], []).
regression_map_ast_size([H|T], [S|ST]) :-
    regression_ast_size(H, S),
    regression_map_ast_size(T, ST).
