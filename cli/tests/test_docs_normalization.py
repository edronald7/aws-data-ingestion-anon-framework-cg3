"""docs/17 (normalización y plantillas): cada ejemplo del documento (valor original → normalizado → token) se recalcula con el código real, así que
el documento no puede mentir. También se comprueba que los enlaces internos resuelvan y que cada normalizador y cada paso estén documentados.

Marcadores `<!-- cg3-… {json} -->` en el Markdown indican qué verifica cada tabla o bloque. El documento lo genera `docs/tools/generar_17_normalizacion.py`:
para cambiarlo, edite el script y regenere."""
import copy
import hashlib
import json
import re
import unittest
from pathlib import Path

import yaml

from cg3 import anonconfig as ac
from cg3.anonlib import core

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "17-normalizacion-y-plantillas.md"
EXAMPLE = ROOT / "examples" / "clientes_360.anon.yaml"
REF, KEYS, _ = core()
DEMO = KEYS.MasterKeys({1: hashlib.sha256(b"cg3-docs-demo").digest()})
TEXT = DOC.read_text(encoding="utf-8")
LINES = TEXT.splitlines()
MARK = re.compile(r"^<!-- (cg3-[a-z-]+)(?: (.*))? -->$")


def markers(name):
    """[(json del marcador, índice de línea)] de los marcadores `name`."""
    out = []
    for i, ln in enumerate(LINES):
        m = MARK.match(ln)
        if m and m.group(1) == name:
            out.append((json.loads(m.group(2)) if m.group(2) else None, i))
    return out


def table_after(i):
    """Filas (listas de celdas) de la tabla que sigue a la línea `i`, sin encabezado ni separador."""
    j = i + 1
    while not LINES[j].startswith("|"):
        j += 1
    rows = []
    j += 2
    while j < len(LINES) and LINES[j].startswith("|"):
        rows.append([c.strip() for c in LINES[j].strip().strip("|").split(" | ")])
        j += 1
    return rows


def val(cell):
    """Celda `"texto"` / `null` / nulo → valor Python (`nulo` y `null` → None)."""
    c = cell.strip().strip("*")
    if c in ("nulo", "`null`"):
        return None
    assert c.startswith("`") and c.endswith("`"), cell
    return json.loads(c[1:-1])


def token(value, spec, dominio):
    return REF.token(DEMO.subkey(1, dominio, table="clientes", isolation="project"), value, spec)


def short(t):
    return "nulo (no se hashea)" if t is None else "`" + t[:12] + "…`"


class ExamplesTest(unittest.TestCase):
    def test_every_example_table_matches_the_code(self):
        found = markers("cg3-ejemplo")
        self.assertGreaterEqual(len(found), 60)                                    # el documento tiene decenas de tablas: que no desaparezcan
        for meta, i in found:
            for row in table_after(i):
                v, n = val(row[0]), val(row[1])
                self.assertEqual(REF.normalize(v, meta["spec"]), n, f"línea {i + 1}: {row[0]} con {meta['spec']}")
                self.assertEqual(row[2], short(token(v, meta["spec"], meta["dominio"])), f"línea {i + 1}: token de {row[0]}")

    def test_catalog_reference_tables_match_the_code_and_the_catalog_when_present(self):
        cat = {k: v for k, v in ac.load_json_schema().get("x-normalizer-templates", {}).items() if not k.startswith("$")}
        found = markers("cg3-plantilla")
        self.assertGreaterEqual(len(found), 1)
        for meta, i in found:
            for row in table_after(i):
                v = val(row[0])
                self.assertEqual(REF.normalize(v, meta["steps"]), val(row[1]), f"{meta['alias']}: {row[0]}")
                self.assertEqual(row[2], short(token(v, meta["steps"], meta["dominio"])), f"{meta['alias']}: token")
            if meta["alias"] in cat:                                               # cada equipo puede recortar el catálogo: solo se compara lo que exista
                self.assertEqual(cat[meta["alias"]]["versions"]["1"]["steps"], meta["steps"],
                                 f"{meta['alias']}: el documento se desfasó del catálogo; regenere la sección 12")

    def test_didactic_template_examples_hold(self):
        found = markers("cg3-plantilla-ejemplo")
        self.assertGreaterEqual(len(found), 3)
        for meta, _ in found:
            REF.parse_steps(meta["steps"])
            for entrada, salida in meta["examples"]:
                self.assertEqual(REF.normalize(entrada, meta["steps"]), salida, f"{meta['alias']}: {entrada!r}")


class OrderTest(unittest.TestCase):
    def test_pairwise_order_table_is_complete_and_correct(self):
        (pasos, i), = markers("cg3-orden-pasos")
        (corpus, _), = markers("cg3-orden-corpus")
        rows = table_after(i + 1)
        self.assertEqual(len(rows), len(pasos) * (len(pasos) - 1) // 2)             # todas las parejas
        seen = set()
        for a, b, imp, ent, ab, ba in rows:
            a, b = a.strip("`"), b.strip("`")
            seen.add((a, b))
            sa, sb = pasos[a], pasos[b]
            diffs = [v for v in corpus if REF.normalize(v, [sa, sb]) != REF.normalize(v, [sb, sa])]
            if imp == "no":
                self.assertEqual(diffs, [], f"{a}+{b}: el documento dice que no importa")
            else:
                self.assertEqual(imp, "**Sí**")
                self.assertEqual(diffs[0], val(ent), f"{a}+{b}: entrada")
                self.assertEqual(REF.normalize(val(ent), [sa, sb]), val(ab), f"{a}->{b}")
                self.assertEqual(REF.normalize(val(ent), [sb, sa]), val(ba), f"{b}->{a}")
        self.assertEqual(len(seen), len(rows))

    def test_the_five_order_cases(self):
        found = markers("cg3-orden-caso")
        self.assertEqual(len(found), 5)
        for meta, i in found:
            a, b = meta["a"], meta["b"]
            for row in table_after(i):
                v = val(row[0])
                self.assertEqual(REF.normalize(v, [a, b]), val(row[1]), row[0])
                self.assertEqual(REF.normalize(v, [b, a]), val(row[2]), row[0])
            self.assertTrue(any(val(r[1]) != val(r[2]) for r in table_after(i)), "un caso de orden debe mostrar una diferencia")

    def test_migration_table_between_versions(self):
        (meta, i), = markers("cg3-migracion")
        rows = table_after(i)
        self.assertGreaterEqual(len(rows), 5)
        for row in rows:
            v = val(row[0])
            a, b = REF.normalize(v, meta["v1"]), REF.normalize(v, meta["v2"])
            self.assertEqual((val(row[1]), val(row[2])), (a, b), row[0])
            cambia = token(v, meta["v1"], "persona_id") != token(v, meta["v2"], "persona_id")
            self.assertEqual(row[3], "**sí**" if cambia else "no", row[0])
        self.assertTrue(any(r[3] == "**sí**" for r in rows) and any(r[3] == "no" for r in rows))


class ErrorsTest(unittest.TestCase):
    def test_validation_messages_are_the_real_ones(self):
        (_, i), = markers("cg3-errores")
        rows = table_after(i)
        self.assertGreaterEqual(len(rows), 15)
        checked = 0
        for spec_cell, msg, _ in rows:
            if "…" in spec_cell or "<" in spec_cell:                                # filas con el normalizador abreviado en el documento
                continue
            spec = json.loads(spec_cell.strip("`"))
            with self.assertRaises(ValueError) as cm:
                REF.parse_steps(spec)
            self.assertEqual(str(cm.exception), msg, spec_cell)
            checked += 1
        self.assertGreaterEqual(checked, 15)
        with self.assertRaises(ValueError) as cm:
            REF.parse_steps(["trim"] * 13)
        self.assertIn("12 pasos", str(cm.exception))


class TemplateErrorsTest(unittest.TestCase):
    def test_template_error_messages_are_the_real_ones(self):
        cat = ac.load_json_schema().get("x-normalizer-templates", {})
        (_, i), = markers("cg3-errores-plantilla")
        n = 0
        for esc, msg, _ in table_after(i):
            if not esc.startswith("`{"):
                continue
            spec = json.loads(esc.strip("`"))
            if spec.get("template") == "dni_pe" and "dni_pe" not in cat:
                continue                                                           # catálogo recortado por el equipo
            cfg = copy.deepcopy(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))
            cfg["columns"][0]["normalizer"] = spec
            errs, _ = ac.validate(cfg)
            want = msg.strip("`")
            want = want[:-1] if want.endswith("…") else want
            self.assertIn(want, errs[0], esc)
            n += 1
        self.assertEqual(n, 5)


class ConfigSnippetsTest(unittest.TestCase):
    def test_every_column_snippet_validates_in_a_config(self):
        cat = {k for k in ac.load_json_schema().get("x-normalizer-templates", {}) if not k.startswith("$")}
        snippets = markers("cg3-columna")
        self.assertGreaterEqual(len(snippets), 40)
        for _, i in snippets:
            j = i + 2
            block = []
            while not LINES[j].startswith("```"):
                block.append(LINES[j])
                j += 1
            col = yaml.safe_load("\n".join(block))[0]
            n = col["normalizer"]
            if isinstance(n, dict) and "template" in n and n["template"] not in cat:
                continue                                                           # catálogo recortado por el equipo
            cfg = copy.deepcopy(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))
            cfg["columns"] = [col] + [c for c in cfg["columns"] if c["name"] != col["name"]]
            errs, _ = ac.validate(cfg)
            self.assertEqual(errs, [], f"línea {i + 1}: {col}")


class StructureTest(unittest.TestCase):
    def test_internal_links_resolve_to_headings(self):
        def slug(h):
            h = re.sub(r"[`*]", "", h.strip().lower())
            h = re.sub(r"[^\w\s-]", "", h, flags=re.UNICODE)
            return re.sub(r"\s", "-", h)
        anchors = {slug(m.group(2)) for ln in LINES if (m := re.match(r"^(#{1,6}) (.+)$", ln))}
        links = re.findall(r"\]\(#([^)]+)\)", TEXT)
        self.assertGreaterEqual(len(links), 20)
        for a in links:
            self.assertIn(a, anchors, f"enlace roto: #{a}")

    def test_every_normalizer_and_step_is_documented(self):
        heads = [ln for ln in LINES if ln.startswith("### 3.") or ln.startswith("### 4.")]
        for name in list(REF.SIMPLE) + list(REF.TYPED) + list(REF.PLAIN_STEPS) + list(REF.ARG_STEPS):
            self.assertTrue(any(name in h for h in heads), f"«{name}» no tiene su sección en docs/17 (3.x o 4.x)")

    def test_diagrams_are_mermaid_and_no_ascii_art(self):
        blocks = re.findall(r"```mermaid\n(.*?)```", TEXT, flags=re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for b in blocks:
            self.assertTrue(b.split("\n", 1)[0].split()[0] in ("flowchart", "sequenceDiagram"), b[:30])
        self.assertNotRegex(TEXT, r"[┌┐└┘├┤─│]")

    def test_the_demo_key_is_documented_as_not_real(self):
        self.assertIn("cg3-docs-demo", TEXT)
        self.assertIn("no es una llave real", TEXT)


if __name__ == "__main__":
    unittest.main()
