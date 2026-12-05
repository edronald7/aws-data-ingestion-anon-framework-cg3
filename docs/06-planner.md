# 06 — Planner, bootstrap y despliegue (fase 3)

Código: [`planner/`](../planner/) (Lambda), [`infra/bootstrap.yaml`](../infra/bootstrap.yaml) (CloudFormation) y comandos `cg3 bootstrap | deploy | run` en [`cli/`](../cli/).

## 1. Ciclo del Planner

Se ejecuta cada `planner_cycle_minutes` (EventBridge Scheduler), con **concurrencia reservada = 1** para que nunca haya dos ciclos a la vez. También lo invocan `cg3 run` y, opcionalmente, los marcadores `_SUCCESS`.

```mermaid
flowchart TD
    A[Leer sizing.yaml y configs de artifacts] --> B{Ingesta en ventana?<br/>cron disparó desde el último lanzamiento}
    B -->|no| Z[Omitir tabla]
    B -->|sí| C[Listar input bajo source.prefix<br/>agrupar por carpeta de partición]
    C --> D{Partición lista?<br/>marcador o ventana quieta}
    D -->|no| Z
    D -->|sí| E{Manifiesto con la misma huella?}
    E -->|sí| Z
    E -->|no| F{Backoff o máx. intentos?}
    F -->|bloqueada| Z
    F -->|ok| G[Candidata: estima bytes]
    G --> H[Agrupar por conjunto de tags<br/>dedicada o empaquetar en lotes]
    H --> I[Ordenar por prioridad y aplicar<br/>límites por ciclo y por grupo]
    I --> J[Tomar lock por partición<br/>escritura condicional S3]
    J --> K[Crear job cg3_ingest_hash si no existe]
    K --> L[Escribir plan.json y start_job_run<br/>con WorkerType y N workers]
    L --> M[Registrar intento y última ejecución]
```

### Decisiones por etapa

| Etapa | Regla |
|---|---|
| **Ventana** | `schedule.cron` (con `timezone`) define el último disparo; la tabla está en ventana si ese disparo es posterior a `_last_launch`. Si no hay nada pendiente no se consume la ventana: las particiones que lleguen después se toman en ciclos siguientes hasta lanzar trabajo. Tras lanzar, la tabla espera al siguiente disparo del cron, **salvo** que quede un reintento pendiente: el Planner deja `_retry.json` y sigue evaluando la tabla (con su backoff) hasta que la partición se ingesta o se agotan los intentos. En ese tiempo también toma particiones nuevas que lleguen. `enabled: false` la excluye. |
| **Partición** | Carpeta que calza con `source.layout`. Archivos válidos según `include_glob`/`exclude_glob` o, si no hay, según `formats` (`csv`, `txt`, `parquet`, `json`, con `.gz`). Se ignoran archivos que empiezan con `_` o `.`. Lo que no calza con el layout se cuenta como `fuera_de_layout`. |
| **Lista** | Con `ready_marker`: existe el marcador en la carpeta. Sin marcador: el último archivo lleva más de `quiet_minutes` sin cambios. |
| **Huella** | `sha256` de (`key`, `size`, `etag`) ordenados. Igual al manifiesto → se omite y se limpian los intentos. Distinta (llegó o cambió un archivo) → reingesta completa de la partición. |
| **Reintentos** | `retry.max_attempts` (3) con `retry.backoff_minutes` (60) mientras la huella no cambie; si los archivos cambian, el contador se reinicia. Pasado el máximo la partición queda detenida y se reporta en el resumen (`max_intentos`). |
| **Lock** | `cg3/locks/<tabla>/<partition_key>.lock` con `If-None-Match`. Un lock con más de `compute.timeout_min` + `lock.stale_margin_minutes` se considera caído y se reemplaza. El job lo borra al terminar. |
| **Clasificación** | Dedicada si los bytes estimados superan `batching.dedicated_above_gb` o `compute.dedicated_run: true`; si no, lote. Los bytes estimados = bytes de archivo × `expansion_factor` por tipo (`csv.gz` ×6, etc.). |
| **Lotes** | First-fit decreasing por bytes dentro de cada grupo de tags, respetando `max_tables` y `max_gb`. Se ordena por `priority` (`alta`, `normal`, `baja`) y luego por tamaño. |
| **Recursos** | `WorkerType` y workers por escalones (`tiers`) sobre los bytes totales de la ejecución. Lote: tope `max_workers_per_run`. Dedicada: manda `compute.max_workers` / `min_workers` / `worker_type`. En todo caso no más de `ceil(archivos/4)` workers (mínimo 2) porque `.gz` no se divide. `execution_class: FLEX` solo si todas las tablas del lote lo piden y el tipo es G.1X o G.2X. |
| **Límites** | `max_runs_per_cycle` en total y `max_runs_per_tag_group` por grupo. Lo que no cabe queda pendiente para el siguiente ciclo (`blocked` en el resumen). |
| **Job** | Si falta `cg3_ingest_<hash8>` se crea con los tags del grupo **más `cg3:project` y `cg3:env`** (permiten al asistente desinstalar solo los jobs del proyecto) (mismo script, Glue 5.0, auto scaling, scheduler FAIR, Spark UI en `logs-qa`, `MaxConcurrentRuns = max_runs_per_tag_group`). |
| **Concurrencia Glue agotada** | Si `StartJobRun` devuelve `ConcurrentRunsExceeded`/límite/throttling, se liberan los locks de esa ejecución, no se consume la ventana y no se lanzan más ejecuciones de ese grupo en el ciclo. |
| **Errores aislados** | Una config inválida o una tabla con error de lectura no frena a las demás (`config_errors`, `tables.<t>.estado`). |
| **Validación de configs** | Antes de planificar, cada config pasa por `config_check` (tabla = carpeta, buckets fijos del proyecto, prefijos seguros, tags completos) y los destinos que se solapan se resuelven a favor de la config más antigua; las rechazadas aparecen en `config_errors` ([02 §7b](02-modelo-config-s3.md)). |

El plan que emite el Planner es exactamente el contrato `plan.json` v1 del [job](05-job-glue.md); una prueba carga el plan del Planner con el parser del job para impedir que diverjan.

### Eventos de entrada

| Evento | Comportamiento |
|---|---|
| Scheduler (`{"source":"cg3.cycle"}`) | Ciclo completo. |
| `{"tabla": "t", "dry_run": true}` (`cg3 run`) | Solo esa tabla, sin ventana. `dry_run` no toma locks ni lanza. |
| `{"tabla": "t", "partition_key": "20250531", "force": true}` | Reingesta forzada de esa partición aunque la huella no haya cambiado. |
| S3 `Object Created` de un marcador (opcional, `--marker-rule`) | Solo atiende ingestas con `compute.priority: alta` (sin esperar el ciclo ni la ventana). Para las demás responde `diferido` y se procesan en el ciclo normal. El bucket `input` debe tener EventBridge habilitado (lo hace el stack si lo crea). |

## 2. Estado que usa el Planner (en `logs-qa`)

| Clave | Quién escribe | Uso |
|---|---|---|
| `cg3/state/<tabla>/<partition_key>.json` | Job | Manifiesto con la huella ingestada |
| `cg3/state/<tabla>/_last_launch.json` | Planner | Ventana del cron |
| `cg3/state/<tabla>/_attempts/<partition_key>.json` | Planner | Intentos y backoff |
| `cg3/state/<tabla>/_retry.json` | Planner | Mantiene la tabla evaluable fuera de su ventana mientras haya reintentos |
| `cg3/locks/<tabla>/<partition_key>.lock` | Planner crea, job borra | Exclusión por partición |
| `cg3/batches/<run_id>/plan.json`, `launch.json` | Planner | Plan y `JobRunId` de Glue |

## 3. Infraestructura (`infra/bootstrap.yaml`)

Un stack `cg3-<project>-<env>` por proyecto y ambiente. Parámetros: `Project`, `Env`, los nombres completos de los buckets (`ArtifactsBucketName`, `InputBucketName`, `LandingBucketName`, `LogsBucketName`; los calcula el CLI aplicando overrides de `cg3.toml`), `LandingDbName`, `MetricsDbName`, `Create*Bucket`, `PlannerCycleMinutes`, `AlertEmail`, `EnableReadyMarkerRule`:

| Recurso | Detalle |
|---|---|
| Buckets `input`, `landing`, `logs-qa` | Creados solo si el parámetro `Create*Bucket` es `true` (el CLI lo decide según si ya existen). Cifrado AES256, sin acceso público, `DeletionPolicy: Retain`. `logs-qa` con ciclo de vida: `rejected/` 30 días, `athena-results/` 7, `spark-ui/` 30, `batches/` 90. |
| Lambda `cg3-planner-<project>-<env>` | Python 3.12, 512 MB, 300 s, concurrencia reservada 1. |
| Scheduler `cg3-planner-cycle-<project>-<env>` | `rate(N minutes)` (por defecto 15). |
| Roles | `cg3-glue-job-<project>-<env>` (sin política administrada de Glue: solo logs de `/aws-glue/*`, métricas `Glue`, lee `input` y `cg3/code/*`, escribe `landing` y `logs-qa`, publica eventos y SNS), `cg3-planner-<project>-<env>` (S3; `glue:CreateJob`/`TagResource` solo con los tags `cg3:project` y `cg3:env` de su proyecto, `glue:StartJobRun` solo sobre jobs con esos tags, `glue:GetJob`; **sin** `UpdateJob` ni `GetJobRun`; `iam:PassRole` solo al rol de Glue), `cg3-scheduler-<project>-<env>`. |
| SNS `cg3-alerts-<project>-<env>` + regla EventBridge | Avisa si un `cg3_ingest_*` termina en `FAILED`, `TIMEOUT` o `ERROR`. Suscripción por correo opcional. |
| Glue DBs y Athena | `db_<slug>_landing_<env>`, `cg3_metrics_<slug>_<env>` y workgroup `cg3-<project>-<env>` (resultados en `logs-qa`). `cg3 bootstrap` crea además las 4 tablas de métricas (`infra/metrics_tables.sql`). |

`<project>-artifacts-<env>` **no** lo crea el stack: lo crea `cg3 bootstrap` (con versioning, cifrado y bloqueo público) porque debe existir antes para alojar el código del Lambda. La plantilla pasa `cfn-lint` sin hallazgos.

### 3.1 Qué hacer si un job muere y deja un lock
Un job que se corta a la fuerza (se detiene desde Glue, se agota la cuenta, falla el nodo) no ejecuta su limpieza y deja el lock de cada partición que tenía en curso. `cg3 status` lo muestra como **en curso**, y pasados 135 minutos avisa de un posible lock huérfano. Mientras el lock exista, el Planner no relanza esa partición (en el resumen aparece `omitidas: {lock_vigente: n}`), y además el backoff de reintentos (60 min) lo frena. **Recuperación (verificada en AWS):**

1. Confirme que ningún job de Glue la esté procesando (`aws glue get-job-runs --job-name <job>`).
2. Borre el lock: `aws s3 rm s3://<project>-logs-qa-<env>/cg3/locks/<tabla>/<partition_key>.lock`.
3. Reprocese: `cg3 run <tabla> --env <env> --partition <partition_key> --force`.

Si no hace nada, el lock se considera vencido a los `compute.timeout_min` + 15 minutos y el siguiente ciclo lo reemplaza (siempre que el backoff lo permita).

## 4. Comandos

```bash
pip install -e '.[aws]'                                   # en cli/
(cd ../planner && ./build.sh) && (cd ../job && ./build.sh) # genera planner.zip, cg3job.zip y cg3_ingest.py

cg3 bootstrap --env dev                                   # simula y lista los pasos
cg3 bootstrap --env dev --yes --alert-email eq@ejemplo.cl # ejecuta (rol de plataforma)
cg3 deploy ventas.yaml --env dev                          # simula
cg3 deploy ventas.yaml --env dev --yes                    # sube config (versionada) y crea la tabla en Athena
cg3 run ventas_diarias --env dev --dry-run                # qué lanzaría el Planner, sin lanzar
cg3 estimate ventas_diarias --env dev                     # lo mismo, en tabla: modo, workers y GB estimados
cg3 run ventas_diarias --env dev --partition 20250531 --force
```

- Todos aceptan `--profile` y `--region`; sin ellos se usa la cadena de credenciales por defecto de `~/.aws`.
- `bootstrap` y `deploy` **simulan** salvo que se pase `--yes`.
- `deploy` rechaza tags con el valor `CAMBIAR`. El DDL usa `CREATE EXTERNAL TABLE IF NOT EXISTS`: un cambio posterior de schema **no** altera una tabla existente (requiere `ALTER`/recrear; pendiente).
- Re-ejecutar `bootstrap` actualiza la plantilla y fuerza `update_function_code` del Planner; `sizing.yaml` ya existente en S3 no se pisa.

## 5. Límites conocidos (fase 3)
1. **Verificado en AWS real** ([07 §0](07-revision-final.md)): stack, Lambda, ciclo, creación y lanzamiento del job de Glue con los permisos acotados, ingesta de una tabla, un lote de 5 tablas más una ejecución dedicada, el reintento de las particiones fallidas fuera de la ventana del cron, el aislamiento entre tablas, una **carga de 360 particiones en 3 grupos de tags** (15 ejecuciones simultáneas; ciclo de 65 s), los locks vencidos y vigentes, el lock huérfano tras cortar un job, el agotamiento de intentos y el marcador `_SUCCESS` por EventBridge. **No** se han probado en AWS real el bloqueo por cuotas de Glue ni cargas mayores (el ciclo crece con las particiones candidatas: ver [07](07-revision-final.md)). El resto está verificado en local (lógica con 37 pruebas, `S3Store` y comandos con moto, plantilla con `cfn-lint`).
2. El **ciclo de vida del plan** no se limpia: `batches/` expira por ciclo de vida del bucket (90 días).
3. Un lote cuyas tablas comparten tags pero tienen distintos `timeout_min` usa el mayor.
4. `max_intentos` solo se refleja en el resumen del Planner y en los logs; no hay alerta SNS por partición detenida ni por SLA.
   Al lanzar, el Planner agrega al plan `alerts_topic_arn` (de `CG3_ALERTS_TOPIC_ARN`), `mode`, `worker_type` y `workers` para que el job alerte y estime costos.
5. Cambiar los tags de una ingesta crea otro job; el anterior queda sin uso (no hay `cg3 jobs prune` todavía).
6. Una partición en `max_intentos` se libera cambiando archivos o con `cg3 run … --partition … --force`.
7. El lock con SDK antiguo sin `IfNoneMatch` degrada a no atómico (con aviso en logs); con concurrencia reservada 1 solo hay un Planner, así que el riesgo es bajo.
8. El Planner lista todo el prefijo de cada ingesta en cada ciclo; con muchos objetos habrá que acotar por fecha o usar S3 Inventory.
