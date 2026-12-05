"""Lógica de la UI web para listar y editar ingestas y para el asistente (docs/12). Sin HTTP: `ui.py` la expone."""
from __future__ import annotations

import base64
import binascii
import re
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from cg3.buckets import substitute_vars
from cg3.infer import DATE_FORMATS, TIMESTAMP_FORMATS, analyze_bytes
from cg3.layout import layout_groups, parse_partition_values
from cg3.tags import REQUIRED_TAGS
from cg3.validate import validate_sample

CONFIG_PREFIX = "cg3/config/ingestas/"
TABLA_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")                    # el mismo patrón que schema/ingesta.schema.json
FORMATS = [("csv", "csv (texto delimitado)"), ("txt", "txt (texto delimitado)"), ("parquet", "parquet"), ("json", "json")]
KEY_ORDER = ["version", "tabla", "descripcion", "owner", "tags", "source", "format", "schema", "schema_drift",
             "partitions", "target", "quality", "alerts", "schedule", "compute"]

# nombre, ayuda y ejemplo de cada tag (los 6 son obligatorios: definen el grupo de ejecución y la facturación)
TAG_HELP = {
    "centro_costo": ("Centro de costos", "Código al que se factura el cómputo de esta ingesta.", "cc-1234"),
    "owner": ("Owner", "Equipo responsable de la ingesta.", "equipo-analytics"),
    "unidad": ("Unidad", "Unidad organizacional o de negocio.", "analytics"),
    "tipo": ("Tipo", "Clase de trabajo (p. ej. iniciativa, proyecto, operación).", "iniciativa"),
    "proyecto_global": ("Proyecto global", "Programa o paraguas al que pertenece.", "datalab"),
    "proyecto": ("Proyecto", "Proyecto o iniciativa específica.", "ingesta datalab"),
}

# plantillas de layout: etiqueta, layout y ruta de ejemplo (relativa a source.prefix). Se verifican con el parser real en las pruebas.
LAYOUT_PRESETS = [
    ("Una carpeta por día — 20250601/", "{periodo:YYYYMMDD}/", "20250601/archivo.csv.gz"),
    ("Fecha con guiones — 2025-06-01/", "{periodo:YYYY-MM-DD}/", "2025-06-01/archivo.csv.gz"),
    ("Año / mes / día — 2025/06/01/", "{YYYY}/{MM}/{DD}/", "2025/06/01/archivo.csv.gz"),
    ("Estilo Hive — year=2025/month=06/day=01/", "year={YYYY}/month={MM}/day={DD}/", "year=2025/month=06/day=01/archivo.csv.gz"),
    ("Una carpeta por mes — 202506/", "{periodo:YYYYMM}/", "202506/archivo.csv.gz"),
]
DEFAULT_PARTITIONS = [{"name": "periodo", "type": "date", "from": "path"}]


# Reglas de calidad: etiqueta, ayuda y campos. El asistente dibuja el formulario de cada regla con estos datos.
# kind: number | int | column. `required`: obligatorio (alguno de `any_of` en row_count). `columns`: tipos de columna admitidos.
_NUM = ["int", "bigint", "double", "decimal", "date", "timestamp"]
QUALITY_RULES = [
    {"type": "row_count", "label": "Cantidad de filas", "help": "Se viola si las filas válidas quedan por debajo del mínimo o por encima del máximo. Indique al menos uno.",
     "fields": [{"name": "min", "label": "Mínimo de filas", "kind": "number"}, {"name": "max", "label": "Máximo de filas", "kind": "number"}],
     "any_of": ["min", "max"], "example": {"min": 1000}},
    {"type": "row_count_delta", "label": "Variación de filas", "help": "Compara las filas con la media de las últimas ingestas exitosas; con menos de 3 ingestas no se evalúa.",
     "fields": [{"name": "max_pct", "label": "Variación máxima (%)", "kind": "number", "required": True},
                {"name": "window", "label": "Ingestas a comparar", "kind": "int", "min": 1}], "example": {"max_pct": 40, "window": 7}},
    {"type": "rejected_pct", "label": "Filas rechazadas", "help": "Porcentaje máximo de filas rechazadas (valores inválidos) sobre las leídas.",
     "fields": [{"name": "max", "label": "Máximo (%)", "kind": "number", "required": True}], "example": {"max": 1.0}},
    {"type": "null_pct", "label": "Nulos en una columna", "help": "Porcentaje máximo de valores vacíos en la columna.",
     "fields": [{"name": "column", "label": "Columna", "kind": "column", "required": True},
                {"name": "max", "label": "Máximo (%)", "kind": "number", "required": True}], "example": {"max": 0.5}},
    {"type": "range", "label": "Rango de valores", "help": "El mínimo y el máximo observados deben estar dentro del rango.",
     "fields": [{"name": "column", "label": "Columna", "kind": "column", "required": True, "columns": _NUM},
                {"name": "min", "label": "Mínimo permitido", "kind": "number"}, {"name": "max", "label": "Máximo permitido", "kind": "number"}],
     "any_of": ["min", "max"], "example": {"min": 0}},
    {"type": "unique", "label": "Valores únicos", "help": "No puede haber duplicados entre los valores no nulos (cuenta exacta; puede ser costosa en columnas de mucha cardinalidad).",
     "fields": [{"name": "column", "label": "Columna", "kind": "column", "required": True}], "example": {}},
    {"type": "freshness", "label": "Frescura de los datos", "help": "Días entre hoy y el valor máximo de la columna de fecha.",
     "fields": [{"name": "column", "label": "Columna de fecha", "kind": "column", "required": True, "columns": ["date", "timestamp"]},
                {"name": "max_age_days", "label": "Antigüedad máxima (días)", "kind": "int", "required": True, "min": 0}], "example": {"max_age_days": 2}},
    {"type": "schema_match", "label": "Columnas de la cabecera", "help": "Se viola si faltan o sobran columnas en la cabecera (útil con schema_drift warn o evolve).",
     "fields": [], "example": {}},
]
CRON_PRESETS = [
    ("Todos los días a las 06:00", "cron(0 6 * * ? *)"), ("Lunes a viernes a las 06:00", "cron(0 6 ? * MON-FRI *)"),
    ("Cada hora", "cron(0 * * * ? *)"), ("Cada 6 horas", "cron(0 0/6 * * ? *)"),
    ("El día 1 de cada mes a las 06:00", "cron(0 6 1 * ? *)"), ("Lunes a las 06:00", "cron(0 6 ? * MON *)"),
]
TIMEZONES = ["UTC", "America/Lima", "America/Bogota", "America/Guayaquil", "America/Santiago", "America/Argentina/Buenos_Aires",
             "America/Sao_Paulo", "America/Mexico_City", "America/New_York", "America/Los_Angeles", "Europe/Madrid", "Europe/London"]
_CRON_FIELD = re.compile(r"^[\w*?,/\-]+$")
_CRON_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (1, 7), (1970, 2199)]


def cron_check(expr: str) -> dict:
    """Validación ligera de cron(min hora dia-mes mes dia-semana año). El Planner la evalúa con su propio intérprete."""
    m = re.fullmatch(r"\s*cron\((.*)\)\s*", expr or "")
    if not m:
        return {"ok": False, "error": "Use el formato cron(min hora dia-mes mes dia-semana año), por ejemplo cron(0 6 * * ? *)."}
    f = m.group(1).split()
    if len(f) != 6:
        return {"ok": False, "error": f"Faltan campos: cron necesita 6 (minuto hora día-mes mes día-semana año) y tiene {len(f)}."}
    for i, part in enumerate(f):
        if not _CRON_FIELD.match(part):
            return {"ok": False, "error": f"El campo {i + 1} («{part}») tiene caracteres no permitidos."}
        lo, hi = _CRON_RANGES[i]
        for n in re.findall(r"\d+", part):
            if not lo <= int(n) <= hi:
                return {"ok": False, "error": f"El campo {i + 1} («{part}») debe estar entre {lo} y {hi}."}
    if f[2] not in ("?", "*") and f[4] not in ("?", "*"):
        return {"ok": False, "error": "Día-del-mes y día-de-la-semana: uno de los dos debe ser «?»."}
    if f[2] == "*" and f[4] == "*":
        return {"ok": False, "error": "Use «?» en día-del-mes o en día-de-la-semana (no ambos «*»)."}
    return {"ok": True}


def pattern_check(pattern: str, filename: str) -> dict:
    """Prueba el patrón de una partición from=filename sobre un nombre de archivo (el job usa re/regexp_extract)."""
    try:
        rx = re.compile(pattern or "")
    except re.error as e:
        return {"ok": False, "error": f"Patrón inválido: {e}"}
    if not pattern:
        return {"ok": False, "error": "Indique el patrón (expresión regular que extrae el valor del nombre del archivo)."}
    m = rx.search(filename or "")
    if not m or not m.group(0):
        return {"ok": False, "error": f"El patrón no encuentra ningún valor en «{filename}»."}
    return {"ok": True, "value": m.group(0)}


def wizard_options(names=None) -> dict:
    """Opciones del asistente (selectores, ayudas y valores por defecto)."""
    return {
        "tabla_pattern": TABLA_RE.pattern,
        "tags": [{"name": t, "label": TAG_HELP[t][0], "help": TAG_HELP[t][1], "example": TAG_HELP[t][2]} for t in REQUIRED_TAGS],
        "formats": [{"value": v, "label": lbl} for v, lbl in FORMATS],
        "layouts": [{"label": lbl, "layout": lay, "example": ex} for lbl, lay, ex in LAYOUT_PRESETS],
        "markers": [{"value": "_SUCCESS", "label": "_SUCCESS (recomendado: el productor lo sube al terminar)"},
                    {"value": "", "label": "Ninguno (se espera a que los archivos no cambien)"}],
        "defaults": {
            "version": 1,
            "partitions": DEFAULT_PARTITIONS,
            "schedule": {"cron": "cron(0 6 * * ? *)", "timezone": "UTC", "enabled": False},
            "target": {"format": "parquet", "compression": "snappy", "mode": "overwrite_partition", "add_ingest_date": True},
            "quality": {"profile": "full", "on_violation": "warn",
                        "rules": [{"type": "row_count", "min": 1}, {"type": "rejected_pct", "max": 1.0}, {"type": "schema_match"}]},
            "alerts": {"on_failure": True, "on_rule_violation": True},
            "compute": {"min_workers": 2, "max_workers": 20},
            "source": {"quiet_minutes": 15, "ready_marker": "_SUCCESS"},
            "format": {"separator": ",", "encoding": "UTF-8", "header": True, "compression": "auto", "null_values": ["", "NULL", "\\N"]},
        },
        "separators": [{"value": "|", "label": "| (barra vertical)"}, {"value": ",", "label": ", (coma)"}, {"value": ";", "label": "; (punto y coma)"},
                       {"value": "\t", "label": "Tabulador"}, {"value": "~", "label": "~ (tilde)"}],
        "encodings": ["UTF-8", "ISO-8859-1", "windows-1252"],
        "date_formats": DATE_FORMATS, "timestamp_formats": TIMESTAMP_FORMATS,
        "column_types": ["string", "int", "bigint", "double", "decimal", "boolean", "date", "timestamp"],
        "quality_rules": QUALITY_RULES,
        "quality_profiles": [{"value": "full", "label": "Completo (todas las métricas por columna)"},
                             {"value": "basic", "label": "Básico (nulos, mínimo, máximo y largos)"}, {"value": "off", "label": "Sin métricas por columna"}],
        "on_violation": [{"value": "warn", "label": "Avisar y publicar los datos (recomendado al empezar)"},
                         {"value": "fail", "label": "Detener: no publicar los datos de esa partición"}],
        "compressions": [{"value": "snappy", "label": "snappy (rápida, recomendada)"}, {"value": "zstd", "label": "zstd (más compacta)"},
                         {"value": "gzip", "label": "gzip (la más compacta, más lenta)"}],
        "schema_drift": [{"value": "fail", "label": "Fallar (recomendado): la ingesta se detiene si cambian las columnas"},
                         {"value": "warn", "label": "Avisar y continuar con las columnas definidas"},
                         {"value": "evolve", "label": "Agregar las columnas nuevas como string"}],
        "partition_types": ["date", "string", "int"],
        "partition_sources": [{"value": "path", "label": "De las carpetas (layout)"}, {"value": "filename", "label": "Del nombre del archivo"},
                              {"value": "column", "label": "De una columna de los datos"}],
        "priorities": [{"value": "normal", "label": "Normal: se toma en el ciclo del Planner"},
                       {"value": "alta", "label": "Alta: se ingesta apenas llega el marcador (si la regla está activa)"},
                       {"value": "baja", "label": "Baja"}],
        "worker_types": [{"value": "", "label": "Automático (según el volumen; recomendado)"}, {"value": "G.1X", "label": "G.1X"},
                         {"value": "G.2X", "label": "G.2X"}, {"value": "G.4X", "label": "G.4X"}, {"value": "G.8X", "label": "G.8X"}],
        "execution_classes": [{"value": "STANDARD", "label": "STANDARD (inmediata)"}, {"value": "FLEX", "label": "FLEX (más barata; puede tardar más en empezar)"}],
        "cron_presets": [{"label": lbl, "cron": c} for lbl, c in CRON_PRESETS],
        "timezones": TIMEZONES,
        "context": ({"landing_bucket": names.bucket("landing"), "input_bucket": names.bucket("input"), "landing_db": names.landing_db,
                     "project": names.project} if names is not None else {}),
    }


def layout_check(layout: str, example: str, partitions: list | None = None) -> dict:
    """Prueba un layout con una ruta de ejemplo con el parser real. {ok, values|error, variables}."""
    parts = partitions or DEFAULT_PARTITIONS
    out = {"variables": layout_groups(layout or "")}
    if not layout or not layout.strip():
        return {**out, "ok": False, "error": "Indique el layout (carpetas dentro del prefijo de la tabla)."}
    try:
        out["values"] = parse_partition_values(layout, parts, example)
        out["ok"] = True
    except ValueError as e:
        out.update(ok=False, error=str(e))
    except Exception as e:                                           # noqa: BLE001 - layout mal formado (regex, fechas)
        out.update(ok=False, error=f"Layout no interpretable: {e}")
    return out


def yaml_to_obj(text: str, names) -> tuple[dict, list[str]]:
    """YAML → objeto. Si el texto no se puede leer tal cual (p. ej. ${env} dentro de un mapa en línea) se reintenta
    sustituyendo las variables y se avisa."""
    notes: list[str] = []
    try:
        obj = yaml.safe_load(text)
    except yaml.YAMLError:
        obj = yaml.safe_load(substitute_vars(text, names.project, names.env))
        notes.append("Se sustituyeron ${env} y ${project} por sus valores al leer el YAML.")
    if not isinstance(obj, dict):
        raise ValueError("el YAML debe ser un objeto")
    return obj, notes


def obj_to_yaml(obj: dict) -> str:
    """Objeto → YAML con las claves en el orden canónico (los comentarios del original no se conservan)."""
    obj = {k: v for k, v in obj.items() if not (k == "descripcion" and not v)}          # una descripción vacía no se escribe
    ordered = {k: obj[k] for k in KEY_ORDER if k in obj}
    ordered.update({k: v for k, v in obj.items() if k not in ordered})
    return yaml.safe_dump(ordered, sort_keys=False, allow_unicode=True, default_flow_style=False)


def _summary(cfg: dict) -> dict:
    tags = cfg.get("tags") or {}
    return {"owner": cfg.get("owner") or tags.get("owner") or "", "centro_costo": tags.get("centro_costo", ""),
            "proyecto": tags.get("proyecto", ""), "tags": {k: str(v) for k, v in tags.items()},
            "formatos": (cfg.get("source") or {}).get("formats", []), "columnas": len(cfg.get("schema") or []),
            "habilitada": bool((cfg.get("schedule") or {}).get("enabled", True))}


def list_ingestas(s3, names, detail_limit: int = 300, workers: int = 8) -> dict:
    """Ingestas con config en S3. Con hasta `detail_limit` se leen para mostrar owner, centro de costos y formatos
    y para sugerir valores de tags; con más solo se lista (la interfaz filtra por nombre)."""
    bucket = names.bucket("artifacts")
    items: dict[str, dict] = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=CONFIG_PREFIX):
        for o in page.get("Contents", []):
            parts = o["Key"].split("/")
            if len(parts) == 5 and parts[-1] == "config.yaml" and TABLA_RE.match(parts[3]):
                items[parts[3]] = {"tabla": parts[3], "modificado": o["LastModified"].isoformat(), "bytes": o["Size"]}
    detail = len(items) <= detail_limit

    def read(tabla: str) -> tuple[str, dict]:
        try:
            body = s3.get_object(Bucket=bucket, Key=f"{CONFIG_PREFIX}{tabla}/config.yaml")["Body"].read().decode("utf-8")
            cfg, _ = yaml_to_obj(body, names)
            return tabla, _summary(cfg)
        except Exception:                                            # noqa: BLE001 - una config ilegible no rompe la lista
            return tabla, {"ilegible": True}

    suggestions: dict[str, set] = {t: set() for t in REQUIRED_TAGS}
    if detail and items:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for tabla, info in pool.map(read, sorted(items)):
                items[tabla].update(info)
                for k, v in (info.get("tags") or {}).items():
                    if k in suggestions and v and v != "CAMBIAR":
                        suggestions[k].add(v)
    return {"ingestas": [items[k] for k in sorted(items)], "detalle": detail,
            "sugerencias": {k: sorted(v) for k, v in suggestions.items()}}


# ------------------------------------------------------------------ muestras (en memoria; nunca se suben a AWS ni se guardan)
MAX_DECOMPRESSED = 4_000_000


def decode_sample(data_b64: str, filename: str = "", truncated: bool = False) -> tuple[bytes, bool]:
    """Bytes de la muestra enviada por el navegador. Descomprime .gz (con tope) y descarta la última línea si el
    archivo llegó cortado. Devuelve (bytes, cortado)."""
    name = (filename or "").lower()
    if name.endswith(".zip"):
        raise ValueError("no se admiten archivos .zip: súbalo sin comprimir o como .gz")
    try:
        raw = base64.b64decode(data_b64 or "", validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError("el archivo de muestra no se recibió bien") from e
    if not raw:
        raise ValueError("el archivo de muestra está vacío")
    if name.endswith(".gz") or raw[:2] == b"\x1f\x8b":
        try:
            d = zlib.decompressobj(31)
            raw = d.decompress(raw, MAX_DECOMPRESSED)
            truncated = truncated or bool(d.unconsumed_tail)
        except zlib.error as e:
            raise ValueError("el archivo .gz no es válido") from e
    if truncated and b"\n" in raw:
        raw = raw[: raw.rindex(b"\n") + 1]
    return raw, truncated


def sample_infer(req: dict) -> dict:
    """Detecta formato y columnas de la muestra. `separator`, `encoding`, `header`, `date_format` y `timestamp_format`
    del pedido corrigen la detección automática."""
    raw, truncated = decode_sample(req.get("data", ""), req.get("filename", ""), bool(req.get("truncated")))
    over = {k: req[k] for k in ("separator", "encoding", "header", "date_format", "timestamp_format") if req.get(k) not in (None, "")}
    if "header" in req and isinstance(req["header"], bool):
        over["header"] = req["header"]
    res = analyze_bytes(raw, **over)
    if truncated:
        res["warnings"].append("La muestra se leyó parcialmente (primeros MB del archivo); es suficiente para detectar tipos.")
    res["truncated"] = truncated
    return res


def sample_validate(req: dict) -> dict:
    """Valida la muestra contra el formato y las columnas que está definiendo el asistente."""
    fmt, cols = req.get("format") or {}, req.get("schema") or []
    if not cols:
        raise ValueError("defina al menos una columna antes de probar con la muestra")
    raw, _ = decode_sample(req.get("data", ""), req.get("filename", ""), bool(req.get("truncated")))
    cfg = {"format": fmt, "schema": cols, "schema_drift": req.get("schema_drift", "fail")}
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "muestra.csv"
        p.write_bytes(raw)
        rep = validate_sample(cfg, str(p))
    return {"rows": rep["rows"], "errors": rep["errors"], "warnings": rep["warnings"]}
