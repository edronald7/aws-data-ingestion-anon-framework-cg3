import tempfile
import unittest
import zipfile
from pathlib import Path

from cg3 import build

ROOT = Path(__file__).resolve().parents[2]


class TestBuild(unittest.TestCase):
    def make_repo(self, tmp: Path) -> Path:
        """Copia mínima del repositorio (solo lo que lee el constructor)."""
        import shutil
        for rel in ("job/cg3job", "job/cg3_ingest.py", "planner/cg3planner", "cli/cg3", "infra/bootstrap.yaml", "examples/sizing.yaml"):
            src, dst = ROOT / rel, tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy(src, dst)
        return tmp

    def test_job_artifacts(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.make_repo(Path(d))
            out = build.build_job(repo)
            names = set(zipfile.ZipFile(out["job_zip"]).namelist())
            self.assertIn("cg3job/plan.py", names)
            self.assertIn("cg3job/runner.py", names)
            self.assertFalse([n for n in names if "__pycache__" in n or n.endswith(".pyc")])
            self.assertTrue(out["job_script"].read_text().startswith('"""Entry point'))

    def test_planner_artifact_has_shared_modules_and_deps(self):
        calls = []

        def fake_pip(target: Path):
            calls.append(target)
            (target / "yaml").mkdir()
            (target / "yaml" / "__init__.py").write_text("# yaml falso")

        with tempfile.TemporaryDirectory() as d:
            repo = self.make_repo(Path(d))
            out = build.build_planner(repo, install_deps=fake_pip)
            names = set(zipfile.ZipFile(out["planner_zip"]).namelist())
        self.assertEqual(len(calls), 1)
        for n in ("cg3planner/handler.py", "cg3planner/planner.py", "yaml/__init__.py",
                  "cg3/__init__.py", "cg3/layout.py", "cg3/tags.py", "cg3/buckets.py"):
            self.assertIn(n, names)
        self.assertNotIn("cg3/cli.py", names)                    # solo el subconjunto compartido
        self.assertNotIn("cg3/aws.py", names)

    def test_shared_modules_only_use_stdlib(self):
        """Los módulos que viajan en el zip del Planner no pueden importar nada de cg3 ni de terceros."""
        import ast
        import sys
        for name in build.SHARED:
            tree = ast.parse((ROOT / "cli" / "cg3" / name).read_text())
            for node in ast.walk(tree):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                       [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
                for m in mods:
                    top = m.split(".")[0]
                    self.assertTrue(top in sys.stdlib_module_names or top == "__future__", f"{name} importa {m}")
                if isinstance(node, ast.ImportFrom) and node.level:
                    self.fail(f"{name} usa import relativo")

    def test_ensure_builds_only_what_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.make_repo(Path(d))
            log = []
            orig = build.build_planner
            built = []
            build.build_planner = lambda r, **k: built.append("planner") or {"planner_zip": r / "planner/dist/planner.zip"}
            try:
                (repo / "planner/dist").mkdir(parents=True)
                (repo / "planner/dist/planner.zip").write_bytes(b"x")
                paths = build.ensure_artifacts(repo, log.append)
                self.assertEqual(built, [])                       # el zip del Planner ya existía
                self.assertTrue(paths["job_zip"].exists())        # el del job se construyó
                self.assertEqual(len(log), 1)
                build.ensure_artifacts(repo, force=True)
                self.assertEqual(built, ["planner"])
            finally:
                build.build_planner = orig

    def test_missing_template_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            repo = self.make_repo(Path(d))
            (repo / "infra/bootstrap.yaml").unlink()
            (repo / "planner/dist").mkdir(parents=True)
            (repo / "planner/dist/planner.zip").write_bytes(b"x")
            with self.assertRaises(FileNotFoundError):
                build.ensure_artifacts(repo)


if __name__ == "__main__":
    unittest.main()
