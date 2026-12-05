"""Plan de anonimización v1 y reglas de confianza de la config (lo que el job REVALIDA antes de leer o escribir)."""
import json
import unittest

from cg3anon import plan as P
from tests.common import BUCKETS, dumps, example_config, item_for, plan_dict


class ValidPlanTest(unittest.TestCase):
    def test_example_plan_parses(self):
        p = P.parse_plan(dumps(plan_dict()))
        it = p.items[0]
        self.assertEqual((it.nombre, it.layer, it.partition_key), ("clientes_360", "staging", "periodo=2025-06-01"))
        self.assertEqual((it.source_prefix, it.marker_key), ("clientes_360/periodo=2025-06-01", "clientes_360/periodo=2025-06-01/_SUCCESS"))
        self.assertEqual((it.target_bucket, it.target_prefix), ("acme-lake-analytics-dev", "clientes_360/periodo=2025-06-01"))
        self.assertEqual(p.secret_name, "cg3/acme-lake/dev/anon-master")

    def test_landing_uses_the_default_marker_and_two_layers_can_coexist(self):
        c = example_config()
        c["source"].update(layer="landing")
        c["source"].pop("marker")
        d = plan_dict(items=[item_for(c)], buckets={**BUCKETS, "landing": "acme-lake-landing-dev"})
        it = P.parse_plan(dumps(d)).items[0]
        self.assertEqual(it.marker_key, "clientes_360/periodo=2025-06-01/_CG3_SUCCESS")
        self.assertEqual(it.source_bucket, "acme-lake-landing-dev")

    def test_marker_none_and_unpartitioned_dataset(self):
        c = example_config()
        c["source"].update(marker="none", partitions=[])
        it = P.parse_plan(dumps(plan_dict(items=[item_for(c)]))).items[0]
        self.assertEqual((it.marker_key, it.partition_key, it.source_prefix, it.target_prefix), (None, "root", "clientes_360", "clientes_360"))

    def test_the_plan_carries_no_key_material(self):
        d = plan_dict()
        self.assertEqual(set(d["secret"]), {"name"})


class PlanRejectionTest(unittest.TestCase):
    def err(self, mutate, text=None):
        d = plan_dict()
        mutate(d)
        with self.assertRaises(P.PlanError) as cm:
            P.parse_plan(json.dumps(d))
        if text:
            self.assertIn(text, str(cm.exception))

    def item(self, d):
        return d["items"][0]

    def test_envelope(self):
        self.err(lambda d: d.update(version=2), "no soportado")
        self.err(lambda d: d.update(kind="ingesta"), "no soportado")
        self.err(lambda d: d.pop("run_id"), "run_id")
        self.err(lambda d: d.update(run_id="../x"), "run_id")
        self.err(lambda d: d.update(run_id=".."), "run_id")
        self.err(lambda d: d.update(items=[]), "sin items")
        with self.assertRaises(P.PlanError):
            P.parse_plan("no es json")

    def test_buckets(self):
        self.err(lambda d: d["buckets"].update(input="otro"), "solo admite")
        self.err(lambda d: d["buckets"].pop("analytics"), "analytics")
        self.err(lambda d: d["buckets"].pop("staging"), "capa de origen")
        self.err(lambda d: d["buckets"].update(staging="MAYUS_INVALIDO"), "nombre de bucket")
        self.err(lambda d: d.update(logs_bucket="otro-bucket"), "logs_bucket")
        self.err(lambda d: d["buckets"].update(staging=d["buckets"]["analytics"]), "mismo bucket")

    def test_secret_is_only_a_name_under_cg3(self):
        self.err(lambda d: d["secret"].update(value="abc"), "secret")
        self.err(lambda d: d.update(secret={"name": "otro/secreto"}), "secret")
        self.err(lambda d: d.update(secret={"name": "cg3/../x y"}), "secret")

    def test_item_buckets_are_fixed_by_the_plan(self):
        self.err(lambda d: self.item(d).update(source_bucket="otro-bucket"), "deben ser")
        self.err(lambda d: self.item(d).update(target_bucket="acme-lake-staging-dev"), "deben ser")
        self.err(lambda d: self.item(d).update(layer="landing"), "no está habilitada")             # landing no está en buckets
        self.err(lambda d: self.item(d)["config"]["source"].update(layer="landing"), "capa")

    def test_paths_must_follow_the_config(self):
        self.err(lambda d: self.item(d).update(source_prefix="otro/periodo=2025-06-01"), "source_prefix")
        self.err(lambda d: self.item(d).update(source_prefix="clientes_360/periodo=2025-06-02"), "source_prefix")
        self.err(lambda d: self.item(d).update(marker_key="clientes_360/periodo=2025-06-01/_x"), "marker_key")
        self.err(lambda d: self.item(d).update(marker_key=None), "marker_key")
        self.err(lambda d: self.item(d).update(partition_key="periodo=2025-06-02"), "partition_key")
        self.err(lambda d: self.item(d).update(target_prefix="otro/periodo=2025-06-01"), "target_prefix")
        self.err(lambda d: self.item(d).update(values={"periodo": "../x"}), "valor de partición")
        self.err(lambda d: self.item(d).update(values={"otra": "1"}), "exactamente")

    def test_config_must_belong_to_the_item(self):
        self.err(lambda d: self.item(d).update(nombre="otro_nombre"), "no corresponde")
        self.err(lambda d: self.item(d)["config"].update(nombre="x"), "nombre")

    def test_duplicates_and_overlapping_targets(self):
        c1, c2 = example_config(), example_config()
        c2["nombre"] = "otra_cosa"
        c2["target"]["prefix"] = "clientes_360/sub"
        d = plan_dict(items=[item_for(c1), item_for(c2)])
        with self.assertRaises(P.PlanError) as cm:
            P.parse_plan(dumps(d))
        self.assertIn("se solapa", str(cm.exception))
        d = plan_dict(items=[item_for(example_config()), item_for(example_config())])
        with self.assertRaises(P.PlanError) as cm:
            P.parse_plan(dumps(d))
        self.assertIn("duplicado", str(cm.exception))
        c3 = example_config()
        c3["nombre"], c3["target"]["prefix"] = "otra_cosa", "otra_salida"
        self.assertEqual(len(P.parse_plan(dumps(plan_dict(items=[item_for(example_config()), item_for(c3)]))).items), 2)


class ConfigRulesTest(unittest.TestCase):
    def err(self, mutate, text):
        c = example_config()
        mutate(c)
        with self.assertRaises(P.PlanError) as cm:
            P.check_config(c)
        self.assertIn(text, str(cm.exception))

    def test_example_is_valid(self):
        P.check_config(example_config())

    def test_prefixes_and_layer(self):
        self.err(lambda c: c["source"].update(prefix="../x"), "source.prefix")
        self.err(lambda c: c["source"].update(prefix="cg3/code"), "reservado")
        self.err(lambda c: c["target"].update(prefix="cg3/state"), "reservado")
        self.err(lambda c: c["source"].update(layer="analytics"), "source.layer")
        self.err(lambda c: c["source"].pop("marker"), "marcador")                    # staging exige marcador
        self.err(lambda c: c["source"].update(marker="otro"), "marker")

    def test_privacy(self):
        for v in (0, -1, "latest", True, None):
            self.err(lambda c, v=v: c["privacy"].update(key_version=v), "key_version")
        self.err(lambda c: c["privacy"].update(on_unlisted_column="keep"), "on_unlisted_column")

    def test_columns(self):
        self.err(lambda c: c.update(columns=[]), "columns")
        self.err(lambda c: c["columns"][0].update(action="encrypt"), "acción inválida")
        self.err(lambda c: c["columns"][0].pop("domain"), "domain")
        self.err(lambda c: c["columns"][0].update(domain="A b"), "domain")
        self.err(lambda c: c["columns"][3].pop("value"), "redact exige")
        self.err(lambda c: c["columns"].append({"name": "monto_total", "action": "keep"}), "repetidos")
        self.err(lambda c: c["columns"][0].update(**{"as": "email"}), "la producen")
        self.err(lambda c: c["columns"].__setitem__(6, {"name": "periodo", "action": "drop"}), "es partición")
        self.err(lambda c: c["columns"][0].update(type="varchar"), "type inválido")
        self.err(lambda c: c["columns"][0].update(type=5), "type inválido")
        self.err(lambda c: c["columns"].append({"name": "x", "action": "keep", "classification": "pii"}), "no puede quedar en keep")
        self.err(lambda c: c["columns"][0].update(isolation="otra"), "isolation")
        self.err(lambda c: c["columns"][0].update(**{"as": "bad name"}), "as inválido")

    def test_normalizers(self):
        for spec in (None, "none", "trim", "lower", "upper", "digits", "alnum_upper", "email",
                     {"type": "phone"}, {"type": "phone", "default_country_code": "51", "national_length": 9},
                     {"type": "regex", "pattern": "[^a-z]", "replace": ""}):
            c = example_config()
            c["columns"][0]["normalizer"] = spec
            P.check_config(c)
        for spec in ("otro", {"type": "otro"}, {"type": "phone", "national_length": 9}, {"type": "phone", "default_country_code": "+51"},
                     {"type": "phone", "default_country_code": "51", "national_length": 3},
                     {"type": "regex"}, {"type": "regex", "pattern": "("}, {"type": "regex", "pattern": "(?P<x>a)"},
                     {"type": "regex", "pattern": "a", "replace": 5}, 5):
            self.err(lambda c, s=spec: c["columns"][0].update(normalizer=s), "normalizer")


class HelpersTest(unittest.TestCase):
    def test_partition_key_matches_the_documented_rule(self):
        self.assertEqual(P.partition_key_from_folder("periodo=2025-06-01"), "periodo=2025-06-01")
        self.assertEqual(P.partition_key_from_folder("a=1/b=2/"), "a=1_b=2")
        self.assertEqual(P.partition_key_from_folder(""), "root")

    def test_partition_dir_orders_by_the_config(self):
        self.assertEqual(P.partition_dir(["a", "b"], {"b": "2", "a": "1"}), "a=1/b=2")
        self.assertEqual(P.partition_dir([], {}), "")

    def test_marker_name(self):
        self.assertEqual(P.marker_name({"source": {"layer": "landing"}}), "_CG3_SUCCESS")
        self.assertIsNone(P.marker_name({"source": {"layer": "staging", "marker": "none"}}))
        with self.assertRaises(P.PlanError):
            P.marker_name({"source": {"layer": "staging"}})


if __name__ == "__main__":
    unittest.main()
