"""UI web: archivos estáticos, cabeceras, conexión (perfiles, sesión, instalación) y la puerta obligatoria (docs/12)."""
import json
import os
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
    from botocore import exceptions as bx
    from moto import mock_aws
except ImportError:  # extras opcionales
    raise unittest.SkipTest("boto3/moto no instalados")

from cg3 import ui, uiapi, uiconn
from cg3.buckets import Names
from cg3.config import load_config, schema_errors, semantic_checks

ART = "acme-lake-artifacts-dev"
CONFIG = "[profile dev-sso]\nregion = us-west-2\nsso_session = corp\n\n[profile plano]\nregion = eu-west-1\n"


class Base(unittest.TestCase):
    project = "acme-lake"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = Path(self.tmp.name) / "aws_config"
        cfg.write_text(CONFIG)
        creds = Path(self.tmp.name) / "aws_credentials"
        creds.write_text("[plano]\naws_access_key_id = x\naws_secret_access_key = x\n")
        self.env = mock.patch.dict(os.environ, {
            "AWS_CONFIG_FILE": str(cfg), "AWS_SHARED_CREDENTIALS_FILE": str(creds),
            "AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x", "AWS_DEFAULT_REGION": "us-east-1"})
        self.env.start()
        self.moto = mock_aws()
        self.moto.start()
        self.token = "tok"
        toml = Path(self.tmp.name) / "cg3.toml"
        toml.write_text(f'project = "{self.project}"\n' if self.project else "")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.token, None, None, None, str(toml)))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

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
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def connect(self, installed=True, **over):
        body = {"profile": "", "region": "us-east-1", "env": "dev", **over}
        info = {"installed": installed, "partial": not installed, "stack_status": "CREATE_COMPLETE" if installed else None,
                "missing": [] if installed else [{"group": "Stack", "label": "Stack cg3-acme-lake-dev", "detail": "no existe"}]}
        with mock.patch.object(uiconn, "check_install", return_value=info):
            return self.post("/api/connect", body)[1]


class StaticTest(Base):
    def test_index_has_token_and_security_headers(self):
        code, headers, body = self.get("/")
        self.assertEqual(code, 200)
        self.assertIn(b'content="tok"', body)
        self.assertNotIn(b"__TOKEN__", body)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["X-Frame-Options"], "DENY")

    def test_assets_and_views_are_served_with_the_right_type(self):
        for path, ctype in (("/css/app.css", "text/css"), ("/js/app.js", "text/javascript"),
                            ("/views/conectar.html", "text/html"), ("/assets/favicon.svg", "image/svg+xml"),
                            ("/assets/wordmark-256.png", "image/png")):
            code, headers, _ = self.get(path)
            self.assertEqual(code, 200, path)
            self.assertTrue(headers["Content-Type"].startswith(ctype), path)
        self.assertNotIn("charset", self.get("/assets/wordmark-256.png")[1]["Content-Type"])

    def test_no_path_traversal_dotfiles_or_other_extensions(self):
        for path in ("/../ui.py", "/css/../../ui.py", "/%2e%2e/ui.py", "/..%2fui.py", "/.DS_Store", "/css/.x.css",
                     "/js/views/", "/nada.js", "/web/index.html"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_every_view_referenced_by_the_router_exists(self):
        app = (ui.WEB / "js" / "app.js").read_text()
        for name in ("conectar", "editor"):               # por convención: views/<ruta>.html y js/views/<ruta>.js
            self.assertIn(f"{name}: {{ module: './views/{name}.js'", app)
            self.assertTrue((ui.WEB / "views" / f"{name}.html").is_file())
            self.assertTrue((ui.WEB / "js" / "views" / f"{name}.js").is_file())

    def test_wide_tables_scroll_inside_their_box_on_narrow_screens(self):
        # el texto .sr-only de la última cabecera es absoluto: sin `position: relative` escapa del contenedor y desplaza toda la página
        css = (ui.WEB / "css" / "app.css").read_text(encoding="utf-8")
        rule = css.split(".table-wrap {", 1)[1].split("}", 1)[0]
        self.assertIn("position: relative", rule)
        self.assertIn("overflow-x: auto", rule)

    def test_no_inline_script_or_style_in_the_page(self):                      # exigido por la CSP
        for f in [ui.WEB / "index.html", *(ui.WEB / "views").glob("*.html")]:
            text = f.read_text()
            self.assertNotRegex(text, r"<script(?![^>]*\bsrc=)", f.name)
            self.assertNotIn("<style", text, f.name)
            self.assertNotRegex(text, r"\sstyle=", f.name)
            self.assertNotRegex(text, r"\son[a-z]+=", f.name)


class ProfilesTest(Base):
    def test_lists_profiles_with_region_and_sso(self):
        code, r = self.post("/api/profiles")
        self.assertEqual(code, 200)
        by = {p["name"]: p for p in r["profiles"]}
        self.assertEqual(by["dev-sso"], {"name": "dev-sso", "region": "us-west-2", "sso": True})
        self.assertEqual(by["plano"]["region"], "eu-west-1")
        self.assertFalse(by["plano"]["sso"])
        self.assertEqual(r["project"], "acme-lake")
        self.assertIn("dev", r["envs"])
        self.assertIn("prd", r["envs"])

    def test_requires_token(self):
        self.assertEqual(self.post("/api/profiles", token=None)[0], 403)


class ClassifyTest(unittest.TestCase):
    def test_codes(self):
        def ce(code):
            return bx.ClientError({"Error": {"Code": code, "Message": "m"}}, "GetCallerIdentity")
        cases = [
            (bx.ProfileNotFound(profile="x"), "perfil_inexistente"),
            (bx.NoCredentialsError(), "sin_credenciales"),
            (bx.UnauthorizedSSOTokenError(), "sso_caducado"),
            (bx.SSOTokenLoadError(error_msg="x"), "sso_caducado"),
            (bx.NoRegionError(), "sin_region"),
            (bx.EndpointConnectionError(endpoint_url="https://x"), "sin_red"),
            (ce("ExpiredToken"), "credenciales_caducadas"),
            (ce("InvalidClientTokenId"), "credenciales_invalidas"),
            (ce("AccessDenied"), "sin_permisos"),
            (ce("Otra"), "error_aws"),
            (ValueError("x"), "error"),
        ]
        for exc, code in cases:
            self.assertEqual(uiconn.classify(exc, "p").code, code, type(exc).__name__)

    def test_sso_gives_login_command_for_the_profile(self):
        err = uiconn.classify(bx.UnauthorizedSSOTokenError(), "mi-perfil")
        self.assertEqual(err.command, "aws sso login --profile mi-perfil")

    def test_validate_inputs(self):
        profiles = [{"name": "a", "region": "", "sso": False}]
        uiconn.validate_inputs("a", "us-east-1", profiles)
        uiconn.validate_inputs("", "us-east-1", profiles)                       # cadena por defecto
        for prof, reg, code in (("b", "us-east-1", "perfil_inexistente"), ("a", "", "sin_region"),
                                ("a", "mars", "region_invalida"), ("a", "us-east-1; rm", "region_invalida")):
            with self.assertRaises(uiconn.ConnError) as cm:
                uiconn.validate_inputs(prof, reg, profiles)
            self.assertEqual(cm.exception.code, code)


class ConnectTest(Base):
    def test_connect_ok_opens_the_gate(self):
        r = self.connect()
        self.assertTrue(r["ok"])
        self.assertEqual(r["stage"], "listo")
        self.assertEqual(r["session"]["region"], "us-east-1")
        self.assertRegex(r["session"]["account"], r"^\d{12}$")
        self.assertEqual(self.post("/api/status")[1]["session_ok"], True)

    def test_not_installed_blocks_and_explains(self):
        r = self.connect(installed=False)
        self.assertFalse(r["ok"])
        self.assertEqual(r["stage"], "instalacion")
        self.assertEqual(r["problem"]["code"], "no_instalado")
        self.assertIn("parcial", r["problem"]["title"])
        self.assertEqual([h["command"] for h in r["install"]["hints"]], ["cg3 wizard", "cg3 bootstrap --env dev --yes"])
        self.assertEqual(r["install"]["missing"][0]["group"], "Stack")
        self.assertEqual(self.post("/api/load", {"tabla": "t"})[1]["code"], "no_conectado")      # puerta cerrada

    def test_check_install_lists_only_the_required_missing_items(self):
        from cg3 import wizard_core as w
        from cg3.buckets import Names
        items = [w.Item("Local", "Archivo cg3.toml", False, "aún no creado"),
                 w.Item("Buckets", "acme-lake-input-dev", True, "existe"),
                 w.Item("Buckets", "acme-lake-landing-dev", False, "no existe"),
                 w.Item("Stack", "Stack CloudFormation", False, "no existe"),
                 w.Item("Jobs", "Jobs de Glue", None, "0")]
        info = {"installed": False, "partial": True, "stack_status": None}
        with mock.patch.object(w, "installed_status", return_value=(items, info)), mock.patch.object(w, "make_clients"):
            r = uiconn.check_install(Names("acme-lake", "dev"), object(), "111111111111")
        self.assertEqual((r["installed"], r["partial"]), (False, True))
        self.assertEqual([(m["group"], m["label"]) for m in r["missing"]],
                         [("Buckets", "acme-lake-landing-dev"), ("Stack", "Stack CloudFormation")])    # sin Local ni Jobs

    def test_check_install_translates_permission_errors(self):
        from cg3 import wizard_core as w
        from cg3.buckets import Names
        denied = bx.ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "DescribeStacks")
        with mock.patch.object(w, "installed_status", side_effect=denied), mock.patch.object(w, "make_clients"):
            with self.assertRaises(uiconn.ConnError) as cm:
                uiconn.check_install(Names("acme-lake", "dev"), object(), "111111111111")
        self.assertEqual(cm.exception.code, "sin_permisos")

    def test_unknown_profile_and_bad_region(self):
        r = self.connect(profile="nope")
        self.assertEqual((r["ok"], r["stage"], r["problem"]["code"]), (False, "sesion", "perfil_inexistente"))
        r = self.connect(region="mars")
        self.assertEqual(r["problem"]["code"], "region_invalida")

    def test_expired_sso_is_reported_with_the_login_command(self):
        with mock.patch.object(uiconn, "open_session", side_effect=uiconn.classify(bx.UnauthorizedSSOTokenError(), "dev-sso")):
            r = self.post("/api/connect", {"profile": "dev-sso", "region": "us-west-2", "env": "dev"})[1]
        self.assertEqual(r["problem"]["code"], "sso_caducado")
        self.assertEqual(r["problem"]["command"], "aws sso login --profile dev-sso")
        self.assertFalse(r["ok"])

    def test_failed_reconnect_closes_the_gate(self):
        self.assertTrue(self.connect()["ok"])
        self.assertFalse(self.connect(profile="nope")["ok"])
        self.assertEqual(self.post("/api/status")[1]["connected"], False)

    def test_bad_env_is_rejected(self):
        self.assertIn("error", self.post("/api/connect", {"profile": "", "region": "us-east-1", "env": "Dev!"})[1])


class MissingProjectTest(Base):
    project = ""

    def test_connect_requires_a_project(self):
        r = self.post("/api/connect", {"profile": "", "region": "us-east-1", "env": "dev"})[1]
        self.assertEqual((r["ok"], r["stage"], r["problem"]["code"]), (False, "proyecto", "sin_proyecto"))
        self.assertIsNone(r["session"])


class GateTest(Base):
    def test_aws_routes_are_blocked_until_connected(self):
        self.assertEqual(self.post("/api/load", {"tabla": "t"})[1]["code"], "no_conectado")
        text = Path(__file__).resolve().parents[2].joinpath("examples", "ventas_diarias.yaml").read_text()
        self.assertEqual(self.post("/api/deploy", {"yaml": text, "env": "dev", "confirm": True})[1]["code"], "no_conectado")

    def test_local_routes_work_without_connection(self):
        text = Path(__file__).resolve().parents[2].joinpath("examples", "ventas_diarias.yaml").read_text()
        self.assertEqual(self.post("/api/validate", {"yaml": text, "env": "dev"})[1]["errors"], [])
        self.assertIn("Simulación", self.post("/api/deploy", {"yaml": text, "env": "dev", "confirm": False})[1]["text"])

    def test_load_after_connecting(self):
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=ART)
        s3.put_object(Bucket=ART, Key="cg3/config/ingestas/ventas/config.yaml", Body=b"tabla: ventas\n")
        self.assertTrue(self.connect()["ok"])
        r = self.post("/api/load", {"tabla": "ventas"})[1]
        self.assertEqual(r["yaml"], "tabla: ventas\n")
        r = self.post("/api/load", {"tabla": "otra"})[1]
        self.assertEqual(r["code"], "no_existe")

    def test_session_expiring_closes_the_gate(self):
        self.assertTrue(self.connect()["ok"])
        err = uiconn.ConnError("sso_caducado", "caducó", command="aws sso login")
        with mock.patch.object(uiconn, "check_session", side_effect=err):
            st = self.post("/api/status")[1]
        self.assertEqual((st["connected"], st["session_ok"], st["problem"]["code"]), (True, False, "sso_caducado"))
        self.assertEqual(self.post("/api/load", {"tabla": "t"})[1]["code"], "sesion_caducada")

    def test_aws_error_midway_marks_the_session_as_expired(self):
        self.assertTrue(self.connect()["ok"])
        expired = bx.ClientError({"Error": {"Code": "ExpiredToken", "Message": "x"}}, "GetObject")
        with mock.patch("cg3.aws.config_key", side_effect=expired):
            r = self.post("/api/load", {"tabla": "t"})[1]
        self.assertEqual(r["code"], "sesion_caducada")
        self.assertEqual(r["problem"]["code"], "credenciales_caducadas")
        self.assertEqual(self.post("/api/load", {"tabla": "t"})[1]["code"], "sesion_caducada")


EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "ventas_diarias.yaml"


class WizardApiTest(Base):
    def test_options_cover_the_six_tags_and_formats(self):
        r = self.post("/api/wizard/options")[1]
        self.assertEqual([t["name"] for t in r["tags"]], ["centro_costo", "owner", "unidad", "tipo", "proyecto_global", "proyecto"])
        self.assertEqual([f["value"] for f in r["formats"]], ["csv", "txt", "parquet", "json"])
        self.assertTrue(all(t["help"] and t["example"] for t in r["tags"]))

    def test_every_layout_preset_parses_its_example_and_passes_the_semantic_checks(self):
        for p in uiapi.wizard_options()["layouts"]:
            r = uiapi.layout_check(p["layout"], p["example"])
            self.assertTrue(r["ok"], p["layout"])
            self.assertEqual(r["values"], {"periodo": "2025-06-01"}, p["layout"])
            cfg = load_config(EXAMPLE, "dev", "acme-lake")
            cfg["source"]["layout"] = p["layout"]
            cfg["partitions"] = uiapi.DEFAULT_PARTITIONS
            errs, _ = semantic_checks(cfg)
            self.assertEqual([e for e in errs if "partitions" in e], [], p["layout"])

    def test_layout_check_reports_mismatch_and_garbage(self):
        self.assertFalse(self.post("/api/layout/check", {"layout": "{periodo:YYYYMMDD}/", "example": "2025-06-01/a.csv"})[1]["ok"])
        self.assertFalse(self.post("/api/layout/check", {"layout": "", "example": "x"})[1]["ok"])
        self.assertFalse(self.post("/api/layout/check", {"layout": "{periodo:YYYYMMDD", "example": "x"})[1]["ok"])

    def test_defaults_plus_the_wizard_steps_make_a_valid_config(self):
        d = uiapi.wizard_options()["defaults"]
        cfg = {"version": d["version"], "tabla": "ventas", "descripcion": "", "owner": "equipo",
               "tags": {t: "x" for t in ("centro_costo", "owner", "unidad", "tipo", "proyecto_global", "proyecto")},
               "source": {"prefix": "ventas/", "layout": "{periodo:YYYYMMDD}/", "formats": ["csv"], **d["source"]},
               "partitions": d["partitions"], "target": {"prefix": "ventas/", **d["target"], "catalog": {"table": "ventas"}},
               "quality": d["quality"], "alerts": d["alerts"], "schedule": d["schedule"], "compute": d["compute"],
               "schema": [{"name": "id", "type": "bigint"}]}
        self.assertEqual(schema_errors(cfg), [])
        self.assertEqual(semantic_checks(cfg)[0], [])

    def test_yaml_round_trip_keeps_content_and_canonical_order(self):
        names = Names("acme-lake", "dev")
        original = EXAMPLE.read_text()
        obj, notes = uiapi.yaml_to_obj(original, names)
        self.assertEqual(notes, [])
        dumped = self.post("/api/yaml/dump", {"config": obj})[1]["yaml"]
        again, _ = uiapi.yaml_to_obj(dumped, names)
        self.assertEqual(again, obj)
        keys = list(again)
        self.assertEqual(keys, sorted(keys, key=lambda k: uiapi.KEY_ORDER.index(k) if k in uiapi.KEY_ORDER else 99))
        self.assertEqual(self.post("/api/yaml/parse", {"yaml": original})[1]["config"], obj)

    def test_yaml_with_env_inside_flow_mapping_is_read_with_a_note(self):
        obj, notes = uiapi.yaml_to_obj("a: {b: ${env}}\n", Names("acme-lake", "dev"))
        self.assertEqual(obj, {"a": {"b": "dev"}})
        self.assertTrue(notes)

    def test_dump_and_parse_reject_garbage(self):
        self.assertIn("error", self.post("/api/yaml/dump", {"config": "x"})[1])
        self.assertIn("error", self.post("/api/yaml/parse", {"yaml": "- a\n"})[1])


class IngestasListTest(Base):
    def setUp(self):
        super().setUp()
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=ART)

    def _put(self, key, body):
        boto3.client("s3", region_name="us-east-1").put_object(Bucket=ART, Key=key, Body=body)

    def test_requires_the_gate(self):
        self.assertEqual(self.post("/api/ingestas")[1]["code"], "no_conectado")

    def test_lists_with_summary_and_tag_suggestions(self):
        self._put("cg3/config/ingestas/ventas_diarias/config.yaml", EXAMPLE.read_bytes())
        self._put("cg3/config/ingestas/rota/config.yaml", b"tabla: [\n")
        self._put("cg3/config/ingestas/Mal-Nombre/config.yaml", b"tabla: x\n")           # nombre inválido: se ignora
        self._put("cg3/config/ingestas/ventas_diarias/otra.txt", b"x")                    # no es config.yaml
        self.assertTrue(self.connect()["ok"])
        r = self.post("/api/ingestas")[1]
        self.assertEqual([i["tabla"] for i in r["ingestas"]], ["rota", "ventas_diarias"])
        v = next(i for i in r["ingestas"] if i["tabla"] == "ventas_diarias")
        self.assertEqual((v["owner"], v["centro_costo"], v["formatos"], v["columnas"]), ("equipo-analytics", "cc-1234", ["csv"], 5))
        self.assertTrue(next(i for i in r["ingestas"] if i["tabla"] == "rota")["ilegible"])
        self.assertTrue(r["detalle"])
        self.assertIn("cc-1234", r["sugerencias"]["centro_costo"])
        self.assertEqual(r["sugerencias"]["tipo"], ["iniciativa"])

    def test_many_configs_are_listed_without_reading_them(self):
        for n in range(4):
            self._put(f"cg3/config/ingestas/t{n:02d}/config.yaml", EXAMPLE.read_bytes())
        s3 = boto3.client("s3", region_name="us-east-1")
        r = uiapi.list_ingestas(s3, Names("acme-lake", "dev"), detail_limit=3)
        self.assertEqual((len(r["ingestas"]), r["detalle"]), (4, False))
        self.assertNotIn("owner", r["ingestas"][0])

    def test_load_returns_the_parsed_config(self):
        self._put("cg3/config/ingestas/ventas_diarias/config.yaml", EXAMPLE.read_bytes())
        self.assertTrue(self.connect()["ok"])
        r = self.post("/api/load", {"tabla": "ventas_diarias"})[1]
        self.assertEqual(r["config"]["tabla"], "ventas_diarias")
        self.assertEqual(r["config"]["tags"]["centro_costo"], "cc-1234")

    def test_status_after_connect_includes_the_project_for_page_reloads(self):
        self.assertTrue(self.connect()["ok"])
        st = self.post("/api/status")[1]
        self.assertEqual((st["project"], st["env"], st["region"]), ("acme-lake", "dev", "us-east-1"))


class WizardFilesTest(unittest.TestCase):
    def test_every_module_imported_by_the_plan_exists_and_has_the_step_contract(self):
        import re
        plan = (ui.WEB / "js" / "wizard" / "plan.js").read_text()
        mods = re.findall(r"from '\./(\w+)\.js'", plan)
        self.assertGreaterEqual(len(mods), 4)
        for m in mods:
            text = (ui.WEB / "js" / "wizard" / f"{m}.js").read_text()
            self.assertIn("export function render(ctx)", text, m)
            if m != "revision":                                  # la revisión es el paso final y no valida
                self.assertRegex(text, r"export (async )?function validate\(ctx\)", m)

    def test_routes_have_their_templates(self):
        app = (ui.WEB / "js" / "app.js").read_text()
        for name in ("ingestas", "asistente"):
            self.assertIn(f"{name}: {{ module: './views/{name}.js'", app)
            self.assertTrue((ui.WEB / "views" / f"{name}.html").is_file())
            self.assertTrue((ui.WEB / "js" / "views" / f"{name}.js").is_file())


SAMPLE_CSV = ("ID Cliente;Nombre;Monto Total;Fecha Alta;Activo;Codigo\n"
              "1;Ana;1250.50;2025-01-03;true;007\n2;Luis;99.00;2025-02-10;false;012\n3;Marta;310.75;2025-02-11;true;\n")


def b64(raw: bytes) -> str:
    import base64
    return base64.b64encode(raw).decode()


class SampleTest(Base):
    def infer(self, raw=SAMPLE_CSV.encode(), **extra):
        return self.post("/api/sample/infer", {"data": b64(raw), "filename": "m.csv", **extra})[1]

    def test_detects_format_and_columns_with_details(self):
        r = self.infer()
        self.assertEqual((r["format"]["separator"], r["format"]["encoding"], r["format"]["header"]), (";", "UTF-8", True))
        cols = {c["name"]: c for c in r["columns"]}
        self.assertEqual(list(cols), ["id_cliente", "nombre", "monto_total", "fecha_alta", "activo", "codigo"])
        self.assertEqual(cols["id_cliente"]["source_name"], "ID Cliente")
        self.assertEqual((cols["id_cliente"]["type"], cols["monto_total"]["type"], cols["fecha_alta"]["type"], cols["activo"]["type"]),
                         ("int", "double", "date", "boolean"))
        self.assertEqual(cols["monto_total"]["decimal"], "decimal(18,2)")
        self.assertEqual(cols["codigo"]["type"], "string")                            # 007 conserva sus ceros
        self.assertEqual(cols["codigo"]["nulls"], 1)
        self.assertIn("double", cols["id_cliente"]["compatible"])
        self.assertEqual(cols["nombre"]["examples"], ["Ana", "Luis", "Marta"])
        self.assertEqual(r["rows_sampled"], 3)
        self.assertEqual(r["preview"][0][:2], ["1", "Ana"])

    def test_gz_and_bom_and_truncated_files(self):
        import gzip
        r = self.post("/api/sample/infer", {"data": b64(gzip.compress(SAMPLE_CSV.encode())), "filename": "m.csv.gz"})[1]
        self.assertEqual(len(r["columns"]), 6)
        r = self.infer(b"\xef\xbb\xbf" + SAMPLE_CSV.encode())
        self.assertTrue(any("BOM" in w for w in r["warnings"]))
        self.assertEqual(r["columns"][0]["name"], "id_cliente")
        cut = SAMPLE_CSV.encode()[:-9]                                               # última fila a medias
        r = self.infer(cut, truncated=True)
        self.assertEqual(r["rows_sampled"], 2)
        self.assertTrue(r["truncated"])

    def test_overrides_correct_the_detection(self):
        r = self.infer(separator=",")
        self.assertEqual(len(r["columns"]), 1)
        self.assertTrue(any("sola columna" in w for w in r["warnings"]))
        r = self.infer(header=False)
        self.assertEqual(r["columns"][0]["name"], "col_1")
        self.assertEqual(r["rows_sampled"], 4)
        r = self.infer(("d\n03/01/2025\n04/01/2025\n").encode(), date_format="dd/MM/yyyy")
        self.assertEqual((r["columns"][0]["type"], r["format"]["date_format"]), ("date", "dd/MM/yyyy"))

    def test_duplicated_names_are_made_unique(self):
        r = self.infer(b"a,A,a\n1,2,3\n")
        self.assertEqual([c["name"] for c in r["columns"]], ["a", "a_2", "a_3"])

    def test_rejects_bad_input(self):
        for body in ({"data": "###", "filename": "m.csv"}, {"data": "", "filename": "m.csv"}, {"data": b64(b"x"), "filename": "m.zip"},
                     {"data": b64(b"not gzip"), "filename": "m.csv.gz"}, {"data": b64(b"\n\n"), "filename": "m.csv"}):
            self.assertIn("error", self.post("/api/sample/infer", body)[1], body["filename"])

    def test_decompression_is_capped(self):
        import gzip
        big = gzip.compress(b"a,b\n" + b"1,2\n" * 2_000_000)                         # ~8 MB descomprimido
        r = self.post("/api/sample/infer", {"data": b64(big), "filename": "big.csv.gz"})[1]
        self.assertTrue(r["truncated"])

    def test_validate_against_the_columns_being_defined(self):
        cols = [{"name": "id", "type": "int"}, {"name": "n", "type": "string"}]
        body = {"data": b64(b"id,n\n1,a\nx,b\n"), "filename": "m.csv", "format": {"separator": ",", "header": True}, "schema": cols}
        r = self.post("/api/sample/validate", body)[1]
        self.assertEqual(r["rows"], 2)
        self.assertTrue(any("columna id" in e for e in r["errors"]))
        body["data"] = b64(b"id,n\n1,a\n2,b\n")
        self.assertEqual(self.post("/api/sample/validate", body)[1]["errors"], [])
        self.assertIn("error", self.post("/api/sample/validate", {**body, "schema": []})[1])

    def test_oversized_body_is_rejected_not_truncated(self):
        import socket
        s = socket.create_connection(("127.0.0.1", self.srv.server_address[1]))
        s.sendall(f"POST /api/sample/infer HTTP/1.1\r\nHost: 127.0.0.1\r\nX-CG3-Token: tok\r\nContent-Length: {ui.MAX_BODY + 1}\r\n\r\n".encode())
        head = s.recv(4096).decode()
        s.close()
        self.assertIn("413", head.splitlines()[0])

    def test_empty_description_is_not_dumped(self):
        self.assertNotIn("descripcion", uiapi.obj_to_yaml({"version": 1, "tabla": "t", "descripcion": ""}))


class SampleOnTheExampleTest(Base):
    def test_example_sample_matches_the_example_config(self):
        raw = (Path(__file__).resolve().parents[2] / "examples" / "ventas_diarias_20250601.csv.gz").read_bytes()
        r = self.post("/api/sample/infer", {"data": b64(raw), "filename": "ventas_diarias_20250601.csv.gz"})[1]
        cfg = load_config(EXAMPLE, "dev", "acme-lake")
        self.assertEqual([c["name"] for c in r["columns"]], [c["name"] for c in cfg["schema"]])
        self.assertEqual((r["format"]["separator"], r["format"]["header"]), (cfg["format"]["separator"], True))
        ok = self.post("/api/sample/validate", {"data": b64(raw), "filename": "m.csv.gz", "format": cfg["format"], "schema": cfg["schema"]})[1]
        self.assertEqual(ok["errors"], [])


class Step4ApiTest(Base):
    def test_rule_metadata_matches_the_schema_and_the_semantic_checks(self):
        import json
        schema = json.loads((Path(__file__).resolve().parents[2] / "schema" / "ingesta.schema.json").read_text())
        enum = schema["properties"]["quality"]["properties"]["rules"]["items"]["properties"]["type"]["enum"]
        self.assertEqual(sorted(r["type"] for r in uiapi.QUALITY_RULES), sorted(enum))
        for r in uiapi.QUALITY_RULES:                                   # cada regla con su ejemplo + columnas válidas pasa el validador
            cfg = load_config(EXAMPLE, "dev", "acme-lake")
            rule = {"type": r["type"], **r["example"]}
            for f in r["fields"]:
                if f["kind"] == "column":
                    rule[f["name"]] = {"freshness": "fecha_venta", "range": "monto"}.get(r["type"], "id_venta")
                if f.get("required") and f["name"] not in rule:
                    rule[f["name"]] = 1
            cfg["quality"]["rules"] = [rule]
            self.assertEqual(schema_errors(cfg), [], r["type"])
            self.assertEqual(semantic_checks(cfg)[0], [], r["type"])

    def test_options_include_context_with_the_real_names(self):
        r = self.post("/api/wizard/options", {"env": "dev"})[1]
        self.assertEqual(r["context"]["landing_bucket"], "acme-lake-landing-dev")
        self.assertEqual(r["context"]["landing_db"], "db_acme_lake_landing_dev")
        self.assertEqual({o["value"] for o in r["priorities"]}, {"alta", "normal", "baja"})
        self.assertEqual([w["value"] for w in r["worker_types"]][1:], ["G.1X", "G.2X", "G.4X", "G.8X"])
        self.assertEqual([x["value"] for x in r["compressions"]], ["snappy", "zstd", "gzip"])

    def test_cron_presets_are_valid_and_bad_ones_are_explained(self):
        for p in uiapi.wizard_options()["cron_presets"]:
            self.assertTrue(self.post("/api/cron/check", {"cron": p["cron"]})[1]["ok"], p["cron"])
        for bad, frag in (("0 6 * * ? *", "cron("), ("cron(0 6 * * ?)", "6"), ("cron(61 6 * * ? *)", "0 y 59"),
                          ("cron(0 6 1 * MON *)", "«?»"), ("cron(0 6 * * * *)", "«?»")):
            r = self.post("/api/cron/check", {"cron": bad})[1]
            self.assertFalse(r["ok"], bad)
            self.assertIn(frag, r["error"], bad)

    def test_timezones_are_real(self):
        import zoneinfo
        for z in uiapi.TIMEZONES:
            zoneinfo.ZoneInfo(z)

    def test_pattern_check(self):
        self.assertEqual(self.post("/api/pattern/check", {"pattern": r"\d{8}", "filename": "ventas_20250601.csv"})[1], {"ok": True, "value": "20250601"})
        self.assertFalse(self.post("/api/pattern/check", {"pattern": r"\d{8}", "filename": "sin_fecha.csv"})[1]["ok"])
        self.assertIn("inválido", self.post("/api/pattern/check", {"pattern": "(", "filename": "x"})[1]["error"])
        self.assertFalse(self.post("/api/pattern/check", {"pattern": "", "filename": "x"})[1]["ok"])

    def test_schema_drift_options_match_the_schema(self):
        import json
        schema = json.loads((Path(__file__).resolve().parents[2] / "schema" / "ingesta.schema.json").read_text())
        self.assertEqual([o["value"] for o in uiapi.wizard_options()["schema_drift"]], schema["properties"]["schema_drift"]["enum"])

    def test_every_step_of_the_plan_is_implemented(self):
        plan = (ui.WEB / "js" / "wizard" / "plan.js").read_text()
        self.assertNotIn("module: null", plan)


if __name__ == "__main__":
    unittest.main()
