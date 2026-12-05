"""Validación de las configs que lee el Planner (el JSON Schema no viaja en el zip).

El Planner y el job confían en estas configs para decidir QUÉ se borra y dónde se escribe. Quien puede escribir en
`cg3/config/ingestas/` no debe poder, con una config, tocar datos de otras tablas ni salir del bucket/prefijo de landing.
"""
from __future__ import annotations

from cg3.buckets import check_prefix, check_tabla, prefixes_overlap
from cg3.tags import PLACEHOLDER, REQUIRED_TAGS


def check_config(cfg, folder_tabla: str, buckets: dict[str, str]) -> list[str]:
    """Errores de una config. `folder_tabla` es el nombre de la carpeta de la que se leyó (identidad canónica)."""
    errs: list[str] = []
    if not isinstance(cfg, dict):
        return ["la config debe ser un objeto YAML"]
    for k in ("tabla", "source", "schema", "target", "tags"):
        if k not in cfg:
            errs.append(f"falta '{k}'")
    if errs:
        return errs
    try:
        check_tabla(cfg["tabla"])
    except ValueError as e:
        errs.append(str(e))
    else:
        if cfg["tabla"] != folder_tabla:
            errs.append(f"tabla '{cfg['tabla']}' no coincide con su carpeta '{folder_tabla}' (identidad de la tabla)")
    src, tgt = cfg["source"], cfg["target"]
    if not isinstance(src, dict) or not isinstance(tgt, dict):
        return errs + ["source y target deben ser objetos"]
    # el bucket lo fija el proyecto: una config no puede apuntar a otro (p. ej. logs-qa)
    for section, key, role in ((src, "source", "input"), (tgt, "target", "landing")):
        if "bucket" in section and section["bucket"] != buckets[role]:
            errs.append(f"{key}.bucket no está permitido: el bucket es siempre {buckets[role]}")
    for what, section, reserve in (("source.prefix", src, False), ("target.prefix", tgt, True)):
        try:
            check_prefix(section.get("prefix"), what, reserve=reserve)
        except ValueError as e:
            errs.append(str(e))
    if not isinstance(cfg["schema"], list) or not cfg["schema"] or not all(
            isinstance(c, dict) and isinstance(c.get("name"), str) and isinstance(c.get("type"), str) for c in cfg["schema"]):
        errs.append("schema: lista no vacía de columnas con name y type (texto)")
    tags = cfg["tags"]
    if not isinstance(tags, dict) or not all(isinstance(v, str) and v for v in tags.values()):
        errs.append("tags: objeto con valores de texto no vacíos")
    else:
        missing = [k for k in REQUIRED_TAGS if k not in tags]
        if missing:
            errs.append(f"tags: faltan {missing}")
        pending = [k for k, v in tags.items() if v == PLACEHOLDER]
        if pending:
            errs.append(f"tags: valores pendientes ({PLACEHOLDER}) en {pending}")
    return errs


def find_target_conflicts(entries: list[tuple[str, str, float]]) -> dict[str, str]:
    """entries: (tabla, target.prefix, orden). Gana la config más antigua; las demás que se solapen se rechazan.
    Devuelve {tabla_rechazada: motivo}."""
    rejected: dict[str, str] = {}
    claimed: list[tuple[str, str]] = []
    for tabla, prefix, _ in sorted(entries, key=lambda e: (e[2], e[0])):
        p = prefix.strip("/")
        owner = next((t for t, q in claimed if prefixes_overlap(p, q)), None)
        if owner:
            rejected[tabla] = f"target.prefix '{prefix}' se solapa con el de la tabla '{owner}' (más antigua)"
        else:
            claimed.append((tabla, p))
    return rejected
