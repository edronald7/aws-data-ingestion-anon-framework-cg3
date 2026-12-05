"""Plantillas de normalización (catálogo `x-normalizer-templates` de schema/anon.schema.json, docs/13 §4): el catálogo es consistente, la config
las referencia por alias y versión fija, `deploy` las expande y una versión nueva nunca se aplica sola."""
import copy
import unittest
from pathlib import Path
from unittest import mock

import yaml

from cg3 import anonconfig as ac
from cg3 import anontemplates as T

try:
    import anon_template_fixture as FX
except ImportError:
    from tests import anon_template_fixture as FX

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "clientes_360.anon.yaml"


def cfg_with(norm) -> dict:
    cfg = copy.deepcopy(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))
    cfg["columns"][0]["normalizer"] = norm
    return cfg


class CatalogTest(unittest.TestCase):
    def test_every_version_has_valid_steps_and_examples_that_hold(self):
        self.assertEqual(T.catalog_problems(), [])

    def test_catalog_entries_are_well_formed_whatever_they_contain(self):
        """Cada equipo recorta el catálogo a sus países: no se asume ninguna plantilla ni un mínimo."""
        for alias, t in T.catalog().items():
            self.assertRegex(alias, r"^[a-z][a-z0-9_]{1,40}$")
            self.assertRegex(t["pais"], r"^([A-Z]{2})?$", alias)
            self.assertTrue(t["tipo"], alias)
            self.assertTrue(t["descripcion"], alias)

    def test_every_template_in_the_catalog_validates_in_a_config_at_its_current_version(self):
        for alias, t in T.catalog().items():
            self.assertEqual(ac.validate(cfg_with({"template": alias, "version": t["current"]})), ([], []), alias)

    def test_published_versions_are_consecutive_and_current_is_the_latest(self):
        for alias, t in T.catalog().items():
            vs = sorted(int(v) for v in t["versions"])
            self.assertEqual(vs, list(range(1, len(vs) + 1)), alias)
            self.assertEqual(t["current"], vs[-1], alias)

    def test_the_catalog_check_catches_a_wrong_example_and_bad_steps(self):
        bad = {"x": {"current": 1, "versions": {"1": {"steps": ["digits"], "examples": [["a1", "2"]]}}},
               "y": {"current": 2, "versions": {"1": {"steps": ["nada"], "examples": []}}}}
        with mock.patch.object(T, "catalog", return_value=bad):
            msgs = " | ".join(T.catalog_problems())
        for needle in ("x v1: 'a1' dio '1'", "y: `current` 2", "y v1:"):
            self.assertIn(needle, msgs)


@FX.patched()
class ValidationTest(unittest.TestCase):
    def test_a_template_reference_is_valid(self):
        self.assertEqual(ac.validate(cfg_with({"template": FX.ALIAS, "version": 1})), ([], []))

    def test_unknown_alias_or_version_lists_the_valid_ones(self):
        errs, _ = ac.validate(cfg_with({"template": "no_existe", "version": 1}))
        self.assertIn("plantilla desconocida 'no_existe'", errs[0])
        self.assertIn(FX.ALIAS, errs[0])
        errs, _ = ac.validate(cfg_with({"template": FX.ALIAS, "version": 9}))
        self.assertIn("no tiene la versión 9", errs[0])
        self.assertIn("vigente: 1", errs[0])

    def test_the_version_is_required_and_must_be_an_integer(self):
        self.assertTrue(ac.schema_errors(cfg_with({"template": FX.ALIAS})))
        self.assertTrue(ac.schema_errors(cfg_with({"template": FX.ALIAS, "version": "1"})))
        self.assertTrue(ac.schema_errors(cfg_with({"template": FX.ALIAS, "version": 0})))
        self.assertTrue(ac.schema_errors(cfg_with({"template": "DNI PE", "version": 1})))

    def test_steps_written_by_hand_must_match_the_catalog(self):
        ok = T.expand(cfg_with({"template": FX.ALIAS, "version": 1}))["columns"][0]["normalizer"]
        self.assertEqual(ac.validate(cfg_with(ok)), ([], []))
        tampered = dict(ok, steps=["trim", "digits"])
        errs, _ = ac.validate(cfg_with(tampered))
        self.assertIn("no coinciden con doc_demo v1", errs[0])

    def test_a_newer_version_only_warns_and_is_never_applied_on_its_own(self):
        cat = copy.deepcopy(FX.FIX)
        cat[FX.ALIAS]["versions"]["2"] = {"steps": ["trim", "digits"], "examples": [["1", "1"]]}
        cat[FX.ALIAS]["current"] = 2
        with mock.patch.object(T, "catalog", return_value=cat):
            errs, warns = ac.validate(cfg_with({"template": FX.ALIAS, "version": 1}))
            self.assertEqual(errs, [])
            self.assertIn("no es la vigente (v2)", warns[0])
            self.assertEqual(T.expand(cfg_with({"template": FX.ALIAS, "version": 1}))["columns"][0]["normalizer"]["steps"],
                             cat[FX.ALIAS]["versions"]["1"]["steps"])                      # sigue en la v1 fijada


@FX.patched()
class ExpandTest(unittest.TestCase):
    def test_expand_pins_the_steps_of_that_version_and_leaves_the_input_alone(self):
        cfg = cfg_with({"template": "doc_demo", "version": 1})
        out = T.expand(cfg)
        self.assertEqual(out["columns"][0]["normalizer"], {"template": "doc_demo", "version": 1, "steps": T.catalog()["doc_demo"]["versions"]["1"]["steps"]})
        self.assertEqual(cfg["columns"][0]["normalizer"], {"template": "doc_demo", "version": 1})
        with self.assertRaises(ValueError):
            T.expand(cfg_with({"template": "doc_demo", "version": 7}))

    def test_expand_text_keeps_text_without_templates_and_preserves_placeholders(self):
        plain = EXAMPLE.read_text(encoding="utf-8")
        self.assertEqual(T.expand_text(plain), plain)                                         # sin plantillas: el archivo TAL CUAL
        raw = yaml.safe_load(plain)
        raw["descripcion"] = "${project}/${env}"
        raw["columns"][0]["normalizer"] = {"template": FX.ALIAS, "version": 1}
        out = T.expand_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
        back = yaml.safe_load(out)
        self.assertEqual(back["descripcion"], "${project}/${env}")
        self.assertEqual(back["columns"][0]["normalizer"]["steps"][:2], ["trim", "digits"])
        self.assertEqual(ac.validate(back)[0], [])                                            # lo expandido vuelve a validar

    def test_expand_only_missing_keeps_an_already_expanded_template(self):
        """El proceso de la vista previa recibe la config ya expandida y no debe depender del catálogo."""
        done = T.expand(cfg_with({"template": FX.ALIAS, "version": 1}))
        with FX.patched({}):
            self.assertEqual(T.expand(done, only_missing=True), done)
            with self.assertRaises(ValueError):
                T.expand(done)                                                                  # sin `only_missing` sí consulta el catálogo

    def test_resolve_spec_and_listing(self):
        self.assertEqual(T.resolve_spec("digits"), "digits")
        self.assertEqual(T.resolve_spec({"type": "phone"}), {"type": "phone"})
        self.assertEqual(T.resolve_spec({"template": FX.ALIAS, "version": 1})[0], "trim")
        row = next(r for r in T.listing() if r["alias"] == FX.ALIAS)
        self.assertEqual((row["pais"], row["tipo"], row["vigente"]), ("", "documento", 1))
        self.assertIn("1", row["versiones"])
        self.assertTrue(row["versiones"]["1"]["ejemplos"])


class SpellingsTest(unittest.TestCase):
    """Un mismo identificador escrito de varias formas da UN solo valor normalizado (el objetivo de las plantillas)."""
    def test_different_spellings_share_one_normalized_value(self):
        from cg3.anonlib import core
        ref = core()[0]
        cases = {"doc_demo": ["12345678", " 12.345.678 ", "12345678"], "tel_demo": ["+51 987 654 321", "987654321", "0051-987-654-321"]}
        with FX.patched():
            for alias, values in cases.items():
                steps = T.catalog()[alias]["versions"]["1"]["steps"]
                self.assertEqual(len({ref.normalize(v, steps) for v in values}), 1, alias)

    def test_an_empty_catalog_is_valid_and_rejects_every_reference(self):
        with FX.patched({}):
            self.assertEqual(T.listing(), [])
            self.assertEqual(T.catalog_problems(), [])
            errs, _ = ac.validate(cfg_with({"template": "doc_demo", "version": 1}))
            self.assertIn("plantilla desconocida", errs[0])


if __name__ == "__main__":
    unittest.main()
