-- Tablas Athena de métricas de la anonimización (base {anon_metrics_db}). `cg3 anon bootstrap` las crea con IF NOT EXISTS.
-- Los placeholders {anon_metrics_db} y {logs_bucket} los reemplaza el CLI. Particionadas solo por fecha (partition projection).
-- No contienen valores de datos ni material de llave.

CREATE EXTERNAL TABLE IF NOT EXISTS {anon_metrics_db}.anon_runs (
  run_id string, job_name string, tags map<string,string>, env string, project string, estado string, items_total int,
  items_ok int, items_skipped int, items_failed int, duration_s double, dpu_seconds double, started_at timestamp,
  finished_at timestamp, error string
)
PARTITIONED BY (fecha date)
STORED AS PARQUET
LOCATION 's3://{logs_bucket}/cg3/metrics/anon_runs/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.fecha.type'='date', 'projection.fecha.range'='2025-01-01,NOW',
  'projection.fecha.format'='yyyy-MM-dd', 'storage.location.template'='s3://{logs_bucket}/cg3/metrics/anon_runs/fecha=${fecha}/');

CREATE EXTERNAL TABLE IF NOT EXISTS {anon_metrics_db}.anon_partitions (
  run_id string, nombre string, particion string, layer string, fingerprint string, config_version_id string,
  key_version int, estado string, rows_in bigint, rows_out bigint, unlisted_dropped int, leak_findings int, audit string,
  duration_s double, error string, created_at timestamp
)
PARTITIONED BY (fecha date)
STORED AS PARQUET
LOCATION 's3://{logs_bucket}/cg3/metrics/anon_partitions/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.fecha.type'='date', 'projection.fecha.range'='2025-01-01,NOW',
  'projection.fecha.format'='yyyy-MM-dd', 'storage.location.template'='s3://{logs_bucket}/cg3/metrics/anon_partitions/fecha=${fecha}/');

CREATE EXTERNAL TABLE IF NOT EXISTS {anon_metrics_db}.anon_columns (
  run_id string, nombre string, particion string, columna string, salida string, accion string, dominio string,
  normalizador string, clasificacion string, filas bigint, nulos bigint, distintos bigint, created_at timestamp
)
PARTITIONED BY (fecha date)
STORED AS PARQUET
LOCATION 's3://{logs_bucket}/cg3/metrics/anon_columns/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.fecha.type'='date', 'projection.fecha.range'='2025-01-01,NOW',
  'projection.fecha.format'='yyyy-MM-dd', 'storage.location.template'='s3://{logs_bucket}/cg3/metrics/anon_columns/fecha=${fecha}/');
