"""Carga y validación de config.yaml (JSON Schema + reglas semánticas)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from cg3.buckets import check_prefix, check_tabla, substitute_vars
from cg3.layout import layout_groups
from cg3.tags import tag_issues

_SCHEMA_CANDIDATES = [
    Path(__file__).resolve().parent / "ingesta.schema.json",
    Path(__file__).resolve().parents[2] / "schema" / "ingesta.schema.json",
]


def load_json_schema() -> dict:
    for p in _SCHEMA_CANDIDATES:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    raise FileNotFoundError("No se encontró ingesta.schema.json")


def load_config(path: str | Path, env: str | None = None, project: str | None = None) -> dict[str, Any]:
    """Carga el YAML sustituyendo ${env} y ${project} (sin valor usa ENV / PROJECT: el literal rompería el YAML)."""
    raw = Path(path).read_text(encoding="utf-8")
    cfg = yaml.safe_load(substitute_vars(raw, project, env))
    if not isinstance(cfg, dict):
        raise ValueError(f"{path}: el YAML debe ser un objeto")
    return cfg


def schema_errors(cfg: dict) -> list[str]:
    validator = Draft202012Validator(load_json_schema())
    out = []
    for e in sorted(validator.iter_errors(cfg), key=lambda e: list(e.absolute_path)):
        loc = ".".join(str(p) for p in e.absolute_path) or "(raíz)"
        out.append(f"{loc}: {e.message}")
    return out


def semantic_checks(cfg: dict) -> tuple[list[str], list[str]]:
    """Reglas que JSON Schema no expresa. Devuelve (errores, advertencias)."""
    errors: list[str] = []
    warns: list[str] = []

    for what, getter in (("tabla", lambda: check_tabla(cfg.get("tabla"))),
                         ("source.prefix", lambda: check_prefix(cfg.get("source", {}).get("prefix"), "source.prefix", reserve=False)),
                         ("target.prefix", lambda: check_prefix(cfg.get("target", {}).get("prefix"), "target.prefix"))):
        try:
            getter()
        except ValueError as e:
            errors.append(str(e))

    names = [c["name"] for c in cfg.get("schema", []) if isinstance(c, dict) and "name" in c]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        errors.append(f"schema: columnas duplicadas: {sorted(dup)}")

    t_err, t_warn = tag_issues(cfg.get("tags", {}))
    errors += t_err
    warns += t_warn

    comp = cfg.get("compute", {})
    if comp.get("min_workers") and comp.get("max_workers") and comp["min_workers"] > comp["max_workers"]:
        errors.append("compute: min_workers no puede ser mayor que max_workers")

    groups = set(layout_groups(cfg.get("source", {}).get("layout", "")))
    for p in cfg.get("partitions", []):
        n = p.get("name")
        if p.get("from") == "path" and groups and n not in groups and not {"YYYY", "MM", "DD"} <= groups:
            errors.append(f"partitions.{n}: no existe en source.layout (variables: {sorted(groups)})")
        if p.get("from") == "column" and n not in names:
            errors.append(f"partitions.{n}: from=column pero no está en schema")
        if p.get("from") == "filename" and not p.get("pattern"):
            errors.append(f"partitions.{n}: from=filename requiere 'pattern'")
        if p.get("pattern"):
            try:
                re.compile(p["pattern"])
            except re.error as e:
                errors.append(f"partitions.{n}: pattern inválido: {e}")

    for i, r in enumerate(cfg.get("quality", {}).get("rules", [])):
        col = r.get("column")
        if col and col not in names:
            errors.append(f"quality.rules[{i}]: columna '{col}' no está en schema")
        t = r["type"]
        if t in ("null_pct", "range", "unique", "freshness") and not col:
            errors.append(f"quality.rules[{i}]: la regla {t} requiere 'column'")
        if t == "row_count" and "min" not in r and "max" not in r:
            errors.append(f"quality.rules[{i}]: row_count requiere min y/o max")
        if t == "row_count_delta" and "max_pct" not in r:
            errors.append(f"quality.rules[{i}]: row_count_delta requiere max_pct")

    fmts = cfg.get("source", {}).get("formats", [])
    if "csv" in fmts and "format" not in cfg:
        warns.append("format: no definido; se usarán valores por defecto (',' UTF-8, con cabecera)")
    if not cfg.get("source", {}).get("ready_marker") and cfg.get("source", {}).get("quiet_minutes", 15) == 0:
        warns.append("source: sin ready_marker y quiet_minutes=0 -> riesgo de ingestar particiones incompletas")
    return errors, warns
