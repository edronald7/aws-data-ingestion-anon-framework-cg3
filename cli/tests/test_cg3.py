import gzip
import tempfile
import unittest
from pathlib import Path

from cg3.buckets import Names, bucket_names, source_bucket, target_bucket, substitute_vars
from cg3.config import load_config, schema_errors, semantic_checks
from cg3.ddl import athena_ddl
from cg3.infer import infer_format
from cg3.layout import parse_partition_values
from cg3.cli import main
from cg3.tags import REQUIRED_TAGS, job_name, tag_group_hash, tag_issues
from cg3.types import check_value
from cg3.validate import validate_sample

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "ventas_diarias.yaml"

CSV = (
    "id_venta|cod_cliente|monto|fecha_venta|canal\n"
    "1|C1|10.50|2025-05-31|web\n"
    "2||20.00|2025-05-31|tienda\n"
    "3|C3|5.25|2025-05-30|web\n"
)


def write_sample(d, text=CSV, name="ventas_20250531.csv.gz"):
    p = Path(d) / name
    p.write_bytes(gzip.compress(text.encode("utf-8")))
    return str(p)


class TestConfig(unittest.TestCase):
    def test_example_is_valid(self):
        cfg = load_config(EXAMPLE, "dev")
        self.assertEqual(schema_errors(cfg), [])
        errs, _ = semantic_checks(cfg)
        self.assertEqual(errs, [])

    def test_schema_rejects_unknown_type(self):
        cfg = load_config(EXAMPLE)
        cfg["schema"][0]["type"] = "varchar"
        self.assertTrue(schema_errors(cfg))

    def test_semantic_bad_partition_and_rule_column(self):
        cfg = load_config(EXAMPLE)
        cfg["partitions"][0]["name"] = "otra"
        cfg["quality"]["rules"].append({"type": "null_pct", "column": "no_existe", "max": 1})
        errs, _ = semantic_checks(cfg)
        self.assertEqual(len(errs), 2)


class TestOutOfScope(unittest.TestCase):
    def test_skip_rows_and_zip_rejected(self):
        cfg = load_config(EXAMPLE, "dev")
        cfg["format"]["skip_rows"] = 1
        self.assertTrue(schema_errors(cfg))
        cfg = load_config(EXAMPLE, "dev")
        cfg["format"]["compression"] = "zip"
        self.assertTrue(schema_errors(cfg))


class TestLayout(unittest.TestCase):
    def test_compact_date(self):
        v = parse_partition_values("{periodo:YYYYMMDD}/", [{"name": "periodo", "type": "date", "from": "path"}], "20250531/a.csv")
        self.assertEqual(v, {"periodo": "2025-05-31"})

    def test_hive_style(self):
        v = parse_partition_values("year={YYYY}/month={MM}/day={DD}/", [{"name": "periodo", "type": "date", "from": "path"}], "year=2025/month=05/day=31/x.csv")
        self.assertEqual(v, {"periodo": "2025-05-31"})

    def test_mismatch(self):
        with self.assertRaises(ValueError):
            parse_partition_values("{periodo:YYYYMMDD}/", [], "2025-05-31/a.csv")


class TestTypes(unittest.TestCase):
    def test_values(self):
        self.assertTrue(check_value("decimal(5,2)", "123.45"))
        self.assertFalse(check_value("decimal(5,2)", "1234.5"))
        self.assertFalse(check_value("int", "3000000000"))
        self.assertTrue(check_value("bigint", "3000000000"))
        self.assertTrue(check_value("date", "20250531", date_fmt="yyyyMMdd"))
        self.assertFalse(check_value("date", "2025-13-01"))


class TestInferValidate(unittest.TestCase):
    def test_infer(self):
        with tempfile.TemporaryDirectory() as d:
            inf = infer_format(write_sample(d))
        self.assertEqual(inf["format"]["separator"], "|")
        self.assertTrue(inf["format"]["header"])
        types = {c["name"]: c["type"] for c in inf["schema"]}
        self.assertEqual(types, {"id_venta": "int", "cod_cliente": "string", "monto": "double",
                                 "fecha_venta": "date", "canal": "string"})

    def test_validate_ok_and_bad(self):
        cfg = load_config(EXAMPLE, "dev")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(validate_sample(cfg, write_sample(d))["errors"], [])
            bad = CSV + "x|C4|abc|2025-05-31|web\n4|C4|1.0|2025-05-31\n"
            rep = validate_sample(cfg, write_sample(d, bad, "bad.csv.gz"))
        joined = " ".join(rep["errors"])
        self.assertIn("id_venta", joined)
        self.assertIn("monto", joined)

    def test_header_missing_column(self):
        cfg = load_config(EXAMPLE, "dev")
        with tempfile.TemporaryDirectory() as d:
            rep = validate_sample(cfg, write_sample(d, "id_venta|cod_cliente\n1|C1\n"))
        self.assertTrue(any("faltan" in e for e in rep["errors"]))


class TestDDL(unittest.TestCase):
    def test_ddl(self):
        ddl = athena_ddl(load_config(EXAMPLE, "dev"), Names("acme-lake", "dev"))
        self.assertIn("`monto` decimal(18,2)", ddl)
        self.assertIn("PARTITIONED BY", ddl)
        self.assertIn("`periodo` date", ddl)
        self.assertIn("projection.periodo.type'='date'", ddl)
        self.assertIn("`cg_ingest_date` timestamp", ddl)


class TestTags(unittest.TestCase):
    TAGS = {"centro_costo": "cc-1", "owner": "eq", "unidad": "u", "tipo": "iniciativa",
            "proyecto_global": "datalab", "proyecto": "ingesta datalab"}

    def test_required_tags_in_schema(self):
        for k in REQUIRED_TAGS:
            cfg = load_config(EXAMPLE, "dev")
            del cfg["tags"][k]
            self.assertTrue(any(k in e for e in schema_errors(cfg)), k)

    def test_missing_tags_block(self):
        cfg = load_config(EXAMPLE, "dev")
        del cfg["tags"]
        self.assertTrue(schema_errors(cfg))

    def test_empty_value_rejected(self):
        cfg = load_config(EXAMPLE, "dev")
        cfg["tags"]["centro_costo"] = ""
        self.assertTrue(schema_errors(cfg))

    def test_job_name_stable_and_order_independent(self):
        a = dict(self.TAGS)
        b = dict(reversed(list(self.TAGS.items())))
        self.assertEqual(job_name(a), job_name(b))
        self.assertRegex(job_name(a), r"^cg3_ingest_[0-9a-f]{8}$")

    def test_job_name_changes_with_any_tag(self):
        base = job_name(self.TAGS)
        for k in self.TAGS:
            t = dict(self.TAGS)
            t[k] = t[k] + "x"
            self.assertNotEqual(job_name(t), base, k)

    def test_whitespace_normalized(self):
        t = dict(self.TAGS)
        t["owner"] = "  eq "
        self.assertEqual(tag_group_hash(t), tag_group_hash(self.TAGS))

    def test_aws_prefix_and_chars(self):
        errs, _ = tag_issues({**self.TAGS, "aws:x": "1"})
        self.assertTrue(errs)
        errs, _ = tag_issues({**self.TAGS, "unidad": "a<b>"})
        self.assertTrue(errs)

    def test_placeholder_warns(self):
        errs, warns = tag_issues({**self.TAGS, "owner": "CAMBIAR"})
        self.assertEqual(errs, [])
        self.assertTrue(warns)


class TestBuckets(unittest.TestCase):
    def test_names_follow_project_and_env(self):
        n = bucket_names("dev", "acme-lake")
        self.assertEqual(n, {"artifacts": "acme-lake-artifacts-dev", "input": "acme-lake-input-dev",
                             "logs_qa": "acme-lake-logs-qa-dev", "landing": "acme-lake-landing-dev",
                             "staging": "acme-lake-staging-dev", "analytics": "acme-lake-analytics-dev"})

    def test_anon_names(self):
        n = Names("acme-lake", "prd")
        self.assertEqual((n.anon_stack, n.anon_function), ("cg3-anon-acme-lake-prd", "cg3-anon-trigger-acme-lake-prd"))
        self.assertEqual((n.anon_job_role, n.anon_trigger_role), ("cg3-anon-job-acme-lake-prd", "cg3-anon-trigger-acme-lake-prd"))
        self.assertEqual((n.anon_schedule, n.anon_dlq), ("cg3-anon-reconcile-acme-lake-prd", "cg3-anon-dlq-acme-lake-prd"))
        self.assertEqual((n.anon_scheduler_role, n.anon_marker_rule), ("cg3-anon-scheduler-acme-lake-prd", "cg3-anon-marker-acme-lake-prd"))
        self.assertEqual((n.anon_secret, n.anon_key_alias), ("cg3/acme-lake/prd/anon-master", "alias/cg3-acme-lake-prd-anon"))
        self.assertEqual(n.anon_secret_version(3), "cg3/acme-lake/prd/anon-master/3")
        for bad in (0, -1, True, "1"):
            with self.assertRaises(ValueError):
                n.anon_secret_version(bad)
        self.assertEqual(n.anon_workgroup, "cg3-anon-wg-acme-lake-prd")
        self.assertEqual(n.analytics_db, "db_acme_lake_analytics_prd")
        self.assertEqual(n.anon_metrics_db, "cg3_anon_metrics_acme_lake_prd")
        self.assertNotIn("-", n.analytics_db + n.anon_metrics_db)                                       # Athena no admite guiones
        self.assertNotEqual(n.anon_metrics_db, n.metrics_db)                                            # independiente de la ingesta

    def test_anon_names_fit_aws_limits_with_longest_project_and_env(self):
        n = Names("a" * 24, "e" * 8)
        for attr in ("anon_stack", "anon_function", "anon_job_role", "anon_trigger_role", "anon_schedule", "anon_dlq",
                     "anon_scheduler_role", "anon_marker_rule", "anon_workgroup"):
            self.assertLessEqual(len(getattr(n, attr)), 64, attr)                                      # límite de IAM/Lambda/Scheduler
        self.assertLessEqual(len(n.analytics_db), 255)
        for role in ("staging", "analytics"):
            self.assertLessEqual(len(n.bucket(role)), 63)

    def test_anon_names_do_not_collide_with_ingestion(self):
        n = Names("acme-lake", "dev")
        ingestion = {n.stack, n.planner_function, n.workgroup, n.alerts_topic, n.schedule}
        anon = {n.anon_stack, n.anon_function, n.anon_job_role, n.anon_trigger_role, n.anon_schedule, n.anon_dlq,
                n.anon_scheduler_role, n.anon_marker_rule, n.anon_workgroup}
        self.assertFalse(ingestion & anon)

    def test_staging_override_is_accepted(self):
        self.assertEqual(Names("acme-lake", "dev", {"staging": "curado-compartido"}).bucket("staging"), "curado-compartido")

    def test_anon_job_name_differs_from_ingest_job_name(self):
        from cg3.tags import anon_job_name, job_name
        tags = {"centro_costo": "cc1", "owner": "o", "unidad": "u", "tipo": "t", "proyecto_global": "pg", "proyecto": "p"}
        self.assertTrue(anon_job_name(tags, "acme-lake/dev").startswith("cg3_anon_"))
        self.assertEqual(anon_job_name(tags, "acme-lake/dev")[len("cg3_anon_"):], job_name(tags, "acme-lake/dev")[len("cg3_ingest_"):])

    def test_derived_resource_names(self):
        n = Names("acme-lake", "prd")
        self.assertEqual((n.stack, n.planner_function, n.workgroup), ("cg3-acme-lake-prd",) * 1 + ("cg3-planner-acme-lake-prd", "cg3-acme-lake-prd"))
        self.assertEqual((n.landing_db, n.metrics_db), ("db_acme_lake_landing_prd", "cg3_metrics_acme_lake_prd"))
        self.assertEqual((n.alerts_topic, n.schedule), ("cg3-alerts-acme-lake-prd", "cg3-planner-cycle-acme-lake-prd"))
        self.assertNotIn("-", n.landing_db + n.metrics_db)                                              # Athena no admite guiones

    def test_projects_do_not_collide(self):
        a, b = Names("proy-a", "dev"), Names("proy-b", "dev")
        self.assertFalse(set(a.buckets.values()) & set(b.buckets.values()))
        for attr in ("stack", "planner_function", "landing_db", "metrics_db", "alerts_topic"):
            self.assertNotEqual(getattr(a, attr), getattr(b, attr))

    def test_placeholders_for_local_commands(self):
        n = Names(None, None)
        self.assertEqual(n.bucket("input"), "PROJECT-input-ENV")

    def test_invalid_values(self):
        for bad_env in ("Prod!", "", "demasiado-largo", "UPPER"):
            with self.assertRaises(ValueError):
                bucket_names(bad_env, "acme")
        for bad_proj in ("A", "ab", "-acme", "acme-", "Acme", "a_b_c", "x" * 25):
            with self.assertRaises(ValueError):
                Names(bad_proj, "dev")
        with self.assertRaises(ValueError):
            Names("acme", "dev", {"rol_inexistente": "otro-bucket"})
        with self.assertRaises(ValueError):
            Names("acme", "dev", {"input": "Mal_Nombre"})

    def test_overrides_replace_only_that_role(self):
        n = Names("acme", "dev", {"input": "datos-del-productor"})
        self.assertEqual(n.bucket("input"), "datos-del-productor")
        self.assertEqual(n.bucket("landing"), "acme-landing-dev")

    def test_source_and_target_bucket(self):
        cfg = load_config(EXAMPLE, "prd", "acme")
        b = bucket_names("prd", "acme")
        self.assertEqual(source_bucket(cfg, b), "acme-input-prd")
        self.assertEqual(target_bucket(cfg, b), "acme-landing-prd")
        cfg["target"]["bucket"] = "otro-bucket"                 # la config no puede elegir el bucket: se ignora
        cfg["source"]["bucket"] = "otro-bucket"
        self.assertEqual((source_bucket(cfg, b), target_bucket(cfg, b)), ("acme-input-prd", "acme-landing-prd"))

    def test_ddl_uses_landing_bucket_and_default_database(self):
        names = Names("acme", "prd")
        ddl = athena_ddl(load_config(EXAMPLE, "prd", "acme"), names)
        self.assertIn("LOCATION 's3://acme-landing-prd/ventas_diarias/'", ddl)
        self.assertIn("`db_acme_landing_prd`.`ventas_diarias`", ddl)
        cfg = load_config(EXAMPLE, "prd", "acme")
        cfg["target"]["catalog"]["database"] = "mi_base"
        self.assertIn("`mi_base`.`ventas_diarias`", athena_ddl(cfg, names))

    def test_substitute_vars(self):
        self.assertEqual(substitute_vars("a-${project}-${env}", "acme", "dev"), "a-acme-dev")
        self.assertEqual(substitute_vars("${project}/${env}", None, None), "PROJECT/ENV")


class TestCLI(unittest.TestCase):
    def test_init_validate_plan(self):
        with tempfile.TemporaryDirectory() as d:
            s = write_sample(d)
            self.assertEqual(main(["init", "ventas_x", "--sample", s, "--out", d]), 0)
            cfg = f"{d}/ventas_x.yaml"
            self.assertEqual(main(["validate", cfg, "--sample", s, "--path-example", "20250531/a.csv.gz", "--env", "dev"]), 0)
            self.assertEqual(main(["plan", cfg, "--env", "dev", "--path-example", "20250531/a.csv.gz"]), 0)
            self.assertEqual(main(["init", "ventas_x", "--sample", s, "--out", d]), 1)  # ya existe
            text = Path(cfg).read_text()
            for k in REQUIRED_TAGS:
                self.assertIn(k + ":", text)
            self.assertIn("CAMBIAR", text)

    def test_init_txt_sample_sets_format(self):
        with tempfile.TemporaryDirectory() as d:
            s = write_sample(d, name="datos.txt.gz")
            self.assertEqual(main(["init", "t_txt", "--sample", s, "--out", d]), 0)
            self.assertIn("txt", Path(d, "t_txt.yaml").read_text())
            self.assertEqual(main(["validate", f"{d}/t_txt.yaml", "--sample", s]), 0)


if __name__ == "__main__":
    unittest.main()


class TestConfigTrustCli(unittest.TestCase):
    """A1/A2 en el CLI: `validate` rechaza antes de desplegar lo que el Planner rechazaría."""

    def errors(self, mutate):
        cfg = load_config(EXAMPLE, "dev")
        mutate(cfg)
        e = schema_errors(cfg)
        return e or semantic_checks(cfg)[0]

    def test_schema_no_longer_allows_bucket_overrides(self):
        self.assertTrue(self.errors(lambda c: c["target"].update(bucket="otro")))
        self.assertTrue(self.errors(lambda c: c["source"].update(bucket="otro")))

    def test_dangerous_prefixes_and_names(self):
        for name, mut in {"traversal": lambda c: c["target"].update(prefix="a/../b"),
                          "vacío": lambda c: c["target"].update(prefix=""),
                          "raíz": lambda c: c["target"].update(prefix="/"),
                          "reservado": lambda c: c["target"].update(prefix="cg3/state"),
                          "espacio": lambda c: c["target"].update(prefix="a b"),
                          "origen ..": lambda c: c["source"].update(prefix="../x")}.items():
            self.assertTrue(self.errors(mut), name)
        self.assertEqual(self.errors(lambda c: c["target"].update(prefix="datos/ventas_diarias")), [])

    def test_validators_agree_between_cli_and_job(self):
        """cg3.buckets (CLI y Planner) y cg3job.plan (job) implementan la misma regla: no pueden divergir."""
        import sys
        sys.path.insert(0, str(ROOT / "job"))
        from cg3job import plan as jp
        from cg3.buckets import check_prefix, check_tabla, prefixes_overlap
        for p in ["a", "a/b", "/a/", "ventas_diarias", "a=1/b-2", "", "/", "..", "a/..", "a//b", ".", "cg3", "cg3/x", "a b", "a\\b",
                  "ñ", "a/./b", "-a", "x" * 300, None, 5]:
            for reserve in (True, False):
                def run(fn):
                    try:
                        return fn(p, "x", reserve)
                    except (ValueError, jp.PlanError):
                        return None
                self.assertEqual(run(check_prefix), run(jp.check_prefix), f"{p!r} reserve={reserve}")
        for t in ["ventas", "a", "Ventas", "a-b", "a" * 64, "t_1", "../x", "", None, "ñ"]:
            def run_t(fn):
                try:
                    return fn(t)
                except (ValueError, jp.PlanError):
                    return None
            self.assertEqual(run_t(check_tabla), run_t(jp.check_tabla), f"{t!r}")
        for a, b in [("a", "a"), ("a/b", "a"), ("a", "a/b"), ("a", "ab"), ("a/b", "a/c")]:
            self.assertEqual(prefixes_overlap(a, b), jp.prefixes_overlap(a, b))
        self.assertTrue(prefixes_overlap("a/b", "a"))
        self.assertFalse(prefixes_overlap("a", "ab"))


class AyudaYErroresTest(unittest.TestCase):
    """Los errores de rutas y argumentos explican cómo se resuelven las rutas y muestran ejemplos."""

    def _run(self, argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = main(argv)
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def test_muestra_inexistente_explica_rutas_y_da_ejemplos(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err = self._run(["init", "t", "--sample", "no_existe.csv.gz", "--out", d])
        self.assertEqual(rc, 2)
        self.assertIn("no se encontró el archivo de muestra", err)
        self.assertIn("no_existe.csv.gz", err)
        self.assertIn("Directorio actual", err)
        self.assertIn("absolutas o relativas", err)
        self.assertIn("cg3 init ventas_diarias --sample", err)

    def test_muestra_fuera_del_proyecto_con_ruta_absoluta_funciona(self):
        with tempfile.TemporaryDirectory() as ext, tempfile.TemporaryDirectory() as out:
            s = write_sample(ext)                      # archivo en otra carpeta, ruta absoluta
            self.assertEqual(self._run(["init", "ventas_x", "--sample", s, "--out", out])[0], 0)

    def test_carpeta_en_vez_de_archivo(self):
        with tempfile.TemporaryDirectory() as d:
            rc, _, err = self._run(["validate", str(EXAMPLE), "--sample", d])
        self.assertEqual(rc, 2)
        self.assertIn("es una carpeta", err)

    def test_yaml_inexistente(self):
        rc, _, err = self._run(["validate", "ingestas/no_existe.yaml"])
        self.assertEqual(rc, 2)
        self.assertIn("no se encontró el YAML de la ingesta", err)
        self.assertIn("cg3 validate ingestas/ventas_diarias.yaml", err)

    def test_argumento_faltante_muestra_ejemplos(self):
        rc, _, err = self._run(["init", "ventas"])
        self.assertEqual(rc, 2)
        self.assertIn("--sample", err)
        self.assertIn("Ejemplos:", err)
        self.assertIn("cg3 init --help", err)

    def test_help_documenta_rutas(self):
        rc, out, _ = self._run(["init", "--help"])
        self.assertEqual(rc, 0)
        self.assertIn("fuera del proyecto", out)
        self.assertIn("Ejemplos:", out)

