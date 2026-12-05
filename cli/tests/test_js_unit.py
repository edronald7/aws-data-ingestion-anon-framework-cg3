"""Ejecuta las pruebas del front (`tests/js/*.test.mjs`, node:test) dentro de la suite de Python. Se omite si no hay Node."""
import shutil
import subprocess
import unittest
from pathlib import Path

JS = Path(__file__).resolve().parent / "js"


class FrontUnitTests(unittest.TestCase):
    def test_node_test_suite_passes(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node no está instalado")
        files = sorted(str(p) for p in JS.glob("*.test.mjs"))
        self.assertTrue(files)
        r = subprocess.run([node, "--test", *files], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-2000:])


if __name__ == "__main__":
    unittest.main()
