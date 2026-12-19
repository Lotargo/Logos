"""Exercise both real daemons with interleaved datasets and invalid candidates."""
import math
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def scores(version, cases):
    queries = [
        f'score_regression("{path}",[{names}],{term},Penalty).'
        for path, names, term in cases
    ]
    reply = subprocess.run(
        ["swipl", "-q", "-s", f"{version}/prolog/daemon.pl"],
        cwd=ROOT, input="\n".join(queries + ["quit", ""]), text=True,
        encoding="utf-8", capture_output=True, timeout=30, check=True,
    )
    lines = reply.stdout.splitlines()
    if len(lines) != len(cases) or not all(s.startswith("score ") for s in lines):
        raise AssertionError((lines, reply.stderr))
    return [float(s[6:]) for s in lines]


class Regression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def table(self, name, content):
        path = self.directory / name
        path.write_text(content, encoding="utf-8")
        return path.as_posix()

    def test_header_positions_cache_and_first_numeric_row(self):
        raw = self.table("with header.csv", "A,S\n4,1\n12,3\n")
        num = self.table("data.csv", "4,2\n12,3\n")
        for version in ("v8", "v9"):
            with self.subTest(version=version):
                a, b, c, d, e = scores(version, [
                    (raw, "", "div(a,4)"), (raw, "a", "div(v1,4)"),
                    (num, "x", "div(x,4)"), (num, "", "div(a,4)"),
                    (raw, "", "div(a,4)"),
                ])
                self.assertAlmostEqual(a, 0.03 * (2 if version == "v8" else math.log(2)))
                self.assertEqual((a, a), (b, e))
                self.assertAlmostEqual(c, 1 + 0.03 * (1.5 if version == "v8" else math.log(1.5)))
                self.assertEqual(d, 1000)

    def test_reject_bad_inputs_and_undefined_rows(self):
        data = self.table("ok.csv", "A,B,Y\n1,2,3\n2,0,4\n")
        cases = [(data, "", term) for term in
                 ("y", "v3", "unknown(a)", "div(a,b)", "sqrt(sub(b,a))", "add(a)")]
        cases.extend((data, schema, "a") for schema in ("a", "b,a", "a,a", "a,b,y", "a,y"))
        for i, contents in enumerate(("", "a,y\n", "a,A\n1,2\n", "1,2\n3,bad\n",
                                      "a,y\n1,2,3\n", "v2,v1,y\n1,2,3\n")):
            cases.append((self.table(f"bad{i}.csv", contents), "", "v1"))
        cases.append((data + ".missing", "", "1"))
        for version in ("v8", "v9"):
            with self.subTest(version=version):
                self.assertEqual(scores(version, cases), [1000] * len(cases))

    def test_valid_costs_remain_ordered(self):
        data = self.table("large.csv", "1,100\n2,200\n")
        for version in ("v8", "v9"):
            with self.subTest(version=version):
                a, b, c = scores(version, [(data, "", t) for t in
                                           ("mul(v1,50)", "1", "div(1,0)")])
                self.assertTrue(500 < a < b < c == 1000)

    def test_equivalent_forms_and_named_sidecar(self):
        for version in ("v8", "v9"):
            with self.subTest(version=version):
                data = f"{version}/data/gravity_data.csv"
                a, b, c = scores(version, [
                    (data, "", "div(mul(m1,m2),mul(r,r))"),
                    (data, "", "mul(m2,div(m1,mul(r,r)))"),
                    (data, "v1,v2,v3", "div(mul(v1,v2),mul(v3,v3))"),
                ])
                self.assertTrue(0 < a < 1)
                self.assertAlmostEqual(a, b)
                self.assertEqual(a, c)


if __name__ == "__main__":
    unittest.main()
