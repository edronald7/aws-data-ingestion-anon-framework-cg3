"""Plantillas de normalización (docs/13 §4): catálogo en `schema/anon.schema.json` (`x-normalizer-templates`), que edita solo el
administrador o arquitecto de datos.

La config del usuario escribe `normalizer: {template: dni_pe, version: 1}`. Al DESPLEGAR se expande a
`{template, version, steps: [...]}` (copia fija de los pasos de esa versión): el job, el Planner y el trigger no leen el catálogo y una
versión nueva nunca cambia los tokens de lo ya desplegado. Una versión publicada no se modifica; un cambio de regla es una versión nueva.
"""
from __future__ import annotations

import copy

import yaml

from cg3.anonconfig import load_json_schema

CATALOG_KEY = "x-normalizer-templates"


def catalog() -> dict:
    """{alias: {pais, tipo, descripcion, current, versions: {"1": {steps, examples}}}} (sin el comentario del archivo)."""
    return {k: v for k, v in load_json_schema().get(CATALOG_KEY, {}).items() if not k.startswith("$")}


def is_template(spec) -> bool:
    return isinstance(spec, dict) and "template" in spec


def lookup(alias: str, version) -> tuple[dict | None, str | None]:
    """(entrada de la versión, error). El error nombra los alias o las versiones válidas."""
    cat = catalog()
    t = cat.get(alias)
    if t is None:
        return None, f"plantilla desconocida {alias!r} (hay: {', '.join(sorted(cat))})"
    v = t["versions"].get(str(version))
    if v is None:
        return None, f"la plantilla {alias!r} no tiene la versión {version!r} (hay: {', '.join(sorted(t['versions'], key=int))}; vigente: {t['current']})"
    return v, None


def refs_errors(cfg: dict) -> tuple[list[str], list[str]]:
    """(errores, avisos) de las referencias a plantillas de una config: alias y versión existentes, pasos guardados idénticos a los del
    catálogo (si no, alguien los alteró a mano) y aviso si hay una versión más nueva."""
    errs: list[str] = []
    warns: list[str] = []
    for c in cfg.get("columns", []):
        n = c.get("normalizer")
        if c.get("action") != "hash" or not is_template(n):
            continue
        where = f"columns.{c.get('name')}.normalizer"
        entry, err = lookup(n["template"], n["version"])
        if err:
            errs.append(f"{where}: {err}")
            continue
        if "steps" in n and n["steps"] != entry["steps"]:
            errs.append(f"{where}: los pasos guardados no coinciden con {n['template']} v{n['version']} del catálogo; "
                        "no se editan a mano (quite `steps` y vuelva a desplegar, o use un normalizador por pasos propio)")
        cur = catalog()[n["template"]]["current"]
        if cur > n["version"]:
            warns.append(f"{where}: {n['template']} v{n['version']} no es la vigente (v{cur}). Pasar a la nueva cambia los tokens de la columna y obliga a reprocesar")
    return errs, warns


def expand(cfg: dict, only_missing: bool = False) -> dict:
    """Copia de la config con cada `{template, version}` expandido a `{template, version, steps}`. Lanza ValueError si no existe.
    `only_missing`: deja como están las plantillas que ya traen `steps` (config ya expandida, p. ej. dentro del proceso de la vista previa)."""
    out = copy.deepcopy(cfg)
    for c in out.get("columns", []):
        n = c.get("normalizer")
        if c.get("action") == "hash" and is_template(n) and not (only_missing and "steps" in n):
            entry, err = lookup(n.get("template"), n.get("version"))
            if err:
                raise ValueError(f"columns.{c.get('name')}.normalizer: {err}")
            c["normalizer"] = {"template": n["template"], "version": n["version"], "steps": copy.deepcopy(entry["steps"])}
    return out


def resolve_spec(spec):
    """Un normalizador suelto: si es `{template, version}` devuelve sus pasos; cualquier otro lo devuelve igual."""
    if not is_template(spec):
        return spec
    entry, err = lookup(spec.get("template"), spec.get("version"))
    if err:
        raise ValueError(err)
    return copy.deepcopy(entry["steps"])


def uses_templates(cfg: dict) -> bool:
    return any(c.get("action") == "hash" and is_template(c.get("normalizer")) for c in cfg.get("columns", []))


def expand_text(text: str) -> str:
    """Texto YAML con las plantillas expandidas, para subirlo a S3. Sin plantillas devuelve el texto TAL CUAL (con sus comentarios);
    con plantillas se reescribe (los `${…}` siguen siendo texto y se resuelven al leer, como siempre)."""
    raw = yaml.safe_load(text)
    if not isinstance(raw, dict) or not uses_templates(raw):
        return text
    return yaml.safe_dump(expand(raw), sort_keys=False, allow_unicode=True, width=1000)


def listing() -> list[dict]:
    """Para la UI: una fila por alias, con la versión vigente y TODAS las versiones (pasos y ejemplos) para mostrar la que usa cada columna."""
    out = []
    for alias, t in sorted(catalog().items()):
        out.append({"alias": alias, "pais": t.get("pais", ""), "tipo": t.get("tipo", ""), "descripcion": t.get("descripcion", ""),
                    "vigente": t["current"],
                    "versiones": {v: {"steps": e["steps"], "ejemplos": e.get("examples", [])} for v, e in t["versions"].items()}})
    return out


def catalog_problems() -> list[str]:
    """Defectos del catálogo (los verifica una prueba): pasos válidos, `current` existente, ejemplos que dan lo escrito."""
    from cg3.anonlib import core
    ref = core()[0]
    out = []
    for alias, t in catalog().items():
        if str(t.get("current")) not in t.get("versions", {}):
            out.append(f"{alias}: `current` {t.get('current')!r} no existe en versions")
        for ver, entry in t.get("versions", {}).items():
            try:
                ref.parse_steps(entry["steps"])
            except ValueError as e:
                out.append(f"{alias} v{ver}: {e}")
                continue
            if not entry.get("examples"):
                out.append(f"{alias} v{ver}: sin ejemplos")
            for i, o in entry.get("examples", []):
                got = ref.normalize(i, entry["steps"])
                if got != o:
                    out.append(f"{alias} v{ver}: {i!r} dio {got!r}, el ejemplo dice {o!r}")
    return out
