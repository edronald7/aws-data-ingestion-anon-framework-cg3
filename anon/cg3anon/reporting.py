"""Tablas de métricas de la anonimización en logs-qa (`cg3/metrics/anon_*`). Esquemas ↔ `infra/anon_metrics_tables.sql` (una
prueba verifica la paridad). Ninguna columna contiene valores de datos ni material de llave."""
from __future__ import annotations

from pyspark.sql import SparkSession
from pyspark.sql import types as T

S, L, D, I, TS = T.StringType(), T.LongType(), T.DoubleType(), T.IntegerType(), T.TimestampType()
MAP = T.MapType(S, S)

ANON_RUNS_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("run_id", S), ("job_name", S), ("tags", MAP), ("env", S), ("project", S), ("estado", S), ("items_total", I),
    ("items_ok", I), ("items_skipped", I), ("items_failed", I), ("duration_s", D), ("dpu_seconds", D), ("started_at", TS),
    ("finished_at", TS), ("error", S), ("fecha", T.DateType())]])
ANON_PARTITIONS_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("run_id", S), ("nombre", S), ("particion", S), ("layer", S), ("fingerprint", S), ("config_version_id", S), ("key_version", I),
    ("estado", S), ("rows_in", L), ("rows_out", L), ("unlisted_dropped", I), ("leak_findings", I), ("audit", S),
    ("duration_s", D), ("error", S), ("created_at", TS), ("fecha", T.DateType())]])
ANON_COLUMNS_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("run_id", S), ("nombre", S), ("particion", S), ("columna", S), ("salida", S), ("accion", S), ("dominio", S),
    ("normalizador", S), ("clasificacion", S), ("filas", L), ("nulos", L), ("distintos", L), ("created_at", TS),
    ("fecha", T.DateType())]])

DPU_PER_WORKER = {"G.025X": 0.25, "G.1X": 1, "G.2X": 2, "G.4X": 4, "G.8X": 8}


def dpu_seconds(duration_s: float, worker_type: str | None, workers: int | None) -> float | None:
    """Estimación para showback (duración × workers × DPU por worker); no incluye el arranque del job de Glue."""
    if not worker_type or not workers:
        return None
    return round(duration_s * workers * DPU_PER_WORKER.get(worker_type, 1), 1)


def write_table(spark: SparkSession, storage, bucket: str, name: str, rows: list[dict], schema: T.StructType) -> None:
    if not rows:
        return
    df = spark.createDataFrame([tuple(r.get(f.name) for f in schema.fields) for r in rows], schema)
    path = storage.uri(bucket, f"cg3/metrics/{name}")
    df.write.mode("append").option("compression", "snappy").partitionBy("fecha").parquet(path)
