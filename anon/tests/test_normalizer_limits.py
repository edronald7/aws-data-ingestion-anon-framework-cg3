"""Límites y bordes del normalizador por pasos, de las plantillas expandidas y de lo que registra el manifiesto (docs/13 §4, docs/17)."""
import unittest

from cg3anon import manifest, ref


def bad(spec):
    with unittest.TestCase().assertRaises(ValueError) as cm:
        ref.parse_steps(spec)
    return str(cm.exception)


class LimitsTest(unittest.TestCase):
    def test_number_of_steps(self):
        self.assertEqual(len(ref.parse_steps(["trim"] * 12)), 12)
        self.assertIn("12 pasos", bad(["trim"] * 13))
        self.assertIn("no vacía", bad([]))
        self.assertIn("no vacía", bad("trim"))

    def test_pad_left_width_and_char(self):
        for w in (1, 64):
            ref.parse_steps([{"pad_left": {"width": w}}])
        for w in (0, 65, -1, True, "8", 8.0, None):
            self.assertIn("pad_left.width", bad([{"pad_left": {"width": w}}]), w)
        for ch in ("0", "x", "Z", "7"):
            self.assertEqual(ref.parse_steps([{"pad_left": {"width": 3, "char": ch}}])[0][1]["char"], ch)
        for ch in ("", "00", "-", " ", "ñ", 0, None):
            self.assertIn("pad_left.char", bad([{"pad_left": {"width": 3, "char": ch}}]), ch)
        self.assertIn("pad_left", bad([{"pad_left": {"width": 3, "otro": 1}}]))
        self.assertIn("pad_left", bad([{"pad_left": 8}]))
        self.assertEqual(ref.parse_steps([{"pad_left": {"width": 3}}])[0][1]["char"], "0")          # por defecto «0»

    def test_take_first_and_take_last_range(self):
        for name in ("take_first", "take_last"):
            for n in (1, 64):
                ref.parse_steps([{name: n}])
            for n in (0, 65, -3, True, "3", 2.5, None):
                self.assertIn(name, bad([{name: n}]), (name, n))

    def test_regex_pattern_length_and_syntax(self):
        ref.parse_steps([{"replace": {"pattern": "a" * 200}}])
        self.assertIn("1 a 200", bad([{"replace": {"pattern": "a" * 201}}]))
        self.assertIn("1 a 200", bad([{"replace": {"pattern": ""}}]))
        self.assertIn("1 a 200", bad([{"replace": {"pattern": 5}}]))
        self.assertIn("Python", bad([{"replace": {"pattern": "(?P<n>a)"}}]))
        self.assertIn("inválida", bad([{"replace": {"pattern": "(["}}]))
        self.assertIn("pattern", bad([{"replace": {"with": "x"}}]))
        self.assertIn("with", bad([{"replace": {"pattern": "a", "with": 3}}]))
        self.assertIn("replace", bad([{"replace": {"pattern": "a", "extra": 1}}]))

    def test_null_if_limits(self):
        ref.parse_steps([{"null_if": [str(i) for i in range(50)]}])
        self.assertIn("50 textos", bad([{"null_if": [str(i) for i in range(51)]}]))
        ref.parse_steps([{"null_if": ["x" * 64]}])
        self.assertIn("1 a 64", bad([{"null_if": ["x" * 65]}]))
        self.assertIn("1 a 64", bad([{"null_if": [""]}]))
        self.assertIn("1 a 64", bad([{"null_if": [5]}]))
        self.assertIn("values o pattern", bad([{"null_if": {"values": []}}]))
        self.assertIn("null_if", bad([{"null_if": {}}]))
        self.assertIn("null_if", bad([{"null_if": {"valores": ["0"]}}]))
        self.assertIn("null_if", bad([{"null_if": 7}]))

    def test_shape_of_each_step(self):
        self.assertIn("una sola clave", bad([{"trim": {}, "lower": {}}]))
        self.assertIn("una sola clave", bad([{}]))
        self.assertIn("una sola clave", bad([5]))
        self.assertIn("argumentos", bad(["pad_left"]))
        self.assertIn("desconocido", bad(["Trim"]))
        self.assertIn("desconocido", bad([{"trim": 1}]))


class SemanticsTest(unittest.TestCase):
    def n(self, v, steps):
        return ref.normalize(v, steps)

    def test_null_if_is_exact_for_values_and_a_search_for_pattern(self):
        self.assertIsNone(self.n("N/A", [{"null_if": ["N/A"]}]))
        self.assertEqual(self.n("N/A ", [{"null_if": ["N/A"]}]), "N/A ")                 # exacto: el espacio lo evita
        self.assertEqual(self.n("n/a", [{"null_if": ["N/A"]}]), "n/a")
        self.assertIsNone(self.n("xx-yy", [{"null_if": {"pattern": "-"}}]))               # `pattern` busca (no exige todo el texto)
        self.assertEqual(self.n("ab", [{"null_if": {"pattern": "^c"}}]), "ab")
        self.assertIsNone(self.n("0", [{"null_if": {"values": ["9"], "pattern": "^0+$"}}]))   # cualquiera de las dos condiciones
        self.assertIsNone(self.n("9", [{"null_if": {"values": ["9"], "pattern": "^0+$"}}]))

    def test_replace_groups_and_empty_result(self):
        self.assertEqual(self.n("5551234", [{"replace": {"pattern": "^(\\d{3})(\\d{4})$", "with": "$1-$2"}}]), "555-1234")
        self.assertEqual(self.n("55512345", [{"replace": {"pattern": "^(\\d{3})(\\d{4})$", "with": "$1-$2"}}]), "55512345")
        self.assertIsNone(self.n("abc", [{"replace": {"pattern": ".*"}}]))                # todo borrado → nulo
        self.assertEqual(self.n("a  b\t c", [{"replace": {"pattern": "\\s+", "with": " "}}]), "a b c")
        self.assertEqual(self.n("DNI-12", [{"replace": {"pattern": "(?i)^dni-?"}}]), "12")

    def test_pads_and_cuts_never_invent_or_lose_more_than_asked(self):
        self.assertEqual(self.n("123456789", [{"pad_left": {"width": 8}}]), "123456789")
        self.assertIsNone(self.n("", [{"pad_left": {"width": 8}}]))
        self.assertEqual(self.n("abc", [{"take_last": 5}]), "abc")
        self.assertEqual(self.n("abc", [{"take_first": 5}]), "abc")
        self.assertEqual(self.n("abcdef", [{"take_last": 2}, {"take_first": 1}]), "e")

    def test_unicode_whitespace_trim_and_digits_are_ascii_only(self):
        self.assertEqual(self.n("   12 　", ["trim"]), "12")
        self.assertEqual(self.n("٣٤٥ 12", ["digits"]), "12")                              # dígitos árabes: se eliminan
        self.assertEqual(self.n("Ñandú", ["alnum"]), "and")                                 # Ñ y ú no son ASCII: se eliminan
        self.assertEqual(self.n("Ñandú", ["strip_accents", "alnum"]), "Nandu")

    def test_none_and_empty_stay_none_in_every_step_position(self):
        for steps in (["trim"], ["digits", {"pad_left": {"width": 4}}], [{"null_if": ["0"]}, "trim"], ["upper", "strip_accents"]):
            self.assertIsNone(self.n(None, steps))
            self.assertIsNone(self.n("", steps))


class TemplateSpecLimitsTest(unittest.TestCase):
    def spec(self, **kw):
        return {"template": "t", "version": 1, "steps": ["trim", "digits"], **kw}

    def test_expanded_template_behaves_exactly_like_its_steps(self):
        spec = self.spec(steps=["trim", "digits", {"pad_left": {"width": 6}}, {"null_if": {"pattern": "^0+$"}}])
        for v in (None, "", " 12.3 ", "0", "abc", "1234567"):
            self.assertEqual(ref.normalize(v, spec), ref.normalize(v, spec["steps"]), v)
        self.assertEqual(ref.token(b"k" * 32, "12", spec), ref.token(b"k" * 32, "12", spec["steps"]))

    def test_template_steps_are_validated_with_the_same_rules(self):
        with self.assertRaises(ValueError):
            ref.normalize("1", self.spec(steps=["bogus"]))
        with self.assertRaises(ValueError):
            ref.normalize("1", self.spec(steps=["trim"] * 13))
        with self.assertRaises(ValueError):
            ref.normalize("1", self.spec(steps=[]))

    def test_describe_and_has_regex_for_templates_and_lists(self):
        self.assertEqual(ref.describe(self.spec()), "plantilla t v1")
        self.assertEqual(ref.describe(["digits", {"pad_left": {"width": 3}}]), "digits → pad_left")
        self.assertFalse(ref.has_regex(self.spec()))
        self.assertTrue(ref.has_regex(self.spec(steps=[{"replace": {"pattern": "a"}}])))
        self.assertFalse(ref.has_regex({"template": "t", "version": 1}))                  # sin expandir: no hay pasos que mirar


class ManifestReportTest(unittest.TestCase):
    def test_column_report_records_every_kind_of_normalizer_without_values(self):
        tpl = {"template": "dni_pe", "version": 1, "steps": ["trim", "digits"]}
        cfg = {"columns": [
            {"name": "a", "action": "hash", "domain": "d", "normalizer": "digits"},
            {"name": "b", "action": "hash", "domain": "d", "normalizer": ["trim", "digits"]},
            {"name": "c", "action": "hash", "domain": "d", "normalizer": {"type": "phone"}},
            {"name": "d", "action": "hash", "domain": "d", "normalizer": tpl},
            {"name": "e", "action": "hash", "domain": "d"},
            {"name": "f", "action": "keep"}]}
        rep = {c["name"]: c for c in manifest.column_report(cfg)}
        self.assertEqual(rep["a"]["normalizer"], "digits")
        self.assertEqual(rep["b"]["normalizer"], ["trim", "digits"])
        self.assertEqual(rep["c"]["normalizer"], "phone")
        self.assertEqual(rep["d"]["normalizer"], tpl)                    # alias, versión y pasos usados: sirve de auditoría
        self.assertEqual(rep["e"]["normalizer"], "none")
        self.assertNotIn("normalizer", rep["f"])


if __name__ == "__main__":
    unittest.main()
