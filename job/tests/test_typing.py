"""Tipado por columna del job de ingesta (`spark_ops._typed`): un valor inválido para su tipo debe quedar NULL (para marcarlo como
rechazo), nunca lanzar ni convertirse en otro valor. Cada tipo con valores válidos, inválidos y con espacios."""
import datetime as dt
import os
import sys
import unittest
from decimal import Decimal

from cg3job.plan import PlanError

try:
    from pyspark.sql import SparkSession
    from pyspark.sql import functions as F
    from cg3job import spark_ops as S
    HAVE_SPARK = True
except Exception:  # pragma: no cover
    HAVE_SPARK = False

_spark = None


def setUpModule():
    global _spark
    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    if HAVE_SPARK:
        _spark = (SparkSession.builder.master("local[1]").appName("cg3-typing").config("spark.ui.enabled", "false")
                  .config("spark.sql.shuffle.partitions", "1").config("spark.driver.host", "127.0.0.1").getOrCreate())
        _spark.sparkContext.setLogLevel("ERROR")


def tearDownModule():
    if _spark:
        _spark.stop()


def typed(values, t, from_text=True, fmt=None):
    df = _spark.createDataFrame([(v,) for v in values], "v string")
    return [r[0] for r in df.select(S._typed(F.col("v"), t, from_text, fmt or {}).alias("x")).collect()]


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class TypedFromTextTest(unittest.TestCase):
    def test_string_is_passed_through_untouched(self):
        self.assertEqual(typed([" a ", "", "ñ"], "string"), [" a ", "", "ñ"])

    def test_integers_accept_sign_and_spaces_and_reject_anything_else(self):
        self.assertEqual(typed(["12", " -7 ", "+3", "1.5", "abc", "", "1e3", "９"], "int"), [12, -7, 3, None, None, None, None, None])
        self.assertEqual(typed(["9999999999", "-9223372036854775808"], "bigint"), [9999999999, -9223372036854775808])
        self.assertEqual(typed(["99999999999999999999"], "bigint"), [None])                      # desborda: rechazo, no truncamiento

    def test_booleans_only_true_false_1_0_in_any_case(self):
        self.assertEqual(typed(["true", "TRUE", " False ", "1", "0", "yes", "si", "2", ""], "boolean"),
                         [True, True, False, True, False, None, None, None, None])

    def test_dates_use_the_configured_or_default_format(self):
        self.assertEqual(typed(["2025-06-01", "2025-13-01", "01/06/2025", "x"], "date"), [dt.date(2025, 6, 1), None, None, None])
        self.assertEqual(typed(["01/06/2025", "2025-06-01"], "date", fmt={"date_format": "dd/MM/yyyy"}), [dt.date(2025, 6, 1), None])

    def test_timestamps_use_the_configured_or_default_format(self):
        got = typed(["2025-06-01 10:20:30", "2025-06-01", "nada"], "timestamp")
        self.assertEqual(got[0], dt.datetime(2025, 6, 1, 10, 20, 30))
        self.assertEqual(got[2], None)
        got = typed(["01/06/2025 10:20"], "timestamp", fmt={"timestamp_format": "dd/MM/yyyy HH:mm"})
        self.assertEqual(got, [dt.datetime(2025, 6, 1, 10, 20)])

    def test_double_and_decimal_reject_text_and_respect_precision(self):
        self.assertEqual(typed(["1.5", " -2 ", "abc", ""], "double"), [1.5, -2.0, None, None])
        self.assertEqual(typed(["10.50", "abc", "1234567.891"], "decimal(10,2)"), [Decimal("10.50"), None, Decimal("1234567.89")])
        self.assertEqual(typed(["123456789012345678.99"], "decimal(18,2)"), [None])               # no cabe en la precisión: rechazo

    def test_unsupported_types_are_a_plan_error_not_a_silent_cast(self):
        for bad in ("uuid", "array<int>", "decimal(10)", "varchar(5)"):
            with self.assertRaises(PlanError):
                S._typed(F.col("v"), bad, True, {})


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class TypedFromBinaryTest(unittest.TestCase):
    def test_parquet_and_json_sources_are_cast_directly(self):
        df = _spark.createDataFrame([(1, "2025-06-01")], "a int, d string")
        row = df.select(S._typed(F.col("a"), "bigint", False, {}).alias("x"), S._typed(F.col("d"), "date", False, {}).alias("y")).collect()[0]
        self.assertEqual((row["x"], row["y"]), (1, dt.date(2025, 6, 1)))


if __name__ == "__main__":
    unittest.main()
