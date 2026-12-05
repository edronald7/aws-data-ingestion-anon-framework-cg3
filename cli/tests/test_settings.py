import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

from cg3 import settings
from cg3.cli import main

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "ventas_diarias.yaml"

TOML = """
project = "acme-lake"
region = "eu-west-1"
profile = "mi-perfil"
alert_email = "x@y.z"
cycle_minutes = 30

[buckets]
input = "bucket-existente-input"

[envs.prd.buckets]
landing = "acme-lake-landing-prd-v2"
"""


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.file = self.dir / "cg3.toml"
        self.file.write_text(TOML)
        self._env = {k: os.environ.pop(k, None) for k in ("CG3_PROJECT", "CG3_CONFIG")}

    def tearDown(self):
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        self.tmp.cleanup()

    def test_load_values(self):
        st = settings.load(str(self.file))
        self.assertEqual((st.project, st.region, st.profile, st.alert_email, st.cycle_minutes),
                         ("acme-lake", "eu-west-1", "mi-perfil", "x@y.z", 30))
        self.assertEqual(st.overrides("dev"), {"input": "bucket-existente-input"})
        self.assertEqual(st.overrides("prd"), {"input": "bucket-existente-input", "landing": "acme-lake-landing-prd-v2"})

    def test_find_in_parent_and_env_var(self):
        sub = self.dir / "a" / "b"
        sub.mkdir(parents=True)
        self.assertEqual(settings.find_config(start=sub), self.dir.resolve() / "cg3.toml")
        other = self.dir / "otro.toml"
        other.write_text('project = "otro-proy"')
        os.environ["CG3_CONFIG"] = str(other)
        self.assertEqual(settings.load().project, "otro-proy")
        with self.assertRaises(settings.SettingsError):
            settings.find_config(str(self.dir / "no_existe.toml"))

    def test_missing_file_gives_empty_settings(self):
        # sin cg3.toml en el directorio ni en sus padres (se simula buscando desde un árbol vacío del sistema)
        st = settings.load(start=Path(tempfile.gettempdir()) / "no_existe_cg3_dir") if not (Path(tempfile.gettempdir()) / "cg3.toml").exists() else settings.Settings()
        self.assertIsNone(st.project)

    def test_invalid_files(self):
        for body, needle in (("projecto = 'x'", "desconocidas"), ("[buckets]\nraro = 'x'", "rol de bucket"),
                             ("[envs.dev.buckets]\nraro = 'x'", "rol de bucket"), ("project = ", "TOML inválido")):
            self.file.write_text(body)
            with self.assertRaises(settings.SettingsError) as cm:
                settings.load(str(self.file))
            self.assertIn(needle, str(cm.exception))

    def test_resolution_order(self):
        st = settings.load(str(self.file))
        self.assertEqual(settings.names_for("dev", settings=st).project, "acme-lake")
        os.environ["CG3_PROJECT"] = "desde-env"
        self.assertEqual(settings.names_for("dev", settings=st).project, "desde-env")
        self.assertEqual(settings.names_for("dev", project="desde-flag", settings=st).project, "desde-flag")

    def test_required_project(self):
        with self.assertRaises(settings.SettingsError) as cm:
            settings.names_for("dev", required=True, settings=settings.Settings())
        self.assertIn("cg3.toml", str(cm.exception))
        self.assertEqual(settings.names_for("dev", settings=settings.Settings()).project, "PROJECT")   # local: placeholder

    def test_env_specific_overrides_reach_names(self):
        st = settings.load(str(self.file))
        self.assertEqual(settings.names_for("dev", settings=st).bucket("input"), "bucket-existente-input")
        self.assertEqual(settings.names_for("dev", settings=st).bucket("landing"), "acme-lake-landing-dev")
        self.assertEqual(settings.names_for("prd", settings=st).bucket("landing"), "acme-lake-landing-prd-v2")

    def test_cli_uses_settings_for_plan_and_requires_project_for_aws(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["plan", str(EXAMPLE), "--env", "prd", "--settings", str(self.file)]), 0)
        text = out.getvalue()
        self.assertIn("proyecto: acme-lake  ambiente: prd", text)
        self.assertIn("s3://bucket-existente-input/ventas_diarias/", text)                      # override de input
        self.assertIn("s3://acme-lake-landing-prd-v2/ventas_diarias/", text)                    # override de landing en prd
        self.assertIn("db_acme_lake_landing_prd", text)
        empty = self.dir / "vacio.toml"
        empty.write_text("")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(main(["status", "--env", "dev", "--settings", str(empty)]), 2)
        self.assertIn("falta el proyecto", err.getvalue())


if __name__ == "__main__":
    unittest.main()
