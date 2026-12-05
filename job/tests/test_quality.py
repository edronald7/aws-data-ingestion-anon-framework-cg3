import unittest
from datetime import date, datetime, timezone

from cg3job.quality import Ctx, evaluate, violations

NOW = datetime(2025, 6, 10, tzinfo=timezone.utc)


def ctx(**kw):
    base = dict(rows_in=1000, rows_out=990, rows_rejected=10, cols={}, unique={}, history_avg=None, history_n=0,
                drift={"missing": [], "extra": []}, now=NOW)
    base.update(kw)
    return Ctx(**base)


def one(rule, **kw):
    return evaluate([rule], ctx(**kw))[0]


class TestRules(unittest.TestCase):
    def test_row_count(self):
        self.assertEqual(one({"type": "row_count", "min": 500})["status"], "OK")
        self.assertEqual(one({"type": "row_count", "min": 2000})["status"], "VIOLATION")
        self.assertEqual(one({"type": "row_count", "max": 100})["status"], "VIOLATION")

    def test_row_count_delta(self):
        r = {"type": "row_count_delta", "max_pct": 40}
        self.assertEqual(one(r)["status"], "SKIPPED")                                   # sin historial
        self.assertEqual(one(r, history_avg=1000, history_n=2)["status"], "SKIPPED")    # < 3 ingestas
        self.assertEqual(one(r, history_avg=1000, history_n=5)["status"], "OK")
        v = one(r, history_avg=2000, history_n=5)
        self.assertEqual(v["status"], "VIOLATION")
        self.assertAlmostEqual(v["value"], 50.5)
        self.assertEqual(one(r, history_avg=0, history_n=5)["status"], "SKIPPED")

    def test_rejected_pct(self):
        self.assertEqual(one({"type": "rejected_pct", "max": 1.0})["status"], "OK")       # 1.0 exacto no excede
        self.assertEqual(one({"type": "rejected_pct", "max": 0.5})["status"], "VIOLATION")
        self.assertEqual(one({"type": "rejected_pct", "max": 0.5}, rows_in=0, rows_rejected=0)["status"], "OK")

    def test_null_pct(self):
        cols = {"a": {"null_pct": 3.2}}
        self.assertEqual(one({"type": "null_pct", "column": "a", "max": 5}, cols=cols)["status"], "OK")
        self.assertEqual(one({"type": "null_pct", "column": "a", "max": 0.5}, cols=cols)["status"], "VIOLATION")
        self.assertEqual(one({"type": "null_pct", "column": "zz", "max": 1}, cols=cols)["status"], "SKIPPED")

    def test_range(self):
        cols = {"m": {"min": 0, "max": 100}, "e": {"min": None, "max": None}}
        self.assertEqual(one({"type": "range", "column": "m", "min": 0, "max": 100}, cols=cols)["status"], "OK")
        self.assertEqual(one({"type": "range", "column": "m", "min": 1}, cols=cols)["status"], "VIOLATION")
        self.assertEqual(one({"type": "range", "column": "m", "max": 99}, cols=cols)["status"], "VIOLATION")
        self.assertEqual(one({"type": "range", "column": "e", "min": 0}, cols=cols)["status"], "SKIPPED")

    def test_unique(self):
        self.assertEqual(one({"type": "unique", "column": "id"}, unique={"id": (10, 10)})["status"], "OK")
        v = one({"type": "unique", "column": "id"}, unique={"id": (10, 8)})
        self.assertEqual((v["status"], v["value"]), ("VIOLATION", 2.0))
        self.assertEqual(one({"type": "unique", "column": "id"})["status"], "SKIPPED")

    def test_freshness(self):
        cols = {"f": {"max": date(2025, 6, 8)}}
        self.assertEqual(one({"type": "freshness", "column": "f", "max_age_days": 2}, cols=cols)["status"], "OK")
        self.assertEqual(one({"type": "freshness", "column": "f", "max_age_days": 1}, cols=cols)["status"], "VIOLATION")
        cols = {"f": {"max": datetime(2025, 6, 1, 12, 0)}}
        self.assertEqual(one({"type": "freshness", "column": "f", "max_age_days": 2}, cols=cols)["status"], "VIOLATION")
        self.assertEqual(one({"type": "freshness", "column": "f", "max_age_days": 2}, cols={"f": {"max": None}})["status"], "SKIPPED")

    def test_schema_match(self):
        self.assertEqual(one({"type": "schema_match"})["status"], "OK")
        v = one({"type": "schema_match"}, drift={"missing": [], "extra": ["nueva"]})
        self.assertEqual(v["status"], "VIOLATION")
        self.assertIn("nueva", v["detail"])

    def test_violations_filter(self):
        res = evaluate([{"type": "row_count", "min": 1}, {"type": "row_count", "min": 5000}], ctx())
        self.assertEqual(len(violations(res)), 1)


if __name__ == "__main__":
    unittest.main()
