"""Esquemas de las tablas de métricas ↔ infra/anon_metrics_tables.sql (contrato 3: no pueden divergir)."""
import re
import unittest
from pathlib import Path

try:
    from cg3anon import reporting as R
    HAVE_SPARK = True
except Exception:  # pragma: no cover
    HAVE_SPARK = False

SQL = (Path(__file__).resolve().parents[2] / "infra" / "anon_metrics_tables.sql").read_text(encoding="utf-8")


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class MetricsDdlTest(unittest.TestCase):
    def test_ddl_matches_schemas(self):
        for name, schema in (("anon_runs", R.ANON_RUNS_SCHEMA), ("anon_partitions", R.ANON_PARTITIONS_SCHEMA),
                             ("anon_columns", R.ANON_COLUMNS_SCHEMA)):
            block = SQL.split(f"{{anon_metrics_db}}.{name} (")[1].split(")\nPARTITIONED")[0]
            cols = re.findall(r"`?(\w+)`? (?:string|bigint|int|double|timestamp|map<string,string>)", block)
            expected = [f.name for f in schema.fields if f.name != "fecha"]          # fecha es la columna de partición
            self.assertEqual(cols, expected, name)                                  # mismo orden: el parquet se lee por nombre, pero conviene igual

    def test_types_match(self):
        tmap = {"StringType": "string", "LongType": "bigint", "IntegerType": "int", "DoubleType": "double", "TimestampType": "timestamp",
                "MapType": "map<string,string>"}
        for name, schema in (("anon_runs", R.ANON_RUNS_SCHEMA), ("anon_partitions", R.ANON_PARTITIONS_SCHEMA),
                             ("anon_columns", R.ANON_COLUMNS_SCHEMA)):
            block = SQL.split(f"{{anon_metrics_db}}.{name} (")[1].split(")\nPARTITIONED")[0]
            decl = dict(re.findall(r"(\w+) (string|bigint|int|double|timestamp|map<string,string>)", block))
            for f in schema.fields:
                if f.name != "fecha":
                    self.assertEqual(decl[f.name], tmap[type(f.dataType).__name__], f"{name}.{f.name}")

    def test_locations_follow_the_iam_scope(self):
        """El rol del job solo escribe en cg3/metrics/anon_*: las tablas deben vivir ahí."""
        for t in ("anon_runs", "anon_partitions", "anon_columns"):
            self.assertIn(f"s3://{{logs_bucket}}/cg3/metrics/{t}/", SQL)

    def test_no_value_columns(self):
        """Ninguna tabla guarda valores de datos: solo conteos, nombres y estados."""
        for bad in ("valor", "value", "dato", "muestra", "sample", "token", "hash"):
            self.assertNotRegex(SQL.lower().split("tblproperties")[0], rf"\b{bad}\b")


if __name__ == "__main__":
    unittest.main()
