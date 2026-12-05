import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

try:
    import boto3
    from moto import mock_aws
except ImportError:  # extras opcionales
    raise unittest.SkipTest("boto3/moto no instalados")

from cg3 import aws, ui
from cg3.buckets import Names
from cg3.cli import _table, main

try:
    import aws_guard
except ImportError:                                  # `python -m unittest tests.<módulo>` (sin la carpeta en sys.path)
    from tests import aws_guard
_saved: dict = {}


def setUpModule():
    _saved.update(aws_guard.isolate())               # sin perfiles ni credenciales reales mientras corre este módulo


def tearDownModule():
    aws_guard.restore(_saved)


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "ventas_diarias.yaml"
ART, LOGS = "acme-lake-artifacts-dev", "acme-lake-logs-qa-dev"
DEV = Names("acme-lake", "dev")


def put(s3, bucket, key, body):
    s3.put_object(Bucket=bucket, Key=key, Body=body if isinstance(body, bytes) else json.dumps(body).encode())


@mock_aws
class TestHistoryRollback(unittest.TestCase):
    def setUp(self):
        os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
        aws_guard.assert_moto()
        self.s3 = boto3.client("s3", region_name="us-east-1")
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")
        self.good = EXAMPLE.read_bytes()
        self.key = aws.config_key("ventas_diarias")

    def test_history_and_rollback(self):
        put(self.s3, ART, self.key, self.good)
        put(self.s3, ART, self.key, self.good + b"# cambio\n")
        put(self.s3, ART, self.key, self.good.replace(b"quiet_minutes: 15", b"quiet_minutes: 99"))
        h = aws.config_history(self.s3, DEV, "ventas_diarias")
        self.assertEqual(len(h), 3)
        self.assertTrue(h[0]["is_latest"])
        old = h[2]["version_id"]
        r = aws.rollback_config(self.s3, DEV, "ventas_diarias", old, dry_run=True)
        self.assertTrue(r["dry_run"])
        self.assertEqual(len(aws.config_history(self.s3, DEV, "ventas_diarias")), 3)         # simulación no escribe
        r = aws.rollback_config(self.s3, DEV, "ventas_diarias", old, dry_run=False)
        self.assertTrue(r["version_nueva"])
        self.assertEqual(len(aws.config_history(self.s3, DEV, "ventas_diarias")), 4)         # historial se conserva
        cur = self.s3.get_object(Bucket=ART, Key=self.key)["Body"].read()
        self.assertEqual(cur, self.good)

    def test_rollback_rejects_invalid_version_and_bad_names(self):
        put(self.s3, ART, self.key, b"tabla: rota\n")
        put(self.s3, ART, self.key, self.good)
        bad = aws.config_history(self.s3, DEV, "ventas_diarias")[1]["version_id"]
        with self.assertRaises(ValueError):
            aws.rollback_config(self.s3, DEV, "ventas_diarias", bad, dry_run=False)
        for t in ("Ventas", "a; drop", "../x", ""):
            with self.assertRaises(ValueError):
                aws.config_key(t)


@mock_aws
class TestStatusAndAthena(unittest.TestCase):
    def setUp(self):
        os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
        aws_guard.assert_moto()
        self.s3 = boto3.client("s3", region_name="us-east-1")
        for b in (ART, LOGS):
            self.s3.create_bucket(Bucket=b)

    def test_status_summary(self):
        for t in ("t1", "t2"):
            put(self.s3, ART, f"cg3/config/ingestas/{t}/config.yaml", b"x")
        put(self.s3, LOGS, "cg3/state/t1/20250531.json", {"fingerprint": "a"})
        put(self.s3, LOGS, "cg3/state/t1/20250601.json", {"fingerprint": "b"})
        put(self.s3, LOGS, "cg3/state/t1/_last_launch.json", {"at": "2025-06-01T06:00:00Z"})
        put(self.s3, LOGS, "cg3/state/t1/_attempts/20250602.json", {"attempts": 3, "last_attempt": "2025-06-02T06:00:00Z"})
        put(self.s3, LOGS, "cg3/state/t1/_attempts/20250603.json", {"attempts": 1, "last_attempt": "2025-06-03T06:00:00Z"})
        put(self.s3, LOGS, "cg3/state/t1/_attempts/20250531.json", {"attempts": 2, "last_attempt": "2025-06-01T06:00:00Z"})   # ya ingestada
        put(self.s3, LOGS, "cg3/locks/t1/20250604.lock", {"run_id": "r", "created_at": "2025-06-04T06:00:00Z"})
        rows = {r["tabla"]: r for r in aws.status_data(self.s3, DEV)}
        self.assertEqual(set(rows), {"t1", "t2"})
        t1 = rows["t1"]
        self.assertEqual(t1["particiones"], 2)                                  # no cuenta archivos que empiezan con _
        self.assertEqual(t1["ultimo_lanzamiento"], "2025-06-01T06:00:00Z")
        self.assertEqual([d["partition_key"] for d in t1["detenidas"]], ["20250602"])
        self.assertEqual([d["partition_key"] for d in t1["reintentando"]], ["20250603"])          # 20250531 tiene manifiesto: no cuenta
        self.assertEqual(t1["en_curso"][0]["partition_key"], "20250604")
        self.assertGreater(t1["en_curso"][0]["minutos"], 135)                                    # lock de 2025: huérfano
        self.assertEqual(rows["t2"]["particiones"], 0)
        self.assertEqual([r["tabla"] for r in aws.status_data(self.s3, DEV, "t2")], ["t2"])
        self.assertEqual(aws.status_data(self.s3, DEV, "nada"), [])

    def test_cli_status_flags_orphan_lock_and_aws_errors_are_clean(self):
        import contextlib, io
        put(self.s3, ART, "cg3/config/ingestas/t1/config.yaml", b"x")
        put(self.s3, LOGS, "cg3/locks/t1/20250604.lock", {"run_id": "r", "created_at": "2025-06-04T06:00:00Z"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["status", "--project", "lakehouse-cl".replace("lakehouse-cl", "acme-lake"), "--env", "dev"]), 0)
        self.assertIn("posible lock HUÉRFANO", out.getvalue())
        self.assertIn("--force", out.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):                                                    # versión inexistente: sin traceback
            rc = main(["rollback", "t1", "--project", "acme-lake", "--env", "dev", "--version", "no-existe", "--yes"])
        self.assertEqual(rc, 2)
        self.assertIn("Error de AWS", err.getvalue())

    def test_cli_status_exit_codes(self):
        put(self.s3, ART, "cg3/config/ingestas/t1/config.yaml", b"x")
        self.assertEqual(main(["status", "--project", "acme-lake", "--env", "dev"]), 0)
        self.assertEqual(main(["status", "inexistente", "--project", "acme-lake", "--env", "dev"]), 1)

    def test_metrics_queries_are_validated(self):
        q = aws.metrics_queries("ventas_diarias", 7)
        self.assertEqual(set(q), {"ingestas", "violaciones", "nulos"})
        self.assertIn("tabla = 'ventas_diarias'", q["ingestas"])
        self.assertIn("date_add('day', -7, current_date)", q["nulos"])
        for bad in (("x'; drop table y; --", 7), ("ventas", 0), ("ventas", 9999)):
            with self.assertRaises(ValueError):
                aws.metrics_queries(*bad)

    def test_athena_rows_runs(self):
        athena = boto3.client("athena", region_name="us-east-1")
        athena.create_work_group(Name="cg3-acme-lake-dev", Configuration={"ResultConfiguration": {"OutputLocation": "s3://x/y/"}})
        self.assertIsInstance(aws.athena_rows(athena, "SELECT 1", DEV.workgroup, DEV.metrics_db), list)
        self.assertIsInstance(aws.recent_runs(athena, DEV, "ventas_diarias"), list)

    def test_table_formatting(self):
        out = _table([{"a": 1, "b": None}, {"a": 22, "b": "x"}], ["a", "b"])
        self.assertIn("a ", out.splitlines()[0])
        self.assertEqual(len(out.splitlines()), 4)
        self.assertEqual(_table([], ["a"]).strip(), "(sin datos)")


class TestUI(unittest.TestCase):
    def setUp(self):
        self.token = "tok123"
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(self.token, None, None, "acme-lake"))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def post(self, path, body, token="tok123"):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", **({"X-CG3-Token": token} if token else {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_page_embeds_token_and_requires_it(self):
        html = urllib.request.urlopen(self.base + "/").read().decode()
        self.assertIn(self.token, html)
        self.assertEqual(self.post("/api/validate", {"yaml": "x"}, token=None)[0], 403)
        self.assertEqual(self.post("/api/validate", {"yaml": "x"}, token="otro")[0], 403)

    def test_validate_plan_and_dry_deploy(self):
        text = EXAMPLE.read_text()
        code, r = self.post("/api/validate", {"yaml": text, "env": "dev"})
        self.assertEqual((code, r["errors"]), (200, []))
        code, r = self.post("/api/plan", {"yaml": text, "env": "dev"})
        self.assertIn("Plan de ingesta: ventas_diarias", r["text"])
        self.assertIn("acme-lake-input-dev", r["text"])
        code, r = self.post("/api/deploy", {"yaml": text, "env": "dev", "confirm": False})        # simulación: sin AWS
        self.assertIn("Simulación", r["text"])
        self.assertIn("CREATE EXTERNAL TABLE", r["text"])

    def test_invalid_inputs(self):
        _, r = self.post("/api/validate", {"yaml": "tabla: x\n", "env": "dev"})
        self.assertTrue(r["errors"])
        _, r = self.post("/api/plan", {"yaml": "tabla: x\n", "env": "dev"})
        self.assertTrue(r["errors"] and "text" not in r)
        _, r = self.post("/api/validate", {"yaml": "- lista\n", "env": "dev"})
        self.assertIn("error", r)
        _, r = self.post("/api/validate", {"yaml": "x", "env": "Dev!"})
        self.assertIn("error", r)

    def test_rejects_foreign_host_header(self):                       # anti DNS rebinding
        for method, path in (("GET", "/"), ("POST", "/api/validate")):
            req = urllib.request.Request(self.base + path, b"{}" if method == "POST" else None, method=method,
                                         headers={"Host": "evil.example.com", "X-CG3-Token": self.token})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 403)
        req = urllib.request.Request(self.base + "/", headers={"Host": f"localhost:{self.srv.server_address[1]}"})
        self.assertEqual(urllib.request.urlopen(req).status, 200)

    def test_serve_only_localhost(self):
        with self.assertRaises(ValueError):
            ui.serve(host="0.0.0.0")


if __name__ == "__main__":
    unittest.main()
