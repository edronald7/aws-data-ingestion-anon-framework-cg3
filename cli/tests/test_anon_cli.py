"""`cg3 anon` sin AWS: init, validate, plan, preview, DDL, sugerencias y construcción de artefactos."""
import contextlib
import io
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

from cg3 import anonconfig as ac
from cg3 import anonlocal as L
from cg3 import build
from cg3.anonddl import analytics_ddl
from cg3.anonsuggest import suggest, synthetic
from cg3.buckets import Names
from cg3.cli import main

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "clientes_360.anon.yaml"
INGESTA = ROOT / "examples" / "ventas_diarias.yaml"
N = Names("acme-lake", "dev")
CSV = "rut,email,telefono_contacto,direccion,monto,fecha\n12.345.678-K,Ana@X.co,987 654 321,Calle 1,10.5,2025-06-01\n12345678k,ana@x.co,+51 987654321,Calle 1,20.0,2025-06-02\n"


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(argv)
    return rc, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="cg3anoncli-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.csv = self.d / "muestra.csv"
        self.csv.write_text(CSV, encoding="utf-8")

    def init(self, *extra, nombre="clientes_360"):
        rc, out, err = run(["anon", "init", nombre, "--out", str(self.d), *extra])
        return rc, out, err, self.d / f"{nombre}.yaml"


class InitTest(Base):
    def test_from_sample_creates_a_valid_config_with_suggestions(self):
        rc, out, err, path = self.init("--from-sample", str(self.csv), "--layer", "staging", "--partitions", "periodo")
        self.assertEqual(rc, 0, err)
        text = path.read_text(encoding="utf-8")
        cfg = yaml.safe_load(text)
        self.assertTrue(cfg["privacy"]["require_classification"])
        self.assertEqual(cfg["quality"]["leak_scan"], "fail")
        errs, warns = ac.validate(cfg)
        self.assertEqual([e.split(":")[0] for e in errs], ["columns.monto", "columns.fecha"])   # solo lo que no parece personal exige confirmarlo
        self.assertIn("exige declarar `classification`", errs[0])
        self.assertIn("NO parece un dato personal", text)                          # y el YAML lo dice
        for c in cfg["columns"]:
            if c["name"] in ("monto", "fecha"):
                c["classification"] = "interno"                                    # la persona lo revisa y lo confirma
        errs, warns = ac.validate(cfg)
        self.assertEqual(errs, [])
        self.assertTrue(any("CAMBIAR" in w for w in warns))                       # los tags quedan por completar
        by = {c["name"]: c for c in cfg["columns"]}
        self.assertEqual((by["rut"]["action"], by["rut"]["domain"], by["rut"]["normalizer"]), ("hash", "persona_id", "alnum_upper"))
        self.assertEqual((by["email"]["action"], by["email"]["classification"]), ("hash", "pii"))
        self.assertEqual(by["telefono_contacto"]["normalizer"], {"type": "phone"})
        self.assertEqual(by["direccion"]["action"], "drop")
        self.assertEqual((by["monto"]["action"], by["monto"]["type"]), ("keep", "double"))
        self.assertEqual(by["periodo"], {"name": "periodo", "action": "keep", "type": "string"})
        self.assertEqual((cfg["source"]["layer"], cfg["source"]["marker"], cfg["source"]["partitions"]), ("staging", "_SUCCESS", ["periodo"]))
        self.assertIn("SUGERENCIAS", text)
        self.assertIn("revíselo", text)

    def test_from_ingesta_uses_landing_and_the_ingestions_prefix_partitions_and_types(self):
        ing = yaml.safe_load(INGESTA.read_text(encoding="utf-8"))
        ing["schema"].append({"name": "rut_cliente", "type": "string"})
        p = self.d / "ing.yaml"
        p.write_text(yaml.safe_dump(ing, sort_keys=False), encoding="utf-8")
        rc, out, err, path = self.init("--from-ingesta", str(p), "--env", "dev", "--project", "acme-lake")
        self.assertEqual(rc, 0, err)
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual((cfg["source"]["layer"], cfg["source"]["prefix"], cfg["source"]["partitions"]), ("landing", "ventas_diarias", ["periodo"]))
        self.assertNotIn("marker", cfg["source"])                                  # landing: el marcador por defecto es _CG3_SUCCESS
        by = {c["name"]: c for c in cfg["columns"]}
        self.assertEqual(by["rut_cliente"]["action"], "hash")
        self.assertEqual(by["periodo"]["type"], "date")
        self.assertIn("cg_ingest_date", by)                                        # la ingesta lo agrega a los archivos
        errs = ac.validate(cfg)[0]
        self.assertTrue(errs and all("exige declarar `classification`" in e for e in errs))     # init obliga a revisar cada columna
        for c in cfg["columns"]:
            if c["action"] == "keep" and c["name"] != "periodo":
                c["classification"] = "interno"
        self.assertEqual(ac.validate(cfg)[0], [])
        self.assertEqual({t for t in cfg["tags"].values()} - {"CAMBIAR"}, {t for t in ing["tags"].values() if t != "CAMBIAR"} & set(cfg["tags"].values()))

    def test_from_columns_marks_unknown_types_as_dropped(self):
        rc, out, err, path = self.init("--columns", "rut,saldo", "--layer", "landing")
        self.assertEqual(rc, 0, err)
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual({c["name"]: c["action"] for c in cfg["columns"]}, {"rut": "hash", "saldo": "drop"})
        self.assertIn("tipo no soportado o desconocido", path.read_text(encoding="utf-8"))

    def test_errors(self):
        self.assertEqual(self.init("--layer", "staging")[0], 2)                                              # sin fuente
        self.assertEqual(self.init("--columns", "a", "--from-sample", str(self.csv), "--layer", "staging")[0], 2)
        self.assertEqual(self.init("--columns", "a")[0], 2)                                                   # sin capa
        self.assertEqual(self.init("--columns", "a", "--layer", "staging", "--prefix", "../x")[0], 2)
        self.assertEqual(self.init("--from-sample", str(self.d / "no_existe.csv"), "--layer", "staging")[0], 2)
        self.assertEqual(self.init("--columns", "a,b", "--layer", "staging")[0], 0)
        rc, _, err, _ = self.init("--columns", "a,b", "--layer", "staging")
        self.assertEqual(rc, 1)                                                                               # ya existe
        self.assertIn("--force", err)
        self.assertEqual(self.init("--columns", "a,b", "--layer", "staging", "--force")[0], 0)
        self.assertEqual(self.init("--columns", "a", "--layer", "staging", nombre="Mal Nombre")[0], 2)


class ValidatePlanPreviewTest(Base):
    def test_validate_ok_and_errors(self):
        rc, out, _ = run(["anon", "validate", str(EXAMPLE), "--env", "dev"])
        self.assertEqual((rc, "VÁLIDO" in out), (0, True))
        bad = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
        bad["columns"][0].pop("domain")
        p = self.d / "mala.yaml"
        p.write_text(yaml.safe_dump(bad), encoding="utf-8")
        rc, out, _ = run(["anon", "validate", str(p)])
        self.assertEqual(rc, 1)
        self.assertIn("columns.0 (documento)", out)
        self.assertIn("'domain' is a required property", out)                       # el motivo real, no «no es válida con ningún esquema»
        self.assertNotIn("any of the given schemas", out)
        bad["columns"][0].update(domain="persona_id", action="encrypt")
        p.write_text(yaml.safe_dump(bad), encoding="utf-8")
        self.assertIn("acción inválida 'encrypt' (válidas: keep, drop, redact, hash)", run(["anon", "validate", str(p)])[1])
        self.assertEqual(run(["anon", "validate", str(self.d / "no_existe.yaml")])[0], 2)

    def test_validate_against_a_sample_reports_missing_and_unlisted_columns(self):
        cfg = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
        cfg["columns"] = [{"name": "rut", "action": "hash", "domain": "persona_id", "normalizer": "alnum_upper"},
                          {"name": "saldo", "action": "keep"}, {"name": "monto", "action": "keep"}]
        cfg["source"]["partitions"] = []
        p = self.d / "c.yaml"
        p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        rc, out, _ = run(["anon", "validate", str(p), "--sample", str(self.csv)])
        self.assertEqual(rc, 1)
        self.assertIn("'saldo' tiene regla y no está en la muestra", out)
        self.assertIn("'email' de la muestra no tiene regla: NO llegará a analytics", out)

    def test_plan_shows_the_whole_picture(self):
        rc, out, _ = run(["anon", "plan", str(EXAMPLE), "--env", "dev", "--project", "acme-lake"])
        self.assertEqual(rc, 0)
        for s in ("staging  ->  bucket acme-lake-staging-dev", "marcador: _SUCCESS", "s3://acme-lake-analytics-dev/clientes_360/periodo=<valor>/",
                  "db_acme_lake_analytics_dev.clientes_360", "cg3_anon_", "cg3/acme-lake/dev/anon-master/1", "documento: hash dominio=persona_id",
                  "direccion: drop [pii]", "periodo: partición", "CREATE EXTERNAL TABLE"):
            self.assertIn(s, out)
        rc, out, _ = run(["anon", "plan", str(EXAMPLE), "--env", "dev", "--project", "acme-lake", "--ddl-only"])
        self.assertTrue(out.startswith("CREATE EXTERNAL TABLE"))

    def test_preview_with_synthetic_data_never_shows_the_original_hashed_values(self):
        rc, out, _ = run(["anon", "preview", str(EXAMPLE), "--rows", "6"])
        self.assertEqual(rc, 0)
        self.assertIn("SINTÉTICOS", out)
        self.assertIn("DEMOSTRACIÓN", out)
        out_section = out.split("Salida (lo que llegaría a analytics):")[1].split("No llegan a analytics")[0]
        self.assertNotIn("Persona", out_section)                                   # los emails de entrada no aparecen en la salida
        self.assertRegex(out_section, r"[0-9a-f]{16}…")
        self.assertIn("***", out_section)                                          # redact
        self.assertNotIn("direccion", out_section)                                 # drop: ni la columna aparece en la salida
        self.assertIn("No llegan a analytics (drop): direccion", out)
        self.assertIn("producidos por valores escritos de forma distinta", out)    # el normalizador une 'Persona' y 'persona'

    def test_preview_with_a_local_sample_uses_its_values_and_a_random_key_each_time(self):
        cfg = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
        cfg["columns"] = [{"name": "rut", "action": "hash", "domain": "persona_id", "normalizer": "alnum_upper"},
                          {"name": "email", "action": "hash", "domain": "email", "normalizer": "email"},
                          {"name": "direccion", "action": "drop"}, {"name": "monto", "action": "keep"}]
        cfg["source"]["partitions"] = []
        p = self.d / "c.yaml"
        p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        rc, a, _ = run(["anon", "preview", str(p), "--sample", str(self.csv)])
        self.assertEqual(rc, 0)
        self.assertIn("muestra local", a)
        self.assertIn("12.345.678-K", a.split("Salida")[0])                         # la entrada es la muestra
        self.assertIn("2 token(s) producidos por valores escritos de forma distinta", a)
        _, b, _ = run(["anon", "preview", str(p), "--sample", str(self.csv)])
        tok = lambda t: re.findall(r"[0-9a-f]{16}…", t.split("Salida")[1])      # noqa: E731
        self.assertNotEqual(tok(a), tok(b))                                        # llave de demostración distinta en cada ejecución


class HelpersTest(unittest.TestCase):
    def test_suggestions(self):
        self.assertEqual(suggest("rut_cliente")["domain"], "persona_id")
        self.assertEqual(suggest("Correo_Contacto")["domain"], "email")
        self.assertEqual(suggest("imei")["normalizer"], "digits")
        self.assertEqual(suggest("direccion_envio")["action"], "drop")
        self.assertEqual(suggest("numero_tarjeta")["classification"], "sensible")
        self.assertIsNone(suggest("monto_total"))
        self.assertEqual(suggest("dni", "double")["action"], "drop")               # un double no es estable como texto: no se hashea

    def test_synthetic_values_repeat_the_person_in_another_format(self):
        a, b = synthetic("rut", "string", 1), synthetic("rut", "string", 2)
        self.assertNotEqual(a, b)
        self.assertEqual(re.sub(r"[^0-9A-Za-z]", "", a).upper(), re.sub(r"[^0-9A-Za-z]", "", b).upper())
        e1, e2 = synthetic("email", "string", 1), synthetic("email", "string", 2)
        self.assertNotEqual(e1, e2)
        self.assertEqual(e1.strip().lower(), e2.strip().lower())                   # misma persona, otro formato
        self.assertIsInstance(synthetic("monto", "double", 3), float)
        self.assertRegex(synthetic("fecha", "date", 4), r"2025-06-\d\d")

    def test_glue_types(self):
        for src, exp in {"string": "string", "INT": "int", "integer": "int", "varchar(20)": "string", "decimal(10,2)": "decimal(10,2)",
                         "array<string>": None, "struct<a:int>": None, "binary": None, "timestamp": "timestamp"}.items():
            self.assertEqual(L.glue_type(src), exp, src)

    def test_columns_from_glue(self):
        class G:
            def get_table(self, DatabaseName, Name):
                return {"Table": {"StorageDescriptor": {"Columns": [{"Name": "rut", "Type": "string"}, {"Name": "x", "Type": "map<string,int>"}]},
                                  "PartitionKeys": [{"Name": "periodo", "Type": "date"}]}}
        r = L.columns_from_glue(G(), "db", "t")
        self.assertEqual(r["columns"], [{"name": "rut", "type": "string"}, {"name": "x", "type": None}])
        self.assertEqual((r["partitions"], r["part_types"]), (["periodo"], {"periodo": "date"}))


class DdlTest(unittest.TestCase):
    def cfg(self):
        return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))

    def test_types_come_from_the_config_and_hash_or_redact_are_strings(self):
        d = analytics_ddl(self.cfg(), N)
        self.assertIn("`monto_total` double COMMENT 'clasificacion=interno'", d)
        self.assertIn("`documento` string COMMENT 'clasificacion=pii'", d)
        self.assertNotIn("direccion", d)
        self.assertIn("PARTITIONED BY (\n  `periodo` date\n)", d)
        self.assertIn("projection.periodo.type'='date'", d)
        self.assertIn("LOCATION 's3://acme-lake-analytics-dev/clientes_360/'", d)

    def test_renamed_columns_use_the_output_name(self):
        c = self.cfg()
        c["columns"][0]["as"] = "documento_tok"
        self.assertIn("`documento_tok` string", analytics_ddl(c, N))

    def test_missing_types_and_unsupported_partition_types_are_explained(self):
        c = self.cfg()
        c["columns"][5].pop("type")
        with self.assertRaises(ValueError) as cm:
            analytics_ddl(c, N)
        self.assertIn("monto_total", str(cm.exception))
        c = self.cfg()
        c["columns"][6]["type"] = "boolean"
        with self.assertRaises(ValueError):
            analytics_ddl(c, N)

    def test_string_partitions_ask_for_msck(self):
        c = self.cfg()
        c["columns"][6]["type"] = "string"
        d = analytics_ddl(c, N)
        self.assertIn("MSCK REPAIR TABLE", d)
        self.assertNotIn("projection.enabled", d)


class BuildTest(unittest.TestCase):
    def test_artifacts_have_exactly_the_expected_modules(self):
        dist = ROOT / "anon" / "dist"
        self.addCleanup(shutil.rmtree, dist, True)
        out = build.build_anon(ROOT, install_deps=lambda target: (target / "yaml").mkdir())
        job = zipfile.ZipFile(out["job_zip"]).namelist()
        self.assertIn("cg3anon/runner.py", job)
        self.assertIn("cg3anon/exprs.py", job)
        trig = zipfile.ZipFile(out["trigger_zip"]).namelist()
        mods = {n.split("/")[1][:-3] for n in trig if n.startswith("cg3anon/") and n.endswith(".py")}
        self.assertEqual(mods, set(build.TRIGGER_MODULES))
        self.assertNotIn("cg3anon/runner.py", trig)                                # el trigger no lleva Spark
        self.assertEqual({n for n in trig if n.startswith("cg3/")}, {"cg3/__init__.py", "cg3/tags.py", "cg3/buckets.py"})
        self.assertTrue(out["job_script"].exists())

    def test_python_and_shell_builders_agree_on_the_trigger_modules(self):
        sh = (ROOT / "anon" / "build_trigger.sh").read_text(encoding="utf-8")
        self.assertEqual(tuple(re.search(r'MODULES="([^"]+)"', sh).group(1).split()), build.TRIGGER_MODULES)


if __name__ == "__main__":
    unittest.main()
