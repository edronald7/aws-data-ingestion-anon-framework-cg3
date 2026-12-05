"""Lectura, tipado y validación con Spark. Todo por DataFrame; sin I/O de estado."""
from __future__ import annotations

import re

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

from cg3job.plan import Item, PlanError, filename_date_format, item_kind

CORRUPT = "_cg3_corrupt"
ERRORS = "_cg3_errors"
SRC_FILE = "_cg3_file"
_NULL_SENTINEL = "\u0001__CG3_NO_NULL__\u0001"
_DEC = re.compile(r"^decimal\((\d+),(\d+)\)$")
DEFAULT_DATE = "yyyy-MM-dd"
DEFAULT_TS = "yyyy-MM-dd HH:mm:ss"


def configure(spark: SparkSession) -> None:
    spark.conf.set("spark.sql.ansi.enabled", "false")
    spark.conf.set("spark.sql.legacy.timeParserPolicy", "CORRECTED")
    spark.conf.set("spark.sql.sources.partitionOverwriteMode", "dynamic")
    spark.conf.set("spark.sql.parquet.outputTimestampType", "TIMESTAMP_MICROS")
    spark.conf.set("spark.sql.session.timeZone", "UTC")


def spark_type(t: str) -> str:
    return t  # los tipos del schema son nombres válidos de cast de Spark SQL


def _spark_paths(item: Item, storage) -> list[str]:
    return [storage.uri(item.source_bucket, f["key"]) for f in item.files]


def read_raw(spark: SparkSession, item: Item, storage) -> tuple[DataFrame, list[str], bool, dict]:
    """Devuelve (df con columnas de texto nombradas como el schema, columnas extra, from_text, drift)."""
    cfg = item.config
    fmt = cfg.get("format", {})
    cols = cfg["schema"]
    kind = item_kind(item)
    paths = _spark_paths(item, storage)
    drift = {"missing": [], "extra": []}

    if kind == "text":
        if fmt.get("skip_rows", 0):
            raise PlanError("format.skip_rows no está soportado aún por el job (fase posterior)")
        opts = dict(sep=fmt.get("separator", ","), encoding=fmt.get("encoding", "UTF-8"),
                    quote=fmt.get("quote", '"'), nullValue=_NULL_SENTINEL, emptyValue="",
                    mode="PERMISSIVE", columnNameOfCorruptRecord=CORRUPT, multiLine=False)
        header = fmt.get("header", True)
        expected = [c.get("source_name", c["name"]) for c in cols]
        extra: list[str] = []
        if header:
            head_cols = spark.read.csv(paths[0], header=True, sep=opts["sep"], encoding=opts["encoding"],
                                       quote=opts["quote"]).columns
            drift["missing"] = [n for n in expected if n not in head_cols]
            drift["extra"] = [n for n in head_cols if n not in expected]
            if drift["missing"]:
                raise PlanError(f"cabecera: faltan columnas {drift['missing']}")
            mode = cfg.get("schema_drift", "fail")
            if drift["extra"] and mode == "fail":
                raise PlanError(f"cabecera: columnas no esperadas {drift['extra']} (schema_drift=fail)")
            names = head_cols
            if drift["extra"] and mode == "evolve":
                extra = drift["extra"]
        else:
            names = expected
        schema = T.StructType([T.StructField(n, T.StringType(), True) for n in names]
                              + [T.StructField(CORRUPT, T.StringType(), True)])
        df = spark.read.csv(paths, schema=schema, header=header, **opts)
        df = df.withColumn(SRC_FILE, F.input_file_name())
        # renombrar source_name -> name
        for c in cols:
            sn = c.get("source_name", c["name"])
            if sn != c["name"]:
                df = df.withColumnRenamed(sn, c["name"])
        return df, extra, True, drift

    # parquet / json: columnas ya tipadas; se castean directo
    df = spark.read.parquet(*paths) if kind == "parquet" else spark.read.json(paths)
    df = df.withColumn(SRC_FILE, F.input_file_name()).withColumn(CORRUPT, F.lit(None).cast("string"))
    for c in cols:
        sn = c.get("source_name", c["name"])
        if sn not in df.columns:
            drift["missing"].append(sn)
        elif sn != c["name"]:
            df = df.withColumnRenamed(sn, c["name"])
    if drift["missing"]:
        raise PlanError(f"origen: faltan columnas {drift['missing']}")
    return df, [], False, drift


def _typed(raw: F.Column, t: str, from_text: bool, fmt: dict) -> F.Column:
    """Expresión ya tipada; NULL si el valor no es válido para el tipo (se distingue luego de NULL original)."""
    if not from_text:
        return raw.cast(t)
    s = F.trim(raw)
    if t == "string":
        return raw
    if t in ("int", "bigint"):
        return F.when(s.rlike(r"^[+-]?\d+$"), s.cast(t))
    if t == "boolean":
        low = F.lower(s)
        return F.when(low.isin("true", "1"), F.lit(True)).when(low.isin("false", "0"), F.lit(False))
    if t == "date":
        return F.to_date(s, fmt.get("date_format", DEFAULT_DATE))
    if t == "timestamp":
        return F.to_timestamp(s, fmt.get("timestamp_format", DEFAULT_TS))
    if t == "double" or _DEC.match(t):
        return s.cast(t)
    raise PlanError(f"tipo no soportado: {t}")


def type_and_validate(df: DataFrame, item: Item, from_text: bool, extra: list[str]) -> DataFrame:
    """Castea, calcula `_cg3_errors` (array de 'col:motivo'). Conserva columnas crudas como `<col>__raw`."""
    cfg = item.config
    fmt = cfg.get("format", {})
    nulls = fmt.get("null_values", [""]) if from_text else []
    checks, out = [], []
    for c in cfg["schema"]:
        n, t = c["name"], c["type"]
        raw = F.col(n)
        if from_text and nulls:
            raw = F.when(raw.isin(nulls), F.lit(None).cast("string")).otherwise(raw)
        typed = _typed(raw, t, from_text, fmt)
        checks.append(F.when(raw.isNotNull() & typed.isNull(), F.lit(f"{n}:tipo_{t}")))
        if c.get("nullable", True) is False:
            checks.append(F.when(raw.isNull(), F.lit(f"{n}:nulo")))
        out.append(typed.alias(n))
    checks.append(F.when(F.col(CORRUPT).isNotNull(), F.lit("fila:malformada")))
    originals = {n: F.col(n).alias(f"{n}__raw") for n in [c["name"] for c in cfg["schema"]] + extra}
    originals_cols = list(originals.values())
    err = F.filter(F.array(*checks), lambda x: x.isNotNull()).alias(ERRORS)
    return df.select(*out, *[F.col(e) for e in extra], err, F.col(SRC_FILE), F.col(CORRUPT),
                     *originals_cols)


def add_partition_columns(df: DataFrame, item: Item) -> tuple[DataFrame, list[str]]:
    """Agrega columnas de partición from=filename (y registra from=column). Devuelve (df, nombres para partitionBy)."""
    cfg = item.config
    by: list[str] = []
    for p in cfg.get("partitions", []):
        n, t = p["name"], p["type"]
        if p["from"] == "filename":
            rx = p["pattern"]
            raw = F.regexp_extract(F.col(SRC_FILE), rx, 0)
            if t == "date":
                fmt = p.get("date_format")
                if not fmt:
                    sample = re.search(rx, item.files[0]["key"].split("/")[-1])
                    if not sample:
                        raise PlanError(f"partición {n}: el patrón no calza con '{item.files[0]['key']}'")
                    fmt = filename_date_format(sample.group(0))
                col = F.to_date(raw, fmt)
            elif t == "int":
                col = raw.cast("int")
            else:
                col = raw
            df = df.withColumn(n, F.when(raw != "", col))
            by.append(n)
        elif p["from"] == "column":
            by.append(n)
    return df, by


def partition_errors(df: DataFrame, by: list[str]) -> DataFrame:
    """Una fila sin valor de partición no se puede ubicar: se rechaza."""
    for n in by:
        df = df.withColumn(ERRORS, F.when(F.col(n).isNull(), F.array_union(F.col(ERRORS), F.array(F.lit(f"{n}:particion_nula")))).otherwise(F.col(ERRORS)))
    return df
