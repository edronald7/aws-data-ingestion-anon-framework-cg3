"""Lógica local de `cg3 anon` (sin AWS): crear la config, validarla, planificarla y ver su efecto con datos sintéticos o una muestra."""
from __future__ import annotations

import re
import secrets

import yaml

from cg3 import anonconfig as ac
from cg3.anonddl import analytics_ddl
from cg3.anonlib import core
from cg3.anonsuggest import suggest, synthetic
from cg3.buckets import Names
from cg3.config import load_config
from cg3.infer import infer_format
from cg3.sample import iter_rows
from cg3.tags import PLACEHOLDER, REQUIRED_TAGS, anon_job_name

_TYPE_OK = re.compile(r"^(string|tinyint|smallint|int|bigint|float|double|boolean|date|timestamp|decimal\([0-9]{1,2},[0-9]{1,2}\))$")


# ---------------------------------------------------------------- origen de las columnas para `init`
def columns_from_ingesta(path: str, env: str | None, project: str | None) -> dict:
    """De una config de INGESTA (archivo): ver `columns_from_ingesta_cfg`."""
    return columns_from_ingesta_cfg(load_config(path, env, project))


def columns_from_ingesta_cfg(c: dict) -> dict:
    """De una config de INGESTA: capa landing, carpeta, particiones, columnas con sus tipos. Es una ayuda al crear: en ejecución la
    anonimización no depende de la ingesta."""
    parts = [p for p in c.get("partitions", []) if p.get("from") == "path"]
    pnames = {p["name"] for p in parts}
    cols = [{"name": x["name"], "type": x["type"]} for x in c["schema"] if x["name"] not in pnames]
    if c["target"].get("add_ingest_date"):
        cols.append({"name": "cg_ingest_date", "type": "timestamp"})
    return {"layer": "landing", "prefix": c["target"]["prefix"].strip("/"), "marker": "_CG3_SUCCESS",
            "partitions": [p["name"] for p in parts], "part_types": {p["name"]: p["type"] for p in parts}, "columns": cols,
            "tags": c.get("tags"), "table": c["target"].get("catalog", {}).get("table", c["tabla"])}


def columns_from_sample(path: str) -> dict:
    inf = infer_format(path)
    return {"columns": [{"name": c["name"], "type": c["type"]} for c in inf["schema"]], "source": inf}


_GLUE_SIMPLE = {"string", "tinyint", "smallint", "int", "bigint", "float", "double", "boolean", "date", "timestamp"}


def glue_type(t: str) -> str | None:
    """Tipo de Glue -> vocabulario de la config (None si no se soporta: struct, array, map, binary...)."""
    t = t.strip().lower()
    if t in _GLUE_SIMPLE:
        return t
    if t == "integer":
        return "int"
    if t.startswith(("varchar", "char")):
        return "string"
    return t if _TYPE_OK.match(t) else None


def columns_from_glue(glue, database: str, table: str) -> dict:
    t = glue.get_table(DatabaseName=database, Name=table)["Table"]
    cols = [{"name": c["Name"], "type": glue_type(c["Type"])} for c in t["StorageDescriptor"]["Columns"]]
    keys = [{"name": c["Name"], "type": glue_type(c["Type"]) or "string"} for c in t.get("PartitionKeys", [])]
    return {"columns": cols, "partitions": [k["name"] for k in keys], "part_types": {k["name"]: k["type"] for k in keys}}


# ---------------------------------------------------------------- generación del YAML
def build_config(nombre: str, *, layer: str, prefix: str, partitions: list[str], part_types: dict, columns: list[dict],
                 marker: str | None, owner: str | None = None, tags: dict | None = None, table: str | None = None) -> tuple[dict, dict]:
    """(config, notas por columna). Las reglas se SUGIEREN por nombre: la persona que define la anonimización las revisa."""
    cols, notes = [], {}
    for c in columns:
        sug = suggest(c["name"], c.get("type"))
        e = {"name": c["name"], "action": (sug or {}).get("action", "keep")}
        for k in ("domain", "normalizer", "classification"):
            if sug and k in sug:
                e[k] = sug[k]
        if c.get("type"):
            e["type"] = c["type"]
        else:
            notes[c["name"]] = "tipo no soportado o desconocido: se descarta; declare `type` y la acción si la necesita"
            e["action"] = "drop" if not sug else e["action"]
        if sug:
            notes.setdefault(c["name"], f"sugerido por el nombre ({sug['action']}): revíselo")
        elif e["action"] == "keep":
            notes.setdefault(c["name"], "NO parece un dato personal por su nombre: confírmelo con `classification: publico|interno` (obligatorio)")
        cols.append(e)
    for p in partitions:
        cols.append({"name": p, "action": "keep", "type": part_types.get(p, "string")})
    src = {"layer": layer, "prefix": prefix}
    if partitions:
        src["partitions"] = list(partitions)
    if marker:
        src["marker"] = marker
    base_tags = {k: PLACEHOLDER for k in REQUIRED_TAGS}
    for k, v in (tags or {}).items():
        if k in base_tags and isinstance(v, str):
            base_tags[k] = v
    if owner:
        base_tags["owner"] = owner
    cfg = {"version": 1, "nombre": nombre, "tags": base_tags, "source": src,
           "target": {"prefix": nombre, "catalog": {"table": table or nombre}},
           "privacy": {"key_version": 1, "on_unlisted_column": "drop", "require_classification": True}, "columns": cols,
           "quality": {"leak_scan": "fail"}, "alerts": {"on_failure": True, "on_rule_violation": True},
           "compute": {"worker_type": "G.1X", "max_workers": 4, "timeout_min": 120}}
    if owner:
        cfg["owner"] = owner
    return cfg, notes


def render_yaml(cfg: dict, notes: dict | None = None) -> str:
    notes = notes or {}
    dump = lambda d: yaml.safe_dump(d, sort_keys=False, allow_unicode=True, default_flow_style=False).rstrip("\n")  # noqa: E731
    flow = lambda d: yaml.safe_dump(d, sort_keys=False, allow_unicode=True, default_flow_style=True, width=10_000).strip()  # noqa: E731
    head = {k: cfg[k] for k in ("version", "nombre", "owner") if k in cfg}
    out = ["# Anonimización generada por `cg3 anon init`. REVISE cada columna: las acciones son SUGERENCIAS por el nombre.",
           "# keep = pasa igual · drop = no llega a analytics · redact = valor fijo · hash = token HMAC (mismo dato -> mismo token).",
           "# Lo que no figura en `columns` NO llega a analytics (privacy.on_unlisted_column). `require_classification: true` OBLIGA a clasificar cada",
           "# columna (un keep solo puede ser publico o interno): `cg3 anon validate` falla hasta que lo haga. `leak_scan: fail` bloquea la publicación si un keep de",
           "# texto parece contener un email o un teléfono.", dump(head),
           "tags:  # completar los valores CAMBIAR", dump(cfg["tags"]).replace("\n", "\n  ").join(["  ", ""]),
           "source:", "  " + dump(cfg["source"]).replace("\n", "\n  "), "target:", "  " + dump(cfg["target"]).replace("\n", "\n  "),
           "privacy:", "  " + dump(cfg["privacy"]).replace("\n", "\n  "),
           "# `type` es el tipo del ORIGEN (crea la tabla de analytics y el job falla si el origen lo cambia).", "columns:"]
    for c in cfg["columns"]:
        note = notes.get(c["name"])
        out.append(f"  - {flow(c)}" + (f"   # {note}" if note else ""))
    out += [dump({k: cfg[k] for k in ("quality", "alerts", "compute")})]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- validación con una muestra local
def check_sample(cfg: dict, path: str) -> dict:
    """Compara las columnas de una muestra de texto (CSV/TXT) con las reglas. No evalúa valores."""
    inf = infer_format(path)
    names = [c.get("source_name") or c["name"] for c in inf["schema"]]
    sample = {c["name"] for c in inf["schema"]} | set(names)
    parts = set(cfg["source"].get("partitions") or [])
    cfg_cols = {c["name"]: c for c in cfg["columns"] if c["name"] not in parts}
    missing = sorted(n for n, c in cfg_cols.items() if c["action"] != "drop" and n not in sample)
    unlisted = sorted(n for n in sample if n not in cfg_cols and n not in parts)
    types = {c["name"]: c["type"] for c in inf["schema"]}
    drift = sorted(f"{n}: declarado {c['type']}, la muestra parece {types[n]}" for n, c in cfg_cols.items()
                   if c.get("type") and n in types and c["action"] != "drop" and c["type"] != types[n]
                   and not (c["type"] == "string" or types[n] == "string"))
    return {"missing": missing, "unlisted": unlisted, "type_hints": drift, "rows": inf["rows_sampled"], "columns": len(names)}


# ---------------------------------------------------------------- plan
def plan_text(cfg: dict, names: Names) -> str:
    c = cfg
    src, parts = c["source"], list(c["source"].get("partitions") or [])
    ref, keys, plan = core()
    marker = plan.marker_name(c)
    sk = {(x["domain"], x.get("isolation", "project")) for x in c["columns"] if x["action"] == "hash"}
    out = [f"# Plan de anonimización: {c['nombre']}", "",
           "## Origen y destino",
           f"- capa: {src['layer']}  ->  bucket {names.bucket(src['layer'])}",
           f"- carpeta: {src['prefix']}/" + "".join(f"{p}=<valor>/" for p in parts),
           f"- marcador: {marker or 'ninguno (se espera ' + str(src.get('quiet_minutes', 15)) + ' min sin cambios)'}",
           f"- salida: s3://{names.bucket('analytics')}/{(c['target'].get('prefix') or c['nombre']).strip('/')}/"
           + "".join(f"{p}=<valor>/" for p in parts),
           f"- tabla: {names.analytics_db}.{c['target']['catalog']['table']}",
           f"- job Glue: {anon_job_name(c['tags'], f'{names.project}/{names.env}')}  (se crea bajo demanda; mismas tags = mismo job)",
           f"- llave: versión {c['privacy']['key_version']} (secreto {names.anon_secret_version(c['privacy']['key_version'])}); "
           f"{len(sk)} subllave(s) por dominio: " + (", ".join(sorted(f"{d}[{i}]" for d, i in sk)) or "ninguna"),
           f"- columnas no listadas: {c['privacy'].get('on_unlisted_column', 'drop')}", "", "## Columnas"]
    for x in c["columns"]:
        if x["name"] in parts:
            out.append(f"- {x['name']}: partición (va en la ruta)")
            continue
        extra = ""
        if x["action"] == "hash":
            n = x.get("normalizer") or "none"
            extra = f" dominio={x['domain']} aislamiento={x.get('isolation', 'project')} normalizador={ref.describe(n)}"
        elif x["action"] == "redact":
            extra = " valor fijo"
        out.append(f"- {x['name']}: {x['action']}{extra}" + (f" [{x['classification']}]" if x.get("classification") else "")
                   + (f" -> {x['as']}" if x.get("as") else ""))
    try:
        out += ["", "## DDL de analytics", analytics_ddl(c, names)]
    except ValueError as e:
        out += ["", f"## DDL de analytics\n(no disponible: {e})"]
    return "\n".join(out)


# ---------------------------------------------------------------- vista previa
def sample_rows(cfg: dict, path: str, n: int) -> list[dict]:
    inf = infer_format(path)
    fmt = inf["format"]
    names = [c.get("source_name") or c["name"] for c in inf["schema"]]
    clean = [c["name"] for c in inf["schema"]]
    rows = []
    for i, r in enumerate(iter_rows(path, fmt["encoding"], fmt["separator"], max_rows=n + 1 + (0 if fmt["header"] else 0))):
        if fmt["header"] and i == 0:
            continue
        rows.append({**dict(zip(names, r)), **dict(zip(clean, r))})
        if len(rows) >= n:
            break
    return rows


def synthetic_rows(cfg: dict, n: int) -> list[dict]:
    parts = set(cfg["source"].get("partitions") or [])
    cols = [c for c in cfg["columns"] if c["name"] not in parts]
    return [{c["name"]: synthetic(c["name"], c.get("type"), i) for c in cols} for i in range(n)]


def preview(cfg: dict, rows: list[dict]) -> dict:
    """Aplica las reglas con una llave de DEMOSTRACIÓN (aleatoria, solo en memoria): los tokens cambian en cada ejecución."""
    from cg3 import anontemplates
    cfg = anontemplates.expand(cfg, only_missing=True)                          # las plantillas se resuelven con el catálogo (en el job viajan ya expandidas)
    ref, keys, _ = core()
    demo = keys.MasterKeys({cfg["privacy"]["key_version"]: secrets.token_bytes(32)})
    table = cfg["target"]["catalog"]["table"]
    parts = set(cfg["source"].get("partitions") or [])
    cols = [c for c in cfg["columns"] if c["name"] not in parts]
    out, tokens = [], {}
    for r in rows:
        o = {}
        for c in cols:
            if c["action"] == "drop":
                continue
            v = r.get(c["name"])
            name = c.get("as") or c["name"]
            if c["action"] == "keep":
                o[name] = v
            elif c["action"] == "redact":
                o[name] = c["value"]
            else:
                sk = demo.subkey(cfg["privacy"]["key_version"], c["domain"], table=table, isolation=c.get("isolation", "project"))
                o[name] = ref.token(sk, None if v is None else str(v), c.get("normalizer"))
                tokens.setdefault((name, o[name]), []).append(v)
        out.append(o)
    joined = sum(1 for (_, t), vs in tokens.items() if t and len({str(x) for x in vs}) > 1)
    return {"rows": out, "joined_tokens": joined}


def load_and_validate(path: str, names: Names) -> tuple[dict, list[str], list[str]]:
    cfg = load_config(path, names.env, names.project)
    errs, warns = ac.validate(cfg)
    return cfg, errs, warns
