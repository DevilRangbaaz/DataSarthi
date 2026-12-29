import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from datasarthi import audit, render_html


class ReportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sales.csv"

    def cli(self, data, *args, strict=True):
        self.path.write_text(data, encoding="utf-8")
        cmd = [sys.executable, "-m", "datasarthi", str(self.path)]
        if strict:
            cmd.append("--fail-on-issues")
        return subprocess.run([*cmd, *args], capture_output=True)

    def test_min_rows(self):
        self.assertEqual(self.cli("a,b\n").returncode, 0)
        self.assertEqual(self.cli("a,b\n", "--min-rows", "0").returncode, 0)
        for rows, expected in [("", 1), ("1,2\n", 1), ("1,2\n3,4\n", 0)]:
            with self.subTest(rows=rows):
                result = self.cli("a,b\n" + rows, "--min-rows", "2", strict=False)
                self.assertEqual(result.returncode, expected)

    def test_combined_requirements(self):
        result = self.cli("order_id, City \n1,Delhi\nprivate", "--min-rows", "2",
                          "--require-column", " city ", "--require-column", "amount",
                          strict=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["valid_records"], 1)
        self.assertIn(b"at least 2 valid records, found 1", result.stderr)
        self.assertIn(b"amount", result.stderr)
        self.assertNotIn(b"city", result.stderr.lower())
        self.assertNotIn(b"private", result.stderr)

    def test_required_column(self):
        args = ("--require-column", " city ")
        self.assertEqual(self.cli("order_id, City ", *args).returncode, 0)
        self.assertEqual(self.cli("City,city", *args, strict=False).returncode, 0)
        self.assertEqual(self.cli("City,city", *args).returncode, 1)
        result = self.cli("order_id", *args, strict=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"city", result.stderr)
        self.assertEqual(json.loads(result.stdout)["columns"][0]["name"], "order_id")

    def test_invalid_requirements(self):
        for args in [("--min-rows", "-1"), ("--min-rows", "1.5"), ("--require-column", " ")]:
            with self.subTest(args=args):
                self.assertEqual(self.cli("a", *args).returncode, 2)

    def test_clean(self):
        self.assertEqual(self.cli("a,b\n0,1").returncode, 0)

    def test_bad_quote_reports_last_physical_line(self):
        for data, line in [('id,"private\n', 1), ('id,city\n1,"private\n', 2),
                           ('id,city\n1,"north\nsouth"\n2,"private\ncontinued', 5)]:
            for strict in (False, True):
                with self.subTest(line=line, strict=strict):
                    result = self.cli(data, strict=strict)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b"")
                    self.assertNotIn(b"private", result.stderr)
                    self.assertIn(f"line {line}: unexpected end of data".encode(), result.stderr)

    def test_quoted_line_break_is_one_record(self):
        result = self.cli('id,city\n1,"north\nsouth"\n')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["valid_records"], 1)

    def test_quality_gate(self):
        for data in ["a,A\n1,2", "a,b\n1", "a,\n1,2", "a,b\n,2", "a\n x "]:
            with self.subTest(data=data):
                self.assertEqual(self.cli(data).returncode, 1)

    def test_exclusive_creation(self):
        data = "amount\n123"
        self.assertEqual(self.cli(data, "--html", self.path).returncode, 2)
        self.assertEqual(self.path.read_text(), data)

    def test_html(self):
        out = self.path.with_suffix(".html")
        r = self.cli("<script>,b\nprivate,\nx,y\nz", "--html", out)
        self.assertEqual(json.loads(r.stdout)["valid_records"], 2)
        html = out.read_text(encoding="utf-8")
        self.assertNotIn("<script>", html)
        self.assertNotIn("private", html)
        self.assertIn("50.0%", html)
        self.assertIn("Record 3", html)

    def test_no_denominator(self):
        self.path.write_text("header\n")
        self.assertIn("—", render_html(audit(self.path)))

    def test_html_reflects_requirements_without_changing_json(self):
        data = "id,city\n1,Agra\n"
        baseline = self.cli(data).stdout
        for i, (args, expected) in enumerate([
            (["--min-rows", "2"], ["Expected at least 2 valid records, found 1"]),
            (["--require-column", "<tax>"], ["Missing required column: &lt;tax&gt;"]),
            (["--min-rows", "2", "--require-column", "tax"],
             ["Expected at least 2", "Missing required column: tax"]),
            (["--min-rows", "1", "--require-column", "CITY"], []),
        ]):
            with self.subTest(args=args):
                out = self.path.with_name(f"report-{i}.html")
                result = self.cli(data, "--html", out, *args, strict=False)
                self.assertEqual(result.stdout, baseline)
                self.assertEqual(result.returncode, 1 if expected else 0)
                html = out.read_text(encoding="utf-8")
                self.assertEqual("Checks passed" in html, not expected)
                self.assertNotIn("<tax>", html)
                for message in expected:
                    self.assertIn(message, html)
