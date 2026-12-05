# 05 — Job Glue `cg3_ingest` (fases 2 y 4)

Código en [`job/`](../job/). Un mismo script sirve a todos los jobs `cg3_ingest_<hash8>` (uno por conjunto de tags). Recibe un `plan.json` y procesa varias tablas en una sola aplicación Spark.

## 1. Flujo por unidad de trabajo (tabla + partición)

```mermaid
flowchart TD
    A[Item del plan] --> B[Leer archivos listados<br/>csv/txt con .gz, parquet o json]
    B --> C[Validar cabecera vs schema<br/>schema_drift fail/warn/evolve]
    C --> D[Tipar columnas y calcular errores por fila]
    D --> Q[Métricas y reglas de calidad<br/>sobre las filas válidas, ver doc 03]
    Q --> E{Violación con on_violation = fail?}
    E -->|sí| X[Escribir rechazos y terminar FAILED<br/>sin publicar]
    E -->|no| W[Escribir filas válidas en landing<br/>overwrite de la partición]
    W --> R[Rechazos en logs-qa<br/>con errores y fila cruda]
    R --> M[_CG3_SUCCESS por partición<br/>+ manifiesto en logs-qa/state]
    M --> V[Evento cg3.ingesta.completada]
    V --> L[Borrar lock]
```

Cada item corre en un hilo (`threads` del plan) sobre la misma aplicación Spark. Un fallo en un item no afecta a los demás.

## 2. Contrato `plan.json` (versión 1)

Lo escribe el Planner (fase 3) en `s3://<project>-logs-qa-<env>/cg3/batches/<run_id>/plan.json`; el job recibe `--plan_uri`.

```json
{
  "version": 1, "run_id": "jr_abc", "env": "prd", "job_name": "cg3_ingest_b1c567a8",
  "tags": {"centro_costo": "cc-1234", "...": "..."},
  "threads": 6, "logs_bucket": "<project>-logs-qa-prd",
  "alerts_topic_arn": "arn:aws:sns:us-east-1:123456789012:cg3-alerts-prd",
  "mode": "lote", "worker_type": "G.1X", "workers": 10,
  "buckets": {"input": "<project>-input-prd", "landing": "<project>-landing-prd", "logs_qa": "<project>-logs-qa-prd"},
  "tables": [{
    "tabla": "ventas_diarias", "partition_key": "20250531",
    "values": {"periodo": "2025-05-31"},
    "files": [{"key": "ventas_diarias/20250531/part-0001.csv.gz", "size": 1048576, "etag": "…"}],
    "fingerprint": "sha256:…", "force": false,
    "source_bucket": "<project>-input-prd", "target_bucket": "<project>-landing-prd",
    "config": { "...": "config.yaml ya parseado, con ${env} resuelto" }
  }]
}
```

- `buckets` (**obligatorio**): los únicos buckets permitidos. `parse_plan` rechaza el plan completo si `logs_bucket` no coincide, si un item usa otro bucket, si `tabla` no cumple `^[a-z][a-z0-9_]{1,62}$` o no coincide con su config, si `target.prefix` es vacío, tiene `..`, empieza por `cg3/` o se solapa con el de otra tabla del plan, o si un archivo no cuelga de `source.prefix` ([02 §7b](02-modelo-config-s3.md)). Es una defensa en profundidad: el Planner ya valida las configs.
- `alerts_topic_arn`, `mode`, `worker_type`, `workers` (opcionales): los usa la fase 4 para alertas SNS y para estimar `dpu_seconds` (workers máximos × DPU por tipo).
- `partition_key`: nombre seguro (`[\w=.-]+`) para estado y lock; único por tabla dentro del plan.
- `values`: valores de las particiones `from: path`, en ISO para fechas. Para particiones `filename`/`column` va vacío.
- `files`: lista exacta de archivos del fingerprint; el job lee **solo** esos (no lista el prefijo).
- La config va embebida: el job no depende de PyYAML ni de leer `artifacts`.

## 3. Salidas

| Qué | Dónde |
|---|---|
| Parquet válido | `landing/<target.prefix>/<part>=<valor>/…` (+ `cg_ingest_date` si `add_ingest_date`); las columnas de partición no van dentro del archivo |
| Marcador y manifiesto | `landing/…/<partición>/_CG3_SUCCESS` (copia del manifiesto) y `logs-qa/cg3/state/<tabla>/<partition_key>.json` |
| Rechazos | `logs-qa/cg3/rejected/<tabla>/<partition_key>/<run_id>/` con las columnas crudas, `archivo_origen`, `fila_cruda` y `errores` |
| Resumen | `logs-qa/cg3/batches/<run_id>/result.json` (estado por item: `SUCCEEDED`/`FAILED`; global `SUCCEEDED`/`PARTIAL`/`FAILED`) |
| Métricas y calidad | `logs-qa/cg3/metrics/{ingesta_metrics,quality_results,run_tables,runs}/fecha=…` (ver [03-metricas-calidad.md](03-metricas-calidad.md)) |
| Alertas | SNS al `alerts_topic_arn` del plan (violaciones, items fallidos, schema drift) |
| Evento | EventBridge `source=cg3`, `detail-type=cg3.ingesta.completada` por partición escrita |

Códigos de error por fila: `col:tipo_<tipo>` (valor no convertible), `col:nulo` (nulo en columna `nullable: false`), `fila:malformada` (nº de columnas distinto), `<partición>:particion_nula`.

## 4. Garantías y decisiones
- **Idempotencia**: reprocesar una partición reemplaza su contenido; el manifiesto y `_CG3_SUCCESS` se escriben al final. Una partición sin `_CG3_SUCCESS` no debe ser consumida.
- **Escritura**:
  - Si todas las particiones vienen del path (caso común) se escribe **directo al directorio de la partición** con `overwrite`, sin `partitionBy`. Así los hilos no comparten el directorio `_temporary` del committer.
  - Si hay particiones `filename`/`column` se usa `partitionBy` + overwrite dinámico, **serializado por tabla** con un lock en memoria. Solo se reemplazan las particiones presentes en el lote.
- **Estado final del job**: si algún item falla, el job termina con error (código 1) para que Glue alerte; el detalle por tabla está en `result.json`. Los items exitosos conservan su resultado.
- **Lock**: lo crea el Planner; el job lo borra siempre (`finally`).
- **Tipado**: `ansi=false`, `timeParserPolicy=CORRECTED`. Enteros y booleanos se validan con regex/lista antes del cast para no aceptar `1.5` como entero. Los valores de `format.null_values` se convierten en nulos antes de tipar; Spark no interpreta vacíos como nulos por su cuenta (se desactiva `nullValue`).
- **Fechas en nombre de archivo**: el formato se detecta (`yyyyMMdd`, `yyyy-MM-dd`, `yyyy_MM_dd`, `yyyyMM`) o se indica con `partitions[].date_format`.
- **Parquet y JSON como origen**: las columnas se castean directamente al tipo del schema (sin parseo de texto).

## 5. Límites conocidos (fase 2)
1. **Fuera de alcance** (decisión): `format.skip_rows` y archivos `.zip`. El schema de la config los rechaza (`cg3 validate` falla); como defensa, el job también falla el item con un mensaje claro si un plan los trae. Si hace falta, preprocesar el archivo origen (recomprimir a `.gz`, quitar filas previas).
2. Con `header: true` los nombres se toman del **primer archivo**; todos los archivos de una partición deben tener el mismo orden de columnas (no se verifica archivo por archivo).
3. Si una partición no produce filas válidas, la partición destino queda vacía (overwrite) y el manifiesto lo refleja. Para frenar una partición con demasiados rechazos use la regla `rejected_pct` con `on_violation: fail`.
4. La escritura directa de la partición usa `overwrite` de Spark: borra el directorio y lo vuelve a escribir, por lo que **no es atómica**. Durante esa ventana (y si el job se cae a mitad) la partición está incompleta y sin `_CG3_SUCCESS`; los consumidores deben leer solo particiones con el marcador, y el Planner reintenta.
5. Probado en local con Spark 3.5.3 y un `Storage` en disco. No se ha ejecutado en Glue ni contra S3 real.

## 6. Cómo probar y empaquetar

```bash
cd job
python3.12 -m venv .venv && . .venv/bin/activate
pip install pyspark==3.5.3 pyyaml        # requiere Java 17/21
PYTHONPATH=. python -m unittest discover -s tests
./build.sh                                # dist/cg3job.zip + dist/cg3_ingest.py
```

Parámetros del job en Glue (los define `cg3 bootstrap` en la fase 3): `--extra-py-files s3://…/cg3job.zip`, `--conf spark.scheduler.mode=FAIR`, `--enable-auto-scaling true`, `--enable-metrics true`, `--enable-spark-ui true --spark-event-logs-path s3://<project>-logs-qa-<env>/cg3/spark-ui/`, versión Glue 5.0.
