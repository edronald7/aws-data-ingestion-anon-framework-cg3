"""Contrato `anon plan v1` (lo genera la Lambda de trigger, lo revalida el job) y reglas de confianza de la config.

Solo biblioteca estándar. Es la MISMA regla que `cg3.buckets` y `cg3.anonconfig` del CLI (una prueba de paridad en
`cli/tests/test_anon_parity.py` impide que diverjan): el job y la Lambda no importan `cg3`. Una config nunca elige bucket.
El plan NO contiene material de llave: solo el nombre del secreto.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from cg3anon import keys as K
from cg3anon import ref

PLAN_VERSION = 1
LAYERS = ("landing", "staging")
ACTIONS = ("keep", "drop", "redact", "hash")
CLASSES = ("publico", "interno", "pii", "sensible")
MARKERS = ("_CG3_SUCCESS", "_SUCCESS", "none")
DEFAULT_MARKER = {"landing": "_CG3_SUCCESS"}      # staging no tiene valor por defecto: el contrato con la curación se declara


class PlanError(ValueError):
    pass


# ---- reglas de confianza (copia de cg3.buckets; el job y la Lambda no importan cg3) ----
_TABLA_RE = re.compile(r"[a-z][a-z0-9_]{1,62}")
_PREFIX_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.=-]*(/[A-Za-z0-9_][A-Za-z0-9_.=-]*)*")
_COL_RE = re.compile(r"(?!_cg3_)[A-Za-z_][A-Za-z0-9_]{0,127}")      # `_cg3_` es de las columnas auxiliares del job
_PART_RE = re.compile(r"[a-z][a-z0-9_]{0,62}")
_PK_RE = re.compile(r"[\w=.\-]+")
_VALUE_RE = re.compile(r"(?!\.+$)[A-Za-z0-9_.\-]+")        # sin valores formados solo por puntos
_RUN_RE = re.compile(r"(?!\.+$)[\w.\-]{1,128}")        # un run_id de solo puntos sería una ruta relativa
_SECRET_RE = re.compile(r"cg3/[A-Za-z0-9/_+=.@-]{1,500}")
_BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
_TYPE_RE = re.compile(r"(string|tinyint|smallint|int|bigint|float|double|boolean|date|timestamp|decimal\([0-9]{1,2},[0-9]{1,2}\))")


def check_tabla(tabla, what: str = "nombre") -> str:
    if not isinstance(tabla, str) or not _TABLA_RE.fullmatch(tabla):
        raise PlanError(f"{what} inválido {tabla!r}")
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


# ---- particiones y rutas ----
def partition_key_from_folder(folder: str) -> str:
    """Igual que `cg3planner.discovery.partition_key_from_folder` (clave de estado de la partición)."""
    return re.sub(r"[^\w=.\-]+", "_", folder.strip("/")) or "root"


def partition_dir(partitions: list[str], values: dict) -> str:
    """'periodo=2025-06-01' (varias separadas por '/'); vacío si el dataset no tiene particiones."""
    if set(values) != set(partitions):
        raise PlanError(f"values debe tener exactamente las particiones {partitions}; tiene {sorted(values)}")
    out = []
    for p in partitions:
        v = values[p]
        if not isinstance(v, str) or not _VALUE_RE.fullmatch(v):
            raise PlanError(f"valor de partición inválido para '{p}': {v!r}")
        out.append(f"{p}={v}")
    return "/".join(out)


RESERVED_FIRST = ("cg3", "_cg3_work")          # `_cg3_work` es el área de trabajo de analytics: ni origen ni destino pueden vivir ahí


def _check_anon_prefix(prefix, what: str) -> str:
    p = check_prefix(prefix, what)
    if p.split("/")[0] == "_cg3_work":
        raise PlanError(f"{what} {prefix!r}: '_cg3_work' es el área de trabajo de la anonimización")
    return p


def source_root(cfg: dict) -> str:
    return _check_anon_prefix(cfg.get("source", {}).get("prefix"), "source.prefix")


def target_root(cfg: dict) -> str:
    return _check_anon_prefix(cfg.get("target", {}).get("prefix") or cfg.get("nombre"), "target.prefix")


def source_partition_prefix(cfg: dict, values: dict) -> str:
    pd = partition_dir(list(cfg["source"].get("partitions") or []), values)
    return "/".join(x for x in (source_root(cfg), pd) if x)


def target_partition_prefix(cfg: dict, values: dict) -> str:
    pd = partition_dir(list(cfg["source"].get("partitions") or []), values)
    return "/".join(x for x in (target_root(cfg), pd) if x)


def marker_name(cfg: dict) -> str | None:
    """Nombre del marcador de la partición o None con `marker: none`. En staging es obligatorio declararlo."""
    src = cfg.get("source", {})
    m = src.get("marker") or DEFAULT_MARKER.get(src.get("layer"))
    if m is None:
        raise PlanError("source.marker: en staging debe declararse el marcador que escribe la curación")
    if m not in MARKERS:
        raise PlanError(f"source.marker inválido {m!r}")
    return None if m == "none" else m


# ---- validación estructural de la config (subconjunto de cg3.anonconfig.semantic_checks que debe cumplir quien EJECUTA) ----
def check_normalizer(spec, what: str) -> None:
    if isinstance(spec, dict) and "template" in spec:           # plantilla expandida por `deploy`: los pasos viajan en la config
        try:
            ref.parse_steps(ref.template_steps(spec))
        except ValueError as e:
            raise PlanError(f"{what}: {e}") from None
        return
    if isinstance(spec, list):                                  # normalizador por pasos: las reglas viven en `ref.parse_steps`
        try:
            ref.parse_steps(spec)
        except ValueError as e:
            raise PlanError(f"{what}: {e}") from None
        return
    if spec is None or isinstance(spec, str):
        if spec is not None and spec not in ref.SIMPLE:
            raise PlanError(f"{what}: normalizador desconocido {spec!r}")
        return
    if not isinstance(spec, dict) or spec.get("type") not in ref.TYPED:
        raise PlanError(f"{what}: normalizador inválido")
    if spec["type"] == "phone":
        cc, nl = spec.get("default_country_code"), spec.get("national_length")
        if cc is not None and not (isinstance(cc, str) and re.fullmatch(r"[0-9]{1,3}", cc)):
            raise PlanError(f"{what}: default_country_code inválido")
        if nl is not None and (isinstance(nl, bool) or not isinstance(nl, int) or not 4 <= nl <= 15 or not cc):
            raise PlanError(f"{what}: national_length inválido (entero 4-15 y requiere default_country_code)")
    else:
        pat = spec.get("pattern")
        if not isinstance(pat, str) or not pat or "(?P" in pat:
            raise PlanError(f"{what}: pattern inválido (sintaxis de Java; '(?P<…>' es de Python)")
        try:
            re.compile(pat)
        except re.error:
            raise PlanError(f"{what}: pattern inválido") from None
        if not isinstance(spec.get("replace", ""), str):
            raise PlanError(f"{what}: replace debe ser texto")


WORKER_TYPES = ("G.1X", "G.2X", "G.4X", "G.8X")


def check_compute(comp) -> None:
    """Un `compute` mal formado no debe tumbar el ciclo de TODAS las anonimizaciones: se rechaza esta config."""
    if comp is None:
        return
    if not isinstance(comp, dict) or set(comp) - {"min_workers", "max_workers", "worker_type", "execution_class", "timeout_min"}:
        raise PlanError("compute: objeto con min_workers, max_workers, worker_type, execution_class y timeout_min")
    if comp.get("worker_type", "G.1X") not in WORKER_TYPES or comp.get("execution_class", "STANDARD") not in ("STANDARD", "FLEX"):
        raise PlanError("compute: worker_type o execution_class inválido")
    for k, lo, hi in (("min_workers", 2, 100), ("max_workers", 2, 100), ("timeout_min", 1, 2880)):
        v = comp.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi):
            raise PlanError(f"compute.{k}: entero entre {lo} y {hi}")


def check_config(cfg: dict) -> None:
    """Lanza PlanError si la config no es ejecutable de forma segura. No evalúa tags ni advertencias (eso es del CLI)."""
    if not isinstance(cfg, dict) or cfg.get("version") != 1:
        raise PlanError("config: version debe ser 1")
    check_tabla(cfg.get("nombre"))
    src, tgt, priv = cfg.get("source"), cfg.get("target"), cfg.get("privacy")
    if not isinstance(src, dict) or not isinstance(tgt, dict) or not isinstance(priv, dict):
        raise PlanError("config: faltan source, target o privacy")
    if src.get("layer") not in LAYERS:
        raise PlanError(f"source.layer inválida {src.get('layer')!r} (válidas: {', '.join(LAYERS)})")
    source_root(cfg)
    target_root(cfg)
    marker_name(cfg)
    parts = list(src.get("partitions") or [])
    if not all(isinstance(p, str) and _PART_RE.fullmatch(p) for p in parts) or len(set(parts)) != len(parts):
        raise PlanError("source.partitions: nombres válidos y sin repetir")
    kv = priv.get("key_version")
    if isinstance(kv, bool) or not isinstance(kv, int) or kv < 1:
        raise PlanError("privacy.key_version: entero ≥ 1 (siempre explícita)")
    if priv.get("on_unlisted_column", "drop") not in ("drop", "fail"):
        raise PlanError("privacy.on_unlisted_column: drop o fail")
    if not isinstance(priv.get("require_classification", False), bool):
        raise PlanError("privacy.require_classification: booleano")
    check_compute(cfg.get("compute"))
    table = tgt.get("catalog", {}).get("table") if isinstance(tgt.get("catalog"), dict) else None
    check_tabla(table, "target.catalog.table")
    cols = cfg.get("columns")
    if not isinstance(cols, list) or not cols or not all(isinstance(c, dict) for c in cols):
        raise PlanError("columns: lista no vacía de reglas")
    all_names = [c.get("name") for c in cols]
    if len(set(map(str, all_names))) != len(all_names):
        raise PlanError("columns: nombres repetidos")
    names, outs = [], {}
    for c in cols:
        n = c.get("name")
        if not isinstance(n, str) or not _COL_RE.fullmatch(n):
            raise PlanError(f"columns: nombre inválido {n!r}")
        names.append(n)
        a = c.get("action")
        if a not in ACTIONS:
            raise PlanError(f"columns.{n}: acción inválida {a!r} (válidas: {', '.join(ACTIONS)})")
        if c.get("type") is not None and not (isinstance(c["type"], str) and _TYPE_RE.fullmatch(c["type"])):
            raise PlanError(f"columns.{n}: type inválido {c.get('type')!r}")
        cls = c.get("classification")
        if cls is not None and cls not in CLASSES:
            raise PlanError(f"columns.{n}: classification inválida {cls!r}")
        if a == "keep" and cls in ("pii", "sensible"):
            raise PlanError(f"columns.{n}: clasificada '{cls}' no puede quedar en keep")
        if priv.get("require_classification") and n not in parts:
            if cls is None:
                raise PlanError(f"columns.{n}: privacy.require_classification exige declarar `classification` en cada columna")
            if a == "keep" and cls not in ("publico", "interno"):
                raise PlanError(f"columns.{n}: con require_classification un keep solo puede ser publico o interno")
        if n in parts and a != "keep":
            raise PlanError(f"columns.{n}: es partición y no admite action={a}")
        if a == "redact" and not isinstance(c.get("value"), str):
            raise PlanError(f"columns.{n}: redact exige value (texto)")
        if a == "hash":
            if not isinstance(c.get("domain"), str) or not K.DOMAIN_RE.fullmatch(c["domain"]):
                raise PlanError(f"columns.{n}: hash exige domain válido")
            if c.get("isolation", "project") not in K.ISOLATIONS:
                raise PlanError(f"columns.{n}: isolation inválido")
            check_normalizer(c.get("normalizer"), f"columns.{n}.normalizer")
            if c.get("as") is not None and not (isinstance(c["as"], str) and _COL_RE.fullmatch(c["as"])):
                raise PlanError(f"columns.{n}: as inválido")
        out = None if a == "drop" else (c.get("as") or n)
        if out is not None:
            if out in outs:
                raise PlanError(f"columns: la salida '{out}' la producen '{outs[out]}' y '{n}'")
            outs[out] = n
            if out in parts and out != n:
                raise PlanError(f"columns.{n}: as='{out}' es una partición")


# ---- plan ----
@dataclass
class Item:
    nombre: str
    partition_key: str
    values: dict
    layer: str
    source_bucket: str
    source_prefix: str
    marker_key: str | None
    fingerprint: str
    target_bucket: str
    target_prefix: str
    config: dict
    config_version_id: str = ""
    force: bool = False


@dataclass
class Plan:
    run_id: str
    env: str
    project: str
    job_name: str
    tags: dict
    logs_bucket: str
    buckets: dict
    secret_name: str
    alerts_topic_arn: str | None = None
    metrics_db: str | None = None
    worker_type: str | None = None
    workers: int | None = None
    threads: int = 4
    items: list[Item] = field(default_factory=list)


def parse_plan(text: str) -> Plan:
    try:
        d = json.loads(text)
    except (ValueError, TypeError):
        raise PlanError("el plan no es JSON válido") from None
    if not isinstance(d, dict) or d.get("version") != PLAN_VERSION or d.get("kind") != "anon":
        raise PlanError(f"plan no soportado: se espera kind='anon' version={PLAN_VERSION}")
    for k in ("run_id", "env", "project", "logs_bucket", "buckets", "secret", "items"):
        if k not in d:
            raise PlanError(f"plan sin campo '{k}'")
    if not isinstance(d["run_id"], str) or not _RUN_RE.fullmatch(d["run_id"]):
        raise PlanError("plan: run_id inválido")
    b = d["buckets"]
    if not isinstance(b, dict) or set(b) - {"landing", "staging", "analytics", "logs_qa"}:
        raise PlanError("plan: 'buckets' solo admite landing, staging, analytics y logs_qa")
    if not all(isinstance(v, str) and _BUCKET_RE.fullmatch(v) for v in b.values()):
        raise PlanError("plan: nombre de bucket inválido")
    if "analytics" not in b or "logs_qa" not in b or not set(b) & set(LAYERS):
        raise PlanError("plan: 'buckets' debe tener analytics, logs_qa y al menos una capa de origen")
    if d["logs_bucket"] != b["logs_qa"]:
        raise PlanError("plan: logs_bucket no coincide con buckets.logs_qa")
    if len(set(b.values())) != len(b):
        raise PlanError("plan: dos roles apuntan al mismo bucket")
    secret = d["secret"]
    if not isinstance(secret, dict) or set(secret) != {"name"} or not isinstance(secret["name"], str) \
            or not _SECRET_RE.fullmatch(secret["name"]):
        raise PlanError("plan: 'secret' debe ser {name} con un nombre cg3/… (el plan nunca lleva material de llave)")
    if not isinstance(d["items"], list) or not d["items"]:
        raise PlanError("plan sin items")
    plan = Plan(run_id=d["run_id"], env=d["env"], project=d["project"], job_name=d.get("job_name", ""), tags=d.get("tags", {}),
                logs_bucket=d["logs_bucket"], buckets=dict(b), secret_name=secret["name"],
                alerts_topic_arn=d.get("alerts_topic_arn"), metrics_db=d.get("metrics_db"),
                worker_type=d.get("worker_type"), workers=d.get("workers"))
    th = d.get("threads", 4)
    if isinstance(th, bool) or not isinstance(th, int) or not 1 <= th <= 16:
        raise PlanError("plan: threads debe ser un entero entre 1 y 16")
    plan.threads = th
    seen: set[tuple[str, str]] = set()
    targets: dict[str, str] = {}               # nombre -> prefijo de salida (una anonimización no puede escribir sobre el de otra)
    for t in d["items"]:
        for k in ("nombre", "partition_key", "values", "layer", "source_bucket", "source_prefix", "target_bucket", "config"):
            if k not in t:
                raise PlanError(f"item sin campo '{k}': {t.get('nombre')}")
        n, cfg = check_tabla(t["nombre"]), t["config"]
        check_config(cfg)
        if cfg["nombre"] != n:
            raise PlanError(f"{n}: la config no corresponde a la anonimización del item")
        layer = t["layer"]
        if layer not in LAYERS or layer not in b or cfg["source"]["layer"] != layer:
            raise PlanError(f"{n}: la capa '{layer}' no está habilitada en el plan o no es la de la config")
        if t["source_bucket"] != b[layer] or t["target_bucket"] != b["analytics"]:
            raise PlanError(f"{n}: los buckets del item deben ser {layer} y analytics del plan")
        sp = source_partition_prefix(cfg, t["values"])
        if t["source_prefix"].strip("/") != sp:
            raise PlanError(f"{n}: source_prefix no corresponde a source.prefix y las particiones")
        mk = marker_name(cfg)
        expected = f"{sp}/{mk}" if mk else None
        if t.get("marker_key") != expected:
            raise PlanError(f"{n}: marker_key no corresponde al marcador de la config")
        if not isinstance(t["partition_key"], str) or not _PK_RE.fullmatch(t["partition_key"]) \
                or t["partition_key"] != partition_key_from_folder(partition_dir(list(cfg["source"].get("partitions") or []), t["values"])):
            raise PlanError(f"{n}: partition_key no corresponde a las particiones")
        tp = target_root(cfg)
        for other, op in targets.items():
            if other != n and prefixes_overlap(tp, op):
                raise PlanError(f"{n}: target.prefix '{tp}' se solapa con el de '{other}'")
        targets[n] = tp
        if t.get("target_prefix", target_partition_prefix(cfg, t["values"])).strip("/") != target_partition_prefix(cfg, t["values"]):
            raise PlanError(f"{n}: target_prefix no corresponde a target.prefix y las particiones")
        ident = (n, t["partition_key"])
        if ident in seen:
            raise PlanError(f"item duplicado en el plan: {ident}")
        seen.add(ident)
        plan.items.append(Item(
            nombre=n, partition_key=t["partition_key"], values=dict(t["values"]), layer=layer, source_bucket=t["source_bucket"],
            source_prefix=sp, marker_key=expected, fingerprint=str(t.get("fingerprint", "")), target_bucket=t["target_bucket"],
            target_prefix=target_partition_prefix(cfg, t["values"]), config=cfg,
            config_version_id=str(t.get("config_version_id", "")), force=bool(t.get("force", False))))
    return plan
