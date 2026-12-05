"""Schema y reglas semánticas de la config de anonimización (docs/13)."""
import copy
import unittest
from pathlib import Path

import yaml

from cg3 import anonconfig as ac

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "clientes_360.anon.yaml"


def base() -> dict:
    return copy.deepcopy(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))


class ExampleTest(unittest.TestCase):
    def test_example_is_valid_without_errors_or_warnings(self):
        errs, warns = ac.validate(base())
        self.assertEqual((errs, warns), ([], []))

    def test_schema_is_the_single_source_for_the_package(self):
        self.assertEqual(ac.load_json_schema()["title"][:13], "Configuración")


class SchemaTest(unittest.TestCase):
    def errs(self, mutate):
        cfg = base()
        mutate(cfg)
        return ac.schema_errors(cfg)

    def test_missing_required_sections(self):
        for key in ("source", "target", "privacy", "columns", "tags", "nombre"):
            self.assertTrue(self.errs(lambda c, k=key: c.pop(k)), key)

    def test_unknown_fields_are_rejected_at_every_level(self):
        self.assertTrue(self.errs(lambda c: c.update(bucket="otro")))
        self.assertTrue(self.errs(lambda c: c["source"].update(bucket="otro")))          # una config nunca elige bucket
        self.assertTrue(self.errs(lambda c: c["target"].update(bucket="otro")))
        self.assertTrue(self.errs(lambda c: c["columns"][0].update(secreto="x")))

    def test_layer_and_actions_are_closed_sets(self):
        self.assertTrue(self.errs(lambda c: c["source"].update(layer="analytics")))
        self.assertTrue(self.errs(lambda c: c["columns"][0].update(action="encrypt")))     # fase 3, aún no existe
        self.assertTrue(self.errs(lambda c: c["privacy"].update(on_unlisted_column="keep")))

    def test_action_specific_fields(self):
        self.assertTrue(self.errs(lambda c: c["columns"][0].pop("domain")))                # hash exige domain
        self.assertTrue(self.errs(lambda c: c["columns"][3].pop("value")))                 # redact exige value
        self.assertTrue(self.errs(lambda c: c["columns"][5].update(domain="x1")))          # keep no admite domain
        self.assertTrue(self.errs(lambda c: c["columns"][4].update(normalizer="trim")))    # drop no admite normalizer

    def test_key_version_is_required_and_positive(self):
        self.assertTrue(self.errs(lambda c: c["privacy"].pop("key_version")))
        self.assertTrue(self.errs(lambda c: c["privacy"].update(key_version=0)))
        self.assertTrue(self.errs(lambda c: c["privacy"].update(key_version="latest")))    # siempre explícita

    def test_identifiers(self):
        self.assertTrue(self.errs(lambda c: c.update(nombre="Mal Nombre")))
        self.assertTrue(self.errs(lambda c: c["columns"][0].update(domain="Persona Id")))
        self.assertTrue(self.errs(lambda c: c["source"].update(partitions=["a", "a"])))

    def test_types_are_a_closed_vocabulary(self):
        for t in ("string", "int", "bigint", "double", "float", "smallint", "tinyint", "boolean", "date", "timestamp", "decimal(10,2)"):
            self.assertEqual(self.errs(lambda c, t=t: c["columns"][0].update(type=t)), [], t)
        for t in ("varchar", "INT", "decimal", "decimal(10)", "decimal(100,2)", "array<string>", "", 5):
            self.assertTrue(self.errs(lambda c, t=t: c["columns"][0].update(type=t)), t)

    def test_phone_normalizer_shape(self):
        self.assertTrue(self.errs(lambda c: c["columns"][2].update(normalizer={"type": "phone", "default_country_code": "+51"})))
        self.assertTrue(self.errs(lambda c: c["columns"][2].update(normalizer={"type": "regex"})))     # regex exige pattern


def example_cfg():
    return base()


class SemanticTest(unittest.TestCase):
    def check(self, mutate):
        cfg = base()
        mutate(cfg)
        self.assertEqual(ac.schema_errors(cfg), [], "el caso debe pasar el schema")
        return ac.semantic_checks(cfg)

    def assertErr(self, mutate, text):
        errs, _ = self.check(mutate)
        self.assertTrue(any(text in e for e in errs), (text, errs))

    def assertWarn(self, mutate, text):
        errs, warns = self.check(mutate)
        self.assertEqual(errs, [], errs)
        self.assertTrue(any(text in w for w in warns), (text, warns))

    def test_staging_requires_explicit_marker(self):
        self.assertErr(lambda c: c["source"].pop("marker"), "debe declararse el marcador")

    def test_landing_does_not_require_marker(self):
        errs, _ = self.check(lambda c: (c["source"].update(layer="landing"), c["source"].pop("marker")))
        self.assertEqual(errs, [])
        self.assertEqual(ac.DEFAULT_MARKER["landing"], "_CG3_SUCCESS")

    def test_marker_none_warns(self):
        self.assertWarn(lambda c: c["source"].update(marker="none"), "sin marcador")

    def test_unsafe_prefixes(self):
        self.assertErr(lambda c: c["source"].update(prefix="../otro"), "source.prefix")
        self.assertErr(lambda c: c["target"].update(prefix="cg3/estado"), "reservado")
        self.assertErr(lambda c: c["source"].update(prefix="cg3/code"), "reservado")

    def test_duplicate_and_colliding_columns(self):
        self.assertErr(lambda c: c["columns"].append({"name": "monto_total", "action": "keep"}), "repetida")
        self.assertErr(lambda c: c["columns"][0].update(**{"as": "email"}), "la producen")

    def test_partition_columns_cannot_be_transformed(self):
        self.assertErr(lambda c: c["columns"].__setitem__(6, {"name": "periodo", "action": "drop"}), "es partición")
        errs, _ = self.check(lambda c: c["columns"].__setitem__(6, {"name": "periodo", "action": "keep", "type": "string"}))
        self.assertEqual(errs, [])

    def test_sensitive_classification_cannot_be_kept(self):
        self.assertErr(lambda c: c["columns"].append({"name": "otro", "action": "keep", "classification": "pii"}), "no puede quedar en keep")
        self.assertErr(lambda c: c["columns"].append({"name": "otro2", "action": "keep", "classification": "sensible"}), "no puede quedar en keep")

    def test_pii_looking_name_in_keep_warns(self):
        self.assertWarn(lambda c: c["columns"].append({"name": "email_alterno", "action": "keep"}), "sugiere datos personales")

    def test_public_classification_on_transformed_column_warns(self):
        self.assertWarn(lambda c: c["columns"][3].update(classification="publico"), "revise la clasificación")

    def test_invalid_regex_normalizer(self):
        self.assertErr(lambda c: c["columns"][0].update(normalizer={"type": "regex", "pattern": "("}), "expresión inválida")

    def test_python_only_regex_syntax_is_rejected_and_java_semantics_warned(self):
        self.assertErr(lambda c: c["columns"][0].update(normalizer={"type": "regex", "pattern": "(?P<x>a)"}), "sintaxis de Python")
        self.assertWarn(lambda c: c["columns"][0].update(normalizer={"type": "regex", "pattern": "[^0-9]"}), "sintaxis de Java")

    def test_heuristic_catches_camelcase_digits_and_english_names(self):
        from cg3.anonsuggest import is_pii_name, suggest
        for n in ("telefono1", "NombreCliente", "mailContacto", "customer_name", "home_address", "SSN", "phone2", "FechaNacimiento", "documento_id"):
            self.assertTrue(is_pii_name(n), n)
        for n in ("monto_total", "canal", "producto", "created_at", "estado"):
            self.assertFalse(is_pii_name(n), n)
        self.assertEqual(suggest("telefono1")["domain"], "telefono")
        self.assertEqual(suggest("customerName")["action"], "drop")

    def test_keep_without_classification_warns_and_require_classification_makes_it_an_error(self):
        add = lambda c: c["columns"].append({"name": "canal", "action": "keep"})            # noqa: E731
        self.assertWarn(add, "keep sin `classification`")
        self.assertErr(lambda c: (c["privacy"].update(require_classification=True), add(c)), "exige declarar `classification`")
        self.assertErr(lambda c: (c["privacy"].update(require_classification=True),
                                  c["columns"][5].update(classification="publico"), c["columns"].append({"name": "x", "action": "keep",
                                                                                                         "classification": "pii"})), "no puede quedar en keep")
        errs, _ = self.check(lambda c: c["privacy"].update(require_classification=True))
        self.assertEqual(errs, [])                                                           # el ejemplo ya clasifica todo; la partición está exenta

    def test_partitions_that_look_personal_warn(self):
        self.assertWarn(lambda c: c["source"].update(partitions=["periodo", "dni"]), "viajan EN CLARO")

    def test_reserved_work_area_and_auxiliary_columns(self):
        self.assertErr(lambda c: c["target"].update(prefix="_cg3_work/algo"), "área de trabajo")
        self.assertErr(lambda c: c["source"].update(prefix="_cg3_work"), "área de trabajo")
        errs = ac.schema_errors({**example_cfg(), "columns": [{"name": "_cg3_o0", "action": "keep"}]})
        self.assertTrue(errs)

    def test_national_length_needs_country_code(self):
        self.assertErr(lambda c: c["columns"][2].update(normalizer={"type": "phone", "national_length": 9}), "default_country_code")

    def test_hash_without_normalizer_warns(self):
        self.assertWarn(lambda c: c["columns"][1].pop("normalizer"), "sin normalizador")

    def test_all_keep_warns(self):
        def only_keep(c):
            c["columns"] = [{"name": "monto_total", "action": "keep"}]
        self.assertWarn(only_keep, "solo copia datos")

    def test_tags_are_validated_like_ingestion(self):
        self.assertWarn(lambda c: c["tags"].update(owner="CAMBIAR"), "valor pendiente")

    def test_validate_skips_semantics_when_schema_fails(self):
        cfg = base()
        cfg.pop("columns")
        errs, warns = ac.validate(cfg)
        self.assertTrue(errs)
        self.assertEqual(warns, [])

    def test_output_name(self):
        self.assertEqual(ac.output_name({"name": "a", "action": "keep"}), "a")
        self.assertEqual(ac.output_name({"name": "a", "action": "hash", "as": "a_tok"}), "a_tok")
        self.assertIsNone(ac.output_name({"name": "a", "action": "drop"}))


class StepNormalizerTest(unittest.TestCase):
    """Normalizador por pasos: lo que acepta el schema, lo que dice `validate` y el aviso de expresiones regulares."""
    ID8 = ["digits", "strip_leading_zeros", {"pad_left": {"width": 8}}, {"null_if": ["0", "00000000"]}]

    def cfg(self, norm):
        c = base()
        next(x for x in c["columns"] if x["name"] == "documento")["normalizer"] = norm
        return c

    def test_a_valid_list_has_no_errors_and_no_warnings(self):
        self.assertEqual(ac.validate(self.cfg(self.ID8)), ([], []))

    def test_the_schema_rejects_malformed_steps(self):
        for bad in ([], ["rot13"], [{"pad_left": 8}], [{"pad_left": {"width": 0}}], [{"pad_left": {"width": 8}, "take_last": 2}], [{"take_last": 0}],
                    [{"replace": {}}], [{"null_if": []}], [{"strip_prefix": ["0"]}], [{"add_prefix": "51"}], ["trim"] * 13, ["digits", None]):
            self.assertTrue(ac.schema_errors(self.cfg(bad)), bad)

    def test_validate_reports_the_step_and_the_column(self):
        errs, _ = ac.validate(self.cfg(["digits", {"replace": {"pattern": "("}}]))
        self.assertTrue(any("columns.documento.normalizer[1].replace" in e and "expresión inválida" in e for e in errs), errs)
        errs, _ = ac.validate(self.cfg([{"replace": {"pattern": "(?P<x>a)"}}]))
        self.assertTrue(any("Python" in e for e in errs), errs)

    def test_regex_inside_steps_warns_about_java_syntax_and_plain_steps_do_not(self):
        _, warns = ac.validate(self.cfg(["digits", {"replace": {"pattern": "[^0-9]"}}]))
        self.assertTrue(any("sintaxis de Java" in w for w in warns), warns)
        _, warns = ac.validate(self.cfg([{"null_if": {"pattern": "^0+$"}}]))
        self.assertTrue(any("sintaxis de Java" in w for w in warns), warns)
        self.assertEqual(ac.validate(self.cfg(["digits", {"pad_left": {"width": 8}}]))[1], [])

    def test_the_old_forms_still_validate_exactly_as_before(self):
        for ok in ("digits", {"type": "phone", "default_country_code": "51", "national_length": 9}, {"type": "regex", "pattern": "[^0-9]"}, None):
            cfg = self.cfg(ok) if ok is not None else self.cfg("none")
            self.assertEqual(ac.schema_errors(cfg), [], ok)


if __name__ == "__main__":
    unittest.main()
