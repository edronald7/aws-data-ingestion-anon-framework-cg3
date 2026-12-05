import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "cli")]

import gen_data
import verify
from cg3.config import schema_errors, semantic_checks
from cg3.layout import parse_partition_values
from cg3.tags import job_name


class TestGenerator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.m = gen_data.generate(self.out, tables=6, days=2, n_rows=100, files=3)

    def tearDown(self):
        self.tmp.cleanup()

    def test_configs_are_valid_and_use_expected_job_groups(self):
        jobs = set()
        for p in sorted((self.out / "configs").glob("*.yaml")):
            cfg = yaml.safe_load(p.read_text().replace("${env}", "dev"))
            self.assertEqual(schema_errors(cfg), [], p.name)
            self.assertEqual(semantic_checks(cfg)[0], [], p.name)
            jobs.add(job_name(cfg["tags"]))
        self.assertEqual(len(jobs), 4)                                  # 3 centros normales + 1 de escenarios

    def test_data_layout_and_expected(self):
        e = self.m["expected"]
        self.assertEqual(len([x for x in e if x["escenario"] == "normal"]), 6 * 2)
        d = self.out / "data" / "smoke_t001" / "20250601"
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["_SUCCESS", "part-0001.csv.gz", "part-0002.csv.gz", "part-0003.csv.gz"])
        total = 0
        for f in d.glob("*.csv.gz"):
            lines = gzip.decompress(f.read_bytes()).decode().splitlines()
            self.assertEqual(lines[0], "id|cod|monto|fecha|canal")
            total += len(lines) - 1
        self.assertEqual(total, 100)
        self.assertFalse((self.out / "data" / "smoke_sin_marcador" / "20250601" / "_SUCCESS").exists())
        self.assertEqual(parse_partition_values("{periodo:YYYYMMDD}/", [{"name": "periodo", "type": "date", "from": "path"}],
                                                "20250601/part-0001.csv.gz"), {"periodo": "2025-06-01"})

    def test_scenarios_have_expected_counts(self):
        by = {x["tabla"]: x for x in self.m["expected"] if x["escenario"] != "normal"}
        self.assertEqual((by["smoke_rejects"]["rows_out"], by["smoke_rejects"]["rows_rejected"]), (900, 100))
        self.assertEqual(by["smoke_quality_fail"]["estado"], "FAILED")
        self.assertEqual(by["smoke_bad_header"]["estado"], "FAILED")
        self.assertEqual(by["smoke_quality_warn"]["quality_status"], "VIOLATION")
        d = self.out / "data" / "smoke_quality_warn" / "20250601"
        ids = [l.split("|")[0] for f in d.glob("*.csv.gz") for l in gzip.decompress(f.read_bytes()).decode().splitlines()[1:]]
        self.assertLess(len(set(ids)), len(ids))                       # hay duplicados reales
        self.assertEqual(self.m["not_expected"][0]["tabla"], "smoke_sin_marcador")
        self.assertEqual(json.loads((self.out / "expected.json").read_text())["seed"], 7)

    def test_deterministic(self):
        with tempfile.TemporaryDirectory() as d2:
            gen_data.generate(Path(d2), tables=6, days=2, n_rows=100, files=3)
            f = "data/smoke_t003/20250602/part-0002.csv.gz"
            self.assertEqual((self.out / f).read_bytes(), (Path(d2) / f).read_bytes())


class TestVerify(unittest.TestCase):
    MANIFEST = {"expected": [
        {"tabla": "a", "particion": "20250601", "estado": "SUCCEEDED", "rows_in": 10, "rows_out": 9, "rows_rejected": 1, "escenario": "x"},
        {"tabla": "b", "particion": "20250601", "estado": "FAILED", "escenario": "y"},
        {"tabla": "c", "particion": "20250601", "estado": "SUCCEEDED", "rows_in": 5, "rows_out": 5, "rows_rejected": 0,
         "quality_status": "VIOLATION", "escenario": "z"}],
        "not_expected": [{"tabla": "n", "particion": "20250601", "escenario": "sin_marcador"}]}

    def rows(self, **over):
        base = [{"tabla": "a", "particion": "20250601", "estado": "SUCCEEDED", "rows_in": "10", "rows_out": "9",
                 "rows_rejected": "1", "created_at": "2"},
                {"tabla": "b", "particion": "20250601", "estado": "FAILED", "created_at": "2"},
                {"tabla": "c", "particion": "20250601", "estado": "SUCCEEDED", "rows_in": "5", "rows_out": "5",
                 "rows_rejected": "0", "quality_status": "VIOLATION", "created_at": "2"}]
        return base + over.get("extra", [])

    def test_all_ok(self):
        self.assertEqual(verify.compare(self.MANIFEST, self.rows()), [])

    def test_detects_problems(self):
        r = self.rows(extra=[{"tabla": "n", "particion": "20250601", "estado": "SUCCEEDED", "created_at": "3"}])
        r[0]["rows_out"] = "8"
        r[1]["estado"] = "SUCCEEDED"
        r = [x for x in r if x["tabla"] != "c"]
        out = " | ".join(verify.compare(self.MANIFEST, r))
        self.assertIn("rows_out=8", out)
        self.assertIn("estado SUCCEEDED (esperado FAILED)", out)
        self.assertIn("FALTA c/20250601", out)
        self.assertIn("NO DEBÍA INGESTARSE n/20250601", out)

    def test_uses_latest_attempt(self):
        r = self.rows(extra=[{"tabla": "b", "particion": "20250601", "estado": "SUCCEEDED", "created_at": "1"}])   # intento viejo
        self.assertEqual(verify.compare(self.MANIFEST, r), [])
        r = self.rows(extra=[{"tabla": "a", "particion": "20250601", "estado": "FAILED", "created_at": "9"}])        # el último falló
        self.assertTrue(verify.compare(self.MANIFEST, r))


if __name__ == "__main__":
    unittest.main()
