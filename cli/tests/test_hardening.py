"""Pruebas de endurecimiento de la plantilla (A3, A4, A5) y de cg3.toml. La plantilla se revisa como texto: lo que
IAM realmente evalúa solo se puede confirmar desplegando (docs/08)."""
import re
import tempfile
import unittest
from pathlib import Path

from cg3 import settings

ROOT = Path(__file__).resolve().parents[2]
# se ignoran los comentarios: solo cuenta lo que IAM evaluaría
TEMPLATE = "\n".join(l for l in (ROOT / "infra" / "bootstrap.yaml").read_text(encoding="utf-8").splitlines()
                     if not l.lstrip().startswith("#"))


def block(name: str) -> str:
    body = TEMPLATE.split("\nResources:\n")[1].split("\nOutputs:\n")[0]
    parts = re.split(r"(?m)^  (?=\w+:\s*$)", body)
    return next(p for p in parts if p.startswith(name + ":"))


class TestTemplateHardening(unittest.TestCase):
    def test_glue_role_has_no_broad_managed_policy(self):                      # A4
        glue = block("GlueJobRole")
        self.assertNotIn("AWSGlueServiceRole", glue)
        self.assertNotIn("ManagedPolicyArns", glue)
        self.assertNotRegex(glue, r"glue:\*")
        self.assertIn("log-group:/aws-glue/*", glue)
        self.assertIn('"cloudwatch:namespace": Glue', glue)

    def test_planner_glue_permissions_are_scoped_to_project_and_env(self):    # A3
        planner = block("PlannerRole")
        self.assertNotIn("glue:UpdateJob", TEMPLATE)
        self.assertNotIn("glue:GetJobRun", TEMPLATE)
        self.assertNotRegex(planner, r"glue:\*")
        create = planner.split("Sid: GlueCreateOwnJobs")[1].split("- Sid:")[0]
        run = planner.split("Sid: GlueRunOwnJobs")[1].split("- Sid:")[0]
        for part in (create, run):
            self.assertIn("!Ref Project", part)
            self.assertIn("!Ref Env", part)
        self.assertIn("aws:RequestTag/cg3:project", create)
        self.assertIn("aws:ResourceTag/cg3:project", run)
        self.assertIn("iam:PassedToService", planner)                           # PassRole sigue acotado

    def test_code_prefixes_are_protected(self):                                # A5
        pol = block("ArtifactsBucketPolicy")
        self.assertIn("Effect: Deny", pol)
        for needle in ("cg3/code/*", "cg3/infra/*", "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion",
                       "ArnNotLike", "!Ref ArtifactsAdminArns", "s3:PutBucketPolicy"):
            self.assertIn(needle, pol)
        self.assertNotIn("cg3/config", pol)                                     # la configuración sigue siendo editable

    def test_runtime_roles_only_read_code(self):
        for role in ("GlueJobRole", "PlannerRole"):
            for line in block(role).splitlines():
                if "cg3/code" in line:
                    self.assertNotIn("PutObject", line)
        glue = block("GlueJobRole").split("Sid: ReadCode")[1].split("- Sid:")[0]
        self.assertIn("s3:GetObject", glue)
        self.assertNotIn("PutObject", glue)

    def test_admin_parameter_is_a_list(self):
        self.assertRegex(TEMPLATE, r"(?m)^  ArtifactsAdminArns:\n    Type: CommaDelimitedList")


class TestArtifactsAdminsSetting(unittest.TestCase):
    def load(self, body):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cg3.toml"
            p.write_text(body)
            return settings.load(str(p))

    def test_valid_and_default(self):
        self.assertEqual(self.load('project = "acme-lake"').artifacts_admins, [])
        st = self.load('artifacts_admins = ["arn:aws:iam::111111111111:role/PlatformAdmin", "arn:aws:iam::111111111111:user/ana",'
                       ' "arn:aws:iam::111111111111:root", "arn:aws:iam::111111111111:role/aws-reserved/sso.amazonaws.com/R"]')
        self.assertEqual(len(st.artifacts_admins), 4)

    def test_rejects_bad_arns(self):
        for bad in ("*", "role/x", "arn:aws:iam::123:role/x", "arn:aws:s3:::bucket", "arn:aws:iam::111111111111:role/"):
            with self.assertRaises(settings.SettingsError, msg=bad):
                self.load(f'artifacts_admins = ["{bad}"]')


if __name__ == "__main__":
    unittest.main()
