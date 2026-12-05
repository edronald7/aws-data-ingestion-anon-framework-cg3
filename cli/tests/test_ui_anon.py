"""`cg3 ui anon`: modo, conexión con la puerta de la anonimización y las rutas /api/anon/* (servidor HTTP real contra moto aislado)."""
import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

try:
    import boto3
    from moto import mock_aws
except ImportError:  # extras opcionales
    raise unittest.SkipTest("boto3/moto no instalados")

import yaml

try:
    import aws_guard
    import anon_template_fixture as FX
    import test_wizard_anon as TA
except ImportError:
    from tests import aws_guard
    from tests import anon_template_fixture as FX
    from tests import test_wizard_anon as TA

from cg3 import anon_aws as A
from cg3 import aws, ui, uiconn
from cg3.anonlib import core
from cg3.buckets import Names

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "clientes_360.anon.yaml"
INGESTA = ROOT / "examples" / "ventas_diarias.yaml"
N = Names("acme-lake", "dev")
ART, LOGS = N.bucket("artifacts"), N.bucket("logs_qa")
_saved: dict = {}


def setUpModule():
    _saved.update(aws_guard.isolate())


def tearDownModule():
    aws_guard.restore(_saved)


def example_text(**mut) -> str:
    cfg = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    for fn in mut.values():
        fn(cfg)
    return yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)


class Base(unittest.TestCase):
    mode = "anon"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        (tmp / "aws_config").write_text("[profile plano]\nregion = eu-west-1\n")
        (tmp / "aws_credentials").write_text("[plano]\naws_access_key_id = testing\naws_secret_access_key = testing\n")
        self.env = mock.patch.dict("os.environ", {"AWS_CONFIG_FILE": str(tmp / "aws_config"), "AWS_SHARED_CREDENTIALS_FILE": str(tmp / "aws_credentials"),
                                                  "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1"})
        self.env.start()
        self.moto = mock_aws()
        self.moto.start()
        aws_guard.assert_moto()
        self.s3 = boto3.client("s3", region_name="us-east-1")
        (tmp / "cg3.toml").write_text('project = "acme-lake"\n')
        self.token = "tok"
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.token, None, None, None, str(tmp / "cg3.toml"), self.mode))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.responses: list[str] = []

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.moto.stop()
        self.env.stop()
        self.tmp.cleanup()

    def post(self, path, body=None, token="tok"):
        req = urllib.request.Request(self.base + path, json.dumps(body or {}).encode(),
                                     {"Content-Type": "application/json", **({"X-CG3-Token": token} if token else {})})
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read()
                self.responses.append(raw.decode())
                return r.status, json.loads(raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def api(self, sub, body=None):
        return self.post(f"/api/anon/{sub}", {"env": "dev", **(body or {})})[1]

    def connect(self, installed=True):
        info = {"installed": installed, "partial": not installed, "stack_status": "CREATE_COMPLETE" if installed else None,
                "missing": [] if installed else [{"group": "Stack", "label": f"Stack {N.anon_stack}", "detail": "no existe"}],
                "layers": ["landing", "staging"], "key_versions": [1]}
        with mock.patch.object(uiconn, "check_anon_install", return_value=info):
            return self.post("/api/connect", {"profile": "", "region": "us-east-1", "env": "dev"})[1]

    def seed(self):
        """Artifacts con una anonimización desplegada y estado en logs-qa."""
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")
        self.s3.create_bucket(Bucket=LOGS)
        self.s3.put_object(Bucket=ART, Key=A.config_key("clientes_360"), Body=example_text().encode())
        put = lambda k, d: self.s3.put_object(Bucket=LOGS, Key=k, Body=json.dumps(d).encode())      # noqa: E731
        put("cg3/anon/state/clientes_360/periodo=2025-06-01.json", {"estado": "SUCCEEDED", "fingerprint": "f1"})
        put("cg3/anon/attempts/clientes_360/periodo=2025-06-02.json", {"fingerprint": "f2", "attempts": 3, "last_attempt": "2026-11-17T10:00:00Z"})


class ModeAndConnectionTest(Base):
    def test_mode_and_route_separation(self):
        self.assertEqual(self.post("/api/mode")[1], {"mode": "anon"})
        for path in ("/api/ingestas", "/api/validate", "/api/deploy", "/api/sample/infer"):
            r = self.post(path, {"env": "dev"})[1]
            self.assertEqual(r["code"], "modo", path)                                                 # las rutas de la ingesta no existen aquí

    def test_anon_routes_do_not_exist_in_the_ingestion_ui(self):
        self.mode = "ingesta"
        self.tearDown()
        self.setUp()
        self.assertEqual(self.post("/api/mode")[1], {"mode": "ingesta"})
        self.assertEqual(self.post("/api/anon/list", {"env": "dev"})[1]["code"], "modo")

    def test_token_is_still_required(self):
        code, body = self.post("/api/anon/parse", {"yaml": ""}, token=None)
        self.assertEqual(code, 403)
        self.assertEqual(self.post("/api/anon/parse", {"yaml": ""}, token="otro")[0], 403)

    def test_connect_checks_the_anonymization_install_and_opens_the_gate(self):
        r = self.connect()
        self.assertTrue(r["ok"])
        self.assertEqual(r["install"]["layers"], ["landing", "staging"])
        self.assertEqual(r["install"]["hints"][0]["command"], "cg3 wizard")
        self.assertEqual(r["install"]["hints"][1]["command"], "cg3 anon bootstrap --env dev --layers landing,staging --yes")

    def test_not_installed_closes_the_gate_and_says_it_is_the_anonymization(self):
        r = self.connect(installed=False)
        self.assertFalse(r["ok"])
        self.assertIn("La anonimización del proyecto", r["problem"]["title"])
        self.assertEqual(self.api("list")["code"], "no_conectado")
        self.assertEqual(self.api("keys/status")["code"], "no_conectado")

    def test_the_real_check_reports_a_missing_stack(self):
        # moto no puede describir stacks sin una dependencia opcional suya: se usan los clientes falsos del asistente
        with mock.patch("cg3.wizard_core.make_clients", return_value=TA.clients(anon_installed=False)):
            r = self.post("/api/connect", {"profile": "", "region": "us-east-1", "env": "dev"})[1]
        self.assertFalse(r["ok"])
        self.assertEqual(r["problem"]["code"], "no_instalado")
        self.assertIn(f"Stack CloudFormation {N.anon_stack}", " ".join(m["label"] for m in r["install"]["missing"]))
        self.assertEqual(r["install"]["layers"], ["landing"])
        self.assertEqual(r["install"]["key_versions"], [])

    def test_static_index_is_served_with_the_token(self):
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn(b"tok", r.read())


class LocalRoutesTest(Base):
    def test_parse_validate_and_dump(self):
        r = self.api("parse", {"yaml": example_text()})
        self.assertEqual((r["errors"], r["config"]["nombre"]), ([], "clientes_360"))
        bad = self.api("validate", {"yaml": example_text(a=lambda c: c["columns"][0].pop("domain"))})
        self.assertIn("'domain' is a required property", " ".join(bad["errors"]))
        self.assertNotIn("any of the given schemas", " ".join(bad["errors"]))
        self.assertEqual(self.api("validate", {"yaml": example_text()})["text"], "config válida")
        dumped = self.api("dump", {"config": r["config"]})["yaml"]
        self.assertEqual(yaml.safe_load(dumped), r["config"])
        self.assertIn("error", self.api("dump", {}))
        self.assertIn("error", self.api("parse", {"yaml": "- no es un objeto"}))

    def test_suggest_marks_what_it_guessed(self):
        r = self.api("suggest", {"columns": [{"name": "rut_cliente", "type": "string"}, {"name": "monto", "type": "double"},
                                             {"name": "NombreCliente", "type": "string"}, {"name": "dni", "type": "double"}]})
        by = {c["name"]: c for c in r["columns"]}
        self.assertEqual((by["rut_cliente"]["action"], by["rut_cliente"]["domain"], by["rut_cliente"]["sugerida"]), ("hash", "persona_id", True))
        self.assertEqual((by["monto"]["action"], by["monto"]["sugerida"]), ("keep", False))
        self.assertEqual(by["NombreCliente"]["action"], "drop")
        self.assertEqual(by["dni"]["action"], "drop")                                                    # un double no se hashea

    def test_columns_from_an_uploaded_sample(self):
        csv = "Rut,Correo,Monto\n12.345.678-K,a@b.example,10.5\n".encode()
        r = self.api("from-sample", {"data": base64.b64encode(csv).decode(), "filename": "m.csv"})
        names = [c["name"] for c in r["columns"]]
        self.assertEqual(names, ["rut", "correo", "monto"])
        self.assertEqual([c["action"] for c in r["columns"]], ["hash", "hash", "keep"])
        self.assertNotIn("12.345.678-K", json.dumps(r))                                                  # los valores de la muestra no vuelven

    def test_preview_with_synthetic_data_uses_a_demo_key(self):
        r = self.api("preview", {"yaml": example_text(), "rows": 6})
        self.assertEqual((r["errors"], r["origen"], r["demo_key"]), ([], "sintetico", True))
        self.assertEqual(r["columnas_salida"], ["documento", "email", "telefono", "segmento", "monto_total"])
        self.assertEqual(r["descartadas"], ["direccion"])
        for row in r["salida"]:
            self.assertRegex(row["documento"], r"^[0-9a-f]{64}$")
            self.assertEqual(row["segmento"], "***")
            self.assertNotIn("direccion", row)
        self.assertGreater(r["tokens_unidos"], 0)
        self.assertNotEqual(self.api("preview", {"yaml": example_text()})["salida"][0]["documento"], r["salida"][0]["documento"])   # llave distinta cada vez

    def test_preview_with_an_uploaded_sample_stays_in_memory_and_caps_rows(self):
        cfg = example_text(a=lambda c: c.update(columns=[{"name": "rut", "action": "hash", "domain": "persona_id", "normalizer": "alnum_upper"},
                                                         {"name": "monto", "action": "keep"}], source={"layer": "staging", "prefix": "x", "marker": "_SUCCESS"}))
        csv = "rut,monto\n" + "\n".join(f"{i}-K,{i}" for i in range(200))
        r = self.api("preview", {"yaml": cfg, "rows": 999, "data": base64.b64encode(csv.encode()).decode(), "filename": "m.csv"})
        self.assertEqual((r["origen"], len(r["salida"])), ("muestra", 50))
        self.assertEqual(r["entrada"][0], {"rut": "0-K", "monto": "0"})

    def test_preview_and_plan_refuse_an_invalid_config(self):
        bad = example_text(a=lambda c: c["privacy"].update(key_version=0))
        for sub in ("preview", "plan"):
            self.assertTrue(self.api(sub, {"yaml": bad})["errors"], sub)

    def test_plan_has_text_and_ddl_and_explains_missing_types(self):
        r = self.api("plan", {"yaml": example_text()})
        self.assertIn("cg3_anon_", r["text"])
        self.assertIn("CREATE EXTERNAL TABLE", r["ddl"])
        self.assertIsNone(r["ddl_error"])
        r = self.api("plan", {"yaml": example_text(a=lambda c: c["columns"][5].pop("type"))})
        self.assertIsNone(r["ddl"])
        self.assertIn("monto_total", r["ddl_error"])

    def test_dry_run_deploy_needs_no_connection_and_writes_nothing(self):
        r = self.api("deploy", {"yaml": example_text()})
        self.assertEqual(r["desplegado"], False)
        self.assertIn("Simulación", r["text"])
        self.assertIn("CREATE EXTERNAL TABLE", r["text"])
        r = self.api("deploy", {"yaml": example_text(a=lambda c: c["tags"].update(owner="CAMBIAR"))})
        self.assertIn("CAMBIAR", " ".join(r["errors"]))

    def test_preview_and_plan_accept_step_normalizers_including_regex_steps(self):
        steps = ["digits", "strip_leading_zeros", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}]
        regex_steps = ["trim", {"replace": {"pattern": "[^0-9]", "with": ""}}, {"pad_left": {"width": 8}}]            # usa `re`: corre en el proceso aparte
        for norm in (steps, regex_steps):
            cfg = example_text(a=lambda c, n=norm: c.update(source={"layer": "staging", "prefix": "x", "marker": "_SUCCESS"}, columns=[
                {"name": "doc", "action": "hash", "domain": "persona_id", "normalizer": n, "classification": "pii"},
                {"name": "monto", "action": "keep", "classification": "interno"}]))
            csv = base64.b64encode(b"doc,monto\n01234567,1\n1234567,2\n0,3\n").decode()
            r = self.api("preview", {"yaml": cfg, "data": csv, "filename": "m.csv"})
            self.assertEqual(r["errors"], [], norm)
            docs = [x["doc"] for x in r["salida"]]
            self.assertEqual(docs[0], docs[1])                                                                          # mismo número, distinto formato
            self.assertRegex(docs[0], r"^[0-9a-f]{64}$")
            if norm is steps:
                self.assertIsNone(docs[2])                                                                              # «0» es basura: nulo, no token
            plan = self.api("plan", {"yaml": cfg})
            self.assertIn("normalizador=" + " → ".join(s if isinstance(s, str) else next(iter(s)) for s in norm), plan["text"])

    def test_the_editor_edits_step_lists_and_guards_changes_to_deployed_normalizers(self):
        text = (Path(ui.WEB) / "js" / "views" / "anon_editor.js").read_text(encoding="utf-8")
        for needle in ("por pasos…", "stepsEditor", "Cambia los tokens de esta columna", "try-normalizers", "dp-ack", "markDeployed",
                       "/api/anon/templates", "templateInfo", "Pasar a la versión vigente"):
            self.assertIn(needle, text)

    def test_try_normalizers_compares_the_deployed_and_the_edited_sequence(self):
        old, new = ["digits"], ["digits", "strip_leading_zeros", {"pad_left": {"width": 6}}, {"null_if": ["000000"]}]
        r = self.api("try-normalizers", {"values": ["0012-3", "N/A", "000"], "normalizers": [new, old]})
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["resultados"][0], ["000123", "00123"])
        self.assertEqual(r["resultados"][1], [None, None])                      # sin dígitos queda vacío: nulo
        self.assertEqual(r["resultados"][2], [None, "000"])                     # el «000» es basura solo con la secuencia nueva

    def test_templates_route_lists_the_catalog_read_only(self):
        with FX.patched():
            r = self.api("templates", {})
        rows = {x["alias"]: x for x in r["plantillas"]}
        self.assertEqual(sorted(rows), ["doc_demo", "tel_demo"])
        self.assertEqual((rows["doc_demo"]["tipo"], rows["doc_demo"]["vigente"]), ("documento", 1))
        self.assertEqual(rows["doc_demo"]["versiones"]["1"]["steps"][:2], ["trim", "digits"])
        self.assertTrue(rows["doc_demo"]["versiones"]["1"]["ejemplos"])
        with FX.patched({}):
            self.assertEqual(self.api("templates", {})["plantillas"], [])               # un catálogo recortado a nada sigue funcionando

    @FX.patched()
    def test_try_normalizers_resolves_template_references(self):
        r = self.api("try-normalizers", {"values": [" 1234567 ", "0"], "normalizers": [{"template": "doc_demo", "version": 1}, ["digits"]]})
        self.assertEqual(r["resultados"], [["01234567", "1234567"], [None, "0"]])
        r = self.api("try-normalizers", {"values": ["1"], "normalizers": [{"template": "nada", "version": 1}]})
        self.assertIn("plantilla desconocida", r["errors"][0])

    @FX.patched()
    def test_preview_and_plan_accept_template_references(self):
        cfg = example_text(a=lambda c: c.update(source={"layer": "staging", "prefix": "x", "marker": "_SUCCESS"}, columns=[
            {"name": "doc", "action": "hash", "domain": "persona_id", "normalizer": {"template": "doc_demo", "version": 1}, "classification": "pii"},
            {"name": "monto", "action": "keep", "classification": "interno"}]))
        csv = base64.b64encode(b"doc,monto\n01234567,1\n1234567,2\n0,3\n").decode()
        r = self.api("preview", {"yaml": cfg, "data": csv, "filename": "m.csv"})
        self.assertEqual(r["errors"], [])
        docs = [x["doc"] for x in r["salida"]]
        self.assertEqual(docs[0], docs[1])
        self.assertIsNone(docs[2])
        self.assertIn("plantilla doc_demo v1", self.api("plan", {"yaml": cfg})["text"])
        bad = example_text(a=lambda c: c["columns"][0].update(normalizer={"template": "doc_demo", "version": 3}))
        self.assertIn("no tiene la versión 3", " ".join(self.api("validate", {"yaml": bad})["errors"]))

    def test_try_normalizers_validates_and_runs_regex_in_the_isolated_process(self):
        r = self.api("try-normalizers", {"values": ["a"], "normalizers": [["bogus"]]})
        self.assertIn("normalizador 1", r["errors"][0])
        r = self.api("try-normalizers", {"values": [" a-1 "], "normalizers": [["trim", {"replace": {"pattern": "[^0-9]", "with": ""}}]]})
        self.assertEqual(r["resultados"], [["1"]])
        for bad in ({"values": [], "normalizers": ["trim"]}, {"values": ["a"], "normalizers": []}, {"values": ["a"], "normalizers": ["trim"] * 3},
                    {"values": ["a"] * 21, "normalizers": ["trim"]}):
            self.assertIn("error", self.api("try-normalizers", bad))
        slow = self.api("try-normalizers", {"values": ["a" * 40 + "!"], "normalizers": [[{"null_if": {"pattern": "(a+)+$"}}]]})
        self.assertTrue("error" in slow or slow.get("resultados"))               # con retroceso catastrófico corta por tiempo, nunca cuelga el servidor


class AwsRoutesTest(Base):
    def setUp(self):
        super().setUp()
        self.seed()
        self.assertTrue(self.connect()["ok"])

    def test_list_shows_summary_and_state(self):
        r = self.api("list")
        self.assertEqual(len(r["anonimizaciones"]), 1)
        a = r["anonimizaciones"][0]
        self.assertEqual((a["nombre"], a["layer"], a["key_version"], a["columnas"], a["tabla"]), ("clientes_360", "staging", 1, 7, "clientes_360"))
        self.assertEqual(a["acciones"], {"hash": 3, "redact": 1, "drop": 1, "keep": 2})
        self.assertEqual((a["particiones"], a["reintentando"], a["detenidas"], a["en_curso"]), (1, 0, 1, 0))

    def test_an_unreadable_config_does_not_break_the_list(self):
        self.s3.put_object(Bucket=ART, Key=A.config_key("rota"), Body=b"{ esto no es yaml")
        names = {x["nombre"]: x for x in self.api("list")["anonimizaciones"]}
        self.assertTrue(names["rota"]["ilegible"])
        self.assertEqual(names["clientes_360"]["layer"], "staging")

    def test_load_and_unknown_names(self):
        r = self.api("load", {"nombre": "clientes_360"})
        self.assertEqual((r["errors"], r["config"]["nombre"]), ([], "clientes_360"))
        self.assertIn("s3://", r["text"])
        self.assertEqual(self.api("load", {"nombre": "no_existe"})["code"], "no_existe")
        self.assertIn("error", self.api("load", {"nombre": "Mal Nombre"}))

    def test_start_from_a_deployed_ingestion_or_the_catalog(self):
        self.s3.put_object(Bucket=ART, Key="cg3/config/ingestas/ventas_diarias/config.yaml", Body=INGESTA.read_bytes())
        self.assertIn("ventas_diarias", [x["tabla"] for x in self.api("ingestas")["ingestas"]])
        r = self.api("from-ingesta", {"tabla": "ventas_diarias"})
        self.assertEqual((r["layer"], r["prefix"], r["partitions"]), ("landing", "ventas_diarias", ["periodo"]))
        self.assertTrue(r["columns"] and "sugerida" in r["columns"][0])
        self.assertEqual(self.api("from-ingesta", {"tabla": "nada"})["code"], "no_existe")
        glue = boto3.client("glue", region_name="us-east-1")
        glue.create_database(DatabaseInput={"Name": "db_curado"})
        glue.create_table(DatabaseName="db_curado", TableInput={
            "Name": "clientes", "StorageDescriptor": {"Columns": [{"Name": "rut", "Type": "string"}, {"Name": "extra", "Type": "map<string,int>"}]},
            "PartitionKeys": [{"Name": "periodo", "Type": "date"}]})
        r = self.api("from-catalog", {"database": "db_curado", "table": "clientes"})
        self.assertEqual((r["partitions"], r["part_types"]), (["periodo"], {"periodo": "date"}))
        self.assertEqual([c["name"] for c in r["columns"]], ["rut"])                                        # el tipo complejo (map) no se ofrece

    def test_diff_against_the_deployed_version(self):
        same = self.api("diff", {"nombre": "clientes_360", "yaml": example_text()})
        self.assertEqual((same["nuevo"], same["sin_cambios"]), (False, True))
        changed = self.api("diff", {"nombre": "clientes_360", "yaml": example_text(a=lambda c: c["privacy"].update(key_version=2))})
        self.assertIn("-  key_version: 1", changed["diff"])
        self.assertIn("+  key_version: 2", changed["diff"])
        self.assertTrue(self.api("diff", {"nombre": "otra", "yaml": example_text()})["nuevo"])

    def test_deploy_needs_confirmation_and_then_writes_a_version_and_the_table(self):
        boto3.client("athena", region_name="us-east-1").create_work_group(
            Name=N.anon_workgroup, Configuration={"ResultConfiguration": {"OutputLocation": f"s3://{LOGS}/cg3/athena-results/"}})
        text = example_text(a=lambda c: c.update(descripcion="v2"))
        dry = self.api("deploy", {"yaml": text})
        self.assertFalse(dry["desplegado"])
        self.assertNotIn(b"v2", self.s3.get_object(Bucket=ART, Key=A.config_key("clientes_360"))["Body"].read())
        real = self.api("deploy", {"yaml": text, "confirm": True})
        self.assertEqual((real["errors"], real["desplegado"]), ([], True))
        self.assertTrue(real["version_id"])
        self.assertIn("Tabla de analytics: SUCCEEDED", real["text"])
        self.assertIn(b"v2", self.s3.get_object(Bucket=ART, Key=A.config_key("clientes_360"))["Body"].read())

    def test_deploy_rejections_are_returned_as_errors_not_crashes(self):
        r = self.api("deploy", {"yaml": example_text(a=lambda c: c["privacy"].update(key_version=7)), "confirm": True, "no_ddl": True})
        other = example_text(a=lambda c: (c.update(nombre="otra"), c["target"].update(prefix="clientes_360/sub")))
        r = self.api("deploy", {"yaml": other, "confirm": True, "no_ddl": True})
        self.assertIn("se solapa", " ".join(r["errors"]))

    def test_run_needs_confirmation_unless_it_is_a_dry_run(self):
        calls = []

        def fake(names, payload, **kw):
            calls.append(payload)
            return {"runs": [], "dry_run": payload.get("dry_run")}
        with mock.patch.object(A, "invoke_trigger", fake):
            self.assertEqual(self.api("run", {"nombre": "clientes_360"})["code"], "sin_confirmar")
            self.assertEqual(calls, [])
            self.assertTrue(self.api("run", {"nombre": "clientes_360", "dry_run": True})["dry_run"])
            self.api("run", {"nombre": "clientes_360", "confirm": True, "partition_key": "periodo=2025-06-01", "force": True})
        self.assertEqual(calls[-1], {"nombre": "clientes_360", "dry_run": False, "partition_key": "periodo=2025-06-01", "force": True})
        self.assertIn("error", self.api("run", {"nombre": "Mal Nombre", "dry_run": True}))

    def test_status_with_check_and_a_failing_check_does_not_hide_the_rest(self):
        with mock.patch.object(A, "invoke_trigger", return_value={"config_errors": ["x/config.yaml: error"],
                                                                  "anonimizaciones": {"clientes_360": {"pendientes": 1, "omitidas": {}, "estado": "ok"}}}):
            r = self.api("status", {"nombre": "clientes_360", "check": True})
        self.assertEqual(r["estado"][0]["nombre"], "clientes_360")
        self.assertEqual(r["configs_rechazadas"], ["x/config.yaml: error"])
        self.assertEqual(r["pendientes"]["clientes_360"]["pendientes"], 1)
        self.assertEqual([x["partition_key"] for x in r["estado"][0]["detenidas"]], ["periodo=2025-06-02"])
        with mock.patch.object(A, "invoke_trigger", side_effect=PermissionError("sin permiso")):
            r = self.api("status", {"check": True})
        self.assertIn("PermissionError", r["check_error"])
        self.assertTrue(r["estado"])

    def test_history_and_rollback(self):
        self.s3.put_object(Bucket=ART, Key=A.config_key("clientes_360"), Body=example_text(a=lambda c: c.update(descripcion="segunda")).encode())
        versions = self.api("history", {"nombre": "clientes_360"})["versiones"]
        self.assertEqual(len(versions), 2)
        old = versions[1]["version_id"]
        self.assertIn("Simulación", self.api("rollback", {"nombre": "clientes_360", "version": old})["text"])
        real = self.api("rollback", {"nombre": "clientes_360", "version": old, "confirm": True})
        self.assertTrue(real["version_nueva"])
        self.assertNotIn(b"segunda", self.s3.get_object(Bucket=ART, Key=A.config_key("clientes_360"))["Body"].read())
        broken = self.s3.put_object(Bucket=ART, Key=A.config_key("clientes_360"), Body=b"version: 1\nnombre: x\n")["VersionId"]
        self.assertEqual(self.api("rollback", {"nombre": "clientes_360", "version": broken, "confirm": True})["code"], "version_invalida")


class KeysRoutesTest(Base):
    def setUp(self):
        super().setUp()
        self.seed()
        kms = boto3.client("kms", region_name="us-east-1")
        kms.create_alias(AliasName=N.anon_key_alias, TargetKeyId=kms.create_key()["KeyMetadata"]["KeyId"])
        self.assertTrue(self.connect()["ok"])

    def key_material(self):
        sm = boto3.client("secretsmanager", region_name="us-east-1")
        _, keys, _ = core()
        out = []
        for v in A.key_versions(sm, N):
            _, key = keys.parse_version_secret(sm.get_secret_value(SecretId=v["name"])["SecretString"])     # (en moto sí se puede leer)
            out += [key.hex(), base64.b64encode(key).decode()]
        return out

    def test_creating_and_rotating_keys_needs_confirm_and_the_typed_project_and_never_returns_values(self):
        sim = self.api("keys/init")
        self.assertEqual((sim["version"], sim["creada"]), (1, False))
        self.assertEqual(A.key_versions(boto3.client("secretsmanager", region_name="us-east-1"), N), [])
        self.assertEqual(self.api("keys/init", {"confirm": True})["code"], "sin_confirmar")
        self.assertEqual(self.api("keys/init", {"confirm": True, "typed_project": "otro"})["code"], "sin_confirmar")
        made = self.api("keys/init", {"confirm": True, "typed_project": "acme-lake"})
        self.assertEqual((made["creada"], made["secreto"]), (True, "cg3/acme-lake/dev/anon-master/1"))
        self.assertIn("error", self.api("keys/init", {"confirm": True, "typed_project": "acme-lake"}))        # ya hay versiones: usar rotate
        rot = self.api("keys/rotate", {"confirm": True, "typed_project": "acme-lake"})
        self.assertEqual((rot["version"], rot["creada"]), (2, True))
        material = self.key_material()
        self.assertEqual(len(material), 4)
        everything = " ".join(self.responses)
        for m in material:
            self.assertNotIn(m, everything, "una respuesta de la API contiene material de llave")

    def test_status_lists_versions_policy_and_which_config_uses_which(self):
        self.api("keys/init", {"confirm": True, "typed_project": "acme-lake"})
        self.api("keys/rotate", {"confirm": True, "typed_project": "acme-lake"})
        self.s3.put_object(Bucket=ART, Key=A.config_key("otra"), Body=example_text(a=lambda c: (c.update(nombre="otra"), c["privacy"].update(key_version=9))).encode())
        r = self.api("keys/status")
        self.assertEqual([v["version"] for v in r["versiones"]], [1, 2])
        self.assertTrue(all(v["lectura_restringida"] for v in r["versiones"]))
        usos = {u["nombre"]: u for u in r["usos"]}
        self.assertEqual((usos["clientes_360"]["existe"], usos["clientes_360"]["hay_mas_nueva"]), (True, True))      # usa la 1, ya existe la 2
        self.assertEqual(usos["otra"]["existe"], False)                                                              # la 9 no existe
        self.assertEqual(r["prefijo"], "cg3/acme-lake/dev/anon-master/")
        for m in self.key_material():
            self.assertNotIn(m, json.dumps(r))


class SecurityReviewTest(Base):
    """Hallazgos de la revisión independiente de la UI (docs/13 §12): cada uno con su prueba."""

    def setUp(self):
        super().setUp()
        self.seed()
        self.assertTrue(self.connect()["ok"])

    # M1: el ambiente del pedido debe ser el de la conexión vigente
    def test_a_request_for_another_environment_is_refused_and_writes_nothing(self):
        for sub, body in (("list", {}), ("deploy", {"yaml": example_text(), "confirm": True}), ("run", {"nombre": "clientes_360", "confirm": True}),
                          ("keys/init", {"confirm": True, "typed_project": "acme-lake"}), ("rollback", {"nombre": "clientes_360", "version": "x", "confirm": True})):
            r = self.post(f"/api/anon/{sub}", {"env": "prd", **body})[1]
            self.assertEqual(r["code"], "ambiente_cambiado", sub)
        self.assertEqual(A.key_versions(boto3.client("secretsmanager", region_name="us-east-1"), N), [])
        self.assertEqual(self.post("/api/anon/list", {"env": "dev"})[1]["anonimizaciones"][0]["nombre"], "clientes_360")
        self.assertEqual(self.post("/api/anon/list", {})[1]["code"], "ambiente_cambiado")                      # sin ambiente declarado: tampoco

    # M3: una muestra sin cabecera no vuelca valores como nombres de columna
    def test_a_sample_whose_first_row_looks_like_data_is_not_taken_as_header(self):
        csv = "Juan,Perez Gomez,juan.perez@acme.example\nAna,Soto Rojas,ana.soto@acme.example\n"
        data = base64.b64encode(csv.encode()).decode()
        r = self.api("from-sample", {"data": data, "filename": "m.csv"})
        self.assertEqual(r["code"], "cabecera_dudosa")
        self.assertNotIn("juan", json.dumps(r).lower())
        r = self.api("from-sample", {"data": data, "filename": "m.csv", "header": False})
        self.assertEqual([c["name"] for c in r["columns"]], ["col_1", "col_2", "col_3"])
        self.assertNotIn("juan", json.dumps(r).lower())
        self.assertIn("columns", self.api("from-sample", {"data": base64.b64encode(b"Rut,Correo\n1-9,a@b.example\n").decode(), "filename": "m.csv"}))

    # B1: ni alias de YAML ni objetos de S3 enormes
    def test_yaml_aliases_and_oversized_configs_are_rejected(self):
        bomb = "a0: &a0 [x, x, x]\na1: &a1 [*a0, *a0, *a0]\ntags: *a1\n"
        self.assertIn("alias", self.api("parse", {"yaml": bomb}).get("error", ""))
        self.assertIn("KB", self.api("parse", {"yaml": "x: " + "y" * 300_000}).get("error", ""))
        self.s3.put_object(Bucket=ART, Key=A.config_key("gigante"), Body=b"nombre: gigante\n" + b"#" * 300_000)
        self.s3.put_object(Bucket=ART, Key=A.config_key("alias"), Body=bomb.encode())
        by = {x["nombre"]: x for x in self.api("list")["anonimizaciones"]}
        self.assertTrue(by["gigante"]["ilegible"] and by["alias"]["ilegible"])
        self.assertEqual(self.api("load", {"nombre": "gigante"}).get("code"), None)                              # el error viaja como mensaje, no revienta
        self.assertIn("error", self.api("load", {"nombre": "gigante"}))

    def test_the_summary_coerces_hostile_types(self):
        from cg3 import uianon
        out = uianon._summary({"source": {"layer": ["x"], "prefix": 5, "partitions": "no-lista"}, "tags": [1, 2], "columns": "x",
                               "privacy": {"key_version": "uno"}, "target": {"catalog": "t"}})
        self.assertEqual((out["partitions"], out["tags"], out["columnas"], out["key_version"], out["tabla"]), ([], {}, 0, None, None))
        out = uianon._summary({"tags": {"a": {"x": [1] * 10}}, "columns": [{"action": "hash"}, "no-dict"]})
        self.assertEqual((out["columnas"], out["acciones"]), (1, {"hash": 1}))
        self.assertIsInstance(out["tags"]["a"], str)

    # B2: nombres repetidos en tiempo lineal
    def test_thousands_of_repeated_headers_are_fast_and_unique(self):
        import time
        from cg3.infer import MAX_COLUMNS, analyze_bytes
        n = MAX_COLUMNS
        t0 = time.time()
        res = analyze_bytes((",".join(["a"] * n) + "\n" + ",".join(["1"] * n) + "\n").encode())
        names = [c["name"] for c in res["columns"]]
        self.assertEqual((len(set(names)), names[:3]), (n, ["a", "a_2", "a_3"]))
        self.assertLess(time.time() - t0, 3)
        with self.assertRaises(ValueError):
            analyze_bytes((",".join(["a"] * (n + 1)) + "\n1\n").encode())

    # B3: regex con retroceso catastrófico no bloquea el servidor
    def test_a_catastrophic_regex_times_out_without_blocking_the_server(self):
        import time
        from cg3 import uianon
        cfg = example_text(a=lambda c: c.update(source={"layer": "staging", "prefix": "x", "marker": "_SUCCESS"}, columns=[
            {"name": "doc", "action": "hash", "domain": "persona_id", "normalizer": {"type": "regex", "pattern": "(a+)+$"}, "classification": "pii"},
            {"name": "monto", "action": "keep", "classification": "interno"}]))
        evil = base64.b64encode(("doc,monto\n" + "a" * 40 + "!,1\n").encode()).decode()
        with mock.patch.object(uianon, "PREVIEW_TIMEOUT", 3):
            t0 = time.time()
            r = self.api("preview", {"yaml": cfg, "data": evil, "filename": "m.csv"})
            self.assertLess(time.time() - t0, 15)
            self.assertIn("retroceso", r["error"])
            self.assertEqual(self.api("validate", {"yaml": cfg})["errors"], [])                                  # el servidor sigue respondiendo
        ok = base64.b64encode(b"doc,monto\n12-3,1\n1.2.3,2\n").decode()                                         # una regex sana sí funciona (en el hijo)
        r = self.api("preview", {"yaml": example_text(a=lambda c: c.update(source={"layer": "staging", "prefix": "x", "marker": "_SUCCESS"}, columns=[
            {"name": "doc", "action": "hash", "domain": "persona_id", "normalizer": {"type": "regex", "pattern": "[^0-9]", "replace": ""}, "classification": "pii"},
            {"name": "monto", "action": "keep", "classification": "interno"}])), "data": ok, "filename": "m.csv"})
        self.assertEqual(r["errors"], [])
        self.assertEqual(r["salida"][0]["doc"], r["salida"][1]["doc"])                                           # 12-3 y 1.2.3 → 123: mismo token

    # B4: cabeceras mal formadas
    def test_malformed_requests_are_rejected_quickly(self):
        import http.client
        host, port = self.srv.server_address[:2]
        for cl in ("-1", "abc"):
            c = http.client.HTTPConnection(host, port, timeout=5)
            c.putrequest("POST", "/api/mode")
            c.putheader("Content-Length", cl)
            c.putheader("X-CG3-Token", "tok")
            c.endheaders()
            self.assertEqual(c.getresponse().status, 400, cl)
            c.close()
        c = http.client.HTTPConnection(host, port, timeout=5)
        c.request("GET", "/%00")
        self.assertEqual(c.getresponse().status, 404)

    # B5: solo un `true` confirma, y la sobrescritura se pide aparte
    def test_only_a_json_true_confirms_and_overwriting_needs_its_own_confirmation(self):
        for v in ("false", "true", 1, "yes"):
            self.assertEqual(self.api("run", {"nombre": "clientes_360", "confirm": v})["code"], "sin_confirmar", repr(v))
            self.assertFalse(self.api("deploy", {"yaml": example_text(), "confirm": v})["desplegado"], repr(v))
            self.assertIn("Simulación", self.api("rollback", {"nombre": "clientes_360", "version": "v", "confirm": v}).get("text", "Simulación"))
        boto3.client("athena", region_name="us-east-1").create_work_group(
            Name=N.anon_workgroup, Configuration={"ResultConfiguration": {"OutputLocation": f"s3://{LOGS}/cg3/athena-results/"}})
        text = example_text(a=lambda c: c.update(descripcion="otra"))
        r = self.api("deploy", {"yaml": text, "confirm": True, "nuevo": True})
        self.assertEqual((r["code"], r["errors"] != []), ("ya_existe", True))
        self.assertNotIn(b"otra", self.s3.get_object(Bucket=ART, Key=A.config_key("clientes_360"))["Body"].read())
        self.assertTrue(self.api("deploy", {"yaml": text, "confirm": True, "nuevo": True, "overwrite": True})["desplegado"])
        self.assertTrue(self.api("deploy", {"yaml": text, "confirm": True})["desplegado"])                       # editar una existente no pide overwrite

    def test_rollback_checks_the_target_like_deploy(self):
        other = example_text(a=lambda c: (c.update(nombre="otra"), c["target"].update(prefix="clientes_360/sub")))
        self.s3.put_object(Bucket=ART, Key=A.config_key("otra"), Body=other.encode())
        self.s3.put_object(Bucket=ART, Key=A.config_key("otra"), Body=example_text(a=lambda c: c.update(nombre="otra")).encode())
        vid = [v["version_id"] for v in A.config_history(self.s3, N, "otra")][1]
        r = self.api("rollback", {"nombre": "otra", "version": vid})
        self.assertIn("se solapa", r.get("error", "") + r.get("code", ""))

    # B6: un salto de línea final no pasa como parte del valor
    def test_trailing_newlines_do_not_pass_the_schema_patterns(self):
        for mut, what in ((lambda c: c["columns"][0].update(domain="persona_id\n"), "domain"), (lambda c: c.update(nombre="clientes_360\n"), "nombre"),
                          (lambda c: c["target"]["catalog"].update(table="t1\n"), "table")):
            errs = self.api("validate", {"yaml": example_text(a=mut)})["errors"]
            self.assertTrue(any("saltos de línea" in e for e in errs), what)


class WebFilesTest(unittest.TestCase):
    """Vistas web del modo anon: cada ruta del router tiene su plantilla y su módulo, y nada rompe la CSP ni inyecta HTML."""
    WEB = Path(ui.WEB)

    def anon_routes(self):
        import re
        app = (self.WEB / "js" / "app.js").read_text(encoding="utf-8")
        block = app.split("anon: {", 1)[1].split("},\n};", 1)[0]
        return re.findall(r"'?([\w-]+)'?: \{ module: '\./views/([\w]+)\.js'", block)

    def test_every_anon_route_has_its_template_and_module(self):
        routes = self.anon_routes()
        self.assertEqual([r for r, _ in routes], ["conectar", "anonimizaciones", "anon-editor", "ejecuciones", "claves"])
        for route, module in routes:
            self.assertTrue((self.WEB / "views" / f"{route}.html").is_file(), route)       # el router pide views/<ruta>.html
            self.assertTrue((self.WEB / "js" / "views" / f"{module}.js").is_file(), module)

    def test_no_innerhtml_or_inline_style_in_the_anon_code(self):
        files = [*(self.WEB / "js" / "anon").glob("*.js"), *(self.WEB / "js" / "views").glob("anon*.js"),
                 *(self.WEB / "js" / "views").glob("ejecuciones.js"), *(self.WEB / "js" / "views").glob("claves.js")]
        self.assertEqual(len(files), 7)
        for f in files:
            text = f.read_text(encoding="utf-8")
            for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "setAttribute('style'", ".style."):
                self.assertNotIn(bad, text, f"{f.name}: {bad}")

    def test_the_views_never_ask_for_or_show_key_values(self):
        for f in (self.WEB / "js" / "views" / "claves.js", self.WEB / "js" / "anon" / "draft.js"):
            text = f.read_text(encoding="utf-8").lower()
            for bad in ("secretstring", "getsecretvalue", "master_key", "localstorage"):
                self.assertNotIn(bad, text, f.name)

    def test_router_discards_a_render_superseded_by_a_faster_navigation(self):
        app = (self.WEB / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("renderSeq", app)
        self.assertEqual(app.count("if (my !== renderSeq) return;"), 4)          # tras cada await, en el catch y al final
        self.assertIn("main.replaceChildren(root)", app)                           # cada vista trabaja sobre su propio contenedor

    def test_every_served_web_file_is_declared_as_package_data(self):
        """Con `pip install` (no editable) solo viajan los archivos de `package-data`: una vista nueva fuera de esos patrones dejaría
        la UI rota en una instalación real, aunque todo funcione en el repositorio."""
        import re
        from pathlib import PurePosixPath
        text = (self.WEB.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
        patterns = re.findall(r'"(web/[^"]+)"', text.split("[tool.setuptools.package-data]", 1)[1])
        self.assertTrue(patterns)
        base = self.WEB.parent                                                                     # cli/cg3
        served = [p for p in self.WEB.rglob("*") if p.is_file() and p.suffix in ui._TYPES]
        self.assertGreater(len(served), 40)
        missing = [p.relative_to(base).as_posix() for p in served
                   if not any(PurePosixPath(p.relative_to(base).as_posix()).match(pat) and pat.count("/") == p.relative_to(base).as_posix().count("/")
                              for pat in patterns)]
        self.assertEqual(missing, [], "faltan en [tool.setuptools.package-data] de cli/pyproject.toml")

    def test_javascript_is_syntactically_valid(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node no está instalado")
        for f in sorted(self.WEB.glob("js/**/*.js")):
            r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{f.name}: {r.stderr[:300]}")


class ServeTest(unittest.TestCase):
    def test_serve_validates_mode_and_host(self):
        with self.assertRaises(ValueError):
            ui.make_handler("t", None, None, None, None, "otro")
        with self.assertRaises(ValueError):
            ui.serve(host="0.0.0.0", mode="anon")

    def test_cli_accepts_the_anon_mode(self):
        from cg3.cli import main
        with mock.patch.object(ui, "serve") as srv:
            self.assertEqual(main(["ui", "anon", "--no-browser", "--project", "acme-lake"]), 0)
            self.assertEqual(srv.call_args.kwargs["mode"], "anon")
            main(["ui", "--no-browser", "--project", "acme-lake"])
            self.assertEqual(srv.call_args.kwargs["mode"], "ingesta")
        with self.assertRaises(SystemExit):
            main(["ui", "otro"])


if __name__ == "__main__":
    unittest.main()
