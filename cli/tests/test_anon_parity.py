"""Paridad entre el CLI (`cg3.buckets`, `cg3.anonconfig`, schema) y el núcleo de la anonimización (`anon/cg3anon`), que el job y la
Lambda ejecutan SIN importar `cg3`. Si estas reglas divergen, el CLI aceptaría configs que el job rechaza (o al revés)."""
import copy
import json
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "anon"))
sys.path.insert(0, str(ROOT / "planner"))

from cg3 import anonconfig as ac                              # noqa: E402
from cg3.buckets import check_prefix, check_tabla, prefixes_overlap  # noqa: E402
from cg3anon import plan as P                                 # noqa: E402
from cg3anon import ref                                       # noqa: E402
from cg3planner.discovery import partition_key_from_folder    # noqa: E402

EXAMPLE = ROOT / "examples" / "clientes_360.anon.yaml"
SCHEMA = json.loads((ROOT / "schema" / "anon.schema.json").read_text(encoding="utf-8"))


def example() -> dict:
    return copy.deepcopy(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))


class RulesAgreeTest(unittest.TestCase):
    def test_prefix_and_name_validators(self):
        for p in ["a", "a/b", "/a/", "ventas_diarias", "a=1/b-2", "", "/", "..", "a/..", "a//b", ".", "cg3", "cg3/x", "a b", "a\\b",
                  "ñ", "a/./b", "-a", "x" * 300, None, 5]:
            for reserve in (True, False):
                def run(fn):
                    try:
                        return fn(p, "x", reserve)
                    except ValueError as e:                   # PlanError y el error del CLI son ValueError
                        return type(e).__name__ and "error"
                self.assertEqual(run(check_prefix), run(P.check_prefix), (p, reserve))
        for t in ["ventas", "a", "A", "ñ", "a" * 63, "a" * 64, "x-y", "x_y", "", None, 3, "1abc"]:
            def run_t(fn):
                try:
                    return fn(t)
                except ValueError:
                    return "error"
            self.assertEqual(run_t(check_tabla), run_t(P.check_tabla), t)
        for a, b in [("a", "a"), ("a", "a/b"), ("a/b", "a"), ("a", "ab"), ("a/b", "a/c"), ("/a/", "a")]:
            self.assertEqual(prefixes_overlap(a, b), P.prefixes_overlap(a, b), (a, b))

    def test_partition_key_matches_the_planner(self):
        for f in ["periodo=2025-06-01", "a=1/b=2/", "", "/", "a b/c", "ñ=1", "x" * 50]:
            self.assertEqual(P.partition_key_from_folder(f), partition_key_from_folder(f), f)


class VocabularyTest(unittest.TestCase):
    """Las listas cerradas (acciones, capas, marcadores, clases, normalizadores) salen del schema: no pueden divergir."""

    def test_closed_sets_match_the_schema(self):
        props = SCHEMA["properties"]
        self.assertEqual(tuple(props["source"]["properties"]["layer"]["enum"]), P.LAYERS)
        self.assertEqual(tuple(props["source"]["properties"]["marker"]["enum"]), P.MARKERS)
        self.assertEqual(tuple(SCHEMA["$defs"]["classification"]["enum"]), P.CLASSES)
        actions = {SCHEMA["$defs"][k]["properties"]["action"]["const"] for k in ("col_keep", "col_drop", "col_redact", "col_hash")}
        self.assertEqual(actions, set(P.ACTIONS))
        norm = SCHEMA["$defs"]["normalizer"]["oneOf"]
        simple = tuple(norm[0]["enum"])
        typed = {n["properties"]["type"]["const"] for n in norm[1:] if n.get("type") == "object" and "type" in n["properties"]}
        tpl = next(n for n in norm if n.get("type") == "object" and "template" in n["properties"])                  # plantilla (expandida por deploy)
        self.assertEqual(set(tpl["properties"]), {"template", "version", "steps"})
        self.assertEqual(tpl["properties"]["steps"]["maxItems"], ref.MAX_STEPS)
        self.assertEqual(simple, ref.SIMPLE)
        self.assertEqual(typed, set(ref.TYPED))
        steps = SCHEMA["$defs"]["norm_step"]["oneOf"]                                             # normalizador por pasos
        self.assertEqual(tuple(steps[0]["enum"]), ref.PLAIN_STEPS)
        self.assertEqual({next(iter(o["properties"])) for o in steps[1:]}, set(ref.ARG_STEPS))
        self.assertEqual(norm[-1]["maxItems"], ref.MAX_STEPS)
        self.assertEqual(tuple(props["privacy"]["properties"]["on_unlisted_column"]["enum"]), ("drop", "fail"))
        import re
        schema_re = re.compile(SCHEMA["$defs"]["col_type"]["pattern"])
        for t in ("string", "int", "bigint", "double", "float", "smallint", "tinyint", "boolean", "date", "timestamp", "decimal(10,2)",
                  "varchar", "INT", "decimal", "decimal(10)", "decimal(100,2)", ""):
            self.assertEqual(bool(schema_re.fullmatch(t)), bool(P._TYPE_RE.fullmatch(t)), t)

    def test_cli_layers_match(self):
        from cg3.buckets import ANON_SOURCE_LAYERS
        self.assertEqual(ANON_SOURCE_LAYERS, P.LAYERS)
        self.assertEqual(ac.DEFAULT_MARKER, P.DEFAULT_MARKER)


class ConfigVerdictsAgreeTest(unittest.TestCase):
    """Para cada mutación, el CLI (`validate`) y el job (`check_config`) emiten el mismo veredicto aceptar/rechazar."""

    MUTATIONS = {
        "ejemplo": lambda c: None,
        "prefijo origen con ..": lambda c: c["source"].update(prefix="../x"),
        "prefijo origen cg3/": lambda c: c["source"].update(prefix="cg3/code"),
        "prefijo destino cg3/": lambda c: c["target"].update(prefix="cg3/estado"),
        "prefijo destino ok": lambda c: c["target"].update(prefix="gold/clientes"),
        "capa inválida": lambda c: c["source"].update(layer="analytics"),
        "staging sin marcador": lambda c: c["source"].pop("marker"),
        "landing sin marcador": lambda c: (c["source"].update(layer="landing"), c["source"].pop("marker")),
        "marker none": lambda c: c["source"].update(marker="none"),
        "marker raro": lambda c: c["source"].update(marker="x"),
        "key_version 0": lambda c: c["privacy"].update(key_version=0),
        "key_version texto": lambda c: c["privacy"].update(key_version="latest"),
        "sin key_version": lambda c: c["privacy"].pop("key_version"),
        "on_unlisted raro": lambda c: c["privacy"].update(on_unlisted_column="keep"),
        "nombre inválido": lambda c: c.update(nombre="Mal Nombre"),
        "tabla catálogo inválida": lambda c: c["target"]["catalog"].update(table="Mal"),
        "columna repetida": lambda c: c["columns"].append({"name": "monto_total", "action": "keep"}),
        "salida repetida": lambda c: c["columns"][0].update(**{"as": "email"}),
        "partición transformada": lambda c: c["columns"].append({"name": "periodo", "action": "drop"}),
        "partición keep": lambda c: c["columns"].__setitem__(6, {"name": "periodo", "action": "keep"}),
        "columna auxiliar _cg3_": lambda c: c["columns"].append({"name": "_cg3_o0", "action": "keep", "classification": "interno"}),
        "alias auxiliar _cg3_": lambda c: c["columns"][0].update(**{"as": "_cg3_t0"}),
        "columna que empieza distinto": lambda c: c["columns"].append({"name": "_cg4_ok", "action": "keep", "classification": "interno"}),
        "destino _cg3_work": lambda c: c["target"].update(prefix="_cg3_work/x"),
        "origen _cg3_work": lambda c: c["source"].update(prefix="_cg3_work"),
        "destino parecido a _cg3_work": lambda c: c["target"].update(prefix="_cg3_work2"),
        "require_classification ok": lambda c: c["privacy"].update(require_classification=True),
        "require_classification sin clasificar": lambda c: (c["privacy"].update(require_classification=True),
                                                            c["columns"].append({"name": "otra", "action": "keep"})),
        "require_classification keep pii-like": lambda c: (c["privacy"].update(require_classification=True),
                                                           c["columns"].append({"name": "otra", "action": "keep", "classification": "pii"})),
        "require_classification no bool": lambda c: c["privacy"].update(require_classification="si"),
        "compute ok": lambda c: c.update(compute={"worker_type": "G.2X", "max_workers": 10, "timeout_min": 30}),
        "compute worker raro": lambda c: c.update(compute={"worker_type": "G.9X"}),
        "compute demasiados workers": lambda c: c.update(compute={"max_workers": 1000}),
        "compute timeout 0": lambda c: c.update(compute={"timeout_min": 0}),
        "compute campo extra": lambda c: c.update(compute={"foo": 1}),
        "compute no objeto": lambda c: c.update(compute="grande"),
        "tipo raro": lambda c: c["columns"][0].update(type="varchar"),
        "tipo decimal": lambda c: c["columns"][0].update(type="decimal(10,2)"),
        "tipo decimal mal": lambda c: c["columns"][0].update(type="decimal(10)"),
        "pii en keep": lambda c: c["columns"].append({"name": "x", "action": "keep", "classification": "pii"}),
        "hash sin domain": lambda c: c["columns"][0].pop("domain"),
        "domain inválido": lambda c: c["columns"][0].update(domain="A b"),
        "isolation raro": lambda c: c["columns"][0].update(isolation="otra"),
        "redact sin value": lambda c: c["columns"][3].pop("value"),
        "acción rara": lambda c: c["columns"][0].update(action="encrypt"),
        "normalizador raro": lambda c: c["columns"][0].update(normalizer="otro"),
        "pasos ok": lambda c: c["columns"][0].update(normalizer=["digits", "strip_leading_zeros", {"pad_left": {"width": 8}}, {"null_if": ["0", "00000000"]}]),
        "pasos con replace y take": lambda c: c["columns"][0].update(normalizer=["trim", "strip_accents", {"replace": {"pattern": "[^A-Z]", "with": ""}}, {"take_last": 9}]),
        "pasos vacíos": lambda c: c["columns"][0].update(normalizer=[]),
        "paso desconocido": lambda c: c["columns"][0].update(normalizer=["digits", "rot13"]),
        "paso con argumentos escrito sin ellos": lambda c: c["columns"][0].update(normalizer=["pad_left"]),
        "paso con dos claves": lambda c: c["columns"][0].update(normalizer=[{"pad_left": {"width": 8}, "take_last": 3}]),
        "pad_left ancho cero": lambda c: c["columns"][0].update(normalizer=[{"pad_left": {"width": 0}}]),
        "pad_left carácter largo": lambda c: c["columns"][0].update(normalizer=[{"pad_left": {"width": 8, "char": "00"}}]),
        "take_last booleano": lambda c: c["columns"][0].update(normalizer=[{"take_last": True}]),
        "replace de Python": lambda c: c["columns"][0].update(normalizer=[{"replace": {"pattern": "(?P<x>a)"}}]),
        "replace inválida": lambda c: c["columns"][0].update(normalizer=[{"replace": {"pattern": "("}}]),
        "null_if sin nada": lambda c: c["columns"][0].update(normalizer=[{"null_if": {}}]),
        "null_if con valor vacío": lambda c: c["columns"][0].update(normalizer=[{"null_if": [""]}]),
        "demasiados pasos": lambda c: c["columns"][0].update(normalizer=["trim"] * 13),
        "regex inválida": lambda c: c["columns"][0].update(normalizer={"type": "regex", "pattern": "("}),
        "regex de Python": lambda c: c["columns"][0].update(normalizer={"type": "regex", "pattern": "(?P<x>a)"}),
        "regex ok": lambda c: c["columns"][0].update(normalizer={"type": "regex", "pattern": "[^0-9]"}),
        "phone sin país": lambda c: c["columns"][2].update(normalizer={"type": "phone", "national_length": 9}),
        "phone país mal": lambda c: c["columns"][2].update(normalizer={"type": "phone", "default_country_code": "+51"}),
        "partición repetida": lambda c: c["source"].update(partitions=["periodo", "periodo"]),
        "classification rara": lambda c: c["columns"][5].update(classification="secreto"),
        "sin columnas": lambda c: c.update(columns=[]),
    }

    def test_same_verdict(self):
        for name, mutate in self.MUTATIONS.items():
            cfg = example()
            mutate(cfg)
            cli_rejects = bool(ac.validate(cfg)[0])
            try:
                P.check_config(cfg)
                job_rejects = False
            except P.PlanError:
                job_rejects = True
            self.assertEqual(cli_rejects, job_rejects, f"{name}: CLI rechaza={cli_rejects}, job rechaza={job_rejects}")

    def test_the_corpus_has_both_verdicts(self):
        """Guarda de la guarda: si todo se aceptara (o rechazara) la prueba no demostraría nada."""
        verdicts = set()
        for mutate in self.MUTATIONS.values():
            cfg = example()
            mutate(cfg)
            verdicts.add(bool(ac.validate(cfg)[0]))
        self.assertEqual(verdicts, {True, False})


if __name__ == "__main__":
    unittest.main()
