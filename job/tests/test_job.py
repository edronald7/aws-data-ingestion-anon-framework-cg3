import gzip
import json
import os
import sys
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from cg3job.plan import (PlanError, filename_date_format, is_direct_write, output_prefix, parse_plan,
                         partition_dir, source_kind)

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "ventas_diarias.yaml"
IN, LZ, LOGS = "acme-lake-input-dev", "acme-lake-landing-dev", "acme-lake-logs-qa-dev"

HEADER = "id_venta|cod_cliente|monto|fecha_venta|canal\n"
F1 = "1|C1|10.50|2025-05-31|web\n2|C2|20.00|2025-05-31|tienda\n3|NULL|5.25|2025-05-30|web\n"
F2 = "4|C4|abc|2025-05-31|web\n|C5|1.00|2025-05-31|web\n6|C6|2.00|2025-05-31\n7|C7|3.00|2025-05-31|web\n"


def load_cfg(**over):
    cfg = yaml.safe_load(EXAMPLE.read_text().replace("${env}", "dev"))
    cfg.update(over)
    return cfg


def item_dict(root, cfg, files, key="20250531", values=None, tabla=None):
    return {"tabla": tabla or cfg["tabla"], "partition_key": key, "values": values if values is not None else {"periodo": "2025-05-31"},
            "files": [{"key": k, "size": 1, "etag": "e"} for k in files], "fingerprint": "sha256:x",
            "source_bucket": IN, "target_bucket": LZ, "config": cfg}


def plan_text(items, threads=2, run_id="jr_test", **extra):
    return json.dumps({"version": 1, "run_id": run_id, "env": "dev", "job_name": "cg3_ingest_test", "tags": {"a": "b"},
                       "threads": threads, "logs_bucket": LOGS, "tables": items,
                       "buckets": {"input": IN, "landing": LZ, "logs_qa": LOGS}, **extra})


def put_gz(root, bucket, key, text):
    p = Path(root) / bucket / key
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(text.encode()))


def put_txt(root, bucket, key, text):
    p = Path(root) / bucket / key
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


class TestPlanPure(unittest.TestCase):
    def test_parse_errors(self):
        with self.assertRaises(PlanError):
            parse_plan(json.dumps({"version": 2}))
        cfg = load_cfg()
        with self.assertRaises(PlanError):
            parse_plan(plan_text([item_dict(".", cfg, ["a.csv"], key="bad key!")]))
        with self.assertRaises(PlanError):
            parse_plan(plan_text([item_dict(".", cfg, ["a.csv"]), item_dict(".", cfg, ["b.csv"])]))
        with self.assertRaises(PlanError):
            parse_plan(plan_text([item_dict(".", cfg, [])]))

    def test_rejects_untrusted_config_decisions(self):
        """Una config no puede elegir buckets, salir de su prefijo ni pisar el destino de otra tabla."""
        def plan(mutate_item=None, mutate_cfg=None, extra_items=(), **top):
            cfg = load_cfg()
            if mutate_cfg:
                mutate_cfg(cfg)
            it = item_dict(".", cfg, ["ventas_diarias/20250531/a.csv.gz"])
            if mutate_item:
                mutate_item(it)
            return plan_text([it, *extra_items], **top)

        parse_plan(plan())                                                              # el caso sano valida
        cases = {
            "bucket destino ajeno": plan(lambda it: it.update(target_bucket=LOGS)),
            "bucket origen ajeno": plan(lambda it: it.update(source_bucket=LOGS)),
            "logs_bucket distinto": plan(logs_bucket="otro"),
            "tabla con ..": plan(lambda it: it.update(tabla="../x")),
            "tabla mayúscula": plan(lambda it: it.update(tabla="Ventas")),
            "prefijo ..": plan(mutate_cfg=lambda c: c["target"].update(prefix="a/../b")),
            "prefijo vacío": plan(mutate_cfg=lambda c: c["target"].update(prefix="")),
            "prefijo raíz": plan(mutate_cfg=lambda c: c["target"].update(prefix="/")),
            "prefijo cg3": plan(mutate_cfg=lambda c: c["target"].update(prefix="cg3/state")),
            "prefijo con espacios": plan(mutate_cfg=lambda c: c["target"].update(prefix="a b")),
            "origen ..": plan(mutate_cfg=lambda c: c["source"].update(prefix="../x")),
            "archivo fuera del prefijo": plan(lambda it: it.update(files=[{"key": "otra_tabla/20250531/a.csv.gz", "size": 1, "etag": "e"}])),
            "archivo con ..": plan(lambda it: it.update(files=[{"key": "ventas_diarias/../secreto/a.csv.gz", "size": 1, "etag": "e"}])),
            "config de otra tabla": plan(lambda it: it["config"].update(tabla="otra")),
        }
        for name, text in cases.items():
            with self.assertRaises(PlanError, msg=name):
                parse_plan(text)
        other = load_cfg(tabla="otra")
        other["target"]["prefix"] = "ventas_diarias/sub"                                 # anidado dentro del destino de la primera
        with self.assertRaises(PlanError):
            parse_plan(plan(extra_items=[item_dict(".", other, ["ventas_diarias/20250531/b.csv.gz"], key="k2", tabla="otra")]))
        with self.assertRaises(PlanError):                                              # plan sin buckets (versión anterior)
            parse_plan(json.dumps({**json.loads(plan()), "buckets": None}))

    def test_partition_helpers(self):
        cfg = load_cfg()
        self.assertEqual(partition_dir(cfg, {"periodo": "2025-05-31"}), "periodo=2025-05-31")
        self.assertEqual(output_prefix(cfg, {"periodo": "2025-05-31"}), "ventas_diarias/periodo=2025-05-31")
        self.assertTrue(is_direct_write(cfg))
        with self.assertRaises(PlanError):
            partition_dir(cfg, {})

    def test_filename_date_format(self):
        self.assertEqual(filename_date_format("20250531"), "yyyyMMdd")
        self.assertEqual(filename_date_format("2025-05-31"), "yyyy-MM-dd")
        with self.assertRaises(PlanError):
            filename_date_format("31/05/2025")

    def test_source_kind(self):
        self.assertEqual(source_kind("a/b.csv.gz"), "text")
        self.assertEqual(source_kind("a/b.TXT"), "text")
        self.assertEqual(source_kind("a/b.parquet"), "parquet")
        with self.assertRaises(PlanError):
            source_kind("a/b.csv.zip")


try:
    from pyspark.sql import SparkSession
    from cg3job.runner import run_plan
    from cg3job.storage import Storage
    HAVE_SPARK = True
except Exception:  # pragma: no cover
    HAVE_SPARK = False

_spark = None


def setUpModule():
    global _spark
    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    if HAVE_SPARK:
        _spark = (SparkSession.builder.master("local[2]").appName("cg3-test").config("spark.ui.enabled", "false")
                  .config("spark.sql.shuffle.partitions", "2").config("spark.driver.host", "127.0.0.1").getOrCreate())
        _spark.sparkContext.setLogLevel("ERROR")


def tearDownModule():
    if _spark:
        _spark.stop()


@unittest.skipUnless(HAVE_SPARK, "pyspark no disponible")
class TestSpark(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.st = Storage(self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_items(self, items, threads=2, run_id="jr_test", publish=None, **extra):
        plan = parse_plan(plan_text(items, threads, run_id, **extra))
        return run_plan(_spark, plan, self.st, publish=publish)

    def metrics_df(self, name):
        return _spark.read.parquet(f"file://{self.root}/{LOGS}/cg3/metrics/{name}")

    def read_landing(self, prefix):
        return _spark.read.parquet(f"file://{self.root}/{LZ}/{prefix}")

    def test_multifile_partition_with_rejects(self):
        cfg = load_cfg()
        put_gz(self.root, IN, "ventas_diarias/20250531/part-0001.csv.gz", HEADER + F1)
        put_txt(self.root, IN, "ventas_diarias/20250531/part-0002.csv", HEADER + F2)
        # lock previo (lo crea el Planner): debe borrarse al terminar
        put_txt(self.root, LOGS, "cg3/locks/ventas_diarias/20250531.lock", "x")
        s = self.run_items([item_dict(self.root, cfg, ["ventas_diarias/20250531/part-0001.csv.gz",
                                                       "ventas_diarias/20250531/part-0002.csv"])])
        it = s["items"][0]
        self.assertEqual(s["estado"], "SUCCEEDED", it)
        self.assertEqual((it["rows_in"], it["rows_out"], it["rows_rejected"]), (7, 4, 3))

        df = self.read_landing("ventas_diarias/periodo=2025-05-31")
        self.assertEqual(sorted(r.id_venta for r in df.collect()), [1, 2, 3, 7])
        self.assertNotIn("periodo", df.columns)           # la partición no va dentro del archivo
        self.assertIn("cg_ingest_date", df.columns)
        dtypes = dict(df.dtypes)
        self.assertEqual(dtypes["monto"], "decimal(18,2)")
        self.assertEqual(dtypes["fecha_venta"], "date")
        self.assertIsNone([r for r in df.collect() if r.id_venta == 3][0].cod_cliente)  # 'NULL' -> null

        self.assertTrue(self.st.exists(LZ, "ventas_diarias/periodo=2025-05-31/_CG3_SUCCESS"))
        manifest = json.loads(self.st.get_text(LOGS, "cg3/state/ventas_diarias/20250531.json"))
        self.assertEqual(manifest["rows_out"], 4)
        self.assertEqual(manifest["fingerprint"], "sha256:x")
        self.assertFalse(self.st.exists(LOGS, "cg3/locks/ventas_diarias/20250531.lock"))
        self.assertTrue(self.st.exists(LOGS, "cg3/batches/jr_test/result.json"))

        rej = _spark.read.parquet(f"file://{self.root}/{LOGS}/cg3/rejected/ventas_diarias/20250531/jr_test")
        errs = sorted(e for r in rej.collect() for e in r.errores)
        self.assertEqual(errs, ["fila:malformada", "id_venta:nulo", "monto:tipo_decimal(18,2)"])

    def test_reprocess_overwrites_partition(self):
        cfg = load_cfg()
        key = "ventas_diarias/20250531/a.csv.gz"
        put_gz(self.root, IN, key, HEADER + F1)
        self.run_items([item_dict(self.root, cfg, [key])])
        put_gz(self.root, IN, key, HEADER + "9|C9|1.00|2025-05-31|web\n")
        s = self.run_items([item_dict(self.root, cfg, [key])])
        self.assertEqual(s["estado"], "SUCCEEDED")
        self.assertEqual([r.id_venta for r in self.read_landing("ventas_diarias/periodo=2025-05-31").collect()], [9])

    def test_batch_partial_failure_isolated(self):
        cfg_ok = load_cfg()
        cfg_bad = load_cfg(tabla="otra")
        cfg_bad["target"]["prefix"] = "otra/"
        cfg_bad["source"]["prefix"] = "otra/"
        put_gz(self.root, IN, "ventas_diarias/20250531/a.csv.gz", HEADER + F1)
        put_gz(self.root, IN, "otra/20250531/a.csv.gz", "id_venta|otro\n1|x\n")   # falta cabecera esperada
        s = self.run_items([item_dict(self.root, cfg_ok, ["ventas_diarias/20250531/a.csv.gz"]),
                            item_dict(self.root, cfg_bad, ["otra/20250531/a.csv.gz"], tabla="otra")])
        by = {i["tabla"]: i for i in s["items"]}
        self.assertEqual(s["estado"], "PARTIAL")
        self.assertEqual(by["ventas_diarias"]["estado"], "SUCCEEDED")
        self.assertEqual(by["otra"]["estado"], "FAILED")
        self.assertIn("faltan columnas", by["otra"]["error"])
        self.assertFalse(self.st.exists(LOGS, "cg3/state/otra/20250531.json"))

    def test_partition_from_filename_dynamic_overwrite(self):
        cfg = load_cfg()
        cfg["partitions"] = [{"name": "periodo", "type": "date", "from": "filename", "pattern": "[0-9]{8}"}]
        self.assertFalse(is_direct_write(cfg))
        h = "id_venta|cod_cliente|monto|fecha_venta|canal\n"
        put_gz(self.root, IN, "ventas_diarias/lote1/v_20250530.csv.gz", h + "1|C1|1.00|2025-05-30|web\n")
        put_gz(self.root, IN, "ventas_diarias/lote1/v_20250531.csv.gz", h + "2|C2|2.00|2025-05-31|web\n")
        it = item_dict(self.root, cfg, ["ventas_diarias/lote1/v_20250530.csv.gz", "ventas_diarias/lote1/v_20250531.csv.gz"],
                       key="lote1", values={})
        s = self.run_items([it])
        self.assertEqual(s["estado"], "SUCCEEDED", s["items"][0])
        self.assertEqual(len(s["items"][0]["output_prefixes"]), 2)
        self.assertTrue(self.st.exists(LZ, "ventas_diarias/periodo=2025-05-30/_CG3_SUCCESS"))
        # partición previa ajena al lote no se toca
        put_txt(self.root, LZ, "ventas_diarias/periodo=2025-01-01/keep.txt", "k")
        put_gz(self.root, IN, "ventas_diarias/lote2/v_20250531.csv.gz", h + "3|C3|3.00|2025-05-31|web\n")
        self.run_items([item_dict(self.root, cfg, ["ventas_diarias/lote2/v_20250531.csv.gz"], key="lote2", values={})])
        self.assertTrue((Path(self.root) / LZ / "ventas_diarias/periodo=2025-01-01/keep.txt").exists())
        self.assertEqual([r.id_venta for r in self.read_landing("ventas_diarias/periodo=2025-05-31").collect()], [3])
        self.assertEqual([r.id_venta for r in self.read_landing("ventas_diarias/periodo=2025-05-30").collect()], [1])

    def test_parquet_source(self):
        cfg = load_cfg(format={})
        cfg["source"]["formats"] = ["parquet"]
        src = f"file://{self.root}/{IN}/ventas_diarias/20250531/p.parquet"
        _spark.createDataFrame([(1, "C1", "10.50", "2025-05-31", "web")],
                               ["id_venta", "cod_cliente", "monto", "fecha_venta", "canal"]
                               ).selectExpr("id_venta", "cod_cliente", "cast(monto as decimal(18,2)) monto",
                                            "cast(fecha_venta as date) fecha_venta", "canal").coalesce(1).write.parquet(src)
        # Spark genera un directorio; usar su archivo part
        part = next((Path(self.root) / IN / "ventas_diarias/20250531/p.parquet").glob("part-*.parquet"))
        rel = str(part.relative_to(Path(self.root) / IN))
        s = self.run_items([item_dict(self.root, cfg, [rel])])
        self.assertEqual(s["estado"], "SUCCEEDED", s["items"][0])
        self.assertEqual(s["items"][0].get("rows_out"), 1, s["items"][0])

    def test_unsupported_zip_and_skip_rows(self):
        cfg = load_cfg()
        put_gz(self.root, IN, "ventas_diarias/20250531/a.csv.gz", HEADER + F1)
        s = self.run_items([item_dict(self.root, cfg, ["ventas_diarias/20250531/a.csv.zip"])])
        self.assertIn(".zip", s["items"][0]["error"])
        cfg["format"]["skip_rows"] = 2
        s = self.run_items([item_dict(self.root, cfg, ["ventas_diarias/20250531/a.csv.gz"])])
        self.assertIn("skip_rows", s["items"][0]["error"])

    # ------------------------------------------------------------ fase 4: métricas, calidad, alertas
    def test_metrics_quality_run_tables_and_alerts(self):
        cfg = load_cfg()
        put_gz(self.root, IN, "ventas_diarias/20250531/part-0001.csv.gz", HEADER + F1)
        put_txt(self.root, IN, "ventas_diarias/20250531/part-0002.csv", HEADER + F2 + "8|  |7.00|2025-05-31|web\n")
        sent = []
        files = ["ventas_diarias/20250531/part-0001.csv.gz", "ventas_diarias/20250531/part-0002.csv"]
        s = self.run_items([item_dict(self.root, cfg, files)], publish=lambda **kw: sent.append(kw),
                           alerts_topic_arn="arn:aws:sns:us-east-1:1:cg3-alerts-dev", worker_type="G.1X", workers=10)
        self.assertEqual(s["estado"], "SUCCEEDED", s["items"][0])
        self.assertEqual(s["alert_errors"], [])
        self.assertNotIn("report_error", s)
        self.assertNotIn("metrics_rows", s["items"][0])                       # no se vuelcan al result.json

        m = {r.columna: r for r in self.metrics_df("ingesta_metrics").collect()}
        self.assertEqual(set(m), {"id_venta", "cod_cliente", "monto", "fecha_venta", "canal"})
        self.assertEqual(m["id_venta"].total_rows, 5)                         # 4 válidas + la fila 8
        self.assertEqual((m["id_venta"].min_val, m["id_venta"].max_val), ("1", "8"))
        self.assertEqual(m["cod_cliente"].null_count, 1)                      # 'NULL' de la fila 3
        self.assertAlmostEqual(m["cod_cliente"].null_pct, 20.0)
        self.assertEqual(m["cod_cliente"].empty_count, 1)                     # '  ' sigue siendo texto vacío
        self.assertEqual((m["cod_cliente"].min_len, m["cod_cliente"].max_len), (2, 2))
        self.assertAlmostEqual(m["monto"].mean, (10.5 + 20 + 5.25 + 3 + 7) / 5)
        self.assertEqual((m["monto"].min_val, m["monto"].max_val), ("3.00", "20.00"))
        self.assertIsNotNone(m["monto"].p95)
        self.assertEqual(m["fecha_venta"].max_val, "2025-05-31")
        self.assertEqual(m["fecha_venta"].future_count, 0)

        q = {r.rule: r for r in self.metrics_df("quality_results").collect()}
        self.assertEqual(q["row_count"].status, "VIOLATION")                  # min 1000 vs 5 filas
        self.assertEqual(q["row_count"].severity, "WARN")
        self.assertEqual(q["unique"].status, "OK")
        self.assertEqual(q["row_count_delta"].status, "SKIPPED")

        rt = self.metrics_df("run_tables").collect()[0]
        self.assertEqual((rt.estado, rt.rows_in, rt.rows_out, rt.rows_rejected), ("SUCCEEDED", 8, 5, 3))
        self.assertEqual(rt.quality_status, "VIOLATION")
        self.assertEqual(rt.tags["a"], "b")
        self.assertEqual(rt.cost_share_pct, 100.0)
        run = self.metrics_df("runs").collect()[0]
        self.assertEqual((run.tables_total, run.tables_ok, run.estado, run.workers_max), (1, 1, "SUCCEEDED", 10))
        self.assertAlmostEqual(rt.dpu_seconds_prorrata, run.dpu_seconds, places=1)

        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["TopicArn"], "arn:aws:sns:us-east-1:1:cg3-alerts-dev")
        body = json.loads(sent[0]["Message"])
        self.assertEqual((body["severidad"], body["tipo"], body["tabla"]), ("WARN", "quality_rule", "ventas_diarias"))
        self.assertEqual(body["violaciones"][0]["rule"], "row_count")
        self.assertEqual(sent[0]["MessageAttributes"]["severidad"]["StringValue"], "WARN")

    def test_on_violation_fail_blocks_publication(self):
        cfg = load_cfg()
        cfg["quality"]["on_violation"] = "fail"
        put_gz(self.root, IN, "ventas_diarias/20250531/a.csv.gz", HEADER + F1 + F2)
        sent = []
        s = self.run_items([item_dict(self.root, cfg, ["ventas_diarias/20250531/a.csv.gz"])],
                           publish=lambda **kw: sent.append(kw), alerts_topic_arn="arn:x")
        it = s["items"][0]
        self.assertEqual((s["estado"], it["estado"]), ("FAILED", "FAILED"))
        self.assertTrue(it["quality_blocked"])
        self.assertIn("row_count", it["error"])
        self.assertFalse((Path(self.root) / LZ / "ventas_diarias/periodo=2025-05-31").exists())   # no se publicó
        self.assertFalse(self.st.exists(LOGS, "cg3/state/ventas_diarias/20250531.json"))
        self.assertTrue((Path(self.root) / LOGS / "cg3/rejected/ventas_diarias/20250531/jr_test").exists())
        body = json.loads(sent[0]["Message"])
        self.assertEqual((body["severidad"], body["tipo"]), ("ERROR", "quality_rule"))
        rt = self.metrics_df("run_tables").collect()[0]
        self.assertEqual(rt.estado, "FAILED")

    def test_row_count_delta_uses_history(self):
        cfg = load_cfg()
        cfg["quality"]["rules"] = [{"type": "row_count_delta", "max_pct": 40, "window": 7}]
        for i, day in enumerate(["20250601", "20250602", "20250603"]):
            rows = "".join(f"{n}|C|1.00|2025-06-0{i + 1}|web\n" for n in range(1, 101))
            put_gz(self.root, IN, f"ventas_diarias/{day}/a.csv.gz", HEADER + rows)
            s = self.run_items([item_dict(self.root, cfg, [f"ventas_diarias/{day}/a.csv.gz"], key=day,
                                          values={"periodo": f"2025-06-0{i + 1}"})], run_id=f"jr_h{i}")
            self.assertEqual(s["estado"], "SUCCEEDED")
        rows = "".join(f"{n}|C|1.00|2025-06-04|web\n" for n in range(1, 11))          # 10 vs media 100
        put_gz(self.root, IN, "ventas_diarias/20250604/a.csv.gz", HEADER + rows)
        sent = []
        s = self.run_items([item_dict(self.root, cfg, ["ventas_diarias/20250604/a.csv.gz"], key="20250604",
                                      values={"periodo": "2025-06-04"})], run_id="jr_h3",
                           publish=lambda **kw: sent.append(kw), alerts_topic_arn="arn:x")
        self.assertEqual(s["estado"], "SUCCEEDED")                                       # warn: se publica igual
        v = s["items"][0]["violations"][0]
        self.assertEqual(v["rule"], "row_count_delta")
        self.assertAlmostEqual(v["value"], 90.0)
        self.assertEqual(len(sent), 1)

    def test_profile_modes(self):
        put_gz(self.root, IN, "ventas_diarias/20250531/a.csv.gz", HEADER + F1)
        files = ["ventas_diarias/20250531/a.csv.gz"]
        cfg = load_cfg()
        cfg["quality"] = {"profile": "basic", "profile_columns": ["id_venta", "monto"], "rules": []}
        self.run_items([item_dict(self.root, cfg, files)], run_id="jr_b")
        rows = self.metrics_df("ingesta_metrics").collect()
        self.assertEqual({r.columna for r in rows}, {"id_venta", "monto"})
        self.assertTrue(all(r.p95 is None and r.approx_distinct is None for r in rows))   # basic: sin percentiles ni distinct
        self.assertIsNotNone([r for r in rows if r.columna == "monto"][0].min_val)
        cfg["quality"] = {"profile": "off", "rules": []}
        shutil.rmtree(Path(self.root) / LOGS / "cg3/metrics")
        s = self.run_items([item_dict(self.root, cfg, files)], run_id="jr_c")
        self.assertEqual(s["estado"], "SUCCEEDED")
        self.assertFalse((Path(self.root) / LOGS / "cg3/metrics/ingesta_metrics").exists())
        self.assertTrue((Path(self.root) / LOGS / "cg3/metrics/runs").exists())

    def test_failure_alert_flags_and_sns_errors(self):
        cfg = load_cfg(tabla="otra")
        cfg["target"]["prefix"] = "otra/"
        cfg["source"]["prefix"] = "otra/"
        put_gz(self.root, IN, "otra/20250531/a.csv.gz", "id_venta|otro\n1|x\n")
        sent = []
        s = self.run_items([item_dict(self.root, cfg, ["otra/20250531/a.csv.gz"], tabla="otra")],
                           publish=lambda **kw: sent.append(kw), alerts_topic_arn="arn:x")
        self.assertEqual(json.loads(sent[0]["Message"])["tipo"], "item_failed")
        self.assertEqual(json.loads(sent[0]["Message"])["severidad"], "ERROR")
        cfg["alerts"]["on_failure"] = False
        sent.clear()
        self.run_items([item_dict(self.root, cfg, ["otra/20250531/a.csv.gz"], tabla="otra")],
                       publish=lambda **kw: sent.append(kw), alerts_topic_arn="arn:x", run_id="jr_2")
        self.assertEqual(sent, [])
        cfg["alerts"]["on_failure"] = True

        def boom(**kw):
            raise RuntimeError("sns caído")
        s = self.run_items([item_dict(self.root, cfg, ["otra/20250531/a.csv.gz"], tabla="otra")],
                           publish=boom, alerts_topic_arn="arn:x", run_id="jr_3")
        self.assertEqual(s["estado"], "FAILED")                                          # el fallo de SNS no altera el resultado
        self.assertIn("sns caído", s["alert_errors"][0])

    def test_schema_drift_evolve_alerts(self):
        cfg = load_cfg(schema_drift="evolve")
        cfg["quality"]["rules"] = []
        put_gz(self.root, IN, "ventas_diarias/20250531/a.csv.gz", "id_venta|cod_cliente|monto|fecha_venta|canal|nuevo\n1|C|1.0|2025-05-31|web|z\n")
        sent = []
        s = self.run_items([item_dict(self.root, cfg, ["ventas_diarias/20250531/a.csv.gz"])],
                           publish=lambda **kw: sent.append(kw), alerts_topic_arn="arn:x")
        self.assertEqual(s["estado"], "SUCCEEDED", s["items"][0])
        self.assertEqual(json.loads(sent[0]["Message"])["tipo"], "schema_drift")
        self.assertIn("nuevo", self.read_landing("ventas_diarias/periodo=2025-05-31").columns)

    def test_metrics_ddl_matches_job_schemas(self):
        import re
        from cg3job import reporting as R
        sql = (ROOT / "infra" / "metrics_tables.sql").read_text()
        for name, schema in (("ingesta_metrics", R.METRICS_SCHEMA), ("quality_results", R.QUALITY_SCHEMA),
                             ("run_tables", R.RUN_TABLES_SCHEMA), ("runs", R.RUNS_SCHEMA)):
            block = sql.split(f"{{metrics_db}}.{name} (")[1].split(")\nPARTITIONED")[0]
            cols = re.findall(r"`?(\w+)`? (?:string|bigint|int|double|timestamp|map<string,string>)", block)
            expected = [f.name for f in schema.fields if f.name != "fecha"]      # fecha es la columna de partición
            self.assertEqual(sorted(cols), sorted(expected), name)

    def test_finish_does_not_exit_on_success(self):
        """Regresión real (AWS): sys.exit(0) hace que Glue marque el job como FAILED con 'SystemExit: 0'."""
        from cg3_ingest import finish
        self.assertIsNone(finish(0))                      # no lanza SystemExit ni nada
        with self.assertRaises(RuntimeError) as cm:
            finish(1)
        self.assertIn("result.json", str(cm.exception))
        self.assertNotIsInstance(cm.exception, SystemExit)

    def test_main_exit_code(self):
        from cg3_ingest import main
        cfg = load_cfg()
        put_gz(self.root, IN, "ventas_diarias/20250531/a.csv.gz", HEADER + F1)
        self.st.put_text(LOGS, "cg3/batches/jr_test/plan.json",
                         plan_text([item_dict(self.root, cfg, ["ventas_diarias/20250531/a.csv.gz"])]))
        uri = f"s3://{LOGS}/cg3/batches/jr_test/plan.json"
        self.assertEqual(main(["--plan_uri", uri, "--storage_root", self.root]), 0)


if __name__ == "__main__":
    unittest.main()
