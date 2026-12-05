-- Tablas Athena de métricas y calidad (base {metrics_db}). `cg3 bootstrap` las crea con IF NOT EXISTS.
-- Los placeholders {metrics_db} y {logs_bucket} los reemplaza el CLI. Particionadas solo por fecha (partition projection).

CREATE EXTERNAL TABLE IF NOT EXISTS {metrics_db}.ingesta_metrics (
  run_id string, particion string, columna string, tipo string, total_rows bigint, null_count bigint,
  null_pct double, empty_count bigint, approx_distinct bigint, min_val string, max_val string, mean double,
  stddev double, p50 double, p95 double, min_len int, max_len int, avg_len double, zero_count bigint,
  negative_count bigint, future_count bigint, true_count bigint, false_count bigint, created_at timestamp, tabla string
)
PARTITIONED BY (fecha date)
STORED AS PARQUET
LOCATION 's3://{logs_bucket}/cg3/metrics/ingesta_metrics/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.fecha.type'='date', 'projection.fecha.range'='2025-01-01,NOW',
  'projection.fecha.format'='yyyy-MM-dd', 'storage.location.template'='s3://{logs_bucket}/cg3/metrics/ingesta_metrics/fecha=${fecha}/');

CREATE EXTERNAL TABLE IF NOT EXISTS {metrics_db}.quality_results (
  run_id string, particion string, rule string, `column` string, status string, value string, threshold string,
  detail string, severity string, created_at timestamp, tabla string
)
PARTITIONED BY (fecha date)
STORED AS PARQUET
LOCATION 's3://{logs_bucket}/cg3/metrics/quality_results/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.fecha.type'='date', 'projection.fecha.range'='2025-01-01,NOW',
  'projection.fecha.format'='yyyy-MM-dd', 'storage.location.template'='s3://{logs_bucket}/cg3/metrics/quality_results/fecha=${fecha}/');

CREATE EXTERNAL TABLE IF NOT EXISTS {metrics_db}.run_tables (
  run_id string, particion string, tags map<string,string>, estado string, rows_in bigint, rows_out bigint,
  rows_rejected bigint, rejected_pct double, files_in bigint, bytes_in bigint, duration_s double,
  dpu_seconds_prorrata double, cost_share_pct double, quality_status string, error string, created_at timestamp, tabla string
)
PARTITIONED BY (fecha date)
STORED AS PARQUET
LOCATION 's3://{logs_bucket}/cg3/metrics/run_tables/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.fecha.type'='date', 'projection.fecha.range'='2025-01-01,NOW',
  'projection.fecha.format'='yyyy-MM-dd', 'storage.location.template'='s3://{logs_bucket}/cg3/metrics/run_tables/fecha=${fecha}/');

CREATE EXTERNAL TABLE IF NOT EXISTS {metrics_db}.runs (
  run_id string, job_name string, tags map<string,string>, env string, modo string, tables_total int, tables_ok int,
  tables_failed int, estado string, bytes_in_total bigint, worker_type string, workers_max int, threads int,
  duration_s double, dpu_seconds double, started_at timestamp, finished_at timestamp, error string
)
PARTITIONED BY (fecha date)
STORED AS PARQUET
LOCATION 's3://{logs_bucket}/cg3/metrics/runs/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.fecha.type'='date', 'projection.fecha.range'='2025-01-01,NOW',
  'projection.fecha.format'='yyyy-MM-dd', 'storage.location.template'='s3://{logs_bucket}/cg3/metrics/runs/fecha=${fecha}/');
