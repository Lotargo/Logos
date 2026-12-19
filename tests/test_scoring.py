"""Run with python tests/test_scoring.py at the repository root."""

import subprocess
import unittest


def scores(daemon, queries):
    process = subprocess.run(
        ["swipl", "-q", "-s", daemon],
        input="\n".join([*queries, "quit", ""]),
        capture_output=True, text=True, timeout=30, check=True,
    )
    lines = process.stdout.splitlines()
    if len(lines) != len(queries):
        raise AssertionError((lines, process.stderr))
    return [float(line) for line in lines]


COMMON = [
    ("unified", "add(1,2)", 0),
    ("unified", "div(x,2)", 0),
    ("unified", "unknown_op(1)", 1000),
    ("unified", "add(x,unknown_op(1))", 1000),
    ("unified", "add(1,2,3)", 1000),
    ("unified", "wormhole(v3_a,v3_b)", 1000),
    ("unified", "teleport(v3_a,v3_b)", 1000),
    ("unified", "fold(m3x3,m3x3)", 1000),
    ("unified", "warp_drive(0.8,0.8)", 1000),
    ("unified", "tachyon(1.2)", 1000),
    ("unified", "div(1,0)", 1000),
    ("unified", "div(1,0.0)", 1000),
    ("unified", "div(1,sub(2,2.0))", 1000),
    ("unified", "div(1,sub(add(1,2),3))", 1000),
    ("unified", "mul(0.0,x)", 1000),
    ("unified", "add(x,0.0)", 20),
    ("unified", "mul(1.0,x)", 20),
    ("unified", "sub(1,1.0)", 20),
    ("unified", "div(x,1.0)", 20),
    ("arithmetic", "div(1,0)", 1000),
    ("arithmetic", "div(1,0.0)", 1000),
    ("quantum", "unknown_op(1)", 1000),
    ("quantum", "seq(oops,oops)", 1000),
]
V7 = [
    ("calculus", "sin(div(1,0))", 1000),
    ("unified", "sin(div(1,0))", 1000),
    ("unified", "deriv(sin(x),x)", 0),
    ("multidim", "cross(v3_a,v3_b)", 0),
    ("relativity", "add_vel(0.8,0.8)", 0),
]
LATER = [
    ("quantum", "matrix(row(1,0),row(0,1))", 0),
    ("quantum", "matrix(row(bad,0),row(0,1))", 1000),
    ("quantum", "matrix(row(2,0),row(0,1))", 1000),
    ("unified", "seq(oops,oops)", 1000),
    ("quantum", "seq(matrix(row(1,0),row(0,1)),oops)", 1000),
    ("quantum", "seq(matrix(row(0,1),row(1,0)),matrix(row(1,0),row(0,1)))", 0),
    ("arithmetic", "div(1,sub(add(1,2),3))", 1000),
]


class Scoring(unittest.TestCase):
    def check_version(self, daemon, extra):
        cases = COMMON + extra
        queries = [f"censor({'structure' if d == 'unified' else 'target'},{d},{ast},P)." for d, ast, _ in cases]
        for (domain, ast, expected), actual in zip(cases, scores(daemon, queries)):
            with self.subTest(domain=domain, ast=ast):
                self.assertEqual(actual, expected)

    def test_v7(self):
        self.check_version("v7/engine/daemon.pl", V7)

    def test_v8(self):
        self.check_version("v8/prolog/daemon.pl", LATER)

    def test_v9(self):
        self.check_version("v9/prolog/daemon.pl", LATER)

    def test_v7_regression_cost(self):
        expr = "div(mul(m1,m2),mul(r,r))"
        for term in (expr, f"add(1,{expr})"):
            with self.subTest(term=term):
                plain, larger = scores("v7/engine/daemon.pl", [
                    f"censor(target,regression,{term},P).",
                    f"censor(target,regression,add(0,{term}),P).",
                ])
                self.assertAlmostEqual(larger - plain, 0.02)

    def test_v7_unitarity(self):
        # A mixed-width composition must work, an unknown leaf must fail.
        goal = (
            "is_unitary_ast(seq(h(q1),cnot(q1,q2))),"
            "is_unitary_ast(tensor(t(q1),s(q2))),"
            "\\+ is_unitary_ast(unknown_op(q1)),"
            "\\+ is_unitary_ast(seq(h(q1),bogus(q2))),"
            "\\+ is_unitary_ast(tensor(h(q1),bogus(q2)))"
        )
        subprocess.run(["swipl", "-q", "-s", "v7/engine/rules.pl", "-g", goal, "-t", "halt"],
                       check=True, timeout=15, capture_output=True)

    def test_v9_packets(self):
        cases = [
            (1, "[add,x,y]", 0), (1, "[div,m,r]", 0),
            (1, "[div,x,0]", 1000), (1, "[div,x,sub,2,2]", 1000),
            (1, "[add,x,unknown]", 1000), (1, "[add,x,y,z]", 1000),
            (2, "[and,p,not,q]", 0), (2, "[and]", 1000),
            (3, "[seq,h,q1,cnot,q1,q2]", 0), (3, "[h,x]", 1000),
            (3, "[cnot,q1,q1]", 1000), (3, "[seq,q1,q2]", 1000),
            (6, "[lc_resonance]", 1000),
        ]
        queries = [f"nspl_invariants:verify_nspl_packet({d},{ast},P)." for d, ast, _ in cases]
        self.assertEqual(scores("v9/prolog/daemon.pl", queries), [c[2] for c in cases])

    def test_registered_rules(self):
        # The unknown operator must fail again once its actual rule is removed.
        rule = "(unified_eval(probe(X),P) :- unified_eval(add(X,0),P))"
        query = "censor(structure,unified,probe(2),P)."
        for version in ("v8", "v9"):
            with self.subTest(version=version):
                self.assertEqual(scores(f"{version}/prolog/daemon.pl", [
                    query, f"assertz({rule}).", query, f"retract({rule}).", query,
                ]), [1000, 0, 20, 0, 1000])


if __name__ == "__main__":
    unittest.main()
