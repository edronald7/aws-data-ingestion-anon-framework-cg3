# 03 — Métricas, calidad y alertas (fase 4)

Código: [`job/cg3job/metrics.py`](../job/cg3job/metrics.py), [`quality.py`](../job/cg3job/quality.py), [`reporting.py`](../job/cg3job/reporting.py), [`alerts.py`](../job/cg3job/alerts.py). DDL de Athena: [`infra/metrics_tables.sql`](../infra/metrics_tables.sql).

## 1. Dónde ocurre

```mermaid
flowchart TD
    A[Filas tipadas y persistidas] --> B[Filas válidas]
    B --> C[Una agregación Spark:<br/>métricas por columna + unicidad exacta]
    C --> D[Historial de run_tables<br/>solo si hay row_count_delta]
    D --> E[Evaluar reglas de calidad]
    E --> F{Violación y on_violation = fail?}
    F -->|sí| G[Escribir rechazos, no publicar partición<br/>item FAILED]
    F -->|no| H[Escribir landing, manifiesto y evento]
    G --> R[Al final del lote, desde el hilo principal:<br/>escribir las 4 tablas de métricas]
    H --> R
    R --> S[Alertas SNS]
```

Las métricas se calculan sobre las **filas válidas** (las rechazadas ya salieron) y **antes** de escribir. Las 4 tablas se escriben una sola vez al final de la ejecución desde el hilo principal (así los hilos no compiten por el mismo directorio de salida). Si falla la escritura de métricas o el envío de alertas, la ingesta no se revierte: queda `report_error` o `alert_errors` en `result.json`.

## 2. Métricas por columna (`ingesta_metrics`)

| Tipo de columna | Métricas |
|---|---|
| Todas | `total_rows`, `null_count`, `null_pct` (0–100), `approx_distinct` (solo `full`) |
| String | `empty_count` (vacíos/espacios, medido sobre el texto original), `min_len`, `max_len`, `avg_len` (solo `full`) |
| Numéricas (`int`, `bigint`, `double`, `decimal`) | `min_val`, `max_val`; en `full`: `mean`, `stddev`, `p50`, `p95` (aproximados), `zero_count`, `negative_count` |
| `date` / `timestamp` | `min_val`, `max_val`; en `full`: `future_count` |
| `boolean` | `true_count`, `false_count` |

`min_val` y `max_val` se guardan como texto. Perfiles (`quality.profile`): `full`, `basic` (solo nulos, mínimo/máximo, vacíos y largos) y `off` (sin métricas por columna). `quality.profile_columns` limita las columnas perfiladas en tablas anchas.

## 3. Tablas de Athena (`cg3_metrics_<slug>_<env>`)

Todas particionadas **solo por `fecha`** con *partition projection* (sin `MSCK REPAIR`). No se particiona por tabla para no generar cientos de particiones diminutas por día; `tabla` es una columna normal. `cg3 bootstrap` las crea con `CREATE … IF NOT EXISTS`. Una prueba verifica que el DDL coincide con los esquemas que escribe el job.

| Tabla | Una fila por | Claves |
|---|---|---|
| `ingesta_metrics` | columna, partición y ejecución | `run_id, tabla, particion, columna` |
| `quality_results` | regla evaluada | `run_id, tabla, particion, rule, column, status (OK\|VIOLATION\|SKIPPED), value, threshold, detail, severity` |
| `run_tables` | tabla y partición dentro de una ejecución | `run_id, tabla, particion, tags, estado, rows_in, rows_out, rows_rejected, rejected_pct, files_in, bytes_in, duration_s, dpu_seconds_prorrata, cost_share_pct, quality_status, error` |
| `runs` | ejecución (job run) | `run_id, job_name, tags, env, modo, tables_total/ok/failed, estado (SUCCEEDED\|PARTIAL\|FAILED), bytes_in_total, worker_type, workers_max, threads, duration_s, dpu_seconds, started_at, finished_at, error` |

**Costo (`dpu_seconds`)**: es una **estimación** = duración del trabajo × `workers_max` × DPU por tipo de worker (G.1X=1, G.2X=2, G.4X=4, G.8X=8). **No incluye el arranque y cierre del job de Glue** (~75 s por ejecución medidos en AWS): en la prueba de carga el consumo real (`DPUSeconds` de Glue) fue ~11 % mayor que `dpu_seconds`; con auto scaling los workers reales pueden ser menos que el máximo. `dpu_seconds_prorrata = dpu_seconds × bytes_in(tabla) / bytes_in_total` (si no hay bytes, reparto parejo). Es showback, no facturación oficial: la factura de AWS sale por job (tags).

```sql
-- Costo estimado por centro de costo y proyecto, último mes
SELECT tags['centro_costo'] AS centro_costo, tags['proyecto'] AS proyecto, SUM(dpu_seconds_prorrata) AS dpu_s
FROM cg3_metrics_<slug>_<env>.run_tables WHERE fecha >= current_date - interval '30' day AND estado = 'SUCCEEDED'
GROUP BY 1, 2 ORDER BY 3 DESC;
```

## 4. Reglas de calidad (`quality` en la config)

```yaml
quality:
  profile: full             # full | basic | off
  on_violation: warn        # warn: publica y alerta | fail: no publica la partición
  rules:
    - {type: row_count, min: 1000}
    - {type: row_count_delta, max_pct: 40, window: 7}
    - {type: rejected_pct, max: 1.0}
    - {type: null_pct, column: cod_cliente, max: 0.5}
    - {type: range, column: monto, min: 0, max: 10000000}
    - {type: unique, column: id_venta}
    - {type: freshness, column: fecha_venta, max_age_days: 2}
    - {type: schema_match}
```

| Regla | Valor medido | Se viola si |
|---|---|---|
| `row_count` | filas válidas (`rows_out`) | `< min` o `> max` |
| `row_count_delta` | desvío % de `rows_out` contra la media de las últimas `window` ingestas exitosas | `> max_pct`. Con menos de 3 ingestas en el historial (o media 0) queda `SKIPPED` |
| `rejected_pct` | % de filas rechazadas sobre las leídas | `> max` |
| `null_pct` | % de nulos de la columna (0–100) | `> max` |
| `range` | mínimo y máximo observados | mínimo `< min` o máximo `> max` |
| `unique` | duplicados entre no nulos | hay alguno. **Siempre exacta** (`countDistinct`): la aproximada daría falsos positivos |
| `freshness` | días entre hoy y el máximo de la columna (`date`/`timestamp`) | `> max_age_days` |
| `schema_match` | columnas faltantes o nuevas en la cabecera | hay alguna (útil con `schema_drift: warn/evolve`; con `fail` la ingesta ya falla antes) |

- **Historial**: `row_count_delta` lee `run_tables` de los últimos 60 días (poda por `fecha`), solo `SUCCEEDED` de esa tabla.
- **Reglas sin datos** (columna sin valores, historial insuficiente) quedan `SKIPPED`, nunca violan.
- **`on_violation: fail`**: no se escribe en landing ni manifiesto; solo quedan los registros rechazados en `logs-qa/cg3/rejected/…`. El item termina `FAILED` y el Planner lo reintentará según `retry` (los datos buenos no se conservan: se reprocesan desde `input`).
- El valor `severity` en `quality_results` es `ERROR` (violación con `fail`), `WARN` (violación con `warn`) o `INFO`.

## 5. Alertas SNS

El job publica en el topic de la ejecución (`alerts_topic_arn` del plan, que el Planner toma de `CG3_ALERTS_TOPIC_ARN`; el stack lo configura). Sin topic no se envía nada. `alerts.on_failure` y `alerts.on_rule_violation` de cada ingesta controlan qué se envía. Atributos de mensaje filtrables: `severidad`, `tipo`, `tabla`, `env`.

```json
{"severidad": "WARN", "tipo": "quality_rule", "tabla": "ventas_diarias", "particion": "20250531",
 "run_id": "cg3-20260101060000-ab12cd34-1", "job": "cg3_ingest_b1c567a8", "env": "prd", "tags": {"centro_costo": "cc-1234"},
 "violaciones": [{"rule": "null_pct", "column": "cod_cliente", "value": 3.2, "threshold": "0.5", "status": "VIOLATION"}],
 "detalle_athena": "SELECT * FROM cg3_metrics_<slug>_prd.ingesta_metrics WHERE run_id='…' AND tabla='ventas_diarias'"}
```

| Evento | Severidad / `tipo` | Origen |
|---|---|---|
| Un item falla (error de lectura, cabecera, etc.) | ERROR / `item_failed` | Job (un mensaje por tabla y partición, también en lotes `PARTIAL`) |
| Violación con `on_violation: fail` | ERROR / `quality_rule` | Job |
| Violación con `on_violation: warn` | WARN / `quality_rule` | Job |
| Columnas nuevas con `schema_drift: warn/evolve` | WARN / `schema_drift` | Job |
| El job Glue completo cae (`FAILED`/`TIMEOUT`/`ERROR`) | — | Regla EventBridge → SNS (stack de bootstrap) |
| Partición esperada que no llegó (SLA, `source.sla_hour`) | — | **No implementado** |
| Partición detenida por `max_intentos` | — | **No implementado** (solo en el resumen del Planner) |

Las suscripciones (correo, Slack/Teams vía Chatbot) quedan fuera de cg3; el stack acepta un correo opcional.

## 6. Consultas útiles

```sql
-- Tendencia de filas válidas por día
SELECT fecha, SUM(rows_out) AS filas FROM cg3_metrics_<slug>_<env>.run_tables
WHERE tabla = 'ventas_diarias' AND estado = 'SUCCEEDED' GROUP BY fecha ORDER BY fecha;

-- Columnas con más nulos en la última semana
SELECT tabla, columna, MAX(null_pct) AS max_null_pct FROM cg3_metrics_<slug>_<env>.ingesta_metrics
WHERE fecha >= current_date - interval '7' day GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20;

-- Violaciones de calidad recientes
SELECT tabla, particion, rule, column, value, threshold FROM cg3_metrics_<slug>_<env>.quality_results
WHERE fecha >= current_date - interval '7' day AND status = 'VIOLATION' ORDER BY fecha DESC;
```

## 7. Costo y rendimiento
- Una sola agregación por partición sobre las filas válidas ya persistidas; percentiles y distinct aproximados. La unicidad exacta añade un `countDistinct` por columna con regla `unique` (puede ser costosa en columnas de alta cardinalidad).
- `profile: basic` o `profile_columns` para tablas muy anchas; `off` para omitir las métricas por columna (se siguen escribiendo `runs`, `run_tables` y `quality_results`).
- Las tablas son pequeñas (una fila por columna y partición); si crecen se puede compactar por mes fuera de cg3.

## 8. Límites conocidos
1. Probado con Spark local; no se ha ejecutado en Glue ni contra S3/Athena reales (el DDL se verificó por paridad con los esquemas y contra Athena simulada).
2. Si el job se cae antes del final, las métricas de las tablas ya procesadas de esa ejecución no se escriben (sí los datos, manifiestos y rechazos).
3. `row_count_delta` compara contra la media de las ingestas previas, sin ajustar por estacionalidad (p. ej. fines de semana).
4. `null_pct`/`range`/`freshness` se evalúan sobre las filas válidas: una columna con muchos valores inválidos mostrará pocos nulos pero un `rejected_pct` alto.
