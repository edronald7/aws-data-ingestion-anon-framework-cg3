"""Manejadores de comandos de `cg3` y `cg3 anon` (cableado, salida y códigos de retorno) con moto y dobles: ninguna prueba toca AWS.
Las funciones de `aws.py`/`anon_aws.py` que hablan con servicios sin soporte en moto (CloudFormation, Lambda) se sustituyen."""
import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import boto3
import yaml
from moto import mock_aws

try:
    import aws_guard
except ImportError:
    from tests import aws_guard

from cg3 import anon_aws as A
from cg3 import aws, build
from cg3.buckets import Names
from cg3.cli import main

ROOT = Path(__file__).resolve().parents[2]
N = Names("acme-lake", "dev")
ART, LOGS = N.bucket("artifacts"), N.bucket("logs_qa")
_saved: dict = {}


def setUpModule():
    _saved.update(aws_guard.isolate())


def tearDownModule():
    aws_guard.restore(_saved)


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def example(**mut):
    cfg = yaml.safe_load((ROOT / "examples" / "clientes_360.anon.yaml").read_text(encoding="utf-8"))
    for fn in mut.values():
        fn(cfg)
    return yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)


class MotoBase(unittest.TestCase):
    def setUp(self):
        self.moto = mock_aws()
        self.moto.start()
        self.addCleanup(self.moto.stop)
        aws_guard.assert_moto()
        self.s3 = boto3.client("s3", region_name="us-east-1")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def base(self, *extra):
        return ["--project", "acme-lake", "--env", "dev", *extra]

    def put(self, bucket, key, body):
        self.s3.put_object(Bucket=bucket, Key=key, Body=body if isinstance(body, bytes) else body.encode())


class AnonOperationTest(MotoBase):
    def setUp(self):
        super().setUp()
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")
        self.s3.create_bucket(Bucket=LOGS)
        self.put(ART, A.config_key("clientes_360"), example())
        old = (datetime.now(timezone.utc) - timedelta(minutes=300)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.put(LOGS, "cg3/anon/state/clientes_360/periodo=2025-06-01.json", json.dumps({"estado": "SUCCEEDED", "fingerprint": "f1"}))
        self.put(LOGS, "cg3/anon/attempts/clientes_360/periodo=2025-06-02.json", json.dumps({"fingerprint": "f2", "attempts": 3, "last_attempt": "2026-11-17T10:00:00Z"}))
        self.put(LOGS, "cg3/anon/attempts/clientes_360/periodo=2025-06-03.json", json.dumps({"fingerprint": "f3", "attempts": 1, "last_attempt": "2026-11-17T10:00:00Z"}))
        self.put(LOGS, "cg3/anon/locks/clientes_360/periodo=2025-06-04.lock", json.dumps({"created_at": old}))

    def test_status_lists_states_and_flags_orphan_locks(self):
        rc, out, err = cli("anon", "status", *self.base())
        self.assertEqual(rc, 0, err)
        self.assertIn("clientes_360", out)
        self.assertIn("DETENIDA (máx. intentos)", out)
        self.assertIn("reintentando", out)
        self.assertIn("posible lock HUÉRFANO", out)
        self.assertIn("cg3/anon/locks/clientes_360/periodo=2025-06-04.lock", out)

    def test_status_for_an_unknown_name_fails_and_without_configs_is_empty(self):
        rc, out, _ = cli("anon", "status", "no_existe", *self.base())
        self.assertEqual(rc, 1)
        self.assertIn("Sin anonimizaciones desplegadas para 'no_existe'", out)

    def test_status_check_and_runs_use_the_trigger_and_athena_helpers(self):
        res = {"config_errors": ["x/config.yaml: error"], "anonimizaciones": {"clientes_360": {"pendientes": 2, "omitidas": {"sin_cambios": 1}, "estado": "ok"}}}
        runs = [{"created_at": "2026-11-18 21:00:00", "particion": "periodo=2025-06-01", "estado": "SUCCEEDED", "rows_in": 10, "rows_out": 10,
                 "audit": "OK", "unlisted_dropped": 0, "leak_findings": 0, "error": None}]
        with mock.patch.object(A, "invoke_trigger", return_value=res) as inv, mock.patch.object(A, "recent_runs", return_value=runs) as rr:
            rc, out, err = cli("anon", "status", "clientes_360", "--check", "--runs", "3", *self.base())
        self.assertEqual(rc, 0, err)
        self.assertEqual(inv.call_args.args[1], {"source": "cg3.anon.reconcile", "dry_run": True})            # `--check` nunca ejecuta nada
        self.assertEqual(rr.call_args.args[2:], ("clientes_360", 3))
        self.assertIn("ERROR  x/config.yaml: error", out)
        self.assertIn("pendientes=2", out)
        self.assertIn("Ejecuciones recientes", out)
        self.assertIn("periodo=2025-06-01", out)

    def test_history_and_rollback_simulate_by_default_and_restore_with_yes(self):
        self.put(ART, A.config_key("clientes_360"), example(a=lambda c: c.update(descripcion="v2")))
        rc, out, _ = cli("anon", "history", "clientes_360", *self.base())
        self.assertEqual(rc, 0)
        versions = [v["version_id"] for v in A.config_history(self.s3, N, "clientes_360")]
        self.assertEqual(len(versions), 2)
        old = versions[1]
        self.assertIn(old, out)
        rc, out, _ = cli("anon", "rollback", "clientes_360", "--version", old, *self.base())
        self.assertEqual(rc, 0)
        self.assertIn("Simulación: se restauraría", out)
        self.assertIn(b"v2", self.s3.get_object(Bucket=ART, Key=A.config_key("clientes_360"))["Body"].read())     # no cambió
        rc, out, _ = cli("anon", "rollback", "clientes_360", "--version", old, "--yes", *self.base())
        self.assertIn("Nueva versión:", out)
        self.assertNotIn(b"v2", self.s3.get_object(Bucket=ART, Key=A.config_key("clientes_360"))["Body"].read())

    def test_rollback_with_a_version_that_does_not_validate_is_an_error_not_a_traceback(self):
        bad = self.s3.put_object(Bucket=ART, Key=A.config_key("clientes_360"), Body=b"version: 1\nnombre: x\n")["VersionId"]
        rc, out, err = cli("anon", "rollback", "clientes_360", "--version", bad, "--yes", *self.base())
        self.assertEqual(rc, 2)
        self.assertIn("no valida", err)

    def test_run_builds_the_trigger_payload(self):
        calls = []
        with mock.patch.object(A, "invoke_trigger", side_effect=lambda names, payload, **kw: calls.append(payload) or {"ok": True}):
            cli("anon", "run", "clientes_360", *self.base())
            cli("anon", "run", "clientes_360", "--force", *self.base())
            cli("anon", "run", "clientes_360", "--partition", "periodo=2025-06-01", "--force", "--dry-run", *self.base())
        self.assertEqual(calls, [{"nombre": "clientes_360", "dry_run": False},
                                 {"nombre": "clientes_360", "dry_run": False, "force": True},
                                 {"nombre": "clientes_360", "dry_run": True, "partition_key": "periodo=2025-06-01", "force": True}])

    def test_keys_status_init_and_rotate(self):
        kms = boto3.client("kms", region_name="us-east-1")
        kms.create_alias(AliasName=N.anon_key_alias, TargetKeyId=kms.create_key()["KeyMetadata"]["KeyId"])
        rc, out, _ = cli("anon", "keys", "init", *self.base())                                              # simulación
        self.assertEqual(rc, 0)
        self.assertIn("(simulación; use --yes para crearla)", out)
        self.assertEqual(A.key_versions(boto3.client("secretsmanager", region_name="us-east-1"), N), [])
        rc, out, _ = cli("anon", "keys", "init", "--yes", *self.base())
        self.assertIn("Creada la versión 1", out)
        self.assertIn("Siguiente:", out)
        rc, out, _ = cli("anon", "keys", "rotate", "--yes", *self.base())
        self.assertIn("Creada la versión 2", out)
        self.assertIn("suba `privacy.key_version`", out)
        rc, out, _ = cli("anon", "keys", "status", *self.base())
        self.assertEqual(rc, 0)
        self.assertIn("los valores NUNCA se muestran", out)
        self.assertIn("clientes_360: key_version 1", out)
        self.assertIn("hay una versión más nueva", out)                                                      # la config usa la 1 y existe la 2

    def test_keys_status_warns_about_a_config_that_uses_a_missing_version(self):
        self.put(ART, A.config_key("otra"), example(a=lambda c: (c.update(nombre="otra"), c["privacy"].update(key_version=9))))
        _, out, _ = cli("anon", "keys", "status", *self.base())
        self.assertIn("otra: key_version 9   <- NO EXISTE esa versión", out)

    def test_deploy_dry_run_then_yes(self):
        boto3.client("athena", region_name="us-east-1").create_work_group(
            Name=N.anon_workgroup, Configuration={"ResultConfiguration": {"OutputLocation": f"s3://{LOGS}/cg3/athena-results/"}})
        path = self.dir / "c.yaml"
        path.write_text(example(a=lambda c: c.update(descripcion="nueva")), encoding="utf-8")
        rc, out, _ = cli("anon", "deploy", str(path), *self.base())
        self.assertEqual(rc, 0)
        self.assertIn("Simulación:", out)
        self.assertIn("(use --yes para subir la config y crear la tabla)", out)
        rc, out, err = cli("anon", "deploy", str(path), "--yes", *self.base())
        self.assertEqual(rc, 0, err)
        self.assertIn("Desplegado:", out)
        self.assertIn("DDL Athena: SUCCEEDED", out)
        self.assertIn(b"nueva", self.s3.get_object(Bucket=ART, Key=A.config_key("clientes_360"))["Body"].read())

    def test_deploy_refuses_a_config_with_pending_tags(self):
        path = self.dir / "c.yaml"
        path.write_text(example(a=lambda c: c["tags"].update(owner="CAMBIAR")), encoding="utf-8")
        rc, _, err = cli("anon", "deploy", str(path), "--yes", *self.base())
        self.assertEqual(rc, 2)
        self.assertIn("CAMBIAR", err)

    def test_bootstrap_wiring_with_the_real_builder_and_aws_replaced(self):
        calls = []

        def fake(names, **kw):
            calls.append(kw)
            return {"dry_run": kw["dry_run"], "steps": ["paso"], "stack": "CREADO"}
        with mock.patch.object(A, "bootstrap", side_effect=fake), mock.patch.object(build, "ensure_anon_artifacts") as ens:
            rc, out, _ = cli("anon", "bootstrap", "--layers", "landing, staging", "--reconcile-minutes", "5", "--alert-email", "", *self.base())
            self.assertEqual(rc, 0)
            self.assertIn("(simulación; use --yes para ejecutar)", out)
            ens.assert_not_called()                                                                          # simular no construye ni sube nada
            rc, out, _ = cli("anon", "bootstrap", "--layers", "staging", "--yes", *self.base())
            self.assertEqual(rc, 0)
            ens.assert_called_once()
        self.assertEqual([c["dry_run"] for c in calls], [True, True, False])                                  # el plan siempre se calcula primero
        self.assertEqual(calls[0]["layers"], ("landing", "staging"))
        self.assertEqual((calls[0]["reconcile_minutes"], calls[0]["alert_email"]), (5, ""))
        self.assertEqual(calls[2]["layers"], ("staging",))
        self.assertIn('"stack": "CREADO"', out)


class IngestionOperationTest(MotoBase):
    """`cg3 history|rollback|status|run|estimate|metrics|deploy|bootstrap` (ingesta)."""

    def setUp(self):
        super().setUp()
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")
        self.s3.create_bucket(Bucket=LOGS)
        self.cfg = (ROOT / "examples" / "ventas_diarias.yaml").read_text(encoding="utf-8")
        self.put(ART, aws.config_key("ventas_diarias"), self.cfg)

    def test_history_and_rollback(self):
        self.put(ART, aws.config_key("ventas_diarias"), self.cfg + "\n# v2\n")
        versions = [v["version_id"] for v in aws.config_history(self.s3, N, "ventas_diarias")]
        rc, out, _ = cli("history", "ventas_diarias", *self.base())
        self.assertEqual(rc, 0)
        self.assertIn(versions[0], out)
        rc, out, _ = cli("rollback", "ventas_diarias", "--version", versions[1], *self.base())
        self.assertIn("Simulación: se restauraría", out)
        rc, out, _ = cli("rollback", "ventas_diarias", "--version", versions[1], "--yes", *self.base())
        self.assertIn("Nueva versión:", out)
        self.assertNotIn(b"# v2", self.s3.get_object(Bucket=ART, Key=aws.config_key("ventas_diarias"))["Body"].read())

    def test_status_with_states_orphan_locks_and_runs(self):
        old = (datetime.now(timezone.utc) - timedelta(minutes=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.put(LOGS, "cg3/state/ventas_diarias/periodo=2025-06-01.json", json.dumps({"estado": "SUCCEEDED", "fingerprint": "f"}))
        self.put(LOGS, "cg3/locks/ventas_diarias/periodo=2025-06-02.lock", json.dumps({"created_at": old}))
        with mock.patch.object(aws, "recent_runs", return_value=[{"created_at": "2026-11-18 21:00", "particion": "p", "estado": "SUCCEEDED",
                                                                 "rows_out": 5, "rows_rejected": 0, "quality_status": "OK", "error": None}]):
            rc, out, err = cli("status", "ventas_diarias", "--runs", "2", *self.base())
        self.assertEqual(rc, 0, err)
        self.assertIn("ventas_diarias", out)
        self.assertIn("posible lock HUÉRFANO", out)
        self.assertIn("Ejecuciones recientes", out)

    def test_run_and_estimate_use_the_planner_invocation(self):
        with mock.patch.object(aws, "invoke_planner", return_value={"runs": [], "tables": {"ventas_diarias": {"estado": "sin_cambios"}}}) as inv:
            rc, out, _ = cli("run", "ventas_diarias", "--partition", "20250601", "--force", "--dry-run", *self.base())
            self.assertEqual(rc, 0)
            self.assertEqual((inv.call_args.kwargs["partition_key"], inv.call_args.kwargs["force"], inv.call_args.kwargs["dry_run"]), ("20250601", True, True))
            rc, out, _ = cli("estimate", "ventas_diarias", *self.base())
            self.assertIn("Nada pendiente", out)
        run = {"mode": "lote", "worker_type": "G.1X", "workers": 4, "est_gb": 1.2, "job": "cg3_ingest_x", "tables": [["ventas_diarias", "p=1"]]}
        with mock.patch.object(aws, "invoke_planner", return_value={"runs": [run]}):
            rc, out, _ = cli("estimate", "ventas_diarias", *self.base())
        self.assertIn("cg3_ingest_x", out)
        self.assertIn("ventas_diarias/p=1", out)

    def test_metrics_prints_the_three_reports(self):
        with mock.patch.object(aws, "athena_rows", return_value=[]) as rows:
            rc, out, _ = cli("metrics", "ventas_diarias", "--last", "3", *self.base())
        self.assertEqual(rc, 0)
        self.assertEqual(rows.call_count, 3)
        for title in ("Ingestas por día", "Violaciones de calidad", "Columnas con nulos"):
            self.assertIn(title, out)

    def test_deploy_simulates_by_default_and_writes_with_yes(self):
        path = self.dir / "v.yaml"
        path.write_text(self.cfg + "\n# nueva\n", encoding="utf-8")
        rc, out, err = cli("deploy", str(path), "--no-ddl", *self.base())
        self.assertEqual(rc, 0, err)
        self.assertIn("Simulación:", out)
        self.assertNotIn(b"# nueva", self.s3.get_object(Bucket=ART, Key=aws.config_key("ventas_diarias"))["Body"].read())
        rc, out, err = cli("deploy", str(path), "--no-ddl", "--yes", *self.base())
        self.assertEqual(rc, 0, err)
        self.assertIn("Desplegado:", out)
        self.assertIn(b"# nueva", self.s3.get_object(Bucket=ART, Key=aws.config_key("ventas_diarias"))["Body"].read())

    def test_deploy_of_an_invalid_config_returns_1_and_writes_nothing(self):
        path = self.dir / "mala.yaml"
        path.write_text("version: 1\ntabla: x\n", encoding="utf-8")
        with mock.patch.object(aws, "deploy_config") as dep:
            rc, out, err = cli("deploy", str(path), "--yes", *self.base())
        self.assertEqual(rc, 1)
        dep.assert_not_called()

    def test_bootstrap_wiring(self):
        calls = []
        with mock.patch.object(aws, "bootstrap", side_effect=lambda names, **kw: calls.append(kw) or {"dry_run": kw["dry_run"], "steps": ["x"], "stack": "CREADO"}):
            rc, out, _ = cli("bootstrap", "--alert-email", "a@acme.example", "--cycle-minutes", "10", *self.base())
            self.assertEqual(rc, 0)
            self.assertIn("(simulación; use --yes para ejecutar)", out)
            rc, out, _ = cli("bootstrap", "--yes", *self.base())
        self.assertEqual([c["dry_run"] for c in calls], [True, True, False])
        self.assertEqual((calls[0]["alert_email"], calls[0]["cycle_minutes"]), ("a@acme.example", 10))


class ErrorMappingTest(unittest.TestCase):
    """`main` traduce los errores esperables en mensajes y códigos de salida, sin traceback."""

    def test_botocore_errors_become_a_clear_message(self):
        from botocore.exceptions import ClientError
        err = ClientError({"Error": {"Code": "AccessDenied", "Message": "no tiene permiso"}}, "GetObject")
        with mock.patch.object(aws, "session", side_effect=err):
            rc, out, e = cli("history", "t", "--project", "acme-lake", "--env", "dev")
        self.assertEqual(rc, 2)
        self.assertIn("Error de AWS (ClientError): no tiene permiso", e)

    def test_missing_files_and_unknown_projects_are_errors_with_code_2(self):
        rc, _, e = cli("validate", "/no/existe.yaml", "--project", "acme-lake", "--env", "dev")
        self.assertEqual(rc, 2)
        self.assertIn("Error:", e)

    def test_unexpected_exceptions_are_not_swallowed(self):
        with mock.patch.object(aws, "session", side_effect=RuntimeError("bug")):
            with self.assertRaises(RuntimeError):
                cli("history", "t", "--project", "acme-lake", "--env", "dev")

    def test_wizard_without_tkinter_is_code_2(self):
        import builtins
        real = builtins.__import__

        def no_tk(name, *a, **kw):
            if name == "cg3" and a and a[2] and "wizard" in a[2]:
                raise ImportError("No module named '_tkinter'")
            return real(name, *a, **kw)
        with mock.patch("builtins.__import__", side_effect=no_tk):
            rc, _, e = cli("wizard")
        self.assertEqual(rc, 2)
        self.assertIn("Tkinter", e)


if __name__ == "__main__":
    unittest.main()
