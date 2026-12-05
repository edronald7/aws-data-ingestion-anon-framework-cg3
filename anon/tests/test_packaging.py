"""Empaquetado de la Lambda de trigger: el zip trae exactamente lo que el handler necesita y funciona sin Spark."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ANON = Path(__file__).resolve().parents[1]
CLI = ANON.parent / "cli"
SCRIPT = (ANON / "build_trigger.sh").read_text(encoding="utf-8")
MODULES = re.search(r'MODULES="([^"]+)"', SCRIPT).group(1).split()
LAZY = {"store"}          # el handler lo importa al ejecutarse (S3Store), no al cargarse; la Lambda lo necesita igual


class TriggerZipTest(unittest.TestCase):
    def test_module_list_is_exactly_the_import_closure_of_the_handler_plus_lazy_imports(self):
        code = ("import sys; sys.path[:0] = [%r, %r]; import cg3anon.handler;"
                "print(' '.join(sorted(m.split('.')[1] if '.' in m else '__init__' for m in sys.modules if m == 'cg3anon' or m.startswith('cg3anon.'))))"
                ) % (str(ANON), str(CLI))
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(set(r.stdout.split()) | LAZY), sorted(MODULES))

    def test_the_packaged_files_alone_import_and_run_without_spark(self):
        tmp = Path(tempfile.mkdtemp(prefix="cg3zip-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "cg3anon").mkdir()
        (tmp / "cg3").mkdir()
        for m in MODULES:
            shutil.copy(ANON / "cg3anon" / f"{m}.py", tmp / "cg3anon")
        for f in ("__init__", "tags", "buckets"):
            shutil.copy(CLI / "cg3" / f"{f}.py", tmp / "cg3")
        code = ("import sys; sys.path.insert(0, %r); import cg3anon.handler as h, cg3.buckets;"
                "assert h.__file__.startswith(%r), h.__file__; assert 'pyspark' not in sys.modules; print('ok')") % (str(tmp), str(tmp))
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr)

    def test_scripts_do_not_clobber_each_other(self):
        self.assertNotIn("rm -rf dist &&", (ANON / "build.sh").read_text())
        self.assertNotIn("rm -rf dist &&", SCRIPT)


if __name__ == "__main__":
    unittest.main()
