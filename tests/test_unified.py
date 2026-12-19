"""Behavioral checks for the task API, independent of the structural grammar."""
import subprocess
import unittest

DAEMONS = ["v7/engine/daemon.pl", "v8/prolog/daemon.pl", "v9/prolog/daemon.pl"]
BELL = "seq(h(q2),cnot(q2,q1))"
OTHER = "seq(h(q1),cnot(q1,q2))"
GOAL = f"add({BELL},carnot(0,t_cold))"
OK = f"add({OTHER},carnot(t_hot,t_cold))"


class Unified(unittest.TestCase):
    def check_all(self, cases):
        for daemon in DAEMONS:
            with self.subTest(daemon=daemon):
                p = subprocess.run(
                    ["swipl", "-q", "-s", daemon],
                    input="".join(q + ".\n" for q, _ in cases) + "quit\n",
                    text=True, capture_output=True, timeout=20, check=True,
                )
                lines = p.stdout.splitlines()
                self.assertEqual(len(lines), len(cases), p.stderr)
                for line, (query, expected) in zip(lines, cases):
                    with self.subTest(query=query):
                        if query.startswith("score_unified"):
                            self.assertTrue(line.startswith("task "))
                            line = line[5:]
                        self.assertEqual(float(line), expected)

    def test_require_the_callers_goal(self):
        self.check_all([
            ("censor(structure,unified,sin(t_cold),P)", 0),
            ("censor(target,unified,sin(t_cold),P)", 1000),
            ("censor(novelty,unified,1,P)", 1000),
            (f"score_unified({GOAL},sin(t_cold),P)", 1000),
            (f"score_unified({GOAL},cos(t_hot),P)", 1000),
            (f"score_unified({GOAL},{GOAL},P)", 500),
            (f"score_unified({GOAL},{OK},P)", 0),
            (f"score_unified({GOAL},mul(0,{OK}),P)", 1000),
            (f"score_unified({GOAL},X,P)", 1000),
            ("score_unified(unknown(x),unknown(x),P)", 1000),
            ("assertz(unified_eval(invented(x),0.0))", 0),
            (f"score_unified({GOAL},invented(x),P)", 1000),
        ])

    def test_physical_obligations_in_both_modes(self):
        cases = [
            (OK, 0), (f"add(carnot(500,300),{BELL})", 0),
            (f"add({BELL},carnot(500,100))", 500),
            (f"add({BELL},carnot(1000,600))", 500),
            (f"add({BELL},carnot(t_cold,t_hot))", 500),
            ("add(h(q1),carnot(500,300))", 500),
            ("add(seq(x_gate(q1),x_gate(q2)),carnot(500,300))", 500),
            (f"add(seq({BELL},z_gate(q1)),carnot(500,300))", 500),
            ("add(cnot(q1,q1),carnot(500,300))", 500),
            ("add(h(q3),carnot(500,300))", 500),
            (f"add({BELL},{BELL})", 500),
            (f"sub({BELL},carnot(500,300))", 1000),
            (f"add({BELL},mul(0,carnot(500,300)))", 500),
        ]
        self.check_all([(f"censor({mode},unified({GOAL}),{ast},P)", score)
                        for mode in ("target", "novelty") for ast, score in cases])

    def test_other_goals_in_the_same_process(self):
        self.check_all([
            ("score_unified(and(p,q),not(or(not(p),not(q))),P)", 0),
            ("score_unified(and(p,q),or(p,q),P)", 1000),
            ("score_unified(sub(1,2),sub(2,1),P)", 1000),
            (f"score_unified({BELL},{OTHER},P)", 0),
            (f"score_unified(h(q1),{OTHER},P)", 1000),
            ("score_unified(carnot(650,350),carnot(500,300),P)", 1000),
            ("score_unified(carnot(650,350),carnot(650,350),P)", 0),
            (f"score_unified({GOAL},{OK},P)", 0),
        ])


if __name__ == "__main__":
    unittest.main()
