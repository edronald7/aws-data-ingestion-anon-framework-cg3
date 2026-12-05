"""Normalizador por pasos (lista, en orden): semántica de cada paso en la referencia de Python y validación de lo que no se acepta.
La paridad con Spark está en test_exprs.py y el efecto sobre los tokens en test_runner.py."""
import unittest

from cg3anon import ref


def n(value, steps):
    return ref.normalize(value, steps)


class EachStepTest(unittest.TestCase):
    def test_basic_steps(self):
        self.assertEqual(n("  Ab 12\t", ["trim"]), "Ab 12")
        self.assertEqual(n("Ab 12", ["lower"]), "ab 12")
        self.assertEqual(n("Ab 12", ["upper"]), "AB 12")
        self.assertEqual(n("12.345-6 x", ["digits"]), "123456")
        self.assertEqual(n("a-1.b 2", ["alnum"]), "a1b2")                                        # conserva mayúsculas y minúsculas

    def test_strip_leading_zeros_never_empties_a_value(self):
        self.assertEqual(n("000123", ["strip_leading_zeros"]), "123")
        self.assertEqual(n("0", ["strip_leading_zeros"]), "0")
        self.assertEqual(n("000", ["strip_leading_zeros"]), "0")                                # «solo ceros» queda «0»: null_if lo decide
        self.assertEqual(n("100", ["strip_leading_zeros"]), "100")
        self.assertEqual(n("0a0", ["strip_leading_zeros"]), "a0")

    def test_pad_left_only_pads_and_never_truncates(self):
        self.assertEqual(n("123", [{"pad_left": {"width": 8}}]), "00000123")
        self.assertEqual(n("123", [{"pad_left": {"width": 6, "char": "X"}}]), "XXX123")
        self.assertEqual(n("123456789", [{"pad_left": {"width": 8}}]), "123456789")           # más largo que el ancho: intacto
        self.assertEqual(n("12345678", [{"pad_left": {"width": 8}}]), "12345678")

    def test_take_last_and_take_first(self):
        self.assertEqual(n("ABCDEFG", [{"take_last": 3}]), "EFG")
        self.assertEqual(n("AB", [{"take_last": 3}]), "AB")
        self.assertEqual(n("ABCDEFG", [{"take_first": 3}]), "ABC")
        self.assertEqual(n("AB", [{"take_first": 3}]), "AB")

    def test_strip_accents_maps_latin_letters_only(self):
        self.assertEqual(n("José Núñez Ángel ÇÜ", ["strip_accents"]), "Jose Nunez Angel CU")
        self.assertEqual(n("日本 ß", ["strip_accents"]), "日本 ß")                              # lo que no está en la tabla no se toca

    def test_replace_uses_the_java_replacement_syntax(self):
        self.assertEqual(n("ab-12", [{"replace": {"pattern": "[^0-9]", "with": ""}}]), "12")
        self.assertEqual(n("ab12", [{"replace": {"pattern": "([0-9]+)", "with": "<$1>"}}]), "ab<12>")
        self.assertEqual(n("a  b", [{"replace": {"pattern": "\\s+"}}]), "ab")                   # `with` es opcional (vacío)

    def test_null_if_values_and_pattern(self):
        steps = [{"null_if": {"values": ["N/A", "SIN DATO"], "pattern": "^0+$"}}]
        for junk in ("N/A", "SIN DATO", "0", "0000"):
            self.assertIsNone(n(junk, steps), junk)
        self.assertEqual(n("n/a", steps), "n/a")                                                 # exacto: distingue mayúsculas
        self.assertEqual(n("123", steps), "123")
        self.assertIsNone(n("x", [{"null_if": ["x"]}]))                                         # forma corta: lista de valores


class ComposeTest(unittest.TestCase):
    ID8 = ["digits", "strip_leading_zeros", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}]

    def test_the_same_identifier_written_three_ways_gives_one_value(self):
        for v in ("01234567", "1234567", "01.234.567", " 1 234 567 "):
            self.assertEqual(n(v, self.ID8), "01234567", v)

    def test_placeholder_values_become_null_instead_of_a_shared_token(self):
        for junk in ("0", "00000000", "N/A", "", "   ", "---", None):
            self.assertIsNone(n(junk, self.ID8), junk)
        self.assertEqual(n("123456789", self.ID8), "123456789")                                   # el desborde no se recorta

    def test_steps_run_in_the_written_order(self):
        self.assertEqual(n("007", ["strip_leading_zeros", {"pad_left": {"width": 5}}]), "00007")
        self.assertEqual(n("007", [{"pad_left": {"width": 5}}, "strip_leading_zeros"]), "7")

    def test_an_empty_value_is_never_padded(self):
        self.assertIsNone(n("", [{"pad_left": {"width": 8}}]))
        self.assertIsNone(n("abc", ["digits", {"pad_left": {"width": 8}}]))                      # «digits» lo deja vacío: sigue siendo nulo

    def test_the_token_of_equivalent_values_is_equal_and_of_different_ones_is_not(self):
        key = bytes(range(32))
        t = lambda v: ref.token(key, v, self.ID8)                                              # noqa: E731
        self.assertEqual(t("01234567"), t("1234567"))
        self.assertNotEqual(t("01234567"), t("01234568"))
        self.assertIsNone(t("0"))

    def test_describe_and_has_regex(self):
        self.assertEqual(ref.describe(self.ID8), "digits → strip_leading_zeros → pad_left → null_if")
        self.assertEqual(ref.describe("digits"), "digits")
        self.assertEqual(ref.describe({"type": "phone"}), "phone")
        self.assertFalse(ref.has_regex(self.ID8[:3]))
        self.assertTrue(ref.has_regex(self.ID8))                                                # null_if con pattern
        self.assertTrue(ref.has_regex(["digits", {"replace": {"pattern": "x"}}]))
        self.assertTrue(ref.has_regex({"type": "regex", "pattern": "x"}))
        self.assertFalse(ref.has_regex("digits"))


class RejectedSpecsTest(unittest.TestCase):
    def rejects(self, spec, text):
        with self.assertRaises(ValueError) as cm:
            ref.parse_steps(spec)
        self.assertIn(text, str(cm.exception))

    def test_shape(self):
        self.rejects([], "no vacía")
        self.rejects("digits", "no vacía")
        self.rejects(["trim"] * 13, "hasta 12")
        self.rejects([5], "texto o un objeto")
        self.rejects([{"pad_left": {"width": 8}, "take_last": 2}], "una sola clave")
        self.rejects([None], "texto o un objeto")

    def test_unknown_and_misused_steps_explain_themselves(self):
        self.rejects(["rot13"], "paso desconocido")
        self.rejects(["pad_left"], "lleva argumentos")                                            # sugiere la forma con argumentos
        self.rejects([{"digits": True}], "paso desconocido")
        for removed in ("strip_prefix", "add_prefix"):
            self.rejects([{removed: "51"}], "paso desconocido")                                  # no existen: se dice claramente

    def test_arguments(self):
        self.rejects([{"pad_left": 8}], "objeto con width")
        self.rejects([{"pad_left": {}}], "width")
        self.rejects([{"pad_left": {"width": 0}}], "width")
        self.rejects([{"pad_left": {"width": 65}}], "width")
        self.rejects([{"pad_left": {"width": True}}], "width")
        self.rejects([{"pad_left": {"width": 8, "char": "ab"}}], "char")
        self.rejects([{"pad_left": {"width": 8, "char": "."}}], "char")
        self.rejects([{"pad_left": {"width": 8, "otro": 1}}], "objeto con width")
        self.rejects([{"take_last": 0}], "entero entre 1 y 64")
        self.rejects([{"take_first": "3"}], "entero entre 1 y 64")
        self.rejects([{"take_last": True}], "entero entre 1 y 64")

    def test_regexes_are_checked_without_running_them(self):
        self.rejects([{"replace": {"pattern": "("}}], "expresión inválida")
        self.rejects([{"replace": {"pattern": "(?P<a>x)"}}], "Python")
        self.rejects([{"replace": {"pattern": ""}}], "pattern")
        self.rejects([{"replace": {"pattern": "x" * 201}}], "pattern")
        self.rejects([{"replace": {"with": "x"}}], "pattern")
        self.rejects([{"replace": {"pattern": "x", "with": 1}}], "with")
        self.rejects([{"null_if": {"pattern": "("}}], "expresión inválida")

    def test_null_if_limits(self):
        self.rejects([{"null_if": {}}], "values y/o pattern")
        self.rejects([{"null_if": []}], "values o pattern")
        self.rejects([{"null_if": [""]}], "1 a 64")
        self.rejects([{"null_if": ["x" * 65]}], "1 a 64")
        self.rejects([{"null_if": [str(i) for i in range(51)]}], "hasta 50")
        self.rejects([{"null_if": [1]}], "1 a 64")
        self.rejects([{"null_if": {"valores": ["x"]}}], "values y/o pattern")


if __name__ == "__main__":
    unittest.main()


class TemplateSpecTest(unittest.TestCase):
    """Plantilla ya expandida por `deploy` ({template, version, steps}): el núcleo no lee el catálogo."""
    SPEC = {"template": "dni_pe", "version": 1, "steps": ["trim", "digits", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}]}

    def test_normalizes_like_its_steps_and_is_described(self):
        for v in ("1234567", " 12.345.678 ", "0", "N/A", None):
            self.assertEqual(ref.normalize(v, self.SPEC), ref.normalize(v, self.SPEC["steps"]), v)
        self.assertEqual(ref.describe(self.SPEC), "plantilla dni_pe v1")
        self.assertEqual(ref.spec_type(self.SPEC), "template")
        self.assertTrue(ref.has_regex(self.SPEC))                                       # null_if con pattern usa regex
        self.assertTrue(ref.has_regex({"template": "t", "version": 1, "steps": [{"replace": {"pattern": "a"}}]}))

    def test_an_unexpanded_or_malformed_template_is_rejected(self):
        for bad in ({"template": "dni_pe", "version": 1}, {"template": "dni_pe", "version": "1", "steps": ["trim"]},
                    {"template": 5, "version": 1, "steps": ["trim"]}, {"template": "x", "version": True, "steps": ["trim"]},
                    {"template": "x", "version": 1, "steps": ["trim"], "otro": 1}):
            with self.assertRaises(ValueError, msg=bad):
                ref.normalize("1", bad)

    def test_the_plan_checks_the_expanded_steps(self):
        from cg3anon import plan
        plan.check_normalizer(self.SPEC, "n")
        with self.assertRaises(plan.PlanError) as cm:
            plan.check_normalizer({"template": "dni_pe", "version": 1}, "n")
        self.assertIn("no está expandida", str(cm.exception))
        with self.assertRaises(plan.PlanError):
            plan.check_normalizer({"template": "dni_pe", "version": 1, "steps": ["bogus"]}, "n")
