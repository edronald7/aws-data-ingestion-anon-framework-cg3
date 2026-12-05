"""Núcleo del asistente para la anonimización: componentes, buckets (crear o usar), estado, instalación y desinstalación por componente."""
import re
import unittest
from pathlib import Path
from unittest import mock

try:
    import botocore.exceptions as _botocore            # extras opcionales: pip install boto3
except ImportError:
    raise unittest.SkipTest("boto3 no instalado")

try:
    import test_wizard_core as T
except ImportError:                                  # `python -m unittest tests.test_wizard_anon`
    from tests import test_wizard_core as T

from cg3 import anon_aws
from cg3 import wizard_anon as wa
from cg3 import wizard_core as w
from cg3.buckets import Names

ROOT = Path(__file__).resolve().parents[2]
N = Names("acme-lake", "dev")
B = N.buckets
ANON_CODE = {(B["artifacts"], k) for k in (f"{anon_aws.CODE}/cg3anon.zip", f"{anon_aws.CODE}/cg3_anon.py",
                                           f"{anon_aws.CODE}/anon_trigger.zip", "cg3/infra/anon.yaml")}


class FakeCfn2:
    """CloudFormation con VARIOS stacks (ingesta y anonimización)."""

    def __init__(self, stacks=None, delete_fail=()):
        self.stacks = {k: dict(v) for k, v in (stacks or {}).items()}        # nombre -> {status, params, outs, resources}
        self.delete_fail = set(delete_fail)
        self.deleted = []

    def describe_stacks(self, StackName):
        if StackName not in self.stacks or StackName in self.deleted:
            raise T.err("ValidationError", f"Stack with id {StackName} does not exist")
        s = self.stacks[StackName]
        return {"Stacks": [{"StackStatus": s["status"],
                            "Parameters": [{"ParameterKey": k, "ParameterValue": v} for k, v in s.get("params", {}).items()],
                            "Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in s.get("outs", {}).items()]}]}

    def get_paginator(self, name):
        assert name == "list_stack_resources"
        outer = self

        class P:
            def paginate(self, StackName):
                return iter([{"StackResourceSummaries": outer.stacks.get(StackName, {}).get("resources", [])}])
        return P()

    def delete_stack(self, StackName):
        T.EVENTS.append(f"stack:{StackName}")
        if StackName not in self.delete_fail:
            self.deleted.append(StackName)

    def get_waiter(self, name):
        outer = self

        class W:
            def wait(self, StackName, **kw):
                if StackName in outer.delete_fail:
                    raise RuntimeError("waiter failed")
        return W()


class FakeSm:
    """Secrets Manager: solo nombres y políticas (el asistente jamás lee valores: no hay `get_secret_value`)."""

    def __init__(self, versions=(), restricted=True):
        self.names = [f"{N.anon_secret}/{v}" for v in versions]
        self.restricted = restricted
        self.created = []

    def get_paginator(self, name):
        assert name == "list_secrets"
        outer = self

        class P:
            def paginate(self, **kw):
                return iter([{"SecretList": [{"Name": n, "CreatedDate": None, "KmsKeyId": "alias/x"} for n in outer.names]}])
        return P()

    def get_resource_policy(self, SecretId):
        return {"ResourcePolicy": '{"Statement":[{"Sid":"OnlyTheAnonJobReadsTheValue"}]}' if self.restricted else None}


def anon_resources(status="CREATE_COMPLETE", skip=()):
    ids = [lid for lid, _ in wa.EXPECTED_ANON_RESOURCES] + ["AnonMarkerRule", "AnonMarkerPermission"]
    return [{"LogicalResourceId": i, "ResourceType": "AWS::X::Y", "ResourceStatus": status, "PhysicalResourceId": f"phys-{i}"}
            for i in ids if i not in skip]


def anon_stack(layers=("landing",), status="CREATE_COMPLETE", marker="true", resources=None):
    return {"status": status,
            "params": {"EnableLandingSource": "true" if "landing" in layers else "false",
                       "EnableStagingSource": "true" if "staging" in layers else "false", "EnableMarkerRule": marker},
            "outs": {"SecretKeyArn": "arn:aws:kms:us-east-1:111111111111:key/aaa", "DataKeyArn": "arn:aws:kms:us-east-1:111111111111:key/bbb"},
            "resources": resources if resources is not None else anon_resources()}


def clients(anon_installed=True, layers=("landing",), versions=(1,), **kw):
    buckets = {B["artifacts"], B["input"], B["landing"], B["logs_qa"]}
    objects = {(B["artifacts"], f"cg3/code/{k}") for k in ("planner/planner.zip", "glue/cg3job.zip", "glue/cg3_ingest.py")}
    stacks = {N.stack: {"status": "CREATE_COMPLETE", "resources": T.stack_resources()}}
    if anon_installed:
        buckets |= {B["analytics"], *(B[r] for r in layers if r == "staging")}
        objects |= ANON_CODE
        stacks[N.anon_stack] = anon_stack(layers)
    base = dict(sts=T.FakeSts(), iam=T.FakeIam(), s3=T.FakeS3(buckets, objects), cfn=FakeCfn2(stacks),
                glue=T.FakeGlue(tables=4), athena=None, logs=T.FakeLogs(), region="us-east-1", sm=FakeSm(versions if anon_installed else ()))
    base.update(kw)
    return w.Clients(**base)


class ComponentsTest(unittest.TestCase):
    def test_validation(self):
        wa.Components()
        wa.Components(ingesta=False, anon=True, layers=("staging",))
        for kw in ({"ingesta": False, "anon": False}, {"anon": True, "layers": ()}, {"anon": True, "layers": ("analytics",)}):
            with self.assertRaises(ValueError, msg=kw):
                wa.Components(**kw)

    def test_required_actions(self):
        base = wa.required_actions(wa.Components())
        self.assertEqual(base, w.REQUIRED_ACTIONS)                                       # solo ingesta: exactamente lo de siempre
        both = wa.required_actions(wa.Components(anon=True))
        self.assertTrue(set(base) < set(both))
        self.assertEqual(len(both), len(set(both)))
        for a in ("kms:CreateKey", "secretsmanager:CreateSecret", "secretsmanager:PutResourcePolicy", "sqs:CreateQueue", "s3:PutBucketPolicy"):
            self.assertIn(a, both)
            self.assertNotIn(a, base)
        only_anon = wa.required_actions(wa.Components(ingesta=False, anon=True))
        self.assertTrue(set(w.REQUIRED_ACTIONS) <= set(only_anon))                       # la anonimización también necesita lo básico
        for a in wa.ANON_REQUIRED_ACTIONS:
            self.assertRegex(a, r"^[a-z0-9]+:[A-Za-z0-9*]+$")
            self.assertNotIn("GetSecretValue", a)                                        # el asistente nunca necesita leer una llave


class BucketTableTest(unittest.TestCase):
    def rows(self, c, comp):
        return {r["role"]: r for r in wa.bucket_table(N, c, comp)}

    def test_ingestion_only_is_what_it_always_was(self):
        c = clients(anon_installed=False)
        r = self.rows(c, wa.Components())
        self.assertEqual(list(r), ["artifacts", "input", "landing", "logs_qa"])
        self.assertTrue(all(x["action"] == "usar" for x in r.values()))

    def test_staging_is_created_only_when_missing_and_selected(self):
        c = clients(anon_installed=False)
        r = self.rows(c, wa.Components(ingesta=False, anon=True, layers=("landing", "staging")))
        self.assertEqual(list(r), ["artifacts", "landing", "staging", "analytics", "logs_qa"])
        self.assertEqual((r["staging"]["action"], r["staging"]["created_by"]), ("crear", "la anonimización"))
        self.assertEqual((r["analytics"]["action"], r["landing"]["action"]), ("crear", "usar"))
        c = clients(layers=("staging",))
        r = self.rows(c, wa.Components(ingesta=False, anon=True, layers=("staging",)))
        self.assertEqual(r["staging"]["action"], "usar")                                  # ya existe: se usa, no se crea
        self.assertNotIn("landing", r)                                                    # solo staging: no se pide landing

    def test_writers_and_readers_are_explicit(self):
        r = self.rows(clients(), wa.Components(anon=True, layers=("landing", "staging")))
        self.assertEqual(r["analytics"]["writer"], "job de anonimización")
        self.assertIn("curación", r["staging"]["writer"])
        self.assertIn("usuarios de datos", r["analytics"]["reader"])

    def test_a_missing_landing_without_ingestion_is_a_problem(self):
        c = clients(anon_installed=False, s3=T.FakeS3({B["artifacts"]}, set()))
        comp = wa.Components(ingesta=False, anon=True, layers=("landing",))
        self.assertEqual(self.rows(c, comp)["landing"]["action"], "falta")
        self.assertIn("landing", wa.install_problems(N, c, comp)[0])
        self.assertEqual(wa.install_problems(N, c, wa.Components(ingesta=False, anon=True, layers=("staging",))), [])
        self.assertEqual(wa.install_problems(N, c, wa.Components(anon=True, layers=("landing",))), [])     # la ingesta lo crea


class StatusTest(unittest.TestCase):
    def test_not_installed(self):
        items, info = wa.anon_status(N, clients(anon_installed=False), "111111111111", ("landing",))
        self.assertEqual((info["installed"], info["stack_status"], info["layers"]), (False, None, ["landing"]))
        self.assertIn("no existe", {i.label: i.detail for i in items if i.group == "Stack"}[f"Stack CloudFormation {N.anon_stack}"])

    def test_fully_installed(self):
        items, info = wa.anon_status(N, clients(layers=("landing", "staging")), "111111111111")
        self.assertEqual((info["installed"], info["partial"], info["layers"], info["key_versions"]), (True, False, ["landing", "staging"], [1]))
        self.assertTrue(info["has_key"])
        groups = {i.group for i in items}
        self.assertEqual(groups, {"Buckets", "Código", "Stack", "Recursos del stack", "Llaves", "Datos", "Jobs"})
        self.assertTrue(all(i.ok for i in items if i.group in ("Buckets", "Código", "Stack", "Recursos del stack", "Datos", "Llaves")))
        self.assertFalse(any("secret" in (i.detail + i.label).lower() and "valor" in i.detail.lower() for i in items))

    def test_partial_when_a_resource_or_the_code_is_missing(self):
        c = clients()
        c.cfn.stacks[N.anon_stack]["resources"] = anon_resources(skip=("AnonTriggerFunction",))
        items, info = wa.anon_status(N, c, "111111111111")
        self.assertEqual((info["installed"], info["partial"]), (False, True))
        self.assertIn(("Lambda del trigger", "no existe"), [(i.label, i.detail) for i in items])

    def test_keys_are_reported_without_values_and_a_missing_policy_is_flagged(self):
        items, info = wa.anon_status(N, clients(versions=()), "111111111111")
        k = [i for i in items if i.group == "Llaves"]
        self.assertEqual((k[0].ok, info["has_key"]), (False, False))
        self.assertIn("keys init", k[0].detail)
        c = clients(versions=(1, 2), sm=FakeSm((1, 2), restricted=False))
        items, info = wa.anon_status(N, c, "111111111111")
        pol = [i for i in items if i.label.startswith("Lectura restringida")][0]
        self.assertEqual((pol.ok, info["key_versions"]), (False, [1, 2]))
        self.assertIn("SIN política", pol.detail)

    def test_without_secrets_manager_or_when_it_fails_the_rest_still_works(self):
        items, info = wa.anon_status(N, clients(sm=None), "111111111111")
        self.assertFalse([i for i in items if i.group == "Llaves"])
        self.assertTrue(info["installed"])

        class Boom:
            def get_paginator(self, n):
                raise RuntimeError("AccessDenied")
        items, info = wa.anon_status(N, clients(sm=Boom()), "111111111111")
        self.assertIsNone([i for i in items if i.group == "Llaves"][0].ok)
        self.assertTrue(info["installed"])

    def test_marker_rule_is_only_expected_when_enabled(self):
        c = clients()
        c.cfn.stacks[N.anon_stack] = anon_stack(marker="false", resources=anon_resources(skip=("AnonMarkerRule",)))
        items, info = wa.anon_status(N, c, "111111111111")
        self.assertTrue(info["installed"])
        self.assertFalse(any("marcadores" in i.label for i in items))

    def test_components_status_only_evaluates_what_is_selected_or_present(self):
        only_ing = wa.components_status(N, clients(anon_installed=False), None, "111111111111")
        self.assertEqual(list(only_ing), ["ingesta"])
        self.assertIn("anon", wa.components_status(N, clients(anon_installed=False), None, "1", wa.Components(anon=True)))
        self.assertIn("anon", wa.components_status(N, clients(), None, "111111111111"))             # ya hay stack: se muestra


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def patch(self, **over):
        defaults = {
            "core_install": lambda *a, **k: (self.calls.append("ingesta"), {"stack": "CREADO"})[1],
            "ensure": lambda repo, say, force=False: (self.calls.append("artefactos"), {})[1],
            "bootstrap": lambda *a, **k: (self.calls.append("anon"), {"stack": "CREADO"})[1],
            "key": lambda sess, names, say: (self.calls.append("llave"), {"estado": "creada", "version": 1})[1]}
        defaults.update(over)
        return [mock.patch.object(w, "install", defaults["core_install"]), mock.patch.object(wa.build, "ensure_anon_artifacts", defaults["ensure"]),
                mock.patch.object(wa.anon_aws, "bootstrap", defaults["bootstrap"]), mock.patch.object(wa, "ensure_first_key", defaults["key"])]

    def run_it(self, comp, **over):
        ps = self.patch(**over)
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        log = []
        res = wa.install_components(N, object(), ROOT, comp, progress=log.append)
        return res, log

    def test_ingestion_only_never_touches_the_anonymization(self):
        res, log = self.run_it(wa.Components())
        self.assertEqual((self.calls, list(res)), (["ingesta"], ["ingesta"]))
        self.assertNotIn("== Anonimización ==", log)

    def test_both_run_ingestion_first_then_anonymization_then_the_key(self):
        res, log = self.run_it(wa.Components(anon=True, layers=("landing", "staging")))
        self.assertEqual(self.calls, ["ingesta", "artefactos", "anon", "llave"])
        self.assertEqual(list(res), ["ingesta", "anonimizacion"])
        self.assertEqual(res["anonimizacion"]["llave"]["estado"], "creada")
        self.assertEqual(log[0], "== Ingesta ==")

    def test_anonymization_alone_and_without_the_key(self):
        res, _ = self.run_it(wa.Components(ingesta=False, anon=True, layers=("staging",), create_key=False))
        self.assertEqual(self.calls, ["artefactos", "anon"])
        self.assertEqual(res["anonimizacion"]["llave"], {"estado": "no_solicitada"})

    def test_a_failed_ingestion_stops_everything(self):
        def boom(*a, **k):
            raise RuntimeError("falló la ingesta")
        ps = self.patch(core_install=boom)
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(RuntimeError):
            wa.install_components(N, object(), ROOT, wa.Components(anon=True))
        self.assertEqual(self.calls, [])                                                  # la anonimización no se intentó


class FirstKeyTest(unittest.TestCase):
    class Sess:
        def __init__(self, sm):
            self.sm = sm

        def client(self, name):
            return self.sm

    def test_existing_versions_are_left_alone(self):
        with mock.patch.object(wa.anon_aws, "create_key_version") as cr:
            r = wa.ensure_first_key(self.Sess(FakeSm((1, 2))), N, lambda m: None)
        self.assertEqual(r, {"estado": "existente", "versiones": [1, 2]})
        cr.assert_not_called()

    def test_creates_version_1_and_never_returns_a_value(self):
        sm = FakeSm(())
        with mock.patch.object(wa.anon_aws, "keys_plan", return_value=(1, [])), \
                mock.patch.object(wa.anon_aws, "create_key_version", return_value={"version": 1, "secreto": N.anon_secret_version(1), "kms": "x"}):
            r = wa.ensure_first_key(self.Sess(sm), N, lambda m: None)
        self.assertEqual(r, {"estado": "creada", "version": 1, "secreto": "cg3/acme-lake/dev/anon-master/1"})

    def test_missing_permissions_do_not_abort_the_installation(self):
        with mock.patch.object(wa.anon_aws, "keys_plan", return_value=(1, [])), \
                mock.patch.object(wa.anon_aws, "create_key_version", side_effect=T.err("AccessDeniedException", "no puede crear secretos")):
            r = wa.ensure_first_key(self.Sess(FakeSm(())), N, lambda m: None)
        self.assertEqual(r["estado"], "omitida")
        self.assertIn("no puede crear secretos", r["motivo"])
        self.assertEqual(r["comando"], "cg3 anon keys init --env dev --yes")


class UninstallTest(unittest.TestCase):
    def setUp(self):
        T.EVENTS.clear()

    def full(self, **kw):
        c = clients(layers=("landing", "staging"), glue=T.FakeGlue(jobs={"cg3_anon_abcd1234": {"cg3:project": "acme-lake", "cg3:env": "dev"},
                                                                         "cg3_anon_otro0000": {"cg3:project": "otro", "cg3:env": "dev"},
                                                                         "cg3_ingest_x": {"cg3:project": "acme-lake", "cg3:env": "dev"}}), **kw)
        return c

    def test_plan_lists_what_goes_and_what_stays(self):
        p = wa.anon_uninstall_plan(N, self.full(), "111111111111")
        self.assertEqual((p["stack"], p["jobs"], p["log_group"]), (N.anon_stack, ["cg3_anon_abcd1234"], f"/aws/lambda/{N.anon_function}"))
        self.assertEqual([b["role"] for b in p["buckets"]], ["staging", "analytics", "logs_qa"])
        self.assertEqual(p["secrets"], [N.anon_secret_version(1)])
        self.assertEqual(len(p["kms_keys"]), 2)

    def test_uninstall_deletes_the_stack_its_own_jobs_and_logs_but_never_data_or_keys(self):
        c = self.full()
        say = []
        res = wa.anon_uninstall(N, c, "111111111111", say.append)
        self.assertEqual((res["stack_deleted"], res["jobs_deleted"]), (True, ["cg3_anon_abcd1234"]))
        self.assertEqual(T.EVENTS, [f"stack:{N.anon_stack}", "job:cg3_anon_abcd1234"])        # primero el stack: así el trigger no recrea jobs
        self.assertEqual(c.logs.deleted, [f"/aws/lambda/{N.anon_function}"])
        self.assertEqual(set(c.glue.jobs), {"cg3_anon_otro0000", "cg3_ingest_x"})              # los de otro proyecto y los de la ingesta, intactos
        self.assertEqual(res["secrets_pending"], [N.anon_secret_version(1)])
        self.assertEqual(len(res["kms_keys_pending"]), 2)
        self.assertEqual([b["role"] for b in res["buckets_pending"]], ["staging", "analytics", "logs_qa"])
        self.assertIn("NO se eliminaron", say[-1])
        # los dobles no tienen delete_bucket ni delete_secret: si el asistente los llamara, esta prueba habría fallado

    def test_refuses_with_an_active_job_and_explains_a_failed_deletion(self):
        c = self.full()
        c.glue.runs = {"cg3_anon_abcd1234": ["RUNNING"]}
        with self.assertRaises(w.WizardError) as cm:
            wa.anon_uninstall(N, c, "111111111111")
        self.assertIn("ejecución(es) activa(s)", str(cm.exception))
        self.assertEqual(T.EVENTS, [])
        c = self.full(cfn=FakeCfn2({N.anon_stack: {**anon_stack(), "resources": [{"LogicalResourceId": "AnonJobRole", "ResourceType": "AWS::IAM::Role",
                                                                                   "ResourceStatus": "DELETE_FAILED", "ResourceStatusReason": "en uso"}]}},
                                   delete_fail=(N.anon_stack,)))
        with self.assertRaises(w.WizardError) as cm:
            wa.anon_uninstall(N, c, "111111111111")
        self.assertIn("AnonJobRole: en uso", str(cm.exception))

    def test_idempotent_when_nothing_is_installed(self):
        c = clients(anon_installed=False)
        res = wa.anon_uninstall(N, c, "111111111111")
        self.assertEqual((res["stack_deleted"], res["jobs_deleted"], res["secrets_pending"], res["kms_keys_pending"]), (False, [], [], []))

    def test_components_are_uninstalled_separately_and_the_anonymization_first(self):
        c = self.full()
        wa.components_uninstall(N, c, "111111111111", ingesta=True, anon=True)
        self.assertEqual([e for e in T.EVENTS if e.startswith("stack:")], [f"stack:{N.anon_stack}", f"stack:{N.stack}"])
        T.EVENTS.clear()
        c = self.full()
        res = wa.components_uninstall(N, c, "111111111111", ingesta=False, anon=True)
        self.assertEqual(list(res), ["anonimizacion"])
        self.assertNotIn(f"stack:{N.stack}", T.EVENTS)                                          # la ingesta sigue instalada
        T.EVENTS.clear()
        res = wa.components_uninstall(N, self.full(), "111111111111", ingesta=True, anon=False)
        self.assertEqual(list(res), ["ingesta"])
        self.assertNotIn(f"stack:{N.anon_stack}", T.EVENTS)
        plan = wa.components_uninstall_plan(N, self.full(), "111111111111", ingesta=True, anon=True)
        self.assertEqual(list(plan), ["anonimizacion", "ingesta"])

    def test_instructions_warn_about_losing_keys_and_never_contain_values(self):
        text = wa.manual_anon_instructions(wa.anon_pending(N, self.full(), {"SecretKeyArn": "arn:aws:kms:us-east-1:111111111111:key/aaa"}))
        for s in ("NO elimina datos ni llaves", N.anon_secret_version(1), "arn:aws:kms:us-east-1:111111111111:key/aaa", "CMK NUEVA",
                  "delete-secret", "schedule-key-deletion", "recovery-window-in-days 30"):
            self.assertIn(s, text)


class TemplateParityTest(unittest.TestCase):
    def test_expected_resources_exist_in_the_template(self):
        text = (ROOT / "infra" / "anon.yaml").read_text(encoding="utf-8")
        body = text.split("\nResources:\n")[1].split("\nOutputs:\n")[0]
        ids = set(re.findall(r"(?m)^  (\w+):\s*$", body))
        for lid, _ in wa.EXPECTED_ANON_RESOURCES:
            self.assertIn(lid, ids, lid)
        for lid in wa.OPTIONAL_RESOURCES:
            self.assertIn(lid, ids, lid)
        param = {v[0] for v in wa.OPTIONAL_RESOURCES.values()}
        self.assertTrue(all(f"\n  {p}:\n" in text for p in param))

    def test_clients_carry_secrets_manager_without_breaking_old_callers(self):
        c = w.Clients(sts=1, iam=1, s3=1, cfn=1, glue=1, athena=1, logs=1)
        self.assertIsNone(c.sm)

        class S:
            region_name = "us-east-1"

            def client(self, n):
                return n
        self.assertEqual(w.make_clients(S()).sm, "secretsmanager")


_ = _botocore


if __name__ == "__main__":
    unittest.main()
