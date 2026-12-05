"""Ensayo local de punta a punta (sin AWS): trigger -> plan v1 -> job de Spark -> estado -> trigger, por los DOS caminos.

Camino 1: landing (marcador `_CG3_SUCCESS` de la ingesta) -> analytics. Camino 2: staging (marcador `_SUCCESS` de la curación) -> analytics.
El trigger y el job comparten solo S3 (aquí, un directorio): el plan es el único contrato entre ellos.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from cg3.buckets import Names
from cg3anon import keys as K
from cg3anon import ref, state
from cg3anon.plan import parse_plan
from cg3anon.runner import run_plan
from cg3anon.storage import Storage, split_uri
from cg3anon.store import LocalStore
from cg3anon.trigger import run_cycle
from tests.common import example_config
from tests.test_trigger import FakeGlue, ROLE, TOPIC

try:
    from pyspark.sql import SparkSession
    HAVE_SPARK = True
except Exception:  # pragma: no cover
    HAVE_SPARK = False

N = Names("acme-lake", "dev")
ART, STG, LAND, LOGS, ANA = (N.bucket(r) for r in ("artifacts", "staging", "landing", "logs_qa", "analytics"))
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
_spark = None


def setUpModule():
    global _spark
    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    if HAVE_SPARK:
        _spark = (SparkSession.builder.master("local[2]").appName("cg3-anon-rehearsal").config("spark.ui.enabled", "false")
                  .config("spark.sql.shuffle.partitions", "2").config("spark.driver.host", "127.0.0.1").getOrCreate())
        _spark.sparkContext.setLogLevel("ERROR")


def tearDownModule():
    if _spark:
        _spark.stop()


def landing_config() -> dict:
    c = example_config()
    c.update(nombre="ventas_anon", descripcion="camino 1")
    c["source"] = {"layer": "landing", "prefix": "ventas_diarias", "partitions": ["periodo"]}          # marcador por defecto: _CG3_SUCCESS
    c["target"] = {"prefix": "ventas_anon", "catalog": {"table": "ventas_anon"}}
    c["columns"] = [{"name": "cliente", "action": "hash", "domain": "persona_id", "normalizer": "alnum_upper", "classification": "pii"},
                    {"name": "monto", "action": "keep"}]
    return c


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class RehearsalTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cg3reh-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store, self.storage, self.glue = LocalStore(self.root), Storage(self.root), FakeGlue()
        self.master = K.MasterKeys({1: K.parse_version_secret(K.new_version_secret(1))[1]})
        for c in (example_config(), landing_config()):
            self.store.put_text(ART, f"cg3/config/anonimizaciones/{c['nombre']}/config.yaml", yaml.safe_dump(c, sort_keys=False))

    def write(self, bucket, prefix, rows, schema, marker):
        _spark.createDataFrame(rows, schema).write.mode("overwrite").parquet(self.storage.uri(bucket, prefix))
        self.store.put_text(bucket, f"{prefix}/{marker}", "")

    def trigger(self, **kw):
        return run_cycle(project="acme-lake", env="dev", store=self.store, glue=self.glue, role_arn=ROLE, alerts_topic_arn=TOPIC,
                         enabled_layers=("landing", "staging"), now=kw.pop("now", NOW), **kw)

    def execute(self, run) -> dict:
        """Lo que haría Glue: leer el plan del URI que recibió y ejecutar el job con ese plan."""
        uri = next(r for r in self.glue.runs if r["Arguments"]["--run_id"] == run["run_id"])["Arguments"]["--plan_uri"]
        bucket, key = split_uri(uri)
        plan = parse_plan(self.storage.get_text(bucket, key))
        return run_plan(_spark, plan, self.storage, self.master)

    def out(self, prefix):
        return _spark.read.parquet(self.storage.uri(ANA, prefix))

    def sources(self):
        self.write(STG, "clientes_360/periodo=2025-06-01",
                   [("12.345.678-k", "Ana@x.co", "987 654 321", "vip", "Calle 1", 10.5, "x")],
                   "documento string, email string, telefono string, segmento string, direccion string, monto_total double, extra string",
                   "_SUCCESS")
        self.write(LAND, "ventas_diarias/periodo=2025-06-01", [("a-1", 100.0), ("A1", 7.0)], "cliente string, monto double", "_CG3_SUCCESS")

    def test_both_paths_end_to_end_and_idempotent(self):
        self.sources()
        s = self.trigger()
        self.assertEqual((len(s["runs"]), len(s["runs"][0]["particiones"])), (1, 2), s)                  # un job, dos capas distintas
        res = self.execute(s["runs"][0])
        self.assertEqual((res["estado"], res["items_ok"]), ("SUCCEEDED", 2), res["items"])
        # camino 2 (staging)
        c2 = self.out("clientes_360/periodo=2025-06-01").first()
        self.assertEqual(c2.documento, ref.token(self.master.subkey(1, "persona_id", table="clientes_360"), "12345678K", "alnum_upper"))
        self.assertEqual((c2.segmento, c2.monto_total), ("***", 10.5))
        self.assertNotIn("direccion", self.out("clientes_360/periodo=2025-06-01").columns)
        # camino 1 (landing): dos formas del mismo cliente -> un solo token
        toks = {r.cliente for r in self.out("ventas_anon/periodo=2025-06-01").collect()}
        self.assertEqual(toks, {ref.token(self.master.subkey(1, "persona_id", table="ventas_anon"), "A1", "alnum_upper")})
        for p in ("clientes_360", "ventas_anon"):
            self.assertTrue(self.store.get_text(ANA, f"{p}/periodo=2025-06-01/_CG3_SUCCESS"))
        # el job liberó los locks y dejó el estado; el siguiente ciclo del trigger no tiene nada que hacer
        for n in ("clientes_360", "ventas_anon"):
            self.assertIsNone(self.store.get_text(LOGS, state.lock_key(n, "periodo=2025-06-01")))
        again = self.trigger(now=NOW + timedelta(hours=1))
        self.assertEqual(again["runs"], [])
        self.assertEqual({k: v["omitidas"] for k, v in again["anonimizaciones"].items()},
                         {"clientes_360": {"sin_cambios": 1}, "ventas_anon": {"sin_cambios": 1}})
        # la curación reprocesa staging (reescribe el marcador): solo esa anonimización se repite
        self.store.put_text(STG, "clientes_360/periodo=2025-06-01/_SUCCESS", "v2")
        third = self.trigger(now=NOW + timedelta(hours=2))
        self.assertEqual([p for r in third["runs"] for p in r["particiones"]], [("clientes_360", "periodo=2025-06-01")])

    def test_a_failed_job_leaves_the_partition_for_a_backoff_retry(self):
        self.sources()
        # la curación entrega la partición SIN la columna `telefono`, que tiene una regla: el job no puede garantizarla y falla
        self.write(STG, "clientes_360/periodo=2025-06-01", [("a", "b", "d", 1.0)],
                   "documento string, email string, segmento string, monto_total double", "_SUCCESS")
        s = self.trigger(only="clientes_360")
        res = self.execute(s["runs"][0])
        self.assertEqual(res["estado"], "FAILED")
        self.assertIsNone(self.store.get_text(LOGS, state.lock_key("clientes_360", "periodo=2025-06-01")))   # el job liberó el lock
        self.assertFalse(Path(self.root, ANA, "clientes_360").exists())                                          # nada publicado
        later = self.trigger(only="clientes_360", now=NOW + timedelta(minutes=5))
        self.assertEqual(later["anonimizaciones"]["clientes_360"]["omitidas"], {"espera_reintento": 1})
        fixed = self.trigger(only="clientes_360", now=NOW + timedelta(hours=1))
        self.assertEqual(len(fixed["runs"]), 1)                                                                  # pasado el backoff reintenta

    def test_key_material_is_in_no_file_of_the_whole_rehearsal(self):
        self.sources()
        self.execute(self.trigger()["runs"][0])
        needles = []
        for d, t in (("persona_id", "clientes_360"), ("persona_id", "ventas_anon"), ("email", "clientes_360"), ("telefono", "clientes_360")):
            k = self.master.subkey(1, d, table=t)
            ipad, opad = K.hmac_pads(k)
            needles += [k, ipad, opad, k.hex().encode(), ipad.hex().encode(), opad.hex().encode()]
        needles += [self.master._keys[1], self.master._keys[1].hex().encode()]
        for p in Path(self.root).rglob("*"):
            if p.is_file():
                data = p.read_bytes()
                for n in needles:
                    self.assertNotIn(n, data, p.relative_to(self.root).as_posix())
        plan = next(p for p in Path(self.root, LOGS, "cg3/anon/batches").rglob("plan.json"))
        self.assertEqual(set(json.loads(plan.read_text())["secret"]), {"name"})


if __name__ == "__main__":
    unittest.main()
