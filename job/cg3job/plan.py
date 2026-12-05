"""Contrato plan.json (lo genera el Planner) y utilidades puras (sin Spark)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

PLAN_VERSION = 1
_TS = {"date": "yyyy-MM-dd", "timestamp": "yyyy-MM-dd HH:mm:ss"}


class PlanError(ValueError):
    pass


# ---- validación de lo que decide la config (misma regla que cg3.buckets del CLI/Planner; el job no importa cg3) ----
_TABLA_RE = re.compile(r"[a-z][a-z0-9_]{1,62}")
_PREFIX_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.=-]*(/[A-Za-z0-9_][A-Za-z0-9_.=-]*)*")


def check_tabla(tabla) -> str:
    if not isinstance(tabla, str) or not _TABLA_RE.fullmatch(tabla):
        raise PlanError(f"nombre de tabla inválido {tabla!r}")
    return tabla


def check_prefix(prefix, what: str, reserve: bool = True) -> str:
    p = prefix.strip("/") if isinstance(prefix, str) else ""
    if not p or not _PREFIX_RE.fullmatch(p) or any(seg in (".", "..") for seg in p.split("/")):
        raise PlanError(f"{what} inválido {prefix!r}")
    if reserve and p.split("/")[0] == "cg3":
        raise PlanError(f"{what} {prefix!r}: el prefijo 'cg3/' está reservado")
    return p


def prefixes_overlap(a: str, b: str) -> bool:
    a, b = a.strip("/"), b.strip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


@dataclass
class Item:
    """Unidad de trabajo: una partición de una tabla."""
    tabla: str
    partition_key: str            # nombre de archivo seguro para estado/lock
    values: dict[str, str]        # valores de particiones from=path (ISO para date)
    files: list[dict]             # [{key, size, etag}]
    fingerprint: str
    source_bucket: str
    target_bucket: str
    config: dict[str, Any]
    force: bool = False

    @property
    def total_bytes(self) -> int:
        return sum(int(f.get("size", 0)) for f in self.files)


@dataclass
class Plan:
    run_id: str
    env: str
    job_name: str
    tags: dict[str, str]
    threads: int
    logs_bucket: str
    items: list[Item] = field(default_factory=list)
    alerts_topic_arn: str | None = None
    metrics_db: str | None = None
    buckets: dict = field(default_factory=dict)       # input, landing, logs_qa: los únicos buckets permitidos
    mode: str = ""                     # dedicada | lote
    worker_type: str | None = None
    workers: int | None = None


def parse_plan(text: str) -> Plan:
    d = json.loads(text)
    if d.get("version") != PLAN_VERSION:
        raise PlanError(f"versión de plan no soportada: {d.get('version')}")
    for k in ("run_id", "env", "logs_bucket", "tables", "buckets"):
        if k not in d:
            raise PlanError(f"plan sin campo '{k}'")
    b = d["buckets"]
    if not isinstance(b, dict) or not all(isinstance(b.get(k), str) and b[k] for k in ("input", "landing", "logs_qa")):
        raise PlanError("plan: 'buckets' debe tener input, landing y logs_qa")
    if d["logs_bucket"] != b["logs_qa"]:
        raise PlanError("plan: logs_bucket no coincide con buckets.logs_qa")
    plan = Plan(run_id=d["run_id"], env=d["env"], job_name=d.get("job_name", ""), tags=d.get("tags", {}),
                threads=int(d.get("threads", 4)), logs_bucket=d["logs_bucket"],
                alerts_topic_arn=d.get("alerts_topic_arn"), metrics_db=d.get("metrics_db"), mode=d.get("mode", ""),
                worker_type=d.get("worker_type"), workers=d.get("workers"))
    plan.buckets = dict(b)
    seen = set()
    targets: dict[str, str] = {}          # tabla -> target.prefix (una tabla no puede escribir sobre el destino de otra)
    for t in d["tables"]:
        for k in ("tabla", "partition_key", "files", "source_bucket", "target_bucket", "config"):
            if k not in t:
                raise PlanError(f"item sin campo '{k}': {t.get('tabla')}")
        if not t["files"]:
            raise PlanError(f"{t['tabla']}/{t['partition_key']}: sin archivos")
        if not re.fullmatch(r"[\w=.\-]+", t["partition_key"]):
            raise PlanError(f"partition_key inválida: {t['partition_key']}")
        check_tabla(t["tabla"])
        if t["source_bucket"] != b["input"] or t["target_bucket"] != b["landing"]:
            raise PlanError(f"{t['tabla']}: los buckets del item deben ser input y landing del plan "
                            f"({t['source_bucket']} -> {t['target_bucket']})")
        cfg = t["config"]
        if not isinstance(cfg, dict) or cfg.get("tabla") != t["tabla"]:
            raise PlanError(f"{t['tabla']}: la config no corresponde a la tabla del item")
        tp = check_prefix(cfg.get("target", {}).get("prefix"), f"{t['tabla']}: target.prefix")
        check_prefix(cfg.get("source", {}).get("prefix"), f"{t['tabla']}: source.prefix", reserve=False)
        for other, op in targets.items():
            if other != t["tabla"] and prefixes_overlap(tp, op):
                raise PlanError(f"{t['tabla']}: target.prefix '{tp}' se solapa con el de la tabla '{other}'")
        targets[t["tabla"]] = tp
        sp = check_prefix(cfg["source"]["prefix"], f"{t['tabla']}: source.prefix", reserve=False)
        for f in t["files"]:                                  # los archivos deben colgar del prefijo de origen de la tabla
            key = f.get("key") if isinstance(f, dict) else None
            if not isinstance(key, str) or not key.startswith(sp + "/") or any(s in (".", "..", "") for s in key.split("/")):
                raise PlanError(f"{t['tabla']}: archivo fuera de source.prefix o con ruta inválida: {key!r}")
        ident = (t["tabla"], t["partition_key"])
        if ident in seen:
            raise PlanError(f"item duplicado en el plan: {ident}")
        seen.add(ident)
        plan.items.append(Item(
            tabla=t["tabla"], partition_key=t["partition_key"], values=t.get("values", {}), files=t["files"],
            fingerprint=t.get("fingerprint", ""), source_bucket=t["source_bucket"], target_bucket=t["target_bucket"],
            config=t["config"], force=bool(t.get("force", False))))
    return plan


# ---------- particiones ----------

def path_partitions(cfg: dict) -> list[dict]:
    return [p for p in cfg.get("partitions", []) if p.get("from") == "path"]


def is_direct_write(cfg: dict) -> bool:
    """True si todas las particiones vienen del path: el destino es un único directorio conocido."""
    parts = cfg.get("partitions", [])
    return all(p.get("from") == "path" for p in parts)


def partition_dir(cfg: dict, values: dict[str, str]) -> str:
    """'periodo=2025-05-31' (varias separadas por '/'); vacío si no hay particiones."""
    out = []
    for p in cfg.get("partitions", []):
        if p["from"] != "path":
            continue
        if p["name"] not in values:
            raise PlanError(f"falta el valor de la partición '{p['name']}' en el plan")
        out.append(f"{p['name']}={values[p['name']]}")
    return "/".join(out)


def output_prefix(cfg: dict, values: dict[str, str]) -> str:
    root = cfg["target"]["prefix"].strip("/")
    pd = partition_dir(cfg, values) if is_direct_write(cfg) else ""
    return "/".join(x for x in (root, pd) if x)


def filename_date_format(sample: str) -> str:
    """Formato Spark según el texto extraído por el patrón de nombre de archivo."""
    if re.fullmatch(r"\d{8}", sample):
        return "yyyyMMdd"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", sample):
        return "yyyy-MM-dd"
    if re.fullmatch(r"\d{4}_\d{2}_\d{2}", sample):
        return "yyyy_MM_dd"
    if re.fullmatch(r"\d{6}", sample):
        return "yyyyMM"
    raise PlanError(f"no se reconoce el formato de fecha en '{sample}'; defina partitions[].date_format")


def source_kind(key: str) -> str:
    k = key.lower()
    for ext in (".gz", ".bz2"):
        if k.endswith(ext):
            k = k[: -len(ext)]
    if k.endswith(".zip"):
        raise PlanError(f"{key}: .zip no está soportado por el job Spark; usar .gz")
    if k.endswith(".parquet"):
        return "parquet"
    if k.endswith((".json", ".jsonl", ".ndjson")):
        return "json"
    return "text"


def item_kind(item: Item) -> str:
    kinds = {source_kind(f["key"]) for f in item.files}
    if len(kinds) != 1:
        raise PlanError(f"{item.tabla}/{item.partition_key}: mezcla de formatos {sorted(kinds)} en una partición")
    return kinds.pop()
