# 08 — Plan de prueba de humo en AWS dev

Objetivo: comprobar en una cuenta **dev** real lo que hasta ahora solo se verificó en local (IAM, cuotas de Glue, Athena, EventBridge, escritura condicional de S3), y decidir si cg3 puede pasar a un piloto. **F1 a F5 ya se ejecutaron con éxito (F6 solo en parte: el evento y el marcador; no con la anonimización real)** (resultados y defectos hallados en [07 §0](07-revision-final.md)); F7 (limpieza) sigue pendiente. Los umbrales marcados *(propuesto)* son un punto de partida para acordar.

Requiere haber completado [09-setup-aws.md](09-setup-aws.md) §1–§3 (qué se despliega, prerrequisitos y credenciales) y tener su `cg3.toml` ([15 §3](15-guia-administrador.md)). Los comandos usan `${PROJECT}` para el prefijo de recursos.

Herramientas en [`smoke/`](../smoke/): `gen_data.py` (datos y configs sintéticos + `expected.json`), `verify.py` (compara `expected.json` con `run_tables`) y un **ensayo local** que corre todo el flujo (generador → Planner → job Spark → verificación) sin AWS.

## 1. Flujo del plan

```mermaid
flowchart TD
    F0[F0 Preparación y ensayo local] --> F1[F1 Bootstrap del ambiente]
    F1 --> F2[F2 Caso feliz: 1 tabla]
    F2 --> F3[F3 Escenarios de fallo y alertas]
    F3 --> F4[F4 Carga: decenas de tablas, 3 centros de costo]
    F4 --> F5[F5 Operación: reproceso, locks, rollback, UI]
    F5 --> F6[F6 Contrato con anonimización]
    F6 --> G{Go / No-go}
    G -->|Go| P[Piloto con tablas reales de bajo riesgo]
    G -->|No-go| X[Corregir y repetir la fase fallida]
    P --> L[F7 Limpieza de lo de humo]
    X --> L
```

Regla: si una fase falla, **se detiene** y se corrige antes de seguir (las fases dependen una de otra). Anotar cada resultado en la plantilla del §9.

## 2. Prerrequisitos

| Qué | Detalle |
|---|---|
| Cuenta | Cuenta **dev** dedicada (confirmar con `aws sts get-caller-identity` antes de cada fase). Nunca prd |
| Quién ejecuta `bootstrap` | Rol de plataforma con permisos sobre CloudFormation, IAM (roles con nombre), Lambda, Glue, Athena, EventBridge Scheduler/Events, SNS y S3 |
| Quién ejecuta el resto | Un data engineer con los permisos de [04-cli-config.md](04-cli-config.md) §5 |
| Cuotas de Glue | Revisar en *Service Quotas* (servicio AWS Glue): ejecuciones concurrentes por cuenta, DPU máximos, nº de jobs y tasa de `StartJobRun`. Anotar los valores; el plan de carga (F4) depende de ellos |
| Bucket `input` | Si ya existe, habilitar notificaciones a EventBridge **fusionando** la configuración actual (el comando `put-bucket-notification-configuration` reemplaza la existente). Solo necesario para probar el marcador `_SUCCESS` (F5) |
| Billing | Activar los tags `centro_costo`, `unidad`, `proyecto`… como *cost allocation tags* (aparecen hasta ~24 h después) |
| Correo | Un buzón para `--alert-email`; confirmar la suscripción SNS cuando llegue el correo |
| Local | Python ≥3.10, Java 17/21 (solo para el ensayo local), `pip install -e 'cli[aws]'` |

Costo: depende de DPU-segundos de Glue, Lambda/Athena/S3 (mínimo). Estimarlo con la columna `dpu_seconds` de `runs` (estimación que subestima ~10 % por no contar el arranque de Glue) o, mejor, con `DPUSeconds` de `aws glue get-job-runs`, y el precio vigente de Glue en la región; fijar un tope antes de F4 (p. ej. alarma de presupuesto en la cuenta dev).

## 3. F0 — Preparación y ensayo local

```bash
cd smoke
PYTHONPATH=. python -m unittest test_smoke test_rehearsal_local   # ensayo punta a punta sin AWS (requiere pyspark)
python gen_data.py --out smoke_out --tables 30 --days 1 --rows 2000
(cd ../planner && ./build.sh) && (cd ../job && ./build.sh)         # planner.zip, cg3job.zip, cg3_ingest.py
export AWS_PROFILE=<perfil-dev> AWS_DEFAULT_REGION=<region>
export PROJECT=<proyecto>                                            # el mismo `project` de su cg3.toml (ver docs/09-setup-aws.md)
aws sts get-caller-identity                                          # confirmar que es dev
```

`gen_data.py` crea 30 tablas normales (repartidas en 3 centros de costo) más 7 escenarios, con `expected.json`:

| Tabla | Centro | Escenario | Resultado esperado |
|---|---|---|---|
| `smoke_t001`…`t030` | a / b / c | Normal (3 archivos + `_SUCCESS`) | `SUCCEEDED`, 2000 filas válidas |
| `smoke_rejects` | d | 10 % de filas con monto inválido | `SUCCEEDED`, 900 válidas / 100 rechazadas |
| `smoke_quality_warn` | d | ids duplicados, `on_violation: warn` | `SUCCEEDED`, `quality_status = VIOLATION`, alerta WARN |
| `smoke_quality_fail` | d | `row_count` mínimo imposible, `on_violation: fail` | `FAILED`, no publica en landing, alerta ERROR `quality_rule` |
| `smoke_bad_header` | d | Cabecera con una columna menos | `FAILED`, alerta ERROR `item_failed` |
| `smoke_dedicated` | d | `dedicated_run: true` | `SUCCEEDED` en ejecución propia |
| `smoke_alta` | d | `priority: alta` (para el evento de marcador) | `SUCCEEDED` |
| `smoke_sin_marcador` | d | Falta `_SUCCESS` | **No** se ingesta |

**Criterio F0:** las pruebas locales pasan. (Si `expected.json` no coincide con el ensayo local, el defecto está en el código, no en AWS.)

## 4. F1 — Bootstrap

```bash
cg3 bootstrap --env dev                                   # simulación: revisar los pasos
cg3 bootstrap --env dev --yes --alert-email <correo>      # ejecuta (rol de plataforma)
```

| Comprobación | Cómo | Esperado |
|---|---|---|
| Stack | `aws cloudformation describe-stacks --stack-name cg3-${PROJECT}-dev` | `CREATE_COMPLETE`; salidas con el Planner, el rol de Glue y el topic |
| Buckets | `aws s3api head-bucket` de los 4 (artifacts, input, logs-qa, landing) | existen; artifacts con versioning |
| Código subido | `aws s3 ls s3://${PROJECT}-artifacts-dev/cg3/code/ --recursive` | `planner.zip`, `cg3job.zip`, `cg3_ingest.py` |
| Lambda | `aws lambda get-function-configuration --function-name cg3-planner-${PROJECT}-dev` | `python3.12`, concurrencia reservada 1, variables `CG3_*` |
| Ciclo | `aws scheduler get-schedule --name cg3-planner-cycle-${PROJECT}-dev` | `rate(15 minutes)` |
| Athena | `aws athena list-table-metadata --catalog-name AwsDataCatalog --database-name cg3_metrics_dev` | 4 tablas: `ingesta_metrics`, `quality_results`, `run_tables`, `runs` |
| Idempotencia | repetir `cg3 bootstrap --env dev --yes` | sin errores; `sizing.yaml` no se pisa |
| Planner vacío | `aws lambda invoke --function-name cg3-planner-${PROJECT}-dev --payload '{"source":"cg3.cycle"}' --cli-binary-format raw-in-base64-out out.json` | respuesta con `runs: []` y `config_errors: []` |

**Criterio F1:** todo lo anterior, sin intervención manual. Si falla un permiso, anotar la acción exacta denegada: es insumo para afinar las políticas del stack.

## 5. F2 — Caso feliz (1 tabla)

```bash
cg3 validate smoke_out/configs/smoke_t001.yaml --env dev --sample <un part-000N.csv.gz>
cg3 deploy smoke_out/configs/smoke_t001.yaml --env dev --yes
aws s3 sync smoke_out/data/smoke_t001 s3://${PROJECT}-input-dev/smoke_t001 --exclude "*/_SUCCESS"
aws s3 sync smoke_out/data/smoke_t001 s3://${PROJECT}-input-dev/smoke_t001 --exclude "*" --include "*/_SUCCESS"   # el marcador va al final
cg3 estimate smoke_t001 --env dev                        # modo lote, G.1X, 2 workers, GB estimados
cg3 run smoke_t001 --env dev                             # no esperar el ciclo de 15 min
aws glue get-job-runs --job-name <cg3_ingest_hash8 de estimate> --max-results 1
```

Esperado (anotar tiempos):
- Job creado `cg3_ingest_<hash8>` con los 6 tags del grupo; ejecución `SUCCEEDED`.
- `landing`: `smoke_t001/periodo=2025-06-01/*.parquet` + `_CG3_SUCCESS`; **sin** la columna `periodo` dentro del archivo.
- `logs-qa`: manifiesto `cg3/state/smoke_t001/20250601.json`, `batches/<run_id>/{plan,launch,result}.json`; el lock **ya no existe**.
- Athena: `SELECT count(*) FROM db_<slug>_landing_dev.smoke_t001 WHERE periodo = DATE '2025-06-01'` → 2000 (sin `MSCK`, por *partition projection*).
- `python verify.py --env dev --expected smoke_out/expected.json` muestra solo las tablas aún no cargadas como faltantes; `smoke_t001` coincide.
- `cg3 status smoke_t001 --env dev --runs 1`, `cg3 metrics smoke_t001 --env dev --last 1` devuelven datos.
- **Idempotencia**: invocar el Planner otra vez → no lanza nada (`sin_cambios`).
- Medir: tiempo total (llegada del archivo → `_CG3_SUCCESS`), arranque de Glue, `dpu_seconds`.

**Criterio F2:** todo lo anterior. Es el criterio mínimo para continuar.

## 6. F3 — Escenarios de fallo y alertas

```bash
for f in smoke_out/configs/smoke_{rejects,quality_warn,quality_fail,bad_header,dedicated,alta,sin_marcador}.yaml; do
  cg3 deploy "$f" --env dev --yes; done
aws s3 sync smoke_out/data s3://${PROJECT}-input-dev/ --exclude "smoke_t*" --exclude "*/_SUCCESS"
aws s3 sync smoke_out/data s3://${PROJECT}-input-dev/ --exclude "*" --include "smoke_*/*/_SUCCESS" --exclude "smoke_t*"
aws lambda invoke --function-name cg3-planner-${PROJECT}-dev --payload '{"source":"cg3.cycle"}' --cli-binary-format raw-in-base64-out out.json
```

| Comprobación | Esperado |
|---|---|
| Planner | Una ejecución dedicada (`smoke_dedicated`) y un lote para el resto del centro `cc-smoke-d`; `smoke_sin_marcador` **no** aparece |
| `verify.py` (solo escenarios) | Sin diferencias para los 7 escenarios |
| SNS (correo) | WARN `quality_rule` (`smoke_quality_warn`), ERROR `quality_rule` (`smoke_quality_fail`), ERROR `item_failed` (`smoke_bad_header`); **ninguna** de `smoke_rejects` ni de las normales |
| Landing | No existe `smoke_quality_fail/` ni `smoke_bad_header/`; `smoke_rejects` tiene 900 filas |
| Rechazos | `logs-qa/cg3/rejected/smoke_rejects/20250601/<run_id>/` con la columna `errores` |
| Estado de reintento | `cg3 status --env dev` muestra las dos fallidas como *reintentando*; tras 3 intentos (backoff 60 min, se puede acortar editando `sizing.yaml`) pasan a *detenidas* |
| Falla del job completo | Opcional: forzar un `--extra-py-files` inválido en un job de prueba y confirmar la alerta EventBridge → SNS de `FAILED` |

**Criterio F3:** todas las alertas llegan con la severidad y el tipo correctos; ningún falso positivo; ningún dato de una partición bloqueada en landing.

## 7. F4 — Carga

```bash
python gen_data.py --out smoke_big --tables 120 --days 3 --rows 20000 --files 4
for f in smoke_big/configs/smoke_t*.yaml; do cg3 deploy "$f" --env dev --yes; done
# subir datos (sin _SUCCESS), luego los marcadores, y dejar que actúe el ciclo programado o invocarlo a mano
```

| Medir | Cómo | Criterio *(propuesto)* |
|---|---|---|
| Duración del ciclo del Planner | CloudWatch Logs / duración de la Lambda | < 180 s (60 % del timeout de 300 s). Si no, acotar por fecha o espaciar ciclos |
| Nº de jobs Glue | `aws glue list-jobs` | 4 (3 centros normales + el de escenarios), no uno por tabla |
| Lotes | `batches/<run_id>/plan.json` y `runs` | ≤ 25 tablas y ≤ 20 GB estimados por lote; las dedicadas aparte |
| Cuotas | resumen del Planner (`blocked`) y errores de `StartJobRun` | Sin errores no controlados; si hay `blocked`, el resto se procesa en ciclos siguientes |
| Resultados | `verify.py` y `run_tables` | 100 % de las particiones esperadas `SUCCEEDED` |
| Tiempo de extremo a extremo | `runs.duration_s` y marcas S3 | Registrar p50/p95 |
| Costo | `SUM(dpu_seconds)` de `runs` por centro de costo | Registrar; contrastar con la factura (tags) cuando estén activos |
| Paralelismo interno | log del job (`threads`) | Sin errores de contención entre tablas del mismo lote |

Con los resultados, **calibrar `sizing.yaml`** (tamaño de lote, umbral de ejecución dedicada, workers por escalón) y repetir una vez para confirmar la mejora.

**Criterio F4:** sin pérdida de datos ni particiones omitidas, sin alertas espurias, ciclo dentro del umbral y cuotas gestionadas sin intervención.

## 8. F5 y F6 — Operación y contrato con anonimización

| # | Prueba | Esperado |
|---|---|---|
| 1 | Llega un archivo nuevo a una partición ya ingestada | La huella cambia → se reingesta **toda** la partición; el conteo en Athena refleja el nuevo total, sin duplicados |
| 2 | `cg3 run smoke_t001 --env dev --partition 20250601 --force` | Reingesta aunque la huella no cambie |
| 3 | Lock vencido: crear a mano `cg3/locks/smoke_t002/20250601.lock` con `created_at` de hace 6 h | El Planner lo reemplaza y procesa; con un lock reciente **no** procesa |
| 4 | Cortar un job a mitad (`aws glue batch-stop-job-run`) | Lock vencido o liberado, reintento posterior con backoff; `cg3 status` lo muestra |
| 5 | `cg3 history smoke_t001` / `rollback` a una versión anterior (`--yes`) | Nueva versión creada, historial intacto; un rollback a una versión que ya no valida se rechaza |
| 6 | Marcador `_SUCCESS` con `--marker-rule` (re-ejecutar `bootstrap` con la bandera; el bucket debe tener EventBridge) | `smoke_alta` se ingesta sin esperar el ciclo; una tabla normal responde `diferido` |
| 7 | `cg3 ui` contra dev: cargar de S3, validar, plan, simular y desplegar | Funciona; un `POST` sin token o con otro `Host` da 403 |
| 8 | Regla EventBridge de prueba (`source: cg3`, `detail-type: cg3.ingesta.completada`) hacia una cola/log | Un evento por partición escrita, con `output_bucket` y `output_prefix` válidos |
| 9 | Un consumidor de prueba que lee de `landing` | Solo debe leer particiones con `_CG3_SUCCESS`; confirmar que durante un reproceso la partición queda sin marcador (escritura no atómica) |
| 10 | Con la anonimización real escuchando el evento | Lee la partición correcta y escribe en `analytics`; sin lecturas parciales |

## 9. Go / No-go y registro

**Go al piloto** si F1–F4 cumplen sus criterios, F5 #1, #2, #3 y #5 pasan, y F6 #8–#10 pasan con la anonimización real. **No-go** ante cualquier pérdida o duplicado de datos, falsos positivos/negativos de alertas, o dependencia de pasos manuales no documentados.

| Fase / paso | Criterio | Resultado (OK / falla) | Evidencia (enlace, log, captura) | Fecha y responsable |
|---|---|---|---|---|
| F0 | Ensayo local verde | | | |
| F1 | Stack y comprobaciones | | | |
| F2 | Caso feliz e idempotencia | | | |
| F3 | Fallos y alertas | | | |
| F4 | Carga y calibración | | | |
| F5 | Operación | | | |
| F6 | Contrato con anonimización | | | |

## 10. Si algo falla: dónde mirar

| Síntoma | Causa probable | Dónde mirar |
|---|---|---|
| `bootstrap` falla con `AccessDenied` | Permisos del rol de plataforma | Evento fallido en CloudFormation; ajustar políticas |
| Planner `AccessDenied` al crear el job | `iam:PassRole` o `glue:CreateJob` | Logs de la Lambda; política `cg3-planner-<project>-<env>` |
| Respuesta `blocked` con `ConcurrentRunsExceeded` / cuota | Cuotas de Glue o `MaxConcurrentRuns` | Service Quotas; bajar `max_runs_per_*` en `sizing.yaml` |
| El job no arranca (`--extra-py-files` o script no encontrados) | Artefactos ausentes o rol sin lectura | `s3://…-artifacts-dev/cg3/code/glue/`; política `ReadCode` |
| El job termina `FAILED` sin `result.json` | Error antes del plan (parámetros, Spark) | Logs del job en CloudWatch; `plan.json` presente |
| Particiones que nunca se lanzan | Falta marcador, `include_glob`, layout o ventana | `cg3 estimate` (muestra `omitidas` por causa) y el resumen del Planner |
| Lock "pegado" | Job caído | Esperar `timeout_min` + 15 min o borrar el lock a mano tras confirmar que no corre |
| Athena sin filas | Falta `bootstrap` de tablas o fecha fuera de la proyección | `SHOW TABLES`; la proyección parte en 2025-01-01 |
| No llegan correos | Suscripción no confirmada o `alerts.on_*` en `false` | SNS (suscripción), config de la ingesta |
| `put_if_absent` no atómico (aviso en logs) | `boto3` del runtime sin `IfNoneMatch` | Empaquetar un `boto3` reciente con el Planner |

## 11. F7 — Limpieza

Hacerla **solo en la cuenta dev** y tras confirmar el perfil. Opción A (el ambiente se reutiliza): borrar solo lo de humo.

```bash
for t in $(aws s3 ls s3://${PROJECT}-artifacts-dev/cg3/config/ingestas/ | awk '/smoke_/{print $2}'); do
  aws s3 rm "s3://${PROJECT}-artifacts-dev/cg3/config/ingestas/$t" --recursive; done
aws s3 rm s3://${PROJECT}-input-dev/ --recursive --exclude "*" --include "smoke_*"
aws s3 rm s3://${PROJECT}-landing-dev/ --recursive --exclude "*" --include "smoke_*"
aws s3 rm s3://${PROJECT}-logs-qa-dev/cg3/state/ --recursive --exclude "*" --include "*smoke_*"
# tablas Athena de landing: DROP TABLE db_<slug>_landing_dev.smoke_*
```

Opción B (desmontar todo): `aws cloudformation delete-stack --stack-name cg3-${PROJECT}-dev`, luego vaciar y borrar los buckets (tienen `DeletionPolicy: Retain`; el de artifacts está versionado: eliminar también las versiones) y borrar los jobs creados por el Planner (`aws glue list-jobs` → `delete-job` de los `cg3_ingest_*`; no pertenecen al stack).
