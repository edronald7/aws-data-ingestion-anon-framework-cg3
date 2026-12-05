"""Job de anonimización de punta a punta con Spark local: Write-Audit-Publish, lista blanca, tokens, idempotencia y fugas."""
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from cg3anon import keys as K
from cg3anon.discovery import marker_fingerprint
from cg3anon import plan as P
from cg3anon import ref
from cg3anon import transform as X
from cg3anon.manifest import SecretLeak
from cg3anon.runner import run_plan, state_key, lock_key
from cg3anon.storage import Storage
from tests.common import BUCKETS, dumps, example_config, item_for, plan_dict

try:
    from pyspark.sql import SparkSession, functions as F
    HAVE_SPARK = True
except Exception:  # pragma: no cover
    HAVE_SPARK = False

STG, ANA, LOGS = BUCKETS["staging"], BUCKETS["analytics"], BUCKETS["logs_qa"]
SRC = "clientes_360/periodo=2025-06-01"
DST = "clientes_360/periodo=2025-06-01"
SCHEMA = "documento string, email string, telefono string, segmento string, direccion string, monto_total double, extra_col string"
ROWS = [("12.345.678-k", "Ana@Ejemplo.com", "987 654 321", "vip", "Calle-Secreta-1", 10.5, "x1"),
        ("12345678K", "ana@ejemplo.com", "+51 987654321", "std", "Calle-Secreta-2", 20.0, "x2"),
        (None, None, None, "std", None, None, "x3"),
        ("", "  ", "---", "std", "Calle-Secreta-4", 1.0, "x4")]
_spark = None


def setUpModule():
    global _spark
    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    if HAVE_SPARK:
        _spark = (SparkSession.builder.master("local[2]").appName("cg3-anon-runner").config("spark.ui.enabled", "false")
                  .config("spark.sql.shuffle.partitions", "2").config("spark.driver.host", "127.0.0.1").getOrCreate())
        _spark.sparkContext.setLogLevel("ERROR")


def tearDownModule():
    if _spark:
        _spark.stop()


@unittest.skipUnless(HAVE_SPARK, "requiere pyspark")
class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cg3anon-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.st = Storage(self.root)
        self.master = K.MasterKeys({1: K.parse_version_secret(K.new_version_secret(1))[1]})
        self.events, self.sns = [], []

    # ---- helpers
    def write_source(self, rows=ROWS, schema=SCHEMA, marker=True, prefix=SRC):
        df = _spark.createDataFrame(rows, schema)
        df.write.mode("overwrite").parquet(self.st.uri(STG, prefix))
        if marker:
            self.st.put_text(STG, f"{prefix}/_SUCCESS", "")

    def cfg(self, **mut):
        c = example_config()
        for k, fn in mut.items():
            fn(c)
        return c

    def marker_fp(self, prefix=SRC, bucket=None):
        """Huella REAL del marcador: el job la vuelve a comprobar antes de leer y antes de publicar."""
        return marker_fingerprint(self.st.head(bucket or STG, f"{prefix}/_SUCCESS"))

    def rewrite_marker(self, prefix=SRC, text="reescrito"):
        self.st.put_text(STG, f"{prefix}/_SUCCESS", text)

    def run_cfg(self, cfg=None, fingerprint=None, force=False, items=None, keys=None, **plan_over):
        plan_over.setdefault("alerts_topic_arn", "arn:aws:sns:us-east-1:111111111111:cg3-anon-alerts")
        cfg = cfg or example_config()
        it = item_for(cfg)
        it.update(fingerprint=fingerprint or self.marker_fp(), force=force, config_version_id="v1")
        d = plan_dict(items=items or [it])
        d.update(plan_over)
        plan = P.parse_plan(dumps(d))
        return run_plan(_spark, plan, self.st, keys or self.master, put_events=self.events.extend,
                        publish=lambda **kw: self.sns.append(kw))

    def out_df(self, prefix=DST):
        return _spark.read.parquet(self.st.uri(ANA, prefix))

    def out_rows(self):
        return [r.asDict() for r in self.out_df().orderBy("monto_total", "segmento").collect()]

    def all_files(self):
        return [p for p in Path(self.root).rglob("*") if p.is_file()]

    def subkey(self, domain="persona_id", table="clientes_360", isolation="project"):
        return self.master.subkey(1, domain, table=table, isolation=isolation)

    def final_files(self):
        return [p.name for p in Path(self.root, ANA, DST).glob("*") if p.is_file()]


class HappyPathTest(Base):
    def test_end_to_end(self):
        self.write_source()
        s = self.run_cfg()
        self.assertEqual((s["estado"], s["items_ok"]), ("SUCCEEDED", 1), s["items"])
        df = self.out_df()
        self.assertEqual(df.columns, ["documento", "email", "telefono", "segmento", "monto_total"])   # orden de la config; periodo va en la ruta
        self.assertEqual(dict(df.dtypes)["monto_total"], "double")                                      # el tipo de keep se conserva
        by = {r["monto_total"]: r for r in self.out_rows()}
        tok_doc, tok_mail, tok_tel = (ref.token(self.subkey(d), v, n) for d, v, n in [
            ("persona_id", "12345678K", "alnum_upper"), ("email", "ana@ejemplo.com", "email"),
            ("telefono", "51987654321", {"type": "phone", "default_country_code": "51", "national_length": 9})])
        for r in (by[10.5], by[20.0]):                                   # mismo dato con distinto formato -> mismo token
            self.assertEqual((r["documento"], r["email"], r["telefono"]), (tok_doc, tok_mail, tok_tel))
        self.assertEqual({by[10.5]["segmento"], by[20.0]["segmento"]}, {"***"})                          # redact
        self.assertEqual(by[1.0]["documento"], None)                                                     # vacío -> nulo, no se hashea
        self.assertEqual((by[1.0]["email"], by[1.0]["telefono"]), (None, None))
        nulls = [r for r in self.out_rows() if r["monto_total"] is None][0]
        self.assertEqual((nulls["documento"], nulls["email"], nulls["telefono"]), (None, None, None))  # nulo -> nulo
        self.assertEqual(df.count(), 4)

    def test_marker_manifest_state_and_event(self):
        self.write_source()
        s = self.run_cfg()
        m = json.loads(self.st.get_text(ANA, f"{DST}/_CG3_SUCCESS"))
        self.assertEqual((m["nombre"], m["filas_entrada"], m["filas_salida"], m["key_version"]), ("clientes_360", 4, 4, 1))
        self.assertEqual(m["columnas_descartadas_no_listadas"], ["extra_col"])
        self.assertEqual({c["name"]: c["action"] for c in m["columnas"]}["direccion"], "drop")
        self.assertEqual(m["archivos"], len([f for f in self.final_files() if f.endswith(".parquet")]))
        st = json.loads(self.st.get_text(LOGS, state_key(P.parse_plan(dumps(plan_dict())).items[0])))
        self.assertEqual((st["estado"], st["fingerprint"], st["rows_out"]), ("SUCCEEDED", self.marker_fp(), 4))
        self.assertEqual(len(self.events), 1)
        d = json.loads(self.events[0]["Detail"])
        self.assertEqual((self.events[0]["DetailType"], d["nombre"], d["rows_out"], d["output_prefix"]),
                         ("cg3.anon.completada", "clientes_360", 4, DST))
        self.assertTrue(self.st.exists(LOGS, f"cg3/anon/batches/{s['run_id']}/result.json"))

    def test_unlisted_and_dropped_columns_never_reach_analytics(self):
        self.write_source()
        self.run_cfg()
        text = b"".join(p.read_bytes() for p in Path(self.root, ANA).rglob("*.parquet"))              # el manifiesto sí nombra lo descartado
        self.assertTrue(text)
        for secret in (b"Calle-Secreta", b"extra_col", b"direccion"):
            self.assertNotIn(secret, text, secret)
        self.assertNotIn("periodo", self.out_df().columns)                                              # la partición vive en la ruta

    def test_work_area_and_lock_are_cleaned(self):
        self.write_source()
        it = P.parse_plan(dumps(plan_dict())).items[0]
        self.st.put_text(LOGS, lock_key(it), json.dumps({"run_id": "ar_001", "created_at": "2026-11-17T10:00:00Z"}))     # el lock de ESTA ejecución
        self.run_cfg()
        self.assertFalse(Path(self.root, ANA, "_cg3_work").exists() and any(Path(self.root, ANA, "_cg3_work").rglob("*.parquet")))
        self.assertFalse(self.st.exists(LOGS, lock_key(it)))

    def test_metrics_rows_have_counts_and_no_values(self):
        self.write_source()
        self.run_cfg()
        cols = _spark.read.parquet(self.st.uri(LOGS, "cg3/metrics/anon_columns")).collect()
        by = {r.columna: r for r in cols}
        self.assertEqual(set(by), {"documento", "email", "telefono", "segmento", "monto_total"})
        self.assertEqual((by["documento"].accion, by["documento"].dominio, by["documento"].clasificacion), ("hash", "persona_id", "pii"))
        self.assertEqual((by["documento"].filas, by["documento"].nulos), (4, 2))                       # None y "" -> nulo
        self.assertGreaterEqual(by["documento"].distintos, 1)
        self.assertIsNone(by["monto_total"].distintos)
        parts = _spark.read.parquet(self.st.uri(LOGS, "cg3/metrics/anon_partitions")).first()
        self.assertEqual((parts.estado, parts.audit, parts.rows_in, parts.rows_out, parts.unlisted_dropped), ("SUCCEEDED", "OK", 4, 4, 1))
        runs = _spark.read.parquet(self.st.uri(LOGS, "cg3/metrics/anon_runs")).first()
        self.assertEqual((runs.estado, runs.items_ok, runs.items_failed), ("SUCCEEDED", 1, 0))


class SecretsNeverWrittenTest(Base):
    def test_no_key_material_in_any_file_or_message(self):
        self.write_source()
        self.run_cfg()
        keys = [self.subkey(d) for d in ("persona_id", "email", "telefono")]
        needles = []
        for k in keys:
            ipad, opad = K.hmac_pads(k)
            for x in (k, ipad, opad):
                needles += [x, x.hex().encode(), x.hex().upper().encode(), base64.b64encode(x).rstrip(b"="), base64.urlsafe_b64encode(x).rstrip(b"=")]
        for raw in self.master._keys.values():
            needles += [raw, raw.hex().encode(), base64.b64encode(raw).rstrip(b"=")]
        for p in self.all_files():
            data = p.read_bytes()
            for n in needles:
                self.assertNotIn(n, data, f"material de llave en {p.relative_to(self.root)}")
        for m in self.sns:                                                                              # las alertas tampoco llevan llaves
            for n in needles:
                self.assertNotIn(n, m["Message"].encode())

    def test_source_values_never_appear_in_state_manifests_or_alerts(self):
        rows = ROWS + [("DOC-SENTINELA-77", "x@y.co", "999", "std", "d", 5.0, "e")]
        self.write_source(rows=rows)
        s = self.run_cfg(cfg=self.cfg(a=lambda c: c["privacy"].update(on_unlisted_column="drop")))
        self.assertEqual(s["estado"], "SUCCEEDED")
        for p in self.all_files():
            if p.suffix == ".parquet" or "/_cg3_work/" in str(p):
                continue
            self.assertNotIn(b"DOC-SENTINELA-77", p.read_bytes(), p.name)
        for m in self.sns:
            self.assertNotIn("DOC-SENTINELA-77", m["Message"])

    def test_plan_leak_guard_aborts_when_the_key_is_a_literal(self):
        k = self.subkey()
        ipad, opad = K.hmac_pads(k)
        df = _spark.createDataFrame([("x",)], "v string").withColumn("t", F.sha2(F.concat(F.lit(bytearray(opad)), F.col("v").cast("binary")), 256))
        with self.assertRaises(SecretLeak) as cm:
            X.check_plan_clean(df, [k])
        self.assertNotIn(k.hex(), str(cm.exception))
        clean = _spark.createDataFrame([("x",)], "v string")
        X.check_plan_clean(clean, [k])


class IdempotencyTest(Base):
    def test_same_fingerprint_is_skipped_and_force_or_new_fingerprint_reprocess(self):
        self.write_source()
        self.assertEqual(self.run_cfg()["estado"], "SUCCEEDED")
        again = self.run_cfg()
        self.assertEqual((again["estado"], again["items"][0]["estado"], again["items_skipped"]), ("SUCCEEDED", "SKIPPED", 1))
        self.assertEqual(len(self.events), 1)                                                          # no hay segundo evento
        self.assertEqual(self.run_cfg(force=True)["items"][0]["estado"], "SUCCEEDED")
        self.rewrite_marker()                                                                           # la curación reprocesó: otra huella
        self.assertEqual(self.run_cfg()["items"][0]["estado"], "SUCCEEDED")

    def test_changed_key_version_or_config_version_reprocesses(self):
        self.write_source()
        self.run_cfg()
        self.master = K.MasterKeys({1: self.master._keys[1], 2: K.parse_version_secret(K.new_version_secret(2))[1]})   # versiones 1 y 2
        r = self.run_cfg(cfg=self.cfg(a=lambda c: c["privacy"].update(key_version=2)))
        self.assertEqual(r["items"][0]["estado"], "SUCCEEDED")
        by = {x["monto_total"]: x for x in self.out_rows()}
        self.assertEqual(by[10.5]["documento"], ref.token(self.master.subkey(2, "persona_id", table="clientes_360"), "12345678K", "alnum_upper"))

    def test_republishing_replaces_old_files_and_data(self):
        self.write_source()
        self.run_cfg()
        old = set(self.final_files())
        self.write_source(rows=[("A1", "a@b.co", "987654321", "x", "d", 99.0, "e")])
        r = self.run_cfg()
        self.assertEqual(r["items"][0]["estado"], "SUCCEEDED")
        self.assertEqual([x["monto_total"] for x in self.out_rows()], [99.0])                          # nada de la versión anterior
        old_parts = {n for n in old if n.endswith(".parquet")}
        self.assertTrue(old_parts)
        self.assertFalse(old_parts & set(self.final_files()))                                          # ningún archivo de la versión anterior
        self.assertEqual(json.loads(self.st.get_text(ANA, f"{DST}/_CG3_SUCCESS"))["filas_salida"], 1)


class FailuresDoNotPublishTest(Base):
    def published(self):
        self.write_source()
        self.assertEqual(self.run_cfg()["estado"], "SUCCEEDED")
        return self.st.get_text(ANA, f"{DST}/_CG3_SUCCESS"), sorted(self.final_files())

    def assertUntouched(self, before):
        self.assertEqual((self.st.get_text(ANA, f"{DST}/_CG3_SUCCESS"), sorted(self.final_files())), before)
        self.assertFalse(any(Path(self.root, ANA, "_cg3_work").rglob("*.parquet")) if Path(self.root, ANA, "_cg3_work").exists() else False)

    def test_missing_configured_column(self):
        before = self.published()
        self.write_source(rows=[("a", "b", "d", "e", 1.0)], schema="documento string, email string, segmento string, direccion string, monto_total double")
        r = self.run_cfg()
        self.assertEqual((r["estado"], r["items"][0]["estado"]), ("FAILED", "FAILED"))
        self.assertIn("no existen en el origen", r["items"][0]["error"])
        self.assertIn("telefono", r["items"][0]["error"])
        self.assertUntouched(before)

    def test_a_missing_drop_column_is_harmless(self):
        """Una regla `drop` sobre una columna que ya no existe no tiene nada que ocultar: no bloquea la partición."""
        self.write_source(rows=[("a", "b", "c", "d", 1.0)], schema="documento string, email string, telefono string, segmento string, monto_total double")
        r = self.run_cfg()
        self.assertEqual(r["items"][0]["estado"], "SUCCEEDED", r["items"][0])

    def test_case_variants_are_not_accepted_as_the_configured_column(self):
        before = self.published()
        self.write_source(rows=[("a", "b", "c", "d", "e", 1.0)],
                          schema="Documento string, email string, telefono string, segmento string, direccion string, monto_total double")
        r = self.run_cfg()
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("documento", r["items"][0]["error"])
        self.assertUntouched(before)

    def test_unlisted_columns_with_fail(self):
        before = self.published()
        self.rewrite_marker()                                                                           # otra huella: se reprocesa
        r = self.run_cfg(cfg=self.cfg(a=lambda c: c["privacy"].update(on_unlisted_column="fail")))
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("extra_col", r["items"][0]["error"])
        self.assertUntouched(before)
        self.assertTrue(any("item_failed" in m["Message"] for m in self.sns))

    def test_hash_on_an_unstable_type(self):
        self.write_source(rows=[(1.5, "a")], schema="documento double, email string")
        cfg = self.cfg(a=lambda c: c.update(columns=[{"name": "documento", "action": "hash", "domain": "persona_id"},
                                                     {"name": "email", "action": "keep"}]))
        r = self.run_cfg(cfg=cfg)
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("no es estable", r["items"][0]["error"])
        self.assertFalse(Path(self.root, ANA, DST).exists())

    def test_empty_source_fails(self):
        self.write_source(rows=[], schema=SCHEMA)
        r = self.run_cfg()
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertFalse(Path(self.root, ANA, DST).exists())

    def test_unknown_key_version_fails_without_key_material(self):
        self.write_source()
        r = self.run_cfg(cfg=self.cfg(a=lambda c: c["privacy"].update(key_version=9)))
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("versión 9", r["items"][0]["error"])

    def test_secret_manager_failure_does_not_leak_or_publish(self):
        self.write_source()

        def boom(version):
            raise RuntimeError("AccessDenied")
        r = self.run_cfg(keys=K.LazyKeys(boom))
        self.assertEqual(r["estado"], "FAILED")
        self.assertIn("AccessDenied", r["items"][0]["error"])
        self.assertFalse(Path(self.root, ANA, DST).exists())


class SecurityHardeningTest(Base):
    """Hallazgos de la revisión de seguridad independiente (docs/13 §12)."""

    def test_a_marker_rewritten_after_the_trigger_saw_it_is_not_processed(self):
        self.write_source()
        stale = self.marker_fp()
        self.rewrite_marker()                                                                           # el productor reescribió a medias
        r = self.run_cfg(fingerprint=stale)
        it = r["items"][0]
        self.assertEqual(it["estado"], "SKIPPED")
        self.assertIn("marcador", it["motivo"])
        self.assertFalse(Path(self.root, ANA, DST).exists())
        self.assertFalse(self.st.exists(LOGS, state_key(P.parse_plan(dumps(plan_dict())).items[0])))    # sin estado: el siguiente ciclo lo toma
        self.assertEqual(self.run_cfg()["items"][0]["estado"], "SUCCEEDED")                              # con la huella nueva sí corre

    def test_a_vanished_marker_is_skipped_too(self):
        self.write_source(marker=False)
        r = self.run_cfg(fingerprint="sha256:cualquiera")
        self.assertEqual(r["items"][0]["estado"], "SKIPPED")

    def test_a_destination_owned_by_another_anonymization_is_never_overwritten(self):
        self.write_source()
        other = f"{DST}/_CG3_SUCCESS"
        self.st.put_text(ANA, other, json.dumps({"nombre": "otra_anonimizacion"}))
        self.st.put_text(ANA, f"{DST}/part-ajeno.parquet", "datos de otro")
        r = self.run_cfg()
        it = r["items"][0]
        self.assertEqual(it["estado"], "FAILED")
        self.assertIn("pertenece a otra anonimización", it["error"])
        self.assertEqual(self.st.get_text(ANA, f"{DST}/part-ajeno.parquet"), "datos de otro")           # intacto

    def test_a_destination_with_unowned_files_is_refused_unless_forced(self):
        self.write_source()
        self.st.put_text(ANA, f"{DST}/part-suelto.parquet", "restos")
        r = self.run_cfg()
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("--force", r["items"][0]["error"])
        self.assertEqual(self.st.get_text(ANA, f"{DST}/part-suelto.parquet"), "restos")
        self.assertEqual(self.run_cfg(force=True)["items"][0]["estado"], "SUCCEEDED")                    # restos de una publicación interrumpida
        self.assertFalse(self.st.exists(ANA, f"{DST}/part-suelto.parquet"))

    def test_our_own_previous_publication_is_replaced(self):
        self.write_source()
        self.assertEqual(self.run_cfg()["items"][0]["estado"], "SUCCEEDED")
        self.rewrite_marker()
        self.assertEqual(self.run_cfg()["items"][0]["estado"], "SUCCEEDED")                              # mismo nombre: sí se reemplaza

    def test_a_lock_taken_over_by_another_run_is_not_released(self):
        self.write_source()
        it = P.parse_plan(dumps(plan_dict())).items[0]
        self.st.put_text(LOGS, lock_key(it), json.dumps({"run_id": "otra_ejecucion", "created_at": "2026-11-18T10:00:00Z"}))
        self.run_cfg()
        self.assertEqual(json.loads(self.st.get_text(LOGS, lock_key(it)))["run_id"], "otra_ejecucion")

    def test_source_columns_with_the_reserved_prefix_fail_instead_of_shadowing_the_helpers(self):
        self.write_source(rows=[("a", "b", "c", "d", "e", 1.0, "x", "ORIGINAL-EN-CLARO")],
                          schema=SCHEMA + ", _cg3_o0 string")
        r = self.run_cfg(cfg=self.cfg(a=lambda c: c["columns"].append({"name": "otra", "action": "keep", "classification": "interno"})))
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("prefijo reservado", r["items"][0]["error"])
        self.assertFalse(Path(self.root, ANA, DST).exists())

    def test_errors_are_scrubbed_of_long_hex_and_key_material(self):
        from cg3anon.runner import _safe_error
        key = bytes(range(1, 33))
        msg = _safe_error(RuntimeError("falló con " + "ab" * 40 + " y " + key.hex()), [key])
        self.assertNotIn(key.hex(), msg)
        self.assertNotIn("ab" * 20, msg)
        self.assertIn("detalle omitido", msg)
        self.assertEqual(_safe_error(ValueError("x" * 5000), []).count("x") <= 1500, True)

    def test_the_audit_does_not_cache_original_values(self):
        import inspect
        from cg3anon import runner
        self.assertNotIn("persist", inspect.getsource(runner).replace("# Sin `persist`", ""))          # nada de originales en memoria/disco de los workers


class AuditCatchesBugsTest(Base):
    """La auditoría es la red de seguridad si el tokenizador falla: una implementación rota no debe publicar nada."""

    def test_identity_tokenizer_is_caught_before_publishing(self):
        from unittest import mock
        self.write_source()
        with mock.patch.object(X.E, "token_col", lambda n, i, o: n):                                   # "token" = valor normalizado
            r = self.run_cfg()
        it = r["items"][0]
        self.assertEqual(it["estado"], "FAILED")
        self.assertTrue(any("formato inválido" in v for v in it["violations"]), it["violations"])
        self.assertFalse(Path(self.root, ANA, DST).exists())
        self.assertFalse(self.st.exists(LOGS, state_key(P.parse_plan(dumps(plan_dict())).items[0])))

    def test_tokenizer_that_returns_the_original_is_caught(self):
        from unittest import mock
        self.write_source(rows=[("a" * 64, "x@y.co", "987654321", "s", "d", 1.0, "e")])                   # el original ya parece un token
        with mock.patch.object(X.E, "token_col", lambda n, i, o: F.lower(F.col("_cg3_o0"))):
            r = self.run_cfg()
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertTrue(any("iguales al valor original" in v for v in r["items"][0]["violations"]), r["items"][0]["violations"])


class DeclaredTypesTest(Base):
    def test_a_source_that_changes_type_fails_and_publishes_nothing(self):
        self.write_source(rows=[("a", "b", "c", "d", "e", "10.5", "x")],
                          schema="documento string, email string, telefono string, segmento string, direccion string, monto_total string, extra_col string")
        r = self.run_cfg()
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("el tipo declarado (double) no coincide con el del origen (string)", r["items"][0]["error"])
        self.assertFalse(Path(self.root, ANA, DST).exists())

    def test_types_are_optional(self):
        cfg = self.cfg(a=lambda c: [col.pop("type", None) for col in c["columns"]])
        self.write_source()
        self.assertEqual(self.run_cfg(cfg=cfg)["items"][0]["estado"], "SUCCEEDED")

    def test_a_partition_entry_in_columns_is_not_a_data_column(self):
        self.write_source()
        r = self.run_cfg()                                                       # el ejemplo trae `periodo` (date) entre las columnas
        self.assertEqual(r["items"][0]["estado"], "SUCCEEDED", r["items"][0])
        self.assertNotIn("periodo", self.out_df().columns)


class LeakScanTest(Base):
    ROWS = [("a", "contacto: ana@ejemplo.com", 1.0), ("b", "sin datos", 2.0), ("c", "+51 987 654 321", 3.0)]
    SCHEMA = "documento string, observacion string, monto_total double"

    def cfg_with(self, mode):
        return self.cfg(a=lambda c: (c.update(columns=[{"name": "documento", "action": "hash", "domain": "persona_id", "normalizer": "trim"},
                                                       {"name": "observacion", "action": "keep"}, {"name": "monto_total", "action": "keep"}]),
                                     c["quality"].update(leak_scan=mode)))

    def test_warn_publishes_and_reports_without_values(self):
        self.write_source(rows=self.ROWS, schema=self.SCHEMA)
        r = self.run_cfg(cfg=self.cfg_with("warn"))
        it = r["items"][0]
        self.assertEqual(it["estado"], "SUCCEEDED")
        self.assertEqual({(f["columna"], f["patron"]) for f in it["findings"]},
                         {("observacion", "email"), ("observacion", "telefono_internacional")})
        m = json.loads(self.st.get_text(ANA, f"{DST}/_CG3_SUCCESS"))
        self.assertEqual(len(m["leak_scan"]["hallazgos"]), 2)
        self.assertNotIn("ana@ejemplo.com", json.dumps(m))
        warns = [json.loads(x["Message"]) for x in self.sns]
        self.assertEqual([w["tipo"] for w in warns], ["leak_scan"])
        self.assertNotIn("ana@ejemplo.com", self.sns[0]["Message"])

    def test_fail_blocks_publication(self):
        self.write_source(rows=self.ROWS, schema=self.SCHEMA)
        r = self.run_cfg(cfg=self.cfg_with("fail"))
        self.assertEqual(r["items"][0]["estado"], "FAILED")
        self.assertIn("posible dato personal", r["items"][0]["error"])
        self.assertFalse(Path(self.root, ANA, DST).exists())

    def test_off_skips_the_scan(self):
        self.write_source(rows=self.ROWS, schema=self.SCHEMA)
        r = self.run_cfg(cfg=self.cfg_with("off"))
        self.assertEqual((r["items"][0]["estado"], r["items"][0]["findings"]), ("SUCCEEDED", []))


class OptionsTest(Base):
    def test_master_is_not_read_without_hash_columns(self):
        self.write_source()
        cfg = self.cfg(a=lambda c: c.update(columns=[{"name": "segmento", "action": "redact", "value": "?"},
                                                     {"name": "monto_total", "action": "keep"}]))

        def forbidden(version):
            raise AssertionError("no debía leerse el secreto")
        r = self.run_cfg(cfg=cfg, keys=K.LazyKeys(forbidden))
        self.assertEqual(r["items"][0]["estado"], "SUCCEEDED", r["items"][0])

    def test_isolation_table_and_rename(self):
        self.write_source()
        cfg = self.cfg(a=lambda c: c["columns"][0].update(isolation="table", **{"as": "documento_tok"}))
        r = self.run_cfg(cfg=cfg)
        self.assertEqual(r["items"][0]["estado"], "SUCCEEDED", r["items"][0])
        self.assertIn("documento_tok", self.out_df().columns)
        self.assertNotIn("documento", self.out_df().columns)
        by = {x["monto_total"]: x for x in self.out_rows()}
        self.assertEqual(by[10.5]["documento_tok"], ref.token(self.subkey("persona_id", isolation="table"), "12345678K", "alnum_upper"))
        self.assertNotEqual(by[10.5]["documento_tok"], ref.token(self.subkey("persona_id"), "12345678K", "alnum_upper"))

    def test_two_partitions_in_one_plan(self):
        self.write_source()
        self.write_source(prefix="clientes_360/periodo=2025-06-02")
        cfg = example_config()
        items = [dict(item_for(cfg, p), fingerprint=self.marker_fp(f"clientes_360/periodo={p}"), config_version_id="v1")
                 for p in ("2025-06-01", "2025-06-02")]
        s = self.run_cfg(items=items)
        self.assertEqual((s["estado"], s["items_ok"]), ("SUCCEEDED", 2), s["items"])
        self.assertTrue(self.st.exists(ANA, "clientes_360/periodo=2025-06-02/_CG3_SUCCESS"))

    def test_partial_run_and_alerts(self):
        self.write_source()
        bad = "clientes_360/periodo=2025-06-09"
        self.write_source(rows=[("a", "b", "d", 1.0)], schema="documento string, email string, segmento string, monto_total double", prefix=bad)
        cfg = example_config()
        items = [dict(item_for(cfg, p), fingerprint=self.marker_fp(f"clientes_360/periodo={p}"), config_version_id="v1")
                 for p in ("2025-06-01", "2025-06-09")]                                                     # el 06-09 no trae `telefono`: falla
        s = self.run_cfg(items=items, alerts_topic_arn="arn:aws:sns:us-east-1:111111111111:t")
        self.assertEqual((s["estado"], s["items_ok"], s["items_failed"]), ("PARTIAL", 1, 1))
        kinds = sorted(json.loads(m["Message"])["tipo"] for m in self.sns)
        self.assertEqual(kinds, ["item_failed", "unlisted_columns"])

    def test_main_local_exit_codes(self):
        import cg3_anon
        self.write_source()
        for v, key in self.master._keys.items():
            Path(self.root, f"keys.{v}").write_text(json.dumps({"schema": 1, "version": v, "key": base64.b64encode(key).decode()}))
        mf = Path(self.root, "keys")
        plan_text = dumps(plan_dict(items=[dict(item_for(example_config()), fingerprint=self.marker_fp(), config_version_id="v1")]))
        self.st.put_text(LOGS, "cg3/anon/batches/ar_001/plan.json", plan_text)
        uri = f"s3://{LOGS}/cg3/anon/batches/ar_001/plan.json"
        self.assertEqual(cg3_anon.main(["--plan_uri", uri, "--storage_root", self.root, "--keys_file", str(mf)]), 0)
        self.assertIsNone(cg3_anon.finish(0))
        with self.assertRaises(RuntimeError):
            cg3_anon.finish(1)
        with self.assertRaises(SystemExit):
            cg3_anon.main(["--plan_uri", uri, "--keys_file", str(mf)])                                  # --keys_file exige --storage_root
        for bad in (f"s3://{LOGS}/cualquier/otro.json", f"s3://{LOGS}/cg3/anon/batches/../plan.json", f"s3://{LOGS}/cg3/anon/batches/x/y/plan.json",
                    f"s3://{LOGS}/cg3/batches/ar_001/plan.json"):                                          # la del Planner de la ingesta tampoco
            with self.assertRaises(SystemExit, msg=bad):
                cg3_anon.main(["--plan_uri", bad, "--storage_root", self.root, "--keys_file", str(mf)])
        self.st.put_text(LOGS, "cg3/anon/batches/otro_run/plan.json", plan_text)                           # plan de OTRA ejecución bajo otro run_id
        with self.assertRaises(SystemExit):
            cg3_anon.main(["--plan_uri", f"s3://{LOGS}/cg3/anon/batches/otro_run/plan.json", "--storage_root", self.root,
                           "--keys_file", str(mf)])


class StepNormalizerJobTest(Base):
    """El normalizador por pasos de punta a punta: mismos tokens para valores equivalentes, nulos para valores basura, y se registra."""
    ID8 = ["digits", "strip_leading_zeros", {"pad_left": {"width": 8}}, {"null_if": {"values": ["N/A"], "pattern": "^0+$"}}]
    ROWS = [("01234567", "a@b.co", "1", "x", "d", 1.0, "e"), ("1234567", "a@b.co", "1", "x", "d", 2.0, "e"),
            ("01.234.567", "a@b.co", "1", "x", "d", 3.0, "e"), ("01234568", "a@b.co", "1", "x", "d", 4.0, "e"),
            ("0", "a@b.co", "1", "x", "d", 5.0, "e"), ("00000000", "a@b.co", "1", "x", "d", 6.0, "e"), ("N/A", "a@b.co", "1", "x", "d", 7.0, "e"),
            ("   ", "a@b.co", "1", "x", "d", 8.0, "e"), (None, "a@b.co", "1", "x", "d", 9.0, "e")]

    def cfg_steps(self):
        return self.cfg(a=lambda c: next(x for x in c["columns"] if x["name"] == "documento").update(normalizer=self.ID8))

    def test_equivalent_values_share_a_token_and_junk_becomes_null(self):
        self.write_source(rows=self.ROWS)
        s = self.run_cfg(self.cfg_steps())
        self.assertEqual((s["estado"], s["items"][0]["estado"]), ("SUCCEEDED", "SUCCEEDED"), s["items"])
        by = {r["monto_total"]: r["documento"] for r in self.out_rows()}
        tok = ref.token(self.subkey("persona_id"), "01234567", self.ID8)
        self.assertEqual((by[1.0], by[2.0], by[3.0]), (tok, tok, tok))                                  # tres formas del mismo número
        self.assertNotEqual(by[4.0], tok)                                                               # otro número, otro token
        self.assertEqual(by[4.0], ref.token(self.subkey("persona_id"), "01234568", self.ID8))
        for junk in (5.0, 6.0, 7.0, 8.0, 9.0):                                                          # 0, 00000000, N/A, espacios, nulo
            self.assertIsNone(by[junk], junk)

    def test_the_rule_is_recorded_in_the_manifest_and_the_metrics(self):
        self.write_source(rows=self.ROWS)
        self.run_cfg(self.cfg_steps())
        manifest = json.loads(self.st.get_text(ANA, f"{DST}/_CG3_SUCCESS"))
        doc = next(c for c in manifest["columnas"] if c["name"] == "documento")
        self.assertEqual(doc["normalizer"], self.ID8)                                                    # reglas, no datos
        cols = _spark.read.parquet(self.st.uri(LOGS, "cg3/metrics/anon_columns")).collect()
        rec = next(r for r in cols if r.columna == "documento")
        self.assertEqual(json.loads(rec.normalizador), self.ID8)
        self.assertEqual(rec.nulos, 5)                                                                   # los 5 valores basura quedaron nulos
        email = next(r for r in cols if r.columna == "email")
        self.assertEqual(email.normalizador, "email")                                                    # y para los simples se guarda su nombre

    def test_an_invalid_step_list_is_rejected_before_reading_anything(self):
        self.write_source(rows=self.ROWS)
        bad = self.cfg(a=lambda c: next(x for x in c["columns"] if x["name"] == "documento").update(normalizer=["digits", {"pad_left": {"width": 0}}]))
        with self.assertRaises(P.PlanError) as cm:
            self.run_cfg(bad)
        self.assertIn("pad_left", str(cm.exception))


class ResilienceTest(Base):
    """Fallos de lo que rodea a la publicación (eventos, informes, copia): no cambian el resultado de la partición ni filtran nada."""

    def test_a_failing_event_emission_does_not_fail_the_partition(self):
        from unittest import mock
        self.write_source()
        with mock.patch("cg3anon.runner.emit_event", side_effect=RuntimeError("EventBridge caído")):
            s = self.run_cfg()
        item = s["items"][0]
        self.assertEqual((s["estado"], item["estado"]), ("SUCCEEDED", "SUCCEEDED"))
        self.assertEqual(item["event_error"], "RuntimeError")                                             # solo el tipo, sin el mensaje
        self.assertTrue(self.st.exists(ANA, f"{DST}/_CG3_SUCCESS"))

    def test_a_failing_report_is_recorded_and_the_run_still_succeeds(self):
        from unittest import mock
        self.write_source()
        with mock.patch("cg3anon.runner._report", side_effect=RuntimeError("Athena sin permiso")):
            s = self.run_cfg()
        self.assertEqual(s["estado"], "SUCCEEDED")
        self.assertIn("RuntimeError", s["report_error"])
        self.assertTrue(self.st.exists(ANA, f"{DST}/_CG3_SUCCESS"))

    def test_an_empty_copy_fails_instead_of_publishing_a_marker(self):
        from unittest import mock
        self.write_source()
        with mock.patch.object(Storage, "copy_prefix", return_value=[]):
            s = self.run_cfg()
        item = s["items"][0]
        self.assertEqual(item["estado"], "FAILED")
        self.assertIn("la salida no tiene archivos de datos", item["error"])
        self.assertFalse(self.st.exists(ANA, f"{DST}/_CG3_SUCCESS"))                                      # sin marcador, nadie lo lee como listo
        self.assertFalse(self.st.exists(LOGS, state_key(self.plan_item())))                               # ni queda estado de éxito

    def plan_item(self):
        cfg = example_config()
        return P.parse_plan(dumps(plan_dict(items=[dict(item_for(cfg), fingerprint=self.marker_fp(), config_version_id="v1")]))).items[0]

    def test_the_work_area_is_cleaned_even_when_the_audit_fails(self):
        self.write_source(rows=[("a", "b", "c", "d", "e", 1.0, "x")], schema=SCHEMA.replace("monto_total double", "monto_total string"))
        s = self.run_cfg()
        self.assertEqual(s["items"][0]["estado"], "FAILED")
        leftovers = [p for p in self.all_files() if "_cg3_work" in str(p)]
        self.assertEqual(leftovers, [])
        self.assertFalse(self.st.exists(LOGS, lock_key(self.plan_item())))                                # y el lock se liberó


if __name__ == "__main__":
    unittest.main()
