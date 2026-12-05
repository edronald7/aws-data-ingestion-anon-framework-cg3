"""`cg3 anon` contra AWS simulado (moto): política de artifacts, stack, llaves (un secreto por versión), deploy, historial y estado."""
import io
import contextlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

try:
    import boto3
    from moto import mock_aws
except ImportError:
    raise unittest.SkipTest("boto3/moto no instalados")

import yaml

from cg3 import anon_aws as A
from cg3 import aws
from cg3.anonlib import core
from cg3.buckets import Names
from cg3.cli import main

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "clientes_360.anon.yaml"
N = Names("acme-lake", "dev")
ART, LOGS = N.bucket("artifacts"), N.bucket("logs_qa")
try:
    import anon_template_fixture as FX
    import aws_guard
except ImportError:                                  # `python -m unittest tests.test_anon_aws` (sin la carpeta en sys.path)
    from tests import anon_template_fixture as FX
    from tests import aws_guard
_saved: dict = {}


def setUpModule():
    _saved.update(aws_guard.isolate())


def tearDownModule():
    aws_guard.restore(_saved)


def fake_dist(d: Path) -> dict:
    out = {}
    for k, n in (("job_zip", "cg3anon.zip"), ("job_script", "cg3_anon.py"), ("trigger_zip", "anon_trigger.zip")):
        (d / n).write_bytes(b"x")
        out[k] = d / n
    out["template"] = ROOT / "infra" / "anon.yaml"
    return out


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(argv)
    return rc, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self._moto = mock_aws()
        self._moto.start()                                   # activo durante setUp Y durante cada prueba (también en las subclases)
        self.addCleanup(self._moto.stop)
        aws_guard.assert_moto()                              # red de seguridad: jamás seguir si no es moto
        self.s3 = boto3.client("s3", region_name="us-east-1")
        self.sess = boto3.Session(region_name="us-east-1")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def athena_wg(self):
        boto3.client("athena", region_name="us-east-1").create_work_group(
            Name=N.anon_workgroup, Configuration={"ResultConfiguration": {"OutputLocation": f"s3://{LOGS}/cg3/athena-results/"}})

    def config_file(self, **mut):
        cfg = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
        for k, fn in mut.items():
            fn(cfg)
        p = self.dir / f"{cfg['nombre']}.yaml"
        p.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return p, cfg


class ArtifactsPolicyTest(Base):
    def test_created_once_and_an_existing_one_is_respected(self):
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")
        admins = ["arn:aws:iam::111111111111:role/Admin", "arn:aws:iam::111111111111:root"]
        self.assertEqual(A.ensure_artifacts_policy(self.s3, ART, admins), "creada")
        pol = json.loads(self.s3.get_bucket_policy(Bucket=ART)["Policy"])
        sids = {s["Sid"]: s for s in pol["Statement"]}
        self.assertEqual(set(sids), {"ProtectCodeAndTemplates", "ProtectThisPolicy"})
        self.assertEqual(sids["ProtectCodeAndTemplates"]["Condition"]["ArnNotLike"]["aws:PrincipalArn"], admins)
        self.assertEqual(A.ensure_artifacts_policy(self.s3, ART, ["otro"]), "existente")           # no pisa la de `cg3 bootstrap`
        self.assertEqual(json.loads(self.s3.get_bucket_policy(Bucket=ART)["Policy"]), pol)

    def test_same_statements_as_the_ingestion_template(self):
        text = (ROOT / "infra" / "bootstrap.yaml").read_text(encoding="utf-8")
        for sid in ("ProtectCodeAndTemplates", "ProtectThisPolicy"):
            self.assertIn(f"Sid: {sid}", text)
        for act in ("s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy"):
            self.assertIn(act, text)
            self.assertIn(act, json.dumps(A.artifacts_policy(ART, ["x"])))
        self.assertIn("cg3/code/*", text)
        self.assertIn("cg3/infra/*", text)


class StackParametersTest(Base):
    def p(self, existing=None, layers=("landing",), **kw):
        return {x["ParameterKey"]: x["ParameterValue"] for x in A.stack_parameters(
            N, existing, self.s3, layers=layers, alert_email=kw.get("email", ""), reconcile_minutes=kw.get("minutes", 30))}

    def test_layers_and_buckets_that_must_be_created(self):
        self.s3.create_bucket(Bucket=N.bucket("landing"))
        p = self.p(layers=("landing",))
        self.assertEqual((p["EnableLandingSource"], p["EnableStagingSource"]), ("true", "false"))
        self.assertEqual((p["CreateStagingBucket"], p["CreateAnalyticsBucket"], p["CreateLogsBucket"]), ("false", "true", "true"))
        self.assertEqual((p["AnalyticsDbName"], p["AnonMetricsDbName"], p["SecretName"]),
                         (N.analytics_db, N.anon_metrics_db, "cg3/acme-lake/dev/anon-master"))
        p = self.p(layers=("landing", "staging"), email="a@b.example", minutes=10)
        self.assertEqual((p["CreateStagingBucket"], p["EnableStagingSource"], p["AlertEmail"], p["ReconcileMinutes"]),
                         ("true", "true", "a@b.example", "10"))

    def test_existing_buckets_are_not_recreated_and_previous_flags_are_kept(self):
        for r in ("staging", "analytics", "logs_qa"):
            self.s3.create_bucket(Bucket=N.bucket(r))
        p = self.p(layers=("staging",))
        self.assertEqual((p["CreateStagingBucket"], p["CreateAnalyticsBucket"], p["CreateLogsBucket"]), ("false", "false", "false"))
        prev = {"Parameters": [{"ParameterKey": "CreateStagingBucket", "ParameterValue": "true"},
                               {"ParameterKey": "CreateAnalyticsBucket", "ParameterValue": "true"}]}
        p = self.p(prev, layers=("staging",))                                                       # los creó el stack: se conserva 'true'
        self.assertEqual((p["CreateStagingBucket"], p["CreateAnalyticsBucket"]), ("true", "true"))

    def test_all_template_parameters_are_supplied_by_the_cli(self):
        import re
        text = (ROOT / "infra" / "anon.yaml").read_text(encoding="utf-8")
        block = text.split("\nParameters:\n")[1].split("\nConditions:\n")[0]
        declared, required = set(), set()
        for m in re.finditer(r"(?m)^  (\w+):\n((?:    .*\n)+)", block + "\n"):
            declared.add(m.group(1))
            if not any(l.startswith("    Default:") for l in m.group(2).splitlines()):
                required.add(m.group(1))
        supplied = set(self.p(layers=("landing", "staging")))
        self.assertTrue(required <= supplied, required - supplied)
        self.assertTrue(supplied <= declared, supplied - declared)


class BootstrapTest(Base):
    def test_dry_run_needs_no_artifacts_and_rejects_bad_layers(self):
        r = A.bootstrap(N, dist={}, dry_run=True)
        self.assertTrue(r["dry_run"])
        self.assertIn(N.anon_stack, " ".join(r["steps"]))
        self.assertIn("keys init", r["steps"][-1])
        with self.assertRaises(ValueError):
            A.bootstrap(N, dist={}, layers=("analytics",), dry_run=True)
        with self.assertRaises(ValueError):
            A.bootstrap(N, dist={}, layers=(), dry_run=True)

    def test_real_run_uploads_policy_stack_and_metrics_tables(self):
        self.s3.create_bucket(Bucket=N.bucket("landing"))
        self.athena_wg()
        dist = fake_dist(self.dir)
        said = []
        with mock.patch.object(aws, "stack_exists", side_effect=[None, {"Outputs": [{"OutputKey": "AnonTriggerFunctionName", "OutputValue": N.anon_function}]}]), \
                mock.patch.object(aws, "deploy_stack", return_value="CREADO") as dep:
            r = A.bootstrap(N, dist=dist, layers=("landing",), dry_run=False, session_obj=self.sess, progress=said.append)
        self.assertEqual((r["stack"], r["politica_artifacts"], r["artifacts_bucket_creado"], r["tablas_metricas"]), ("CREADO", "creada", True, 3))
        keys = {o["Key"] for o in self.s3.list_objects_v2(Bucket=ART)["Contents"]}
        self.assertEqual(keys, {"cg3/code/anon/cg3anon.zip", "cg3/code/anon/cg3_anon.py", "cg3/code/anon/anon_trigger.zip", "cg3/infra/anon.yaml"})
        self.assertEqual(dep.call_args.args[1], N.anon_stack)
        self.assertTrue(any("tablas Athena" in m for m in said))

    def test_missing_landing_bucket_is_explained(self):
        with self.assertRaises(RuntimeError) as cm:
            A.bootstrap(N, dist=fake_dist(self.dir), layers=("landing",), dry_run=False, session_obj=self.sess)
        self.assertIn("--layers staging", str(cm.exception))

    def test_missing_built_artifacts_are_reported_only_on_a_real_run(self):
        self.s3.create_bucket(Bucket=N.bucket("landing"))
        with self.assertRaises(FileNotFoundError) as cm:
            A.bootstrap(N, dist={k: self.dir / "no_existe" for k in A.ARTIFACT_KEYS}, layers=("landing",), dry_run=False, session_obj=self.sess)
        self.assertIn("build.sh", str(cm.exception))

    def test_metrics_statements(self):
        st = A.metrics_statements(N)
        self.assertEqual(len(st), 3)
        self.assertTrue(all(N.anon_metrics_db in s and "{" not in s.split("TBLPROPERTIES")[0] for s in st))
        self.assertIn(f"s3://{LOGS}/cg3/metrics/anon_partitions/", st[1])


class KeysTest(Base):
    def setUp(self):
        super().setUp()
        kms = boto3.client("kms", region_name="us-east-1")                                       # la CMK del secreto la crea el stack
        kms.create_alias(AliasName=N.anon_key_alias, TargetKeyId=kms.create_key()["KeyMetadata"]["KeyId"])

    def test_init_creates_version_1_applies_the_policy_and_never_returns_the_value(self):
        sm = self.sess.client("secretsmanager")
        version, existing = A.keys_plan(self.sess, N, rotate=False)
        self.assertEqual((version, existing), (1, []))
        res = A.create_key_version(self.sess, N, version)
        self.assertEqual(res, {"version": 1, "secreto": "cg3/acme-lake/dev/anon-master/1", "kms": N.anon_key_alias})
        _, keys, _ = core()
        v, key = keys.parse_version_secret(sm.get_secret_value(SecretId=res["secreto"])["SecretString"])     # (en moto sí se puede leer)
        self.assertEqual((v, len(key)), (1, 32))
        self.assertNotIn(key.hex(), json.dumps(res))
        pol = json.loads(sm.get_resource_policy(SecretId=res["secreto"])["ResourcePolicy"])
        st = pol["Statement"][0]
        self.assertEqual((st["Effect"], st["Action"], st["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]),
                         ("Deny", "secretsmanager:GetSecretValue", f"arn:aws:iam::123456789012:role/{N.anon_job_role}"))
        frozen = {s["Sid"]: s for s in pol["Statement"]}["VersionsNeverChange"]                     # una versión de llave nunca cambia
        self.assertEqual(frozen["Effect"], "Deny")
        for act in ("secretsmanager:PutSecretValue", "secretsmanager:UpdateSecret", "secretsmanager:PutResourcePolicy"):
            self.assertIn(act, frozen["Action"])
        tags = {t["Key"]: t["Value"] for t in sm.describe_secret(SecretId=res["secreto"])["Tags"]}
        self.assertEqual((tags["cg3:project"], tags["cg3:key_version"]), ("acme-lake", "1"))
        self.assertTrue(A.key_policy_ok(sm, N, res["secreto"]))

    def spied_session(self, order, fail_on=()):
        """Sesión cuyo cliente de Secrets Manager registra el orden de las llamadas (y puede fallar en una)."""
        real = self.sess.client

        class Spy:
            def __init__(self, c):
                self.c = c

            def __getattr__(self, name):
                fn = getattr(self.c, name)
                if name not in ("create_secret", "put_resource_policy", "put_secret_value", "delete_secret"):
                    return fn

                def call(*a, **kw):
                    tag = name if name != "put_resource_policy" else ("policy_frozen" if "VersionsNeverChange" in kw["ResourcePolicy"]
                                                                       else "policy_read_only")
                    if name == "create_secret":
                        assert "SecretString" not in kw, "el secreto se crea VACÍO"
                    order.append(tag)
                    if name in fail_on:
                        raise RuntimeError("AccessDenied")
                    return fn(*a, **kw)
                return call

        class Sess:
            def client(self_, name, *a, **kw):
                c = real(name, *a, **kw)
                return Spy(c) if name == "secretsmanager" else c
        return Sess()

    def test_the_secret_is_created_empty_restricted_then_filled_then_frozen(self):
        """Nunca existe un instante con el valor y sin restricción de lectura; y si algo falla a medias no queda un secreto."""
        order = []
        A.create_key_version(self.spied_session(order), N, 1)
        self.assertEqual(order, ["create_secret", "policy_read_only", "put_secret_value", "policy_frozen"])
        order2 = []
        with self.assertRaises(RuntimeError):
            A.create_key_version(self.spied_session(order2, fail_on=("put_secret_value",)), N, 2)
        self.assertEqual(order2, ["create_secret", "policy_read_only", "put_secret_value", "delete_secret"])   # se limpia lo creado
        self.assertEqual([v["version"] for v in A.key_versions(self.sess.client("secretsmanager"), N)], [1])   # el 2 no quedó a medias

    def test_rotation_adds_the_next_version_without_reading_the_previous_ones(self):
        A.create_key_version(self.sess, N, 1)
        sm = self.sess.client("secretsmanager")
        real_get = sm.get_secret_value
        with mock.patch.object(type(sm), "get_secret_value", side_effect=AssertionError("rotar NO debe leer valores")):
            version, existing = A.keys_plan(self.sess, N, rotate=True)
            self.assertEqual((version, [e["version"] for e in existing]), (2, [1]))
            A.create_key_version(self.sess, N, version)
        self.assertEqual([v["version"] for v in A.key_versions(sm, N)], [1, 2])
        a = real_get(SecretId=N.anon_secret_version(1))["SecretString"]
        b = real_get(SecretId=N.anon_secret_version(2))["SecretString"]
        self.assertNotEqual(json.loads(a)["key"], json.loads(b)["key"])

    def test_init_twice_and_rotate_without_init_are_refused(self):
        with self.assertRaises(ValueError) as cm:
            A.keys_plan(self.sess, N, rotate=True)
        self.assertIn("keys init", str(cm.exception))
        A.create_key_version(self.sess, N, 1)
        with self.assertRaises(ValueError) as cm:
            A.keys_plan(self.sess, N, rotate=False)
        self.assertIn("keys rotate", str(cm.exception))

    def test_other_projects_and_unrelated_secrets_are_not_listed(self):
        sm = self.sess.client("secretsmanager")
        sm.create_secret(Name="cg3/otro-proyecto/dev/anon-master/1", SecretString="{}")
        sm.create_secret(Name="cg3/acme-lake/dev/anon-master/abc", SecretString="{}")
        sm.create_secret(Name="cg3/acme-lake/dev/otra-cosa/1", SecretString="{}")
        self.assertEqual(A.key_versions(sm, N), [])

    def test_cli_keys_dry_run_status_and_yes(self):
        rc, out, _ = run(["anon", "keys", "init", "--project", "acme-lake", "--env", "dev"])
        self.assertEqual(rc, 0)
        self.assertIn("simulación", out)
        self.assertEqual(A.key_versions(self.sess.client("secretsmanager"), N), [])
        rc, out, _ = run(["anon", "keys", "init", "--project", "acme-lake", "--env", "dev", "--yes"])
        self.assertEqual(rc, 0, out)
        self.assertIn("el valor no se muestra", out)
        rc, out, _ = run(["anon", "keys", "rotate", "--project", "acme-lake", "--env", "dev", "--yes"])
        self.assertIn("versión 2", out)
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")
        p, cfg = self.config_file(a=lambda c: c["privacy"].update(key_version=5))
        self.s3.put_object(Bucket=ART, Key=A.config_key("clientes_360"), Body=p.read_bytes())
        rc, out, _ = run(["anon", "keys", "status", "--project", "acme-lake", "--env", "dev"])
        self.assertEqual(rc, 0)
        self.assertIn("anon-master/", out)
        self.assertIn("clientes_360: key_version 5   <- NO EXISTE esa versión", out)
        self.assertNotRegex(out, r'"key"')                                                           # jamás un valor
        rc, out, err = run(["anon", "keys", "init", "--project", "acme-lake", "--env", "dev", "--yes"])
        self.assertEqual(rc, 2)
        self.assertIn("keys rotate", err)


class DeployTest(Base):
    def setUp(self):
        super().setUp()
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")

    def test_dry_run_returns_the_ddl_and_writes_nothing(self):
        p, cfg = self.config_file()
        r = A.deploy_config(p, cfg, N, dry_run=True)
        self.assertTrue(r["dry_run"])
        self.assertIn("CREATE EXTERNAL TABLE", r["ddl"])
        self.assertEqual(self.s3.list_objects_v2(Bucket=ART).get("KeyCount"), 0)

    def test_deploy_uploads_the_raw_file_versioned_and_creates_the_table(self):
        self.athena_wg()
        A.create_key_version(self.sess, N, 1)
        p, cfg = self.config_file(a=lambda c: c.update(descripcion="${project}/${env}"))
        r = A.deploy_config(p, cfg, N, dry_run=False, session_obj=self.sess)
        self.assertEqual((r["ddl_estado"], r["versiones_de_llave"]), ("SUCCEEDED", [1]))
        self.assertTrue(r["version_id"])
        body = self.s3.get_object(Bucket=ART, Key="cg3/config/anonimizaciones/clientes_360/config.yaml")["Body"].read()
        self.assertIn(b"${project}/${env}", body)                                                  # se sube tal cual; el trigger resuelve

    @FX.patched()
    def test_deploy_expands_templates_to_the_fixed_steps_of_their_version(self):
        self.athena_wg()
        A.create_key_version(self.sess, N, 1)
        p, cfg = self.config_file(a=lambda c: c["columns"][0].update(normalizer={"template": "doc_demo", "version": 1}))
        A.deploy_config(p, cfg, N, dry_run=False, session_obj=self.sess)
        body = self.s3.get_object(Bucket=ART, Key="cg3/config/anonimizaciones/clientes_360/config.yaml")["Body"].read().decode()
        norm = yaml.safe_load(body)["columns"][0]["normalizer"]
        self.assertEqual((norm["template"], norm["version"]), ("doc_demo", 1))
        self.assertEqual(norm["steps"][:3], ["trim", "digits", {"pad_left": {"width": 8}}])      # el job no necesita el catálogo
        raw = p.read_text(encoding="utf-8")
        self.assertNotIn("steps", raw)                                                           # el archivo local no se toca

    @FX.patched()
    def test_deploy_rejects_an_unknown_template_version(self):
        p, cfg = self.config_file(a=lambda c: c["columns"][0].update(normalizer={"template": "doc_demo", "version": 5}))
        with self.assertRaises(ValueError) as cm:
            A.deploy_config(p, cfg, N, dry_run=True)
        self.assertIn("no tiene la versión 5", str(cm.exception))

    def test_key_version_must_exist_when_versions_are_known(self):
        self.athena_wg()
        A.create_key_version(self.sess, N, 1)
        p, cfg = self.config_file(a=lambda c: c["privacy"].update(key_version=3))
        with self.assertRaises(ValueError) as cm:
            A.deploy_config(p, cfg, N, dry_run=False, session_obj=self.sess)
        self.assertIn("keys rotate", str(cm.exception))
        self.assertEqual(self.s3.list_objects_v2(Bucket=ART).get("KeyCount"), 0)                   # no se subió nada

    def test_rejections(self):
        p, cfg = self.config_file(a=lambda c: c["tags"].update(owner="CAMBIAR"))
        with self.assertRaises(ValueError) as cm:
            A.deploy_config(p, cfg, N, dry_run=True)
        self.assertIn("CAMBIAR", str(cm.exception))
        p, cfg = self.config_file(a=lambda c: c["columns"][0].pop("domain"))
        with self.assertRaises(ValueError):
            A.deploy_config(p, cfg, N, dry_run=True)
        p, cfg = self.config_file(a=lambda c: c["columns"][5].pop("type"))
        with self.assertRaises(ValueError) as cm:
            A.deploy_config(p, cfg, N, dry_run=True)
        self.assertIn("faltan los tipos", str(cm.exception))
        p, cfg = self.config_file()
        with self.assertRaises(RuntimeError):
            A.deploy_config(p, cfg, N.__class__("acme-lake", "prd"), dry_run=False, session_obj=self.sess)   # no existe el bucket de prd

    def test_overlapping_targets_are_rejected(self):
        self.athena_wg()
        p, cfg = self.config_file()
        A.deploy_config(p, cfg, N, dry_run=False, session_obj=self.sess, with_ddl=False)
        p2, cfg2 = self.config_file(a=lambda c: (c.update(nombre="otra"), c["target"].update(prefix="clientes_360/sub")))
        with self.assertRaises(ValueError) as cm:
            A.deploy_config(p2, cfg2, N, dry_run=False, session_obj=self.sess, with_ddl=False)
        self.assertIn("se solapa", str(cm.exception))
        p3, cfg3 = self.config_file(a=lambda c: (c.update(nombre="tercera"), c["target"].update(prefix="otra_salida")))
        with self.assertRaises(ValueError) as cm:                                                      # destino distinto pero misma tabla
            A.deploy_config(p3, cfg3, N, dry_run=False, session_obj=self.sess, with_ddl=False)
        self.assertIn("ya la usa", str(cm.exception))
        p4, cfg4 = self.config_file(a=lambda c: (c.update(nombre="cuarta"), c["target"].update(prefix="otra_salida"),
                                                 c["target"]["catalog"].update(table="cuarta")))
        A.deploy_config(p4, cfg4, N, dry_run=False, session_obj=self.sess, with_ddl=False)            # destino y tabla distintos sí

    def test_cli_deploy_dry_run_and_bad_input(self):
        p, _ = self.config_file()
        self.assertEqual(run(["anon", "deploy", str(p), "--project", "acme-lake", "--env", "dev"])[0], 0)
        self.assertEqual(run(["anon", "deploy", str(p), "--project", "acme-lake", "--env", "Dev!"])[0], 2)
        self.assertEqual(run(["anon", "deploy", str(self.dir / "no.yaml"), "--project", "acme-lake", "--env", "dev"])[0], 2)

    def test_history_and_rollback_restore_a_valid_version_only(self):
        p, cfg = self.config_file()
        key = A.config_key("clientes_360")
        self.s3.put_object(Bucket=ART, Key=key, Body=p.read_bytes())
        p2, _ = self.config_file(a=lambda c: c.update(descripcion="segunda"))
        self.s3.put_object(Bucket=ART, Key=key, Body=p2.read_bytes())
        hist = A.config_history(self.s3, N, "clientes_360")
        self.assertEqual(len(hist), 2)
        self.assertTrue(hist[0]["is_latest"])
        old = hist[1]["version_id"]
        dry = A.rollback_config(self.s3, N, "clientes_360", old, dry_run=True)
        self.assertTrue(dry["dry_run"])
        r = A.rollback_config(self.s3, N, "clientes_360", old, dry_run=False)
        self.assertTrue(r["version_nueva"])
        self.assertNotIn(b"segunda", self.s3.get_object(Bucket=ART, Key=key)["Body"].read())
        broken = self.s3.put_object(Bucket=ART, Key=key, Body=b"version: 1\nnombre: x\n")["VersionId"]
        with self.assertRaises(ValueError):
            A.rollback_config(self.s3, N, "clientes_360", broken, dry_run=False)
        with self.assertRaises(ValueError):
            A.config_key("Mal Nombre")


class StatusAndRunTest(Base):
    def test_status_classifies_partitions(self):
        aws.ensure_artifacts_bucket(self.s3, ART, "us-east-1")
        self.s3.create_bucket(Bucket=LOGS)
        self.s3.put_object(Bucket=ART, Key=A.config_key("clientes_360"), Body=b"x")
        put = lambda k, d: self.s3.put_object(Bucket=LOGS, Key=k, Body=json.dumps(d).encode())      # noqa: E731
        put("cg3/anon/state/clientes_360/periodo=2025-06-01.json", {"estado": "SUCCEEDED", "fingerprint": "f1"})
        put("cg3/anon/attempts/clientes_360/periodo=2025-06-01.json", {"fingerprint": "f1", "attempts": 2, "last_attempt": "2026-11-17T10:00:00Z"})   # obsoleto
        put("cg3/anon/attempts/clientes_360/periodo=2025-06-02.json", {"fingerprint": "f2", "attempts": 1, "last_attempt": "2026-11-17T10:00:00Z"})
        put("cg3/anon/attempts/clientes_360/periodo=2025-06-03.json", {"fingerprint": "f3", "attempts": 3, "last_attempt": "2026-11-17T10:00:00Z"})
        put("cg3/anon/locks/clientes_360/periodo=2025-06-04.lock", {"run_id": "r", "created_at": "2026-11-17T08:00:00Z"})
        r = A.status_data(self.s3, N, now=datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(len(r), 1)
        x = r[0]
        self.assertEqual((x["nombre"], x["particiones"]), ("clientes_360", 1))
        self.assertEqual([a["partition_key"] for a in x["reintentando"]], ["periodo=2025-06-02"])
        self.assertEqual([a["partition_key"] for a in x["detenidas"]], ["periodo=2025-06-03"])
        self.assertEqual((x["en_curso"][0]["partition_key"], x["en_curso"][0]["minutos"]), ("periodo=2025-06-04", 240))
        self.assertEqual(A.status_data(self.s3, N, "otra"), [])
        with self.assertRaises(ValueError):
            A.status_data(self.s3, N, "Mal Nombre")

    def test_invoke_trigger(self):
        calls = []

        class Lam:
            def __init__(self, err=False):
                self.err = err

            def invoke(self, FunctionName, Payload):
                calls.append((FunctionName, json.loads(Payload)))
                return {"Payload": io.BytesIO(json.dumps({"runs": []}).encode()), **({"FunctionError": "Unhandled"} if self.err else {})}

        class Sess:
            def __init__(self, err=False):
                self.err = err

            def client(self, name):
                return Lam(self.err)
        self.assertEqual(A.invoke_trigger(N, {"nombre": "x", "force": True}, session_obj=Sess()), {"runs": []})
        self.assertEqual(calls, [(N.anon_function, {"nombre": "x", "force": True})])
        with self.assertRaises(RuntimeError):
            A.invoke_trigger(N, {}, session_obj=Sess(err=True))


if __name__ == "__main__":
    unittest.main()
