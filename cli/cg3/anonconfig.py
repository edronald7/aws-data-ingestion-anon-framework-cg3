"""Validación de la config de anonimización (`cg3/config/anonimizaciones/<nombre>/config.yaml`, docs/13).

JSON Schema (`schema/anon.schema.json`, única fuente) + reglas semánticas. La config nunca elige bucket: la capa de origen
(`landing` o `staging`) y el destino (`analytics`) los fija el proyecto (`cg3.buckets.Names`).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from cg3.anonsuggest import is_pii_name
from cg3.buckets import ANON_SOURCE_LAYERS, check_prefix, check_tabla
from cg3.tags import tag_issues

_SCHEMA_CANDIDATES = [
    Path(__file__).resolve().parent / "anon.schema.json",
    Path(__file__).resolve().parents[2] / "schema" / "anon.schema.json",
]

DEFAULT_MARKER = {"landing": "_CG3_SUCCESS"}      # staging NO tiene valor por defecto: el contrato con la curación se declara
SENSITIVE_CLASSES = ("pii", "sensible")
RESERVED_WORK = "_cg3_work"            # área de trabajo de analytics (docs/13 §6): ni origen ni destino pueden vivir ahí


def load_json_schema() -> dict:
    for p in _SCHEMA_CANDIDATES:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    raise FileNotFoundError("No se encontró anon.schema.json")


def _column_errors(schema: dict, idx: int, col) -> list[str]:
    """Errores de UNA columna contra la definición de su acción (el `oneOf` del schema solo diría «no es válida»)."""
    where = f"columns.{idx}" + (f" ({col.get('name')})" if isinstance(col, dict) and col.get("name") else "")
    action = col.get("action") if isinstance(col, dict) else None
    ref = f"col_{action}" if isinstance(action, str) else None
    if ref is None or ref not in schema["$defs"]:
        valid = ", ".join(k[4:] for k in schema["$defs"] if k.startswith("col_") and k != "col_name" and k != "col_type")
        return [f"{where}: acción inválida {action!r} (válidas: {valid})"]
    v = Draft202012Validator({"$ref": f"#/$defs/{ref}", "$defs": schema["$defs"]})
    return [f"{where}: " + ".".join(str(p) for p in e.absolute_path) + (": " if e.absolute_path else "") + e.message
            for e in sorted(v.iter_errors(col), key=lambda e: [str(p) for p in e.absolute_path])]


def schema_errors(cfg: dict) -> list[str]:
    schema = load_json_schema()
    validator = Draft202012Validator(schema)
    out = []
    for e in sorted(validator.iter_errors(cfg), key=lambda e: [str(p) for p in e.absolute_path]):
        path = list(e.absolute_path)
        if e.validator == "oneOf" and len(path) == 2 and path[0] == "columns" and isinstance(path[1], int):
            out += _column_errors(schema, path[1], e.instance) or [f"columns.{path[1]}: no es válida"]
            continue
        loc = ".".join(str(p) for p in path) or "(raíz)"
        out.append(f"{loc}: {e.message}")
    return out


def output_name(col: dict) -> str | None:
    """Nombre de la columna en `analytics` (None si la acción es `drop`)."""
    if col.get("action") == "drop":
        return None
    return col.get("as") or col["name"]


def _strict_pattern_errors(cfg: dict) -> list[str]:
    """`jsonschema` evalúa `pattern` con `re.search`, y `$` acepta un salto de línea final (`domain: "doc\\n"` pasaría y produciría otra subllave
    que `doc`). Se vuelve a comprobar con coincidencia completa, como hace el job."""
    schema = load_json_schema()
    defs, props = schema["$defs"], schema["properties"]

    def pat(p: str) -> re.Pattern:
        return re.compile(p.removeprefix("^").removesuffix("$"))
    checks = [("nombre", cfg.get("nombre"), props["nombre"]["pattern"]),
              ("target.catalog.table", ((cfg.get("target") or {}).get("catalog") or {}).get("table"), props["target"]["properties"]["catalog"]["properties"]["table"]["pattern"])]
    checks += [("source.partitions", p, props["source"]["properties"]["partitions"]["items"]["pattern"]) for p in (cfg.get("source") or {}).get("partitions") or []]
    for c in cfg.get("columns") or []:
        if not isinstance(c, dict):
            continue
        checks.append(("columns.name", c.get("name"), defs["col_name"]["pattern"]))
        checks.append((f"columns.{c.get('name')}.as", c.get("as"), defs["col_name"]["pattern"]))
        checks.append((f"columns.{c.get('name')}.domain", c.get("domain"), defs["col_hash"]["properties"]["domain"]["pattern"]))
    return [f"{where}: valor no válido {v!r} (no admite saltos de línea ni espacios al final)" for where, v, p in checks
            if isinstance(v, str) and not pat(p).fullmatch(v)]


def semantic_checks(cfg: dict) -> tuple[list[str], list[str]]:
    """Reglas que JSON Schema no expresa. Devuelve (errores, advertencias). Asume que el schema ya pasó."""
    errors: list[str] = []
    warns: list[str] = []
    src, tgt = cfg.get("source", {}), cfg.get("target", {})

    def prefix(value, what):
        p = check_prefix(value, what)
        if p.split("/")[0] == RESERVED_WORK:
            raise ValueError(f"{what} {value!r}: '{RESERVED_WORK}' es el área de trabajo de la anonimización")
        return p

    for what, getter in (("nombre", lambda: check_tabla(cfg.get("nombre"))),
                         ("source.prefix", lambda: prefix(src.get("prefix"), "source.prefix")),
                         ("target.prefix", lambda: prefix(tgt.get("prefix") or cfg.get("nombre"), "target.prefix"))):
        try:
            getter()
        except ValueError as e:
            errors.append(str(e))

    errors += _strict_pattern_errors(cfg)
    layer = src.get("layer")
    if layer not in ANON_SOURCE_LAYERS:
        errors.append(f"source.layer inválida {layer!r} (válidas: {', '.join(ANON_SOURCE_LAYERS)})")
    if layer == "staging" and not src.get("marker"):
        errors.append("source.marker: en staging debe declararse el marcador que escribe la curación (_SUCCESS, _CG3_SUCCESS o none)")
    if src.get("marker") == "none":
        warns.append(f"source.marker: none -> se esperan {src.get('quiet_minutes', 15)} min sin cambios; sin marcador "
                     "la partición puede leerse a medias si el productor tarda más")

    cols = [c for c in cfg.get("columns", []) if isinstance(c, dict) and "name" in c]
    names = [c["name"] for c in cols]
    for n in sorted({n for n in names if names.count(n) > 1}):
        errors.append(f"columns: la columna '{n}' está repetida")
    parts = list(src.get("partitions") or [])
    by_name = {c["name"]: c for c in cols}
    for p in parts:
        c = by_name.get(p)
        if c and c["action"] != "keep":
            errors.append(f"source.partitions: '{p}' es partición (parte de la ruta) y no admite action={c['action']}; "
                          "las particiones se conservan siempre")

    outs: dict[str, str] = {}
    for c in cols:
        out = output_name(c)
        if out is None:
            continue
        if out in outs and outs[out] != c["name"]:
            errors.append(f"columns: la salida '{out}' la producen '{outs[out]}' y '{c['name']}'")
        elif out in parts and out != c["name"]:
            errors.append(f"columns: '{c['name']}' usa as='{out}', que es una partición")
        outs[out] = c["name"]

    for c in cols:
        action, cls, name = c["action"], c.get("classification"), c["name"]
        if action == "keep" and cls in SENSITIVE_CLASSES:
            errors.append(f"columns.{name}: clasificada '{cls}' no puede quedar en keep (use hash, redact o drop)")
        elif action == "keep" and not cls and is_pii_name(name):
            warns.append(f"columns.{name}: el nombre sugiere datos personales y está en keep sin clasificación; "
                         "declare classification o cambie la acción")
        if cfg.get("privacy", {}).get("require_classification") and name not in parts:
            if not cls:
                errors.append(f"columns.{name}: privacy.require_classification exige declarar `classification` en cada columna")
            elif action == "keep" and cls not in ("publico", "interno"):
                errors.append(f"columns.{name}: con require_classification un keep solo puede ser publico o interno")
        elif action == "keep" and not cls and name not in parts:
            warns.append(f"columns.{name}: keep sin `classification`: nadie confirmó que no sea un dato personal "
                         "(use privacy.require_classification: true para exigirlo)")
        if action in ("hash", "redact", "drop") and cls == "publico":
            warns.append(f"columns.{name}: clasificada 'publico' pero se transforma ({action}); revise la clasificación")
        norm = c.get("normalizer")
        if action == "hash" and isinstance(norm, dict) and norm.get("type") == "regex":
            # Se ejecuta con regexp_replace de Spark (sintaxis de Java): Python solo sirve para detectar errores groseros.
            try:
                re.compile(norm["pattern"])
            except re.error as e:
                errors.append(f"columns.{name}.normalizer.pattern: expresión inválida ({e})")
            if "(?P" in norm["pattern"]:
                errors.append(f"columns.{name}.normalizer.pattern: '(?P<…>' es sintaxis de Python; Spark usa la de Java ('(?<nombre>…)')")
            warns.append(f"columns.{name}.normalizer: la expresión regular se evalúa con la sintaxis de Java (Spark), no la de Python; "
                         "pruébela con `cg3 anon preview`")
        if action == "hash" and isinstance(norm, dict) and norm.get("type") == "phone":
            if norm.get("national_length") and not norm.get("default_country_code"):
                errors.append(f"columns.{name}.normalizer: national_length requiere default_country_code")
        if action == "hash" and isinstance(norm, list):
            from cg3.anonlib import core
            ref = core()[0]
            try:
                ref.parse_steps(norm)
            except ValueError as e:
                errors.append(f"columns.{name}.{e}")
            if ref.has_regex(norm):
                warns.append(f"columns.{name}.normalizer: `replace`/`null_if.pattern` se evalúan con la sintaxis de Java (Spark), no la de Python; "
                             "pruébelos con `cg3 anon preview`")
        if action == "hash" and (norm in (None, "none")):
            warns.append(f"columns.{name}: hash sin normalizador; valores con distinto formato (mayúsculas, espacios, guiones) "
                         "producirán tokens distintos y se perderá el join")

    for p in parts:
        if is_pii_name(p):
            warns.append(f"source.partitions: '{p}' parece un dato personal y los valores de una partición viajan EN CLARO en la ruta, el "
                         "estado, los eventos y las alertas: no particione por datos personales")
    if not any(c["action"] != "keep" for c in cols):
        warns.append("columns: ninguna columna se transforma (todo es keep): esta anonimización solo copia datos")

    errs, ws = tag_issues(cfg.get("tags") or {})
    errors += errs
    warns += ws
    from cg3 import anontemplates                                  # import tardío: anontemplates importa este módulo
    errs, ws = anontemplates.refs_errors(cfg)
    errors += errs
    warns += ws
    return errors, warns


def validate(cfg: dict) -> tuple[list[str], list[str]]:
    """(errores, advertencias): el schema primero; si falla no se evalúan las reglas semánticas."""
    errs = schema_errors(cfg)
    if errs:
        return errs, []
    return semantic_checks(cfg)
