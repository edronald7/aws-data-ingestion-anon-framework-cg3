"""Transformación de una partición: lista blanca, acciones y tipos. Solo Spark y funciones nativas (sin UDF, sin pandas).

Salida: un DataFrame con las columnas de salida (en el orden de la config) y, aparte, columnas auxiliares `_cg3_*` que solo usa la
auditoría (normalizado y original de cada columna `hash`). La subllave viaja como datos (broadcast), nunca como literal.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from pyspark.sql import DataFrame, SparkSession, functions as F

from cg3anon import exprs as E
from cg3anon import keys as K
from cg3anon.manifest import SecretLeak
from cg3anon.plan import Item

HASH_TYPES = ("string", "tinyint", "smallint", "int", "bigint", "decimal", "date", "timestamp", "boolean")
AUX = "_cg3_"


class TransformError(ValueError):
    """La partición no se puede transformar con la config (columna faltante o tipo no soportado, o columnas no listadas con fail)."""


def configure(spark: SparkSession) -> None:
    spark.conf.set("spark.sql.ansi.enabled", "false")
    spark.conf.set("spark.sql.caseSensitive", "true")                    # nombres exactos: ninguna columna entra por otra de distinta caja
    spark.conf.set("spark.sql.session.timeZone", "UTC")                  # fecha/hora -> texto estable (entrada del token)
    spark.conf.set("spark.sql.parquet.outputTimestampType", "TIMESTAMP_MICROS")


@dataclass
class HashCol:
    name: str
    out: str
    idx: int                 # posición en `subkeys`
    spec: object             # normalizador
    norm: str                # columna auxiliar con el valor normalizado
    orig: str                # columna auxiliar con el original como texto
    tok: str                 # columna auxiliar con el token


@dataclass
class Transformed:
    df: DataFrame                          # salida + auxiliares
    out_cols: list[str]
    out_types: dict[str, str]
    actions: dict[str, str]                # salida -> acción (keep|redact|hash)
    hash_cols: list[HashCol]
    scan_cols: list[str]                   # columnas keep de texto para el escaneo de fugas
    unlisted: list[str]
    subkeys: list[bytes] = field(repr=False, default_factory=list)


def _dtype_base(t: str) -> str:
    return t.split("(")[0]


def _norm_type(t: str) -> str:
    """Spark informa `timestamp_ntz` donde la config dice `timestamp`; fuera de eso, el texto del tipo es el mismo."""
    return {"timestamp_ntz": "timestamp"}.get(t, t)


def build(spark: SparkSession, src: DataFrame, item: Item, master) -> Transformed:
    cfg = item.config
    parts = list(cfg["source"].get("partitions") or [])
    cols = [c for c in cfg["columns"] if c["name"] not in parts]       # una partición solo puede ser keep: va en la ruta, no hay nada que aplicar
    by_name = {c["name"]: c for c in cols}
    src = src.drop(*[p for p in parts if p in src.columns])             # las particiones viven en la ruta, no dentro del archivo
    types = dict(src.dtypes)
    present = list(src.columns)
    reserved = sorted(c for c in present if c.startswith(AUX))
    if reserved:            # una columna del origen con nombre de auxiliar pisaría la del job (y dejaría pasar el original de un hash)
        raise TransformError(f"el origen tiene columnas con el prefijo reservado '{AUX}': {reserved}")

    missing = [n for n, c in by_name.items() if c["action"] != "drop" and n not in present]
    if missing:
        raise TransformError(f"columnas configuradas que no existen en el origen: {sorted(missing)}")
    unlisted = [c for c in present if c not in by_name]
    if unlisted and cfg["privacy"].get("on_unlisted_column", "drop") == "fail":
        raise TransformError(f"columnas del origen sin regla (privacy.on_unlisted_column=fail): {sorted(unlisted)}")
    for c in cols:
        declared = c.get("type")
        if declared and c["action"] != "drop" and _norm_type(declared) != _norm_type(types[c["name"]]):
            raise TransformError(f"columns.{c['name']}: el tipo declarado ({declared}) no coincide con el del origen ({types[c['name']]}): "
                                 "el origen cambió de schema")
        if c["action"] == "hash" and _dtype_base(types[c["name"]]) not in HASH_TYPES:
            raise TransformError(f"columns.{c['name']}: el tipo {types[c['name']]} no es estable como texto para hash "
                                 f"(válidos: {', '.join(HASH_TYPES)})")

    table = cfg["target"]["catalog"]["table"]
    version = cfg["privacy"]["key_version"]
    sk_index: dict[tuple, int] = {}
    subkeys: list[bytes] = []
    for c in cols:
        if c["action"] == "hash":
            k = (c["domain"], c.get("isolation", "project"))
            if k not in sk_index:
                sk_index[k] = len(subkeys)
                subkeys.append(master.subkey(version, k[0], table=table, isolation=k[1]))

    d = src
    pairs: list[tuple[str, str]] = []
    if subkeys:
        kf, pairs = E.key_frame(spark, subkeys)
        d = d.crossJoin(F.broadcast(kf))
    hashes: list[HashCol] = []
    exprs, out_cols, out_types, actions = [], [], {}, {}
    for c in cols:
        a, n = c["action"], c["name"]
        if a == "drop":
            continue
        out = c.get("as") or n
        out_cols.append(out)
        actions[out] = a
        if a == "keep":
            exprs.append(F.col(f"`{n}`").alias(out))
            out_types[out] = types[n]
        elif a == "redact":
            exprs.append(F.lit(c["value"]).alias(out))
            out_types[out] = "string"
        else:
            i = len(hashes)
            idx = sk_index[(c["domain"], c.get("isolation", "project"))]
            h = HashCol(n, out, idx, c.get("normalizer"), f"{AUX}n{i}", f"{AUX}o{i}", f"{AUX}t{i}")
            ki, ko = pairs[idx]
            d = (d.withColumn(h.orig, F.col(f"`{n}`").cast("string"))
                  .withColumn(h.norm, E.normalize_col(F.col(f"`{n}`"), h.spec))
                  .withColumn(h.tok, E.token_col(F.col(h.norm), F.col(ki), F.col(ko))))
            exprs.append(F.col(h.tok).alias(out))
            out_types[out] = "string"
            hashes.append(h)
    aux = [F.col(x) for h in hashes for x in (h.norm, h.orig)]
    df = d.select(*exprs, *aux)
    scan = [c["name"] for c in cols if c["action"] == "keep" and types[c["name"]] == "string"]
    # las columnas keep de texto se escanean por su nombre de salida
    scan = [(by_name[n].get("as") or n) for n in scan]
    return Transformed(df=df, out_cols=out_cols, out_types=out_types, actions=actions, hash_cols=hashes, scan_cols=scan,
                       unlisted=sorted(unlisted), subkeys=subkeys)


def check_plan_clean(df: DataFrame, subkeys: list[bytes]) -> None:
    """Defensa en profundidad: si la subllave o sus bloques ipad/opad aparecen en el texto del plan (UI de Spark, registros de
    eventos), se aborta ANTES de ejecutar. El mensaje no cita la llave."""
    text = df._jdf.queryExecution().toString().lower()
    for k in subkeys:
        ipad, opad = K.hmac_pads(k)
        if any(x.hex()[:32] in text for x in (k, ipad, opad)):
            raise SecretLeak("la subllave aparece en el plan de Spark: no se ejecuta")
