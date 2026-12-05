# 01 — Arquitectura

## 1. Objetivos
1. Un único camino de ejecución: **AWS Glue (Spark)** con tamaño de cluster dinámico.
2. Ingerir **carpetas/particiones completas** (N archivos csv/parquet/json por periodo), no un archivo por evento.
3. Sin SQS, sin DynamoDB, sin RDS: **config y estado en S3**.
4. Métricas de distribución y calidad por corrida, con alertas SNS.
5. Configuración portable para cualquier data engineer con solo `~/.aws` por defecto.
6. Anonimización como **módulo independiente** de la ingesta ([13](13-anonimizacion.md)); la ingesta solo define el contrato de entrega (`_CG3_SUCCESS` y evento).

## 2. Flujo

![Visión general: del dato original al dato listo para analizar](assets/diagramas/generated_images/CG3-vista-general.png)

```mermaid
flowchart TD
    SCH[EventBridge Scheduler<br/>ciclo global cada 15 min] --> PL
    EVT[Evento opcional<br/>partición lista] --> PL
    ART[(artifacts<br/>config + código)] -.-> PL
    IN[(input<br/>archivos origen)] -.-> PL
    subgraph PL[Planner - Lambda]
        direction TB
        p1[1. Lee configs y estado] --> p2[2. Lista origen y detecta<br/>particiones pendientes y elegibles]
        p2 --> p3[3. Estima bytes por partición]
        p3 --> p4[4. Agrupa por conjunto exacto de tags]
        p4 --> p5[5. Ejecución dedicada si es grande,<br/>si no empaqueta en lotes]
        p5 --> p6[6. Escribe plan.json por ejecución]
        p6 --> p7[7. Asegura job cg3_ingest_hash<br/>y llama start_job_run]
    end
    PL --> GJ
    IN -.-> GJ
    subgraph GJ[Job Glue del grupo de tags - multi-tabla]
        direction TB
        g0[Lee plan.json] --> g1[Por cada tabla en paralelo<br/>pool de hilos]
        g1 --> g2[Leer, tipar, rechazos]
        g2 --> g3[Métricas y calidad]
        g3 --> g4[Escribir Parquet<br/>overwrite dinámico por partición]
        g4 --> g5[Manifiesto por tabla]
        g5 --> g6[Consolida runs y run_tables]
    end
    GJ --> LZ[(landing<br/>parquet particionado)]
    GJ --> MT[(logs-qa<br/>estado, métricas, rechazos)]
    GJ --> SNS[SNS alertas]
    GJ -->|evento cg3.ingesta.completada<br/>por tabla y partición| EB[EventBridge]
    EB --> AN[Módulo de anonimización<br/>stack y roles propios, docs/13]
    LZ -.-> AN
    AN --> AY[(analytics<br/>datos anonimizados)]
```

### Disparo: ciclo global del Planner (clave para agrupar cientos de tablas)
- **Por defecto: un único ciclo global** (EventBridge Scheduler, p. ej. cada 15 min; `planner_cycle_minutes` en `sizing.yaml`). En cada ciclo el Planner ve **todas** las particiones pendientes de todas las ingestas, que es lo que permite agruparlas por tags y empaquetarlas. Con un schedule por tabla no podría agrupar.
- El `schedule.cron` de cada ingesta pasa a ser su **ventana de elegibilidad**: el Planner no ingesta esa tabla antes de que el cron haya disparado desde la última vez que lanzó trabajo para ella. Mientras haya un reintento pendiente (falla con backoff) la tabla sigue evaluándose aunque la ventana esté cerrada. `cg3 deploy` ya no crea un schedule por ingesta.
- **Opcional: evento de "partición lista"**: el productor deja un marcador (`_READY` o `_SUCCESS`) en la carpeta; una regla de EventBridge invoca al mismo Planner. Solo las ingestas con `compute.priority: alta` se atienden de inmediato (sin esperar el ciclo ni la ventana del cron); para las demás el evento se ignora y la partición se toma en el ciclo normal.
- Ambos caminos terminan en el mismo Planner; no hay lógica duplicada.

### Detección de particiones completas
Una partición se ingesta cuando: (a) existe el marcador configurado, o (b) no hay cambios (ETag/tamaño/lastModified) durante `quiet_minutes` (default 15). Sin marcador ni quiet window no se ingesta.

### Idempotencia y reproceso
- Manifiesto por partición en `logs-qa/cg3/state/<tabla>/` con lista de archivos (key, size, etag) y huella. Si el hash no cambió → se omite. Si cambió (llegó un archivo nuevo) → se reingesta **toda la partición** (overwrite dinámico), consistente y sin duplicados.
- Reproceso manual: `cg3 run <tabla> --partition 20250531 --force`.

## 3. Dimensionamiento dinámico (Planner)

Entrada: `total_bytes`, `n_files`, formato y compresión **de la ejecución** (una partición si es dedicada, la suma de bytes si es un lote). Se estima bytes descomprimidos (`csv.gz` ×6, `csv` ×1, parquet ×3 al leer en memoria).

| Bytes estimados | WorkerType | Workers (máx. con auto scaling) |
|---|---|---|
| < 2 GB | G.1X | 2 |
| 2–30 GB | G.1X | 4–20 (≈ 1 por 1.5 GB) |
| 30–300 GB | G.2X | 10–60 |
| > 300 GB | G.4X | 20–100 |

- Se usa **Glue Auto Scaling** (Glue ≥ 3.0): `NumberOfWorkers` actúa como máximo; Glue escala hacia abajo si faltan tareas.
- `start_job_run` permite sobrescribir `WorkerType` y `NumberOfWorkers` por ejecución, así que no se define un job por tamaño. Sí hay **un job por conjunto de tags** (ver §3.1), todos con el mismo script.
- Los `csv.gz` no son divisibles: el paralelismo máximo = nº de archivos; el Planner limita workers a `ceil(n_files / 4)` en ese caso.
- `compute.max_workers` de la ingesta acota las ejecuciones **dedicadas**; en lotes manda `batching.max_workers_per_run` de `sizing.yaml`. `ExecutionClass: FLEX` opcional para cargas no urgentes (más barato).
- Todos los umbrales viven en un único `config/sizing.yaml` (ejemplo en [`examples/sizing.yaml`](../examples/sizing.yaml)); son valores iniciales a calibrar con datos reales.

### 3.1 Agrupación por tags y lotes

Para cientos de tablas diarias se agrupa en lugar de lanzar una ejecución por tabla (mínimo de facturación de 1 min, arranque de Glue, 2 workers mínimos y cuotas de ejecuciones concurrentes).

1. **Grupo = conjunto exacto de tags** (`centro_costo`, `owner`, `unidad`, `tipo`, `proyecto_global`, `proyecto`). Dos ingestas con cualquier valor distinto van a grupos distintos.
2. **Un job Glue por grupo**: `cg3_ingest_<hash8>` (hash del conjunto de tags en forma canónica). Los tags quedan fijos en el recurso job, así la facturación por centro de costos es exacta aunque haya ejecuciones en paralelo (`StartJobRun` no admite tags por ejecución, por eso no se re-etiqueta un job compartido como en v1). El Planner crea el job si no existe (mismo script, rol y argumentos por defecto, `MaxConcurrentRuns` = `batching.max_runs_per_tag_group`).
3. **Ejecución dedicada** si la partición supera `batching.dedicated_above_gb` o la ingesta tiene `compute.dedicated_run: true`.
4. **Lotes** para el resto: se ordenan por prioridad y SLA y se empaquetan (first-fit decreasing) hasta `max_tables` o `max_gb` por ejecución.
5. **Plan por referencia**: `s3://<project>-logs-qa-<env>/cg3/batches/<run_id>/plan.json` con tablas, particiones, archivos y configs; el job recibe solo `--plan_uri` (sin el límite de ~40 KB de argumentos de v1).
6. **Dentro del job**: las tablas del lote se procesan en paralelo con un pool de hilos (`threads_per_run`) sobre la misma aplicación Spark, con scheduler FAIR. Cada tabla tiene su propio `try/except`, manifiesto, métricas y evento; si una falla el lote termina `PARTIAL` y solo esa tabla se reintenta.
7. **Contención**: el Planner lanza como máximo `max_runs_per_cycle` ejecuciones por ciclo y `max_runs_per_tag_group` por grupo; el resto queda pendiente (el estado en S3 lo recalcula). Si `StartJobRun` devuelve límite de concurrencia, reintenta en el siguiente ciclo.
8. **Costo por tabla**: AWS factura por job, no por tabla. Cada corrida registra `dpu_seconds` y el job reparte el costo entre sus tablas proporcionalmente a bytes procesados (`run_tables.dpu_seconds_prorrata`) para showback.
9. **Cambio de tags**: si se editan los tags de una ingesta, sus siguientes ejecuciones usan otro job; el job anterior queda sin uso (se podrá limpiar con un comando futuro `cg3 jobs prune`).

## 4. Componentes

![Componentes de cg3 en AWS](assets/diagramas/generated_images/CG3-componentes.png)

| Componente | Detalle |
|---|---|
| 5 buckets por ambiente (ver §4.1) | `artifacts`, `input`, `logs-qa`, `landing`, `analytics` |
| Planner | Lambda Python, rol con lectura de `input`, `artifacts` y `logs-qa` (estado), y `glue:StartJobRun`. |
| Jobs Glue `cg3_ingest_<hash8>` | Uno por conjunto de tags, mismo script PySpark (Glue 5.0), multi-tabla. Argumentos: `--plan_uri`, `--run_id`, `--env`. |
| EventBridge Scheduler | Un schedule por ingesta (creado por `cg3 deploy`). |
| SNS `cg3-alerts-<project>-<env>` | Alertas de calidad y fallas. |
| Athena/Glue Catalog | Tabla `cg3_metrics` y tablas de landing (DDL generado). |

### 4.1 Buckets (`<project>-<rol>-<env>`, `<env>` = `dev` | `prd`)

| Bucket | Rol | Contenido que usa cg3 | Escribe | Lee |
|---|---|---|---|---|
| `<project>-artifacts-<env>` | Artefactos y configuración | Código (script Glue, zip del Planner), plantilla CFN, `config.yaml` de cada ingesta, `sizing.yaml`. **Versioning activado** | `cg3` (deploy/bootstrap) | Planner, job Glue |
| `<project>-input-<env>` | Entrada | Archivos origen: `.csv`, `.csv.gz`, `.txt`, `.txt.gz`, `.parquet`, etc., en carpetas por partición | Productores externos | Planner, job Glue |
| `<project>-logs-qa-<env>` | Logs, calidad y monitoreo | Estado/manifiestos, locks, rechazos, métricas de ingesta, resultados de calidad, historial de corridas, resultados de Athena, Spark UI | Planner, job Glue | Planner, `cg3 status/metrics`, Athena |
| `<project>-landing-<env>` | Datos ingestados | Parquet particionado (datos originales, aún sin anonimizar) + `_CG3_SUCCESS` | Job Glue | Anonimización |
| `<project>-staging-<env>` | Capa curada (opcional) | Datos curados por un proceso externo; origen del camino 2 de anonimización | Curación externa | Anonimización ([13](13-anonimizacion.md)) |
| `<project>-analytics-<env>` | Datos para usuarios | Datos anonimizados (seudonimizados) | **Módulo de anonimización** ([13](13-anonimizacion.md)) | Usuarios de datos |

### 4.2 Nombres, proyectos y ambientes

Todo se deriva de dos valores: el **proyecto** (`project`, 3–24 caracteres: minúsculas, dígitos y guiones) y el **ambiente** (`env`, p. ej. `dev`, `prd`). Los buckets son `<project>-<rol>-<env>`; el resto de los recursos incluyen también el proyecto y el ambiente, así que **varios proyectos y ambientes conviven en una misma cuenta y región** sin colisiones:

| Recurso | Nombre |
|---|---|
| Stack CloudFormation | `cg3-<project>-<env>` |
| Lambda del Planner | `cg3-planner-<project>-<env>` |
| Ciclo (Scheduler), roles, topic SNS | `cg3-planner-cycle-…`, `cg3-glue-job-…`, `cg3-planner-…`, `cg3-scheduler-…`, `cg3-alerts-…` (todos `-<project>-<env>`) |
| Workgroup de Athena | `cg3-<project>-<env>` |
| Bases de Glue (`<slug>` = proyecto con `_`) | `db_<slug>_landing_<env>` y `cg3_metrics_<slug>_<env>` |
| Jobs de Glue | `cg3_ingest_<hash8>` (el hash incluye proyecto, ambiente y tags) |

Una ingesta solo indica prefijos (`source.prefix`, `target.prefix`). Para usar un bucket que ya existe se sobrescribe el rol en `cg3.toml` (`[buckets]` o `[envs.<env>.buckets]`); Una config **no** puede elegir bucket: lee siempre del `input` del proyecto y escribe en su `landing` (ver [02 §7b](02-modelo-config-s3.md)). Las configs pueden usar `${project}` y `${env}`.

Los nombres de bucket son únicos en todo AWS: elija un prefijo propio.

Infraestructura base (buckets, Lambda, job, rol, SNS) se despliega **una vez por ambiente** con `cg3 bootstrap` (plantilla CloudFormation incluida en el paquete).

## 5. Decisiones (ADR resumidas)

| # | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|
| 1 | Solo Glue, sin Lambda de carga | Lambda+Glue, EMR | Un código, un comportamiento; auto scaling cubre volúmenes chicos; el arranque de Glue (~1 min) es aceptable en batch |
| 2 | Config en S3 (YAML versionado) | DynamoDB, RDS | Portable, versionable, diff-able, sin servicio extra; Planner lee un objeto por ingesta |
| 3 | Estado en manifiestos S3 | Tabla DynamoDB de cola | Sin cola: el estado es derivado de "qué hay en origen vs qué se ingestó" |
| 4 | Sin SQS | SQS por evento | Con schedule + listado de particiones no hace falta encolar; se evita 1 archivo = 1 evento |
| 5 | Unidad de trabajo = partición completa | Archivo individual | Resuelve N archivos por periodo y los sobrescritos parciales |
| 6 | Planner Lambda separada del job | Step Functions; lógica en el propio job | El dimensionamiento debe decidirse **antes** de arrancar Glue. Step Functions se puede añadir luego si se quiere orquestación visual |
| 7 | Anonimización separada | Etapa dentro del job | Decisión del equipo; módulo propio con su stack, su config y sus roles ([13](13-anonimizacion.md)); la ingesta emite marcador, manifiesto y evento como contrato |
| 8 | Métricas en Parquet/S3 + Athena | CloudWatch custom metrics, DynamoDB | Costo bajo, consultable, histórico para detectar anomalías |
| 9 | Config con CLI, sin servidor | Aplicación web con servidor y base de datos | Portabilidad total; la UI queda opcional |
| 10 | Agrupar por conjunto de tags y empaquetar en lotes multi-tabla | Una ejecución por tabla con paralelismo alto | Evita el costo fijo por ejecución y las cuotas de concurrencia; ver §3.1 |
| 11 | Un job Glue por conjunto de tags (creado bajo demanda) | Un job compartido re-etiquetado antes de cada ejecución | Los tags son del recurso job: con paralelismo un job compartido mezclaría centros de costo |
| 12 | Planner con ciclo global y no un schedule por ingesta | EventBridge Scheduler por tabla | Solo con visión global se puede agrupar y limitar concurrencia |

## 6. Observabilidad
- Cada ejecución (`runs`) y cada tabla dentro de ella (`run_tables`): estado (`SUCCEEDED|FAILED|PARTIAL`), duración, bytes, workers, tags, `dpu_seconds` (estimación; no incluye el arranque de Glue) y su prorrata. Parquet en `logs-qa`, consultable con Athena (detalle en [03](03-metricas-calidad.md)).
- Fallas del job → SNS vía EventBridge (`Glue Job State Change`) sin código adicional.

## 7. Seguridad
- Credenciales: solo cadena por defecto de AWS (perfil/SSO); ningún secreto en config.
- Cifrado SSE-KMS en todos los buckets; mínimo privilegio por rol (Planner, Glue, usuario CLI). `landing` e `input` contienen datos sin anonimizar: acceso restringido a Planner, Glue y el proceso de anonimización; los usuarios de datos acceden solo a `analytics`.
- `logs-qa` guarda `rejected/` con registros originales (pueden incluir datos sensibles): mismo nivel de restricción que `landing`, con ciclo de vida (p. ej. 30 días).
- Las llaves de anonimización viven en Secrets Manager, cifradas con una CMK propia y solo las puede leer el rol del job de anonimización ([13 §5](13-anonimizacion.md)); la ingesta no las usa.
- Nota: los buckets de la ingesta usan SSE-S3 (AES256). SSE-KMS se usa en `staging` y `analytics` cuando los crea el stack de anonimización.

## 8. Fuera de alcance / riesgos abiertos
- Módulo de anonimización: implementado y probado en local; verificado en una cuenta dev real con datos sintéticos (camino 1 landing y camino 2 staging, fallos, rotación de llave y UI; evidencia en [14](14-plan-humo-anonimizacion.md)). Límites: la cuenta raíz queda fuera de la garantía de lectura del secreto, las denegaciones de roles de servicio se probaron por simulación de IAM y la ventana del asistente no se manejó ([13](13-anonimizacion.md)).
- Cuotas de Glue (ejecuciones concurrentes por job y por cuenta, DPU, tasa de `StartJobRun`, nº de jobs): verificar en Service Quotas y ajustar `batching.*`. El Planner no lanza por encima de los límites y reintenta en el siguiente ciclo.
- Crecimiento del nº de jobs por combinaciones de tags: se recomienda gobernar los valores permitidos de `centro_costo`, `unidad`, etc.
- Los valores iniciales de `sizing.yaml` (lote de 25 tablas / 20 GB, dedicada sobre 10 GB) son supuestos sin medir.
- Cambios de esquema en origen: política `schema_drift: fail|warn|evolve` (ver doc 02).
- Cold start de Glue (~1–2 min) en cargas muy pequeñas: se acepta; si molesta, agrupar varias ingestas pequeñas en una corrida (futuro).
