"""Manifiesto: describe qué se hizo, nunca valores ni llaves."""
import base64
import json
import unittest

from cg3anon import manifest as M
from cg3anon import plan as P
from tests.common import dumps, plan_dict


def item():
    return P.parse_plan(dumps(plan_dict())).items[0]


class ManifestTest(unittest.TestCase):
    def build(self, **kw):
        return M.build_manifest(item(), run_id="ar_001", rows_in=10, rows_out=10, started_at="2026-11-17T10:00:00Z",
                                finished_at="2026-11-17T10:01:00Z", **kw)

    def test_fields(self):
        m = self.build(unlisted_dropped=["zeta", "alfa"])
        self.assertEqual((m["nombre"], m["key_version"], m["filas_entrada"], m["filas_salida"]), ("clientes_360", 1, 10, 10))
        self.assertEqual(m["origen"], {"layer": "staging", "prefix": "clientes_360/periodo=2025-06-01", "fingerprint": "sha256:abc"})
        self.assertEqual(m["columnas_descartadas_no_listadas"], ["alfa", "zeta"])
        self.assertEqual(m["config_version_id"], "v1")
        json.dumps(m)                                                       # serializable

    def test_column_report_has_actions_without_values(self):
        cols = {c["name"]: c for c in self.build()["columnas"]}
        self.assertEqual(cols["documento"], {"name": "documento", "action": "hash", "classification": "pii", "output": "documento",
                                             "domain": "persona_id", "isolation": "project", "normalizer": "alnum_upper"})
        self.assertEqual(cols["telefono"]["normalizer"], "phone")
        self.assertNotIn("output", cols["direccion"])
        self.assertNotIn("value", cols["segmento"])                         # el valor de redact no se repite en el manifiesto
        self.assertEqual(cols["monto_total"]["action"], "keep")

    def test_leak_scan_defaults_to_the_config_mode(self):
        self.assertEqual(self.build()["leak_scan"], {"modo": "warn", "hallazgos": []})


class SecretLeakTest(unittest.TestCase):
    KEY = bytes(range(32))

    def test_detects_every_encoding(self):
        for form in (self.KEY.hex(), self.KEY.hex().upper(), base64.b64encode(self.KEY).decode(),
                     base64.b64encode(self.KEY).decode().rstrip("="), base64.urlsafe_b64encode(self.KEY).decode()):
            with self.assertRaises(M.SecretLeak) as cm:
                M.assert_no_secrets({"x": {"y": [f"prefijo-{form}-sufijo"]}}, [self.KEY])
            self.assertNotIn(form, str(cm.exception))                       # el error no cita la llave

    def test_clean_data_passes(self):
        M.assert_no_secrets({"a": 1, "b": ["x"]}, [self.KEY, bytes(32)])
        M.assert_no_secrets(MANIFEST := M.build_manifest(item(), run_id="r", rows_in=1, rows_out=1, started_at="a", finished_at="b"),
                            [self.KEY])
        self.assertTrue(MANIFEST)


if __name__ == "__main__":
    unittest.main()
