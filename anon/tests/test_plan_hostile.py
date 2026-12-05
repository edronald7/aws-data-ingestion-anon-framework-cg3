"""Entradas hostiles o mal formadas para `check_config` y `parse_plan`: el job y el trigger las revalidan porque la config vive en S3 y
cualquiera con permiso de escritura ahí podría intentar algo (docs/13 §12). Cada caso debe rechazarse con un mensaje que oriente."""
import copy
import json
import unittest

from cg3anon import plan as P
from tests.common import dumps, example_config, item_for, plan_dict




def col(cfg, name):
    return next(c for c in cfg["columns"] if c["name"] == name)


CONFIG_CASES = [
    ("version distinta de 1", lambda c: c.update(version=2), "version"),
    ("config que no es un objeto", lambda c: c.clear() or c.update(version=1, nombre="clientes_360"), "faltan source"),
    ("capa de origen desconocida", lambda c: c["source"].update(layer="raw"), "source.layer"),
    ("prefijo con ..", lambda c: c["source"].update(prefix="../otro"), "prefix"),
    ("origen dentro del área de trabajo", lambda c: c["source"].update(prefix="_cg3_work/x"), "_cg3_work"),
    ("destino dentro del área de trabajo", lambda c: c["target"].update(prefix="_cg3_work/x"), "_cg3_work"),
    ("particiones repetidas", lambda c: c["source"].update(partitions=["periodo", "periodo"]), "partitions"),
    ("partición con mayúsculas", lambda c: c["source"].update(partitions=["Periodo"]), "partitions"),
    ("key_version cero", lambda c: c["privacy"].update(key_version=0), "key_version"),
    ("key_version booleana", lambda c: c["privacy"].update(key_version=True), "key_version"),
    ("key_version ausente", lambda c: c["privacy"].pop("key_version"), "key_version"),
    ("on_unlisted_column desconocido", lambda c: c["privacy"].update(on_unlisted_column="ignore"), "on_unlisted_column"),
    ("require_classification no booleano", lambda c: c["privacy"].update(require_classification="si"), "require_classification"),
    ("compute que no es un objeto", lambda c: c.update(compute="grande"), "compute"),
    ("compute con una clave desconocida", lambda c: c.update(compute={"gpu": 1}), "compute"),
    ("worker_type inválido", lambda c: c.update(compute={"worker_type": "G.16X"}), "worker_type"),
    ("execution_class inválida", lambda c: c.update(compute={"execution_class": "SPOT"}), "execution_class"),
    ("max_workers fuera de rango", lambda c: c.update(compute={"max_workers": 1000}), "max_workers"),
    ("max_workers booleano", lambda c: c.update(compute={"max_workers": True}), "max_workers"),
    ("timeout_min cero", lambda c: c.update(compute={"timeout_min": 0}), "timeout_min"),
    ("tabla del catálogo inválida", lambda c: c["target"]["catalog"].update(table="Tabla-1"), "target.catalog.table"),
    ("sin columnas", lambda c: c.update(columns=[]), "columns"),
    ("columnas que no son objetos", lambda c: c.update(columns=["a", "b"]), "columns"),
    ("columnas repetidas", lambda c: c["columns"].append(dict(c["columns"][0])), "repetidos"),
    ("nombre de columna con prefijo reservado", lambda c: c["columns"].append({"name": "_cg3_o0", "action": "keep", "classification": "interno"}), "nombre inválido"),
    ("acción desconocida", lambda c: col(c, "segmento").update(action="mask"), "acción inválida"),
    ("tipo inválido", lambda c: col(c, "monto_total").update(type="varchar(10)"), "type inválido"),
    ("clasificación inválida", lambda c: col(c, "segmento").update(classification="secreto"), "classification inválida"),
    ("pii en keep", lambda c: col(c, "monto_total").update(classification="pii"), "no puede quedar en keep"),
    ("sin clasificar con require_classification", lambda c: (c["privacy"].update(require_classification=True), col(c, "monto_total").pop("classification")), "exige declarar"),
    ("partición transformada", lambda c: col(c, "periodo").update(action="hash", domain="x_dom"), "partición"),
    ("dos columnas con la misma salida", lambda c: col(c, "segmento").update(**{"as": "monto_total"}), "la producen"),
    ("alias que es una partición", lambda c: col(c, "segmento").update(**{"as": "periodo"}), "partición"),
    ("hash sin dominio", lambda c: col(c, "documento").pop("domain"), "domain"),
    ("dominio con mayúsculas", lambda c: col(c, "documento").update(domain="Persona"), "domain"),
    ("normalizador desconocido", lambda c: col(c, "documento").update(normalizer="rot13"), "normalizer"),
    ("pasos: lista vacía", lambda c: col(c, "documento").update(normalizer=[]), "normalizer"),
    ("pasos: paso desconocido", lambda c: col(c, "documento").update(normalizer=["digits", "rot13"]), "paso desconocido"),
    ("pasos: pad_left sin ancho", lambda c: col(c, "documento").update(normalizer=[{"pad_left": {}}]), "pad_left"),
    ("pasos: dos claves en un paso", lambda c: col(c, "documento").update(normalizer=[{"take_last": 3, "take_first": 2}]), "una sola clave"),
    ("pasos: replace con sintaxis de Python", lambda c: col(c, "documento").update(normalizer=[{"replace": {"pattern": "(?P<x>a)"}}]), "Python"),
    ("pasos: demasiados", lambda c: col(c, "documento").update(normalizer=["trim"] * 13), "hasta 12"),
    ("pasos: null_if sin nada", lambda c: col(c, "documento").update(normalizer=[{"null_if": {}}]), "values y/o pattern"),
]


class CheckConfigRejectsTest(unittest.TestCase):
    def test_every_hostile_or_malformed_config_is_rejected_with_a_useful_message(self):
        for name, mutate, text in CONFIG_CASES:
            with self.subTest(name):
                cfg = example_config()
                mutate(cfg)
                with self.assertRaises(P.PlanError) as cm:
                    P.check_config(cfg)
                self.assertIn(text, str(cm.exception), name)

    def test_a_non_dict_config_is_rejected(self):
        for bad in (None, [], "x", 3):
            with self.assertRaises(P.PlanError):
                P.check_config(bad)

    def test_the_example_still_passes(self):
        P.check_config(example_config())                                                     # el contrato de los casos anteriores es el de este


class ParsePlanEnvelopeTest(unittest.TestCase):
    def rejects(self, mutate, text):
        d = plan_dict()
        mutate(d)
        with self.assertRaises(P.PlanError) as cm:
            P.parse_plan(json.dumps(d))
        self.assertIn(text, str(cm.exception))

    def test_not_json_and_wrong_kind(self):
        for bad in ("", "{no json", "[]", "null"):
            with self.assertRaises(P.PlanError):
                P.parse_plan(bad)
        self.rejects(lambda d: d.update(kind="ingest"), "no soportado")
        self.rejects(lambda d: d.update(version=2), "no soportado")

    def test_run_id_cannot_be_a_relative_path(self):
        for bad in ("..", ".", "../x", "a/b", "", 7):
            with self.subTest(bad):
                self.rejects(lambda d, b=bad: d.update(run_id=b), "run_id")

    def test_bucket_map_rules(self):
        self.rejects(lambda d: d["buckets"].update(otro="b-x-dev"), "solo admite")
        self.rejects(lambda d: d["buckets"].update(analytics="MAYUS"), "bucket inválido")
        self.rejects(lambda d: d["buckets"].pop("analytics"), "analytics")
        self.rejects(lambda d: d["buckets"].update(staging=d["buckets"]["analytics"]), "mismo bucket")
        self.rejects(lambda d: d.update(logs_bucket="otro-bucket-dev"), "logs_bucket")

    def test_secret_must_be_a_name_never_key_material(self):
        self.rejects(lambda d: d["secret"].update(key="AAAA"), "secret")
        self.rejects(lambda d: d.update(secret={"name": "no-cg3/x"}), "secret")
        self.rejects(lambda d: d.update(secret="x"), "secret")

    def test_items_rules(self):
        self.rejects(lambda d: d.update(items=[]), "sin items")
        self.rejects(lambda d: d.update(items="x"), "sin items")
        self.rejects(lambda d: d["items"][0].pop("config"), "sin campo")
        self.rejects(lambda d: d.update(items=[d["items"][0], copy.deepcopy(d["items"][0])]), "duplicado")
        for bad in (0, 17, True, "4"):
            with self.subTest(threads=bad):
                self.rejects(lambda d, b=bad: d.update(threads=b), "threads")

    def test_item_fields_must_match_the_config(self):
        self.rejects(lambda d: d["items"][0].update(source_bucket="otro-bucket-dev"), "buckets del item")
        self.rejects(lambda d: d["items"][0].update(target_bucket="acme-lake-staging-dev"), "buckets del item")
        self.rejects(lambda d: d["items"][0].update(source_prefix="otra/carpeta"), "source_prefix")
        self.rejects(lambda d: d["items"][0].update(marker_key="clientes_360/periodo=2025-06-01/_OTRO"), "marker_key")
        self.rejects(lambda d: d["items"][0].update(partition_key="periodo=2099-01-01"), "partition_key")
        self.rejects(lambda d: d["items"][0].update(target_prefix="otro/destino"), "target_prefix")
        self.rejects(lambda d: d["items"][0].update(layer="landing"), "capa")
        self.rejects(lambda d: d["items"][0]["config"].update(nombre="otra_cosa"), "no corresponde")

    def test_values_that_would_build_a_path_traversal_are_rejected(self):
        for bad in ("..", "a/b", "x y", ""):
            with self.subTest(bad):
                d = plan_dict()
                d["items"][0]["values"] = {"periodo": bad}
                with self.assertRaises(P.PlanError):
                    P.parse_plan(json.dumps(d))

    def test_two_anonymizations_cannot_write_over_each_other(self):
        a, b = example_config(), example_config()
        b.update(nombre="otra")
        b["target"].update(prefix="clientes_360/sub", catalog={"table": "otra"})
        with self.assertRaises(P.PlanError) as cm:
            P.parse_plan(dumps(plan_dict(items=[item_for(a), item_for(b)])))
        self.assertIn("se solapa", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
