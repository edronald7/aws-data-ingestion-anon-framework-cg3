import tempfile
import unittest
from pathlib import Path

try:
    from botocore.exceptions import ClientError
except ImportError:  # extras opcionales: pip install boto3
    raise unittest.SkipTest("boto3 no instalado")

from cg3 import wizard_core as w
from cg3.buckets import Names
from cg3.settings import tomllib                          # tomllib no existe en Python 3.10

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_TOML = (ROOT / "cg3.toml.example").read_text(encoding="utf-8")
NAMES = Names("acme-lake", "dev")


def err(code, msg="x"):
    return ClientError({"Error": {"Code": code, "Message": msg}}, "op")


class Paginator:
    def __init__(self, pages):
        self.pages = pages

    def paginate(self, **kw):
        return iter(self.pages)


class FakeSts:
    def get_caller_identity(self):
        return {"Account": "111111111111", "Arn": "arn:aws:sts::111111111111:assumed-role/Admin/sesion"}


class FakeIam:
    def __init__(self, denied=(), fail=None):
        self.denied, self.fail, self.calls = set(denied), fail, []

    def get_role(self, RoleName):
        return {"Role": {"Arn": f"arn:aws:iam::111111111111:role/aws-reserved/sso.amazonaws.com/{RoleName}"}}

    def simulate_principal_policy(self, PolicySourceArn, ActionNames, ResourceArns):
        self.calls.append(PolicySourceArn)
        if self.fail:
            raise self.fail
        return {"EvaluationResults": [{"EvalActionName": a, "EvalDecision": "implicitDeny" if a in self.denied else "allowed"}
                                      for a in ActionNames]}


class FakeS3:
    def __init__(self, buckets=(), objects=()):
        self.buckets, self.objects = set(buckets), set(objects)

    def head_bucket(self, Bucket):
        if Bucket not in self.buckets:
            raise err("404")

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise err("404")


EVENTS = []                      # orden de las eliminaciones entre servicios


class FakeCfn:
    def __init__(self, status=None, resources=(), delete_fail=False):
        self.status, self.resources, self.deleted, self.delete_fail = status, list(resources), False, delete_fail

    def describe_stacks(self, StackName):
        if self.status is None or self.deleted:
            raise err("ValidationError", f"Stack with id {StackName} does not exist")
        return {"Stacks": [{"StackStatus": self.status}]}

    def get_paginator(self, name):
        assert name == "list_stack_resources"
        return Paginator([{"StackResourceSummaries": self.resources}])

    def delete_stack(self, StackName):
        EVENTS.append("stack")
        self.deleted = not self.delete_fail

    def get_waiter(self, name):
        outer = self

        class W:
            def wait(self, **kw):
                if outer.delete_fail:
                    raise RuntimeError("waiter failed")
        return W()


class FakeGlue:
    def __init__(self, jobs=None, tables=0, runs=None):
        self.jobs = dict(jobs or {})          # nombre -> tags
        self.tables, self.runs, self.deleted = tables, runs or {}, []

    def get_paginator(self, name):
        if name == "list_jobs":
            return Paginator([{"JobNames": list(self.jobs)}])
        if name == "get_tables":
            return Paginator([{"TableList": [{"Name": f"t{i}"} for i in range(self.tables)]}])
        raise AssertionError(name)

    def get_tags(self, ResourceArn):
        return {"Tags": self.jobs[ResourceArn.rsplit("/", 1)[1]]}

    def get_job_runs(self, JobName, MaxResults):
        return {"JobRuns": [{"JobRunState": s} for s in self.runs.get(JobName, [])]}

    def delete_job(self, JobName):
        EVENTS.append(f"job:{JobName}")
        self.deleted.append(JobName)
        self.jobs.pop(JobName)


class FakeLogs:
    def __init__(self):
        self.deleted = []

    def delete_log_group(self, logGroupName):
        self.deleted.append(logGroupName)


def stack_resources(status="CREATE_COMPLETE"):
    ids = [lid for lid, _ in w.EXPECTED_STACK_RESOURCES] + ["PlannerPolicyX"]
    return [{"LogicalResourceId": i, "ResourceType": "AWS::X::Y", "ResourceStatus": status, "PhysicalResourceId": f"phys-{i}"}
            for i in ids]


def clients(**kw):
    b = NAMES.buckets
    code = {(b["artifacts"], f"cg3/code/{k}") for k in ("planner/planner.zip", "glue/cg3job.zip", "glue/cg3_ingest.py")}
    base = dict(sts=FakeSts(), iam=FakeIam(), s3=FakeS3({b["artifacts"], b["input"], b["landing"], b["logs_qa"]}, code),
                cfn=FakeCfn("CREATE_COMPLETE", stack_resources()), glue=FakeGlue(tables=4), athena=None, logs=FakeLogs(),
                region="us-east-1")
    base.update(kw)
    return w.Clients(**base)


class TestPermissions(unittest.TestCase):
    def test_whoami(self):
        self.assertEqual(w.whoami(clients())["account"], "111111111111")

    def test_ok_denied_unknown(self):
        c = clients()
        r = w.check_permissions(c, w.whoami(c)["arn"])
        self.assertEqual(r["state"], "ok")
        self.assertTrue(c.iam.calls[0].endswith("aws-reserved/sso.amazonaws.com/Admin"))            # usa el ARN real del rol (SSO)
        c = clients(iam=FakeIam(denied={"iam:CreateRole", "glue:CreateJob"}))
        r = w.check_permissions(c, w.whoami(c)["arn"])
        self.assertEqual((r["state"], sorted(r["missing"])), ("denied", ["glue:CreateJob", "iam:CreateRole"]))
        c = clients(iam=FakeIam(fail=err("AccessDenied")))
        self.assertEqual(w.check_permissions(c, w.whoami(c)["arn"])["state"], "unknown")

    def test_root_and_user_arns(self):
        c = clients()
        self.assertEqual(w.check_permissions(c, "arn:aws:iam::111111111111:root")["state"], "ok")
        w.check_permissions(c, "arn:aws:iam::111111111111:user/ana")
        self.assertEqual(c.iam.calls[-1], "arn:aws:iam::111111111111:user/ana")


class TestToml(unittest.TestCase):
    def test_render_replaces_only_requested_values(self):
        t = w.render_toml(EXAMPLE_TOML, project="mi-proy", region="eu-west-1", alert_email="a@b.example", cycle_minutes=30,
                          profile="otro")
        d = tomllib.loads(t)
        self.assertEqual((d["project"], d["region"], d["alert_email"], d["cycle_minutes"], d["profile"]),
                         ("mi-proy", "eu-west-1", "a@b.example", 30, "otro"))
        self.assertIn("# Los nombres de bucket son únicos", t)                     # conserva los comentarios del ejemplo

    def test_defaults_and_validation(self):
        d = tomllib.loads(w.render_toml(EXAMPLE_TOML, project="mi-proy"))
        self.assertEqual(d["project"], "mi-proy")
        self.assertNotIn("alert_email", d)
        with self.assertRaises(ValueError):
            w.render_toml(EXAMPLE_TOML, project="Mal Nombre")
        with self.assertRaises(w.WizardError):
            w.render_toml("region = 'x'\n", project="mi-proy")

    def test_write_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cg3.toml"
            w.write_toml(p, "project = 'x'")
            with self.assertRaises(w.WizardError):
                w.write_toml(p, "otro")
            w.write_toml(p, "otro", overwrite=True)
            self.assertEqual(p.read_text(), "otro")


class TestStatus(unittest.TestCase):
    def test_fully_installed(self):
        c = clients(glue=FakeGlue(jobs={"cg3_ingest_a": {"cg3:project": "acme-lake", "cg3:env": "dev"},
                                        "cg3_ingest_b": {"cg3:project": "otro", "cg3:env": "dev"},
                                        "no_es_cg3": {}}, tables=4))
        with tempfile.TemporaryDirectory() as d:
            toml = Path(d) / "cg3.toml"
            toml.write_text("x")
            items, summ = w.installed_status(NAMES, c, toml, "111111111111")
        self.assertTrue(summ["installed"])
        self.assertFalse(summ["partial"])
        by = {i.label: i for i in items}
        self.assertTrue(by["Archivo cg3.toml"].ok)
        self.assertTrue(by["acme-lake-input-dev"].ok)
        self.assertIn("1", by["Jobs de Glue creados por el Planner"].detail)             # solo el job de este proyecto/ambiente
        self.assertTrue(all(i.ok for i in items if i.group == "Recursos del stack"))
        self.assertTrue(by["Lambda del Planner: phys-PlannerFunction"].ok)

    def test_not_installed(self):
        c = clients(s3=FakeS3(), cfn=FakeCfn(None), glue=FakeGlue(tables=0))
        items, summ = w.installed_status(NAMES, c, None, "111111111111")
        self.assertEqual((summ["installed"], summ["partial"]), (False, False))
        self.assertTrue(all(i.ok is False for i in items if i.group in ("Buckets", "Stack", "Recursos del stack", "Datos")))
        self.assertEqual(len([i for i in items if i.group == "Recursos del stack"]), len(w.EXPECTED_STACK_RESOURCES))
        self.assertFalse(items[0].ok)                                                     # sin cg3.toml

    def test_partial_and_in_progress(self):
        c = clients(cfn=FakeCfn("UPDATE_IN_PROGRESS", stack_resources("UPDATE_IN_PROGRESS")), glue=FakeGlue(tables=2))
        items, summ = w.installed_status(NAMES, c, None, "1")
        self.assertFalse(summ["installed"])
        self.assertTrue(summ["partial"])                                                  # los buckets existen
        self.assertIsNone([i for i in items if i.group == "Stack"][0].ok)

    def test_failed_stack_is_not_ok(self):
        c = clients(cfn=FakeCfn("ROLLBACK_COMPLETE", stack_resources("CREATE_FAILED")))
        items, summ = w.installed_status(NAMES, c, None, "1")
        self.assertFalse(summ["installed"])
        self.assertFalse([i for i in items if i.group == "Stack"][0].ok)


class TestUninstall(unittest.TestCase):
    def test_deletes_jobs_stack_and_log_group_but_never_buckets(self):
        glue = FakeGlue(jobs={"cg3_ingest_a": {"cg3:project": "acme-lake", "cg3:env": "dev"},
                              "cg3_ingest_x": {"cg3:project": "acme-lake", "cg3:env": "prd"}}, tables=4,
                        runs={"cg3_ingest_a": ["SUCCEEDED", "FAILED"]})
        c = clients(glue=glue)
        log = []
        EVENTS.clear()
        res = w.uninstall(NAMES, c, "111111111111", progress=log.append)
        self.assertEqual(EVENTS, ["stack", "job:cg3_ingest_a"])                           # stack primero: sin Planner no se recrean jobs
        self.assertEqual(glue.deleted, ["cg3_ingest_a"])                                  # el de prd no se toca
        self.assertIn("cg3_ingest_x", glue.jobs)
        self.assertTrue(c.cfn.deleted and res["stack_deleted"])
        self.assertEqual(c.logs.deleted, ["/aws/lambda/cg3-planner-acme-lake-dev"])
        self.assertEqual([b["name"] for b in res["buckets_pending"]],
                         ["acme-lake-artifacts-dev", "acme-lake-input-dev", "acme-lake-logs-qa-dev", "acme-lake-landing-dev"])
        self.assertTrue(c.s3.buckets)                                                     # FakeS3 no tiene delete_bucket: no se llamó
        self.assertFalse(hasattr(c.s3, "delete_bucket"))
        self.assertTrue(any("NO se eliminaron" in m for m in log))

    def test_refuses_with_running_jobs(self):
        glue = FakeGlue(jobs={"cg3_ingest_a": {"cg3:project": "acme-lake", "cg3:env": "dev"}}, runs={"cg3_ingest_a": ["RUNNING"]})
        c = clients(glue=glue)
        with self.assertRaises(w.WizardError) as cm:
            w.uninstall(NAMES, c, "1")
        self.assertIn("activa", str(cm.exception))
        self.assertEqual(glue.deleted, [])
        self.assertFalse(c.cfn.deleted)

    def test_stack_delete_failure_is_reported(self):
        res = stack_resources("DELETE_FAILED")
        res[0]["ResourceStatusReason"] = "bucket no vacío"
        c = clients(cfn=FakeCfn("DELETE_FAILED", res, delete_fail=True))
        with self.assertRaises(w.WizardError) as cm:
            w.uninstall(NAMES, c, "1")
        self.assertIn("bucket no vacío", str(cm.exception))

    def test_nothing_installed(self):
        c = clients(cfn=FakeCfn(None), s3=FakeS3(), glue=FakeGlue())
        res = w.uninstall(NAMES, c, "1")
        self.assertEqual((res["stack_deleted"], res["jobs_deleted"], res["buckets_pending"]), (False, [], []))

    def test_plan_and_instructions(self):
        c = clients(s3=FakeS3({NAMES.buckets["artifacts"], NAMES.buckets["analytics"]}))
        plan = w.uninstall_plan(NAMES, c, "1")
        self.assertEqual(plan["stack"], NAMES.stack)
        self.assertEqual([b["managed"] for b in plan["buckets"]], [True, False])
        text = w.manual_bucket_instructions(plan["buckets"])
        self.assertIn("NO se eliminan automáticamente", text)
        self.assertIn("acme-lake-analytics-dev", text)
        self.assertIn("no lo gestiona cg3", text)


if __name__ == "__main__":
    unittest.main()


class TestTemplateParity(unittest.TestCase):
    def test_expected_stack_resources_exist_in_template(self):
        """Los ids lógicos que muestra el asistente deben existir en infra/bootstrap.yaml."""
        import re
        text = (ROOT / "infra" / "bootstrap.yaml").read_text(encoding="utf-8")
        body = text.split("\nResources:\n")[1].split("\nOutputs:\n")[0]
        ids = set(re.findall(r"(?m)^  (\w+):\s*$", body))
        for logical, _ in w.EXPECTED_STACK_RESOURCES:
            self.assertIn(logical, ids)

    def test_template_never_deletes_buckets_with_the_stack(self):
        import re
        text = (ROOT / "infra" / "bootstrap.yaml").read_text(encoding="utf-8")
        blocks = re.split(r"(?m)^  (?=\w+:\s*$)", text.split("\nResources:\n")[1].split("\nOutputs:\n")[0])
        buckets = [b for b in blocks if "Type: AWS::S3::Bucket\n" in b]
        self.assertEqual(len(buckets), 3)
        for b in buckets:
            self.assertIn("DeletionPolicy: Retain", b)


class TestInstall(unittest.TestCase):
    def test_install_builds_then_bootstraps_with_progress(self):
        from unittest import mock
        calls = {}
        paths = {k: Path(k) for k in ("planner_zip", "job_zip", "job_script", "template", "sizing")}
        with mock.patch.object(w.build, "ensure_artifacts", lambda repo, say, force=False: (say("construyendo"), paths)[1]), \
             mock.patch.object(w.aws, "bootstrap", lambda names, **kw: (calls.update(kw, names=names), kw["progress"]("bootstrap"), {"stack": "CREADO"})[2]):
            log = []
            res = w.install(NAMES, object(), Path("."), alert_email="a@b.example", cycle_minutes=30, progress=log.append)
        self.assertEqual(res, {"stack": "CREADO"})
        self.assertEqual((calls["alert_email"], calls["cycle_minutes"], calls["dry_run"]), ("a@b.example", 30, False))
        self.assertEqual(calls["dist"], paths)
        self.assertEqual(calls["names"], NAMES)
        self.assertEqual(log, ["construyendo", "bootstrap", "Instalación terminada."])
