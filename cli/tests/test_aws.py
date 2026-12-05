import os
import tempfile
import unittest
from pathlib import Path

try:
    import boto3
    from moto import mock_aws
except ImportError:  # extras opcionales: pip install boto3 moto
    raise unittest.SkipTest("boto3/moto no instalados")

from cg3 import aws
from cg3.buckets import Names
from cg3.cli import main
from cg3.config import load_config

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
DEV, PRD = Names("acme-lake", "dev"), Names("acme-lake", "prd")


def fake_dist(d: Path) -> dict:
    out = {}
    for k, n in (("planner_zip", "planner.zip"), ("job_zip", "cg3job.zip"), ("job_script", "cg3_ingest.py")):
        (d / n).write_bytes(b"x")
        out[k] = d / n
    out["template"] = ROOT / "infra" / "bootstrap.yaml"
    out["sizing"] = ROOT / "examples" / "sizing.yaml"
    return out


@mock_aws
class TestAws(unittest.TestCase):
    def setUp(self):
        os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
        aws_guard.assert_moto()
        self.s3 = boto3.client("s3", region_name="us-east-1")

    def test_bootstrap_dry_run_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            dist = fake_dist(Path(d))
            r = aws.bootstrap(DEV, dist=dist, dry_run=True)
            self.assertTrue(r["dry_run"])
            self.assertIn("acme-lake-artifacts-dev", r["steps"][0])
            dist["planner_zip"] = Path(d) / "no_existe.zip"
            with self.assertRaises(FileNotFoundError):
                aws.bootstrap(DEV, dist=dist, dry_run=True)

    def test_artifacts_bucket_and_upload_keeps_sizing(self):
        self.assertTrue(aws.ensure_artifacts_bucket(self.s3, "acme-lake-artifacts-dev", "us-east-1"))
        self.assertFalse(aws.ensure_artifacts_bucket(self.s3, "acme-lake-artifacts-dev", "us-east-1"))   # idempotente
        self.assertEqual(self.s3.get_bucket_versioning(Bucket="acme-lake-artifacts-dev")["Status"], "Enabled")
        with tempfile.TemporaryDirectory() as d:
            dist = fake_dist(Path(d))
            files = aws.artifact_files(dist["planner_zip"], dist["job_zip"], dist["job_script"], dist["template"], dist["sizing"])
            first = aws.upload_artifacts(self.s3, "acme-lake-artifacts-dev", files)
            self.assertIn("cg3/code/planner/planner.zip", first)
            self.assertIn("cg3/config/sizing.yaml", first)
            second = aws.upload_artifacts(self.s3, "acme-lake-artifacts-dev", files)
            self.assertNotIn("cg3/config/sizing.yaml", second)                    # no pisa el sizing calibrado
            self.assertIn("cg3/code/glue/cg3_ingest.py", second)

    def test_stack_parameters_detect_existing_buckets_and_keep_previous(self):
        self.s3.create_bucket(Bucket="acme-lake-input-dev")                      # el input ya existe (productores)
        p = {x["ParameterKey"]: x["ParameterValue"] for x in aws.stack_parameters(
            DEV, None, self.s3, alert_email="a@b.c", cycle_minutes=10, marker_rule=True, admin_arns=["arn:aws:iam::111111111111:role/Admin"])}
        self.assertEqual((p["CreateInputBucket"], p["CreateLandingBucket"], p["CreateLogsBucket"]), ("false", "true", "true"))
        self.assertEqual((p["PlannerCycleMinutes"], p["EnableReadyMarkerRule"], p["AlertEmail"]), ("10", "true", "a@b.c"))
        prev = {"Parameters": [{"ParameterKey": "CreateLandingBucket", "ParameterValue": "true"},
                               {"ParameterKey": "CreateInputBucket", "ParameterValue": "true"},
                               {"ParameterKey": "CreateLogsBucket", "ParameterValue": "true"}]}
        self.s3.create_bucket(Bucket="acme-lake-landing-dev")                    # lo creó el stack: se conserva 'true'
        p = {x["ParameterKey"]: x["ParameterValue"] for x in aws.stack_parameters(
            DEV, prev, self.s3, alert_email="", cycle_minutes=15, marker_rule=False, admin_arns=[])}
        self.assertEqual((p["CreateInputBucket"], p["CreateLandingBucket"]), ("true", "true"))

    def test_deploy_config_uploads_versioned_and_runs_ddl(self):
        aws.ensure_artifacts_bucket(self.s3, "acme-lake-artifacts-dev", "us-east-1")
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "ventas.yaml"
            src.write_text(EXAMPLE.read_text().replace("descripcion: Ventas diarias por canal", "descripcion: Ventas ${project}/${env}"))
            cfg = load_config(src, "dev", "acme-lake")
            r = aws.deploy_config(src, cfg, DEV, with_ddl=True, dry_run=True)
            self.assertTrue(r["dry_run"])
            self.assertIn("CREATE EXTERNAL TABLE", r["ddl"])
            r = aws.deploy_config(src, cfg, DEV, with_ddl=False, dry_run=False)
            self.assertTrue(r["version_id"])
            body = self.s3.get_object(Bucket="acme-lake-artifacts-dev", Key="cg3/config/ingestas/ventas_diarias/config.yaml")["Body"].read()
            self.assertIn(b"${project}/${env}", body)               # se sube tal cual; el Planner resuelve las variables
            # con DDL (Athena simulada; el workgroup lo crea el stack de bootstrap)
            boto3.client("athena", region_name="us-east-1").create_work_group(Name="cg3-acme-lake-dev", Configuration={
                "ResultConfiguration": {"OutputLocation": "s3://acme-lake-logs-qa-dev/cg3/athena-results/"}})
            r = aws.deploy_config(src, cfg, DEV, with_ddl=True, dry_run=False)
            self.assertEqual(r["ddl_estado"], "SUCCEEDED")

    def test_artifacts_admin_parameter_and_caller_resolution(self):
        p = {x["ParameterKey"]: x["ParameterValue"] for x in aws.stack_parameters(
            DEV, None, self.s3, alert_email="", cycle_minutes=15, marker_rule=False,
            admin_arns=["arn:aws:iam::111111111111:role/Admin", "arn:aws:iam::111111111111:root"])}
        self.assertEqual(p["ArtifactsAdminArns"], "arn:aws:iam::111111111111:role/Admin,arn:aws:iam::111111111111:root")

        class Sess:
            def client(self, name):
                class Sts:
                    def get_caller_identity(self):
                        return {"Arn": "arn:aws:sts::111111111111:assumed-role/PlatformAdmin/ana", "Account": "111111111111"}

                class Iam:
                    def get_role(self, RoleName):
                        return {"Role": {"Arn": f"arn:aws:iam::111111111111:role/aws-reserved/sso.amazonaws.com/{RoleName}"}}
                return {"sts": Sts, "iam": Iam}[name]()
        arn, acct, part = aws.caller_principal_arn(Sess())
        self.assertEqual((arn, acct, part), ("arn:aws:iam::111111111111:role/aws-reserved/sso.amazonaws.com/PlatformAdmin",
                                            "111111111111", "aws"))
        lst = aws.admin_arn_list(arn, acct, part, ["arn:aws:iam::111111111111:role/Otro", arn])
        self.assertEqual(lst, [arn, "arn:aws:iam::111111111111:role/Otro", "arn:aws:iam::111111111111:root"])   # sin duplicados

    def test_bootstrap_explains_denied_code_upload(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            dist = fake_dist(Path(d))
            sess = boto3.Session(region_name="us-east-1")
            with mock.patch.object(aws, "upload_artifacts", side_effect=RuntimeError("An error occurred (AccessDenied) when calling PutObject")):
                with self.assertRaises(PermissionError) as cm:
                    aws.bootstrap(DEV, dist=dist, dry_run=False, session_obj=sess)
        self.assertIn("artifacts_admins", str(cm.exception))
        self.assertIn("administradores de la plataforma", str(cm.exception))

    def test_deploy_rejects_overlapping_target_prefix(self):
        aws.ensure_artifacts_bucket(self.s3, "acme-lake-artifacts-dev", "us-east-1")
        with tempfile.TemporaryDirectory() as d:
            ya = Path(d) / "a.yaml"
            ya.write_text(EXAMPLE.read_text())
            cfg_a = load_config(ya, "dev", "acme-lake")
            aws.deploy_config(ya, cfg_a, DEV, with_ddl=False, dry_run=False)             # ventas_diarias -> ventas_diarias/
            yb = Path(d) / "b.yaml"
            yb.write_text(EXAMPLE.read_text().replace("tabla: ventas_diarias", "tabla: otra_tabla")
                          .replace("  prefix: ventas_diarias/\n  format: parquet", "  prefix: ventas_diarias/sub/\n  format: parquet"))
            cfg_b = load_config(yb, "dev", "acme-lake")
            self.assertEqual(cfg_b["target"]["prefix"], "ventas_diarias/sub/")
            with self.assertRaises(ValueError) as cm:
                aws.deploy_config(yb, cfg_b, DEV, with_ddl=False, dry_run=False)
            self.assertIn("se solapa", str(cm.exception))
            aws.deploy_config(ya, cfg_a, DEV, with_ddl=False, dry_run=False)             # volver a desplegar la misma tabla sí se puede

    def test_deploy_rejects_placeholder_tags_and_missing_bucket(self):
        cfg = load_config(EXAMPLE, "dev")
        cfg["tags"]["owner"] = "CAMBIAR"
        with self.assertRaises(ValueError):
            aws.deploy_config(EXAMPLE, cfg, DEV, dry_run=True)
        with self.assertRaises(RuntimeError):
            aws.deploy_config(EXAMPLE, load_config(EXAMPLE, "dev"), DEV, with_ddl=False, dry_run=False)

    def test_metrics_tables(self):
        stm = aws.metrics_statements(PRD)
        self.assertEqual(len(stm), 4)
        self.assertTrue(all("{metrics_db}" not in s and "{logs_bucket}" not in s and "cg3_metrics_acme_lake_prd" in s for s in stm))
        self.assertTrue(all(s.startswith("CREATE EXTERNAL TABLE IF NOT EXISTS") for s in stm))
        self.assertIn("acme-lake-logs-qa-prd/cg3/metrics/runs/", stm[3])
        athena = boto3.client("athena", region_name="us-east-1")
        athena.create_work_group(Name="cg3-acme-lake-prd", Configuration={"ResultConfiguration": {"OutputLocation": "s3://x/y/"}})
        self.assertEqual(aws.create_metrics_tables(athena, PRD), 4)

    def test_cli_deploy_dry_run_and_bad_env(self):
        self.assertEqual(main(["deploy", str(EXAMPLE), "--project", "acme-lake", "--env", "dev"]), 0)
        self.assertEqual(main(["deploy", str(EXAMPLE), "--project", "acme-lake", "--env", "Dev!"]), 2)


if __name__ == "__main__":
    unittest.main()
