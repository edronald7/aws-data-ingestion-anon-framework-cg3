"""Ensayo local de punta a punta: generador -> Planner -> plan.json -> job Spark -> run_tables -> verify.

Usa el mismo código que correrá en AWS, con un directorio en disco como S3 y un Glue falso.
Requiere pyspark (Java). Sirve para comprobar que los resultados esperados del generador son correctos.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "cli"), str(ROOT / "job"), str(ROOT / "planner")]

try:
    from pyspark.sql import SparkSession
    HAVE_SPARK = True
except Exception:  # pragma: no cover
    HAVE_SPARK = False

import gen_data
import verify

IN, ART, LOGS = "acme-lake-input-dev", "acme-lake-artifacts-dev", "acme-lake-logs-qa-dev"


class FakeGlue:
    def __init__(self):
        self.jobs, self.runs = {}, []

    def get_job(self, JobName):
        from botocore.exceptions import ClientError
        if JobName not in self.jobs:
            raise ClientError({"Error": {"Code": "EntityNotFoundException", "Message": "x"}}, "GetJob")
        return {"Job": self.jobs[JobName]}

    def create_job(self, **kw):
        self.jobs[kw["Name"]] = kw

    def start_job_run(self, **kw):
        self.runs.append(kw)
        return {"JobRunId": f"jr_{len(self.runs)}"}


@unittest.skipUnless(HAVE_SPARK, "pyspark no disponible")
class TestLocalRehearsal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["PYSPARK_PYTHON"] = os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
        cls.spark = (SparkSession.builder.master("local[2]").appName("cg3-ensayo").config("spark.ui.enabled", "false")
                     .config("spark.sql.shuffle.partitions", "2").config("spark.driver.host", "127.0.0.1").getOrCreate())
        cls.spark.sparkContext.setLogLevel("ERROR")

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()

    def test_full_flow_matches_expected(self):
        from cg3job.plan import parse_plan
        from cg3job.runner import run_plan
        from cg3job.storage import Storage
        from cg3planner.planner import run_cycle
        from cg3planner.store import LocalStore

        root = Path(tempfile.mkdtemp())
        try:
            gen = Path(tempfile.mkdtemp())
            manifest = gen_data.generate(gen, tables=4, days=1, n_rows=200, files=3)
            # "subir" datos y configs a los buckets locales
            shutil.copytree(gen / "data", root / IN)
            for c in (gen / "configs").glob("*.yaml"):
                dst = root / ART / "cg3/config/ingestas" / c.stem / "config.yaml"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(c, dst)

            store, glue = LocalStore(str(root)), FakeGlue()
            now = datetime.now(timezone.utc)
            summary = run_cycle(env="dev", project="acme-lake", store=store, glue=glue, role_arn="arn:aws:iam::1:role/r",
                                alerts_topic_arn="arn:aws:sns:us-east-1:1:cg3-alerts-dev", now=now)
            self.assertEqual(summary["config_errors"], [])
            self.assertEqual(summary["blocked"], [])
            # 3 centros normales (un lote cada uno) + centro d: 1 dedicada + 1 lote con el resto
            self.assertEqual(len(glue.jobs), 4)
            modes = sorted(r["mode"] for r in summary["runs"])
            self.assertEqual(modes.count("dedicada"), 1)
            self.assertEqual(len(summary["runs"]), 3 + 2)
            self.assertNotIn("smoke_sin_marcador", json.dumps(summary["runs"]))      # sin _SUCCESS no se lanza

            alerts = []
            st = Storage(str(root))
            for run in glue.runs:
                key = run["Arguments"]["--plan_uri"].split(f"s3://{LOGS}/")[1]
                plan = parse_plan(store.get_text(LOGS, key))
                res = run_plan(self.spark, plan, st, publish=lambda **kw: alerts.append(json.loads(kw["Message"])))
                self.assertNotIn("report_error", res)
                self.assertEqual(res["alert_errors"], [])

            df = self.spark.read.parquet(f"file://{root}/{LOGS}/cg3/metrics/run_tables")
            rows = [{k: (None if v is None else str(v)) for k, v in r.asDict().items()} for r in df.collect()]
            self.assertEqual(verify.compare(manifest, rows), [])

            by = {(a["tabla"], a["tipo"]): a for a in alerts}
            self.assertEqual(by[("smoke_quality_warn", "quality_rule")]["severidad"], "WARN")
            self.assertEqual(by[("smoke_quality_fail", "quality_rule")]["severidad"], "ERROR")
            self.assertEqual(by[("smoke_bad_header", "item_failed")]["severidad"], "ERROR")
            self.assertFalse([a for a in alerts if a["tabla"].startswith("smoke_t")])     # las normales no alertan
            # las dos fallidas no publican en landing; la dedicada y las normales sí
            self.assertFalse((root / "acme-lake-landing-dev" / "smoke_quality_fail").exists())
            self.assertTrue((root / "acme-lake-landing-dev/smoke_dedicated/periodo=2025-06-01/_CG3_SUCCESS").exists())
            # segundo ciclo: lo exitoso no se relanza (huella igual); lo fallido espera su backoff
            s2 = run_cycle(env="dev", project="acme-lake", store=store, glue=FakeGlue(), role_arn="arn", now=now)
            self.assertEqual(s2["runs"], [])
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
