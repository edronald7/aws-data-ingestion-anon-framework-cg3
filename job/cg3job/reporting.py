"""Escritura de las tablas de métricas en logs-qa y lectura del historial (todo al final, desde el hilo principal)."""
from __future__ import annotations

from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

S, L, D, DB, I, TS = T.StringType(), T.LongType(), T.DoubleType(), T.BooleanType(), T.IntegerType(), T.TimestampType()
MAP = T.MapType(S, S)

METRICS_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("run_id", S), ("particion", S), ("columna", S), ("tipo", S), ("total_rows", L), ("null_count", L), ("null_pct", D),
    ("empty_count", L), ("approx_distinct", L), ("min_val", S), ("max_val", S), ("mean", D), ("stddev", D), ("p50", D),
    ("p95", D), ("min_len", I), ("max_len", I), ("avg_len", D), ("zero_count", L), ("negative_count", L),
    ("future_count", L), ("true_count", L), ("false_count", L), ("created_at", TS), ("tabla", S), ("fecha", T.DateType())]])
QUALITY_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("run_id", S), ("particion", S), ("rule", S), ("column", S), ("status", S), ("value", S), ("threshold", S),
    ("detail", S), ("severity", S), ("created_at", TS), ("tabla", S), ("fecha", T.DateType())]])
RUN_TABLES_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("run_id", S), ("particion", S), ("tags", MAP), ("estado", S), ("rows_in", L), ("rows_out", L), ("rows_rejected", L),
    ("rejected_pct", D), ("files_in", L), ("bytes_in", L), ("duration_s", D), ("dpu_seconds_prorrata", D),
    ("cost_share_pct", D), ("quality_status", S), ("error", S), ("created_at", TS), ("tabla", S), ("fecha", T.DateType())]])
RUNS_SCHEMA = T.StructType([T.StructField(n, t) for n, t in [
    ("run_id", S), ("job_name", S), ("tags", MAP), ("env", S), ("modo", S), ("tables_total", I), ("tables_ok", I),
    ("tables_failed", I), ("estado", S), ("bytes_in_total", L), ("worker_type", S), ("workers_max", I), ("threads", I),
    ("duration_s", D), ("dpu_seconds", D), ("started_at", TS), ("finished_at", TS), ("error", S), ("fecha", T.DateType())]])

DPU_PER_WORKER = {"G.025X": 0.25, "G.1X": 1, "G.2X": 2, "G.4X": 4, "G.8X": 8}


def dpu_seconds(duration_s: float, worker_type: str | None, workers: int | None) -> float | None:
    """Estimación: duración del trabajo × workers máx × DPU por worker. NO incluye el arranque y cierre del job de Glue
    (~75 s por ejecución medidos en AWS, ~11 % del consumo real en la prueba de carga); con auto scaling los workers
    reales pueden ser menos que el máximo. Sirve para repartir costos (showback), no como cifra de facturación."""
    if not worker_type or not workers:
        return None
    return round(duration_s * workers * DPU_PER_WORKER.get(worker_type, 1), 1)


def write_table(spark: SparkSession, storage, bucket: str, name: str, rows: list[dict], schema: T.StructType,
                partition_by: list[str]) -> None:
    if not rows:
        return
    df = spark.createDataFrame([tuple(r.get(f.name) for f in schema.fields) for r in rows], schema)
    path = storage.uri(bucket, f"cg3/metrics/{name}")
    df.write.mode("append").option("compression", "snappy").partitionBy(*partition_by).parquet(path)


def history_avg(spark: SparkSession, storage, bucket: str, tabla: str, window: int,
                lookback_days: int = 60) -> tuple[float | None, int]:
    """Media de rows_out de las últimas `window` ingestas exitosas de la tabla (desde run_tables).

    Solo lee las particiones `fecha` de los últimos `lookback_days` (poda de particiones)."""
    path = storage.uri(bucket, "cg3/metrics/run_tables")
    try:
        df = spark.read.parquet(path)
    except Exception:
        return None, 0
    since = F.date_sub(F.current_date(), lookback_days)
    rows = (df.filter((F.col("fecha") >= since) & (F.col("tabla") == tabla) & (F.col("estado") == "SUCCEEDED"))
            .orderBy(F.col("created_at").desc()).limit(window)
            .select("rows_out").collect())
    vals = [r["rows_out"] for r in rows if r["rows_out"] is not None]
    return (sum(vals) / len(vals), len(vals)) if vals else (None, 0)
