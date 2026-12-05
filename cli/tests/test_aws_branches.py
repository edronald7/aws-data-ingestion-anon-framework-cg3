"""Ramas de `cg3.aws` que las pruebas de integración con moto no alcanzan: orquestación de `bootstrap` (con CloudFormation y Lambda
sustituidos, porque moto no los describe en este entorno), creación/actualización de stacks, esperas de Athena y resolución de la
identidad que despliega. Ninguna prueba toca AWS."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

try:
    import aws_guard
except ImportError:
    from tests import aws_guard

from cg3 import aws
from cg3.buckets import Names

N = Names("acme-lake", "dev")
_saved: dict = {}


def setUpModule():
    _saved.update(aws_guard.isolate())


def tearDownModule():
    aws_guard.restore(_saved)


def client_error(code, message="x", op="Op"):
    return ClientError({"Error": {"Code": code, "Message": message}}, op)


class FakeCfn:
    """Solo lo que usa `deploy_stack`/`stack_exists`."""

    def __init__(self, exists=False, update_error=None):
        self.stack = {"StackName": N.stack, "StackStatus": "CREATE_COMPLETE", "Outputs": [{"OutputKey": "SnsTopicArn", "OutputValue": "arn:x"}],
                      "Parameters": [{"ParameterKey": "CreateInputBucket", "ParameterValue": "true"}]} if exists else None
        self.calls, self.update_error = [], update_error

    def describe_stacks(self, StackName):
        if self.stack is None:
            raise client_error("ValidationError", f"Stack with id {StackName} does not exist")
        return {"Stacks": [self.stack]}

    def create_stack(self, **kw):
        self.calls.append(("create", kw))
        self.stack = {"StackName": kw["StackName"], "StackStatus": "CREATE_COMPLETE", "Outputs": [{"OutputKey": "SnsTopicArn", "OutputValue": "arn:x"}],
                      "Parameters": kw["Parameters"]}

    def update_stack(self, **kw):
        if self.update_error:
            raise self.update_error
        self.calls.append(("update", kw))

    def get_waiter(self, name):
        self.calls.append(("wait", name))
        return mock.Mock(wait=lambda **kw: None)


class SessionTest(unittest.TestCase):
    def test_region_falls_back_to_us_east_1_with_a_notice(self):
        no_region = mock.Mock(region_name=None)
        ok = mock.Mock(region_name="us-east-1")
        with mock.patch("boto3.Session", side_effect=[no_region, ok]) as S, mock.patch("builtins.print") as pr:
            s = aws.session("perfil", None)
        self.assertIs(s, ok)
        self.assertEqual(S.call_args.kwargs, {"profile_name": "perfil", "region_name": "us-east-1"})
        self.assertIn("us-east-1", str(pr.call_args))

    def test_a_configured_region_is_kept_silently(self):
        with mock.patch("boto3.Session", return_value=mock.Mock(region_name="eu-west-1")), mock.patch("builtins.print") as pr:
            aws.session(None, "eu-west-1")
        pr.assert_not_called()


class BucketAndIdentityTest(unittest.TestCase):
    def setUp(self):
        self.moto = mock_aws()
        self.moto.start()
        self.addCleanup(self.moto.stop)
        aws_guard.assert_moto()
        self.s3 = boto3.client("s3", region_name="us-east-1")

    def test_bucket_exists_distinguishes_missing_from_forbidden(self):
        self.s3.create_bucket(Bucket="acme-lake-x-dev")
        self.assertTrue(aws.bucket_exists(self.s3, "acme-lake-x-dev"))
        self.assertFalse(aws.bucket_exists(self.s3, "acme-lake-no-dev"))
        with mock.patch.object(self.s3, "head_bucket", side_effect=client_error("403", "Forbidden", "HeadBucket")):
            with self.assertRaises(ClientError):
                aws.bucket_exists(self.s3, "ajeno")                                # un 403 no se confunde con «no existe»

    def test_caller_principal_resolves_assumed_roles_to_the_real_role_arn(self):
        sess = mock.Mock()
        sess.client("sts").get_caller_identity.return_value = {"Arn": "arn:aws:sts::111111111111:assumed-role/Plataforma/sesion", "Account": "111111111111"}
        sess.client("iam").get_role.return_value = {"Role": {"Arn": "arn:aws:iam::111111111111:role/aws-reserved/sso.amazonaws.com/Plataforma"}}
        self.assertEqual(aws.caller_principal_arn(sess),
                         ("arn:aws:iam::111111111111:role/aws-reserved/sso.amazonaws.com/Plataforma", "111111111111", "aws"))
        sess.client("iam").get_role.side_effect = RuntimeError("sin permiso iam:GetRole")
        self.assertEqual(aws.caller_principal_arn(sess)[0], "arn:aws:iam::111111111111:role/Plataforma")      # cae al ARN armado

    def test_caller_principal_for_a_plain_user_is_unchanged(self):
        sess = mock.Mock()
        sess.client("sts").get_caller_identity.return_value = {"Arn": "arn:aws-cn:iam::111111111111:user/ana", "Account": "111111111111"}
        self.assertEqual(aws.caller_principal_arn(sess), ("arn:aws-cn:iam::111111111111:user/ana", "111111111111", "aws-cn"))


class StackTest(unittest.TestCase):
    def test_stack_exists_returns_none_only_for_a_missing_stack(self):
        self.assertIsNone(aws.stack_exists(FakeCfn(False), N.stack))
        self.assertEqual(aws.stack_exists(FakeCfn(True), N.stack)["StackName"], N.stack)
        cfn = mock.Mock()
        cfn.describe_stacks.side_effect = client_error("AccessDenied", "User is not authorized")
        with self.assertRaises(ClientError):
            aws.stack_exists(cfn, N.stack)

    def test_deploy_creates_updates_and_reports_no_changes(self):
        cfn = FakeCfn(False)
        self.assertEqual(aws.deploy_stack(cfn, N.stack, "T", [], exists=False), "CREADO")
        self.assertEqual([c[0] for c in cfn.calls], ["create", "wait"])
        self.assertEqual(cfn.calls[0][1]["Capabilities"], ["CAPABILITY_NAMED_IAM"])
        cfn = FakeCfn(True)
        self.assertEqual(aws.deploy_stack(cfn, N.stack, "T", [], exists=True), "ACTUALIZADO")
        self.assertEqual(cfn.calls[-1], ("wait", "stack_update_complete"))
        same = FakeCfn(True, update_error=client_error("ValidationError", "No updates are to be performed."))
        self.assertEqual(aws.deploy_stack(same, N.stack, "T", [], exists=True), "SIN_CAMBIOS")
        self.assertEqual(same.calls, [])                                                                     # y no espera nada
        bad = FakeCfn(True, update_error=client_error("ValidationError", "Template format error"))
        with self.assertRaises(ClientError):
            aws.deploy_stack(bad, N.stack, "T", [], exists=True)
        nowait = FakeCfn(False)
        aws.deploy_stack(nowait, N.stack, "T", [], exists=False, wait=False)
        self.assertEqual([c[0] for c in nowait.calls], ["create"])


class AthenaTest(unittest.TestCase):
    def fake(self, states, rows=None):
        a = mock.Mock()
        a.start_query_execution.return_value = {"QueryExecutionId": "q1"}
        a.get_query_execution.side_effect = [{"QueryExecution": {"Status": {"State": s, "StateChangeReason": "motivo"}}} for s in states]
        a.get_paginator.return_value.paginate.return_value = [{"ResultSet": {"Rows": rows or []}}]
        return a

    def test_run_athena_success_failure_and_timeout(self):
        with mock.patch("time.sleep"):
            self.assertEqual(aws.run_athena(self.fake(["RUNNING", "SUCCEEDED"]), "SELECT 1", "wg", "db"), "SUCCEEDED")
            with self.assertRaises(RuntimeError) as cm:
                aws.run_athena(self.fake(["FAILED"]), "SELECT 1", "wg", "db")
            self.assertIn("motivo", str(cm.exception))
            with mock.patch("time.time", side_effect=[0, 1, 999]):
                with self.assertRaises(TimeoutError):
                    aws.run_athena(self.fake(["RUNNING", "RUNNING"]), "SELECT 1", "wg", "db", timeout_s=5)

    def test_athena_rows_builds_dicts_from_the_header_and_surfaces_failures(self):
        rows = [{"Data": [{"VarCharValue": "a"}, {"VarCharValue": "b"}]}, {"Data": [{"VarCharValue": "1"}, {}]}]
        with mock.patch("time.sleep"):
            self.assertEqual(aws.athena_rows(self.fake(["SUCCEEDED"], rows), "SELECT", "wg", "db"), [{"a": "1", "b": None}])
            with self.assertRaises(RuntimeError):
                aws.athena_rows(self.fake(["CANCELLED"]), "SELECT", "wg", "db")
            with mock.patch("time.time", side_effect=[0, 999]):
                with self.assertRaises(TimeoutError):
                    aws.athena_rows(self.fake(["RUNNING"]), "SELECT", "wg", "db", timeout_s=1)


class BootstrapOrchestrationTest(unittest.TestCase):
    """`aws.bootstrap(dry_run=False)` completo con S3, Athena, STS e IAM de moto y CloudFormation/Lambda sustituidos."""

    def setUp(self):
        self.moto = mock_aws()
        self.moto.start()
        self.addCleanup(self.moto.stop)
        aws_guard.assert_moto()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.dist = {}
        for k, name, body in (("planner_zip", "planner.zip", "z"), ("job_zip", "cg3job.zip", "z"), ("job_script", "cg3_ingest.py", "print(1)"),
                              ("template", "bootstrap.yaml", "Resources: {}"), ("sizing", "sizing.yaml", "tiers: []")):
            (d / name).write_text(body)
            self.dist[k] = d / name
        boto3.client("athena", region_name="us-east-1").create_work_group(
            Name=N.workgroup, Configuration={"ResultConfiguration": {"OutputLocation": "s3://acme-lake-logs-qa-dev/athena/"}})
        self.cfn, self.lam = FakeCfn(False), mock.Mock()
        real = boto3.Session(region_name="us-east-1")

        class Sess:
            region_name = "us-east-1"

            def client(inner, name, **kw):
                return {"cloudformation": self.cfn, "lambda": self.lam}.get(name) or real.client(name)
        self.sess = Sess()

    def run_bootstrap(self, **kw):
        return aws.bootstrap(N, dist=self.dist, dry_run=False, session_obj=self.sess, **kw)

    def test_first_install_creates_the_stack_and_the_metrics_tables_and_does_not_touch_the_lambda_code(self):
        steps = []
        res = self.run_bootstrap(progress=steps.append)
        self.assertEqual((res["stack"], res["artifacts_bucket_creado"], res["tablas_metricas"]), ("CREADO", True, 4))
        self.assertEqual(res["outputs"], {"SnsTopicArn": "arn:x"})
        self.assertIn("cg3/code/planner/planner.zip", res["subidos"])
        self.lam.update_function_code.assert_not_called()                                   # la Lambda se crea con el stack
        self.assertTrue(any("Creando el stack" in s for s in steps))

    def test_an_update_refreshes_the_planner_code_and_keeps_existing_sizing(self):
        self.cfn.stack = FakeCfn(True).stack
        s3 = boto3.client("s3", region_name="us-east-1")
        self.run_bootstrap()
        s3.put_object(Bucket="acme-lake-artifacts-dev", Key="cg3/config/sizing.yaml", Body=b"mio: true")        # ajustado por la persona
        res = self.run_bootstrap()
        self.assertEqual(res["stack"], "ACTUALIZADO")
        self.lam.update_function_code.assert_called_with(FunctionName=N.planner_function, S3Bucket="acme-lake-artifacts-dev",
                                                         S3Key="cg3/code/planner/planner.zip")
        self.assertEqual(s3.get_object(Bucket="acme-lake-artifacts-dev", Key="cg3/config/sizing.yaml")["Body"].read(), b"mio: true")

    def test_a_protected_prefix_gives_an_actionable_permission_error(self):
        with mock.patch.object(aws, "upload_artifacts", side_effect=RuntimeError("An error occurred (AccessDenied) when calling PutObject")):
            with self.assertRaises(PermissionError) as cm:
                self.run_bootstrap()
        self.assertIn("artifacts_admins", str(cm.exception))
        self.assertEqual(self.cfn.calls, [])                                                # sin permiso no se toca CloudFormation

    def test_missing_artifacts_are_reported_before_any_call(self):
        self.dist["job_zip"].unlink()
        with self.assertRaises(FileNotFoundError) as cm:
            aws.bootstrap(N, dist=self.dist, dry_run=False, session_obj=self.sess)
        self.assertIn("cg3job.zip", str(cm.exception))

    def test_dry_run_lists_the_steps_without_a_session(self):
        res = aws.bootstrap(N, dist=self.dist, dry_run=True)
        self.assertTrue(res["dry_run"])
        self.assertEqual(len(res["steps"]), 5)


if __name__ == "__main__":
    unittest.main()
