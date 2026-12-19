% Keep this version's original dataset and complexity coefficient.
:- dynamic active_dataset/1.
active_dataset('v9/data/anomaly_data.csv').
regression_lambda(Sigma, Lambda) :- Lambda is 0.01 * log(1.0 + Sigma).

:- include('../../shared/regression.pl').
