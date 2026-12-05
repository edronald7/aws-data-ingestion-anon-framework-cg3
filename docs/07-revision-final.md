# 07 — Revisión final y checklist previo a producción

Estado: diseño completo e implementado en las fases 0–5. Verificado en local (Spark 3.5.3 en un `Storage` de disco, moto para S3/Athena/Glue simulados, `cfn-lint`) y, **parcialmente, en AWS real**: el bootstrap y el caso feliz de una tabla (ver §0). El resto del plan de humo sigue pendiente.

## 0. Evidencia en AWS real (2026-11-13)

Se ejecutaron en una cuenta de pruebas (`us-east-1`, usuario raíz y datos sintéticos) las fases F1 a F5 del [plan de humo](08-plan-prueba-humo.md): bootstrap, caso feliz, escenarios de fallo con alertas, una carga de 360 particiones y la operación (locks, reintentos, marcadores, rollback, UI). Resultados, defectos hallados, costos y **lo que no se probó**: [docs/11](11-evidencia-pruebas-aws.md) (datos crudos en [evidencia/](../evidencia/aws-2026-11-13/README.md)). La anonimización tiene su propia evidencia en [docs/14](14-plan-humo-anonimizacion.md).

Observaciones de esas pruebas que conviene conocer y que no están en los defectos corregidos:

**Comportamientos observados en F3 que conviene conocer:** (a) cada intento fallido vuelve a emitir sus alertas (hasta `max_attempts` = 3 veces); (b) un lote `PARTIAL` genera además el evento de falla del job de Glue, así que una tabla fallida produce 2 notificaciones distintas (la de cg3 con el detalle y la del job); (c) una ejecución de 2 workers G.1X tarda ~107–116 s incluso con 3 archivos pequeños por tabla.
**Hallazgos de calibración de F4 (no son defectos):** (1) el dimensionamiento por **bytes** dio siempre el mínimo (2 workers) porque cada lote pesaba ~4 MB comprimidos, pero el tiempo lo domina el costo por partición (~13 s por partición con 6 hilos y 2 workers), no los bytes: si interesa bajar la latencia con muchas tablas pequeñas, conviene que el dimensionamiento considere también el número de particiones del lote o subir `threads_per_run`; (2) el costo del Planner crece con las particiones candidatas (~0,18 s por candidata: listados y lecturas/escrituras de estado secuenciales): ~1600 candidatas en un ciclo superarían el timeout de 300 s; hoy no hay un tope de candidatas por ciclo ni paralelismo en esas llamadas; (3) el límite `max_runs_per_tag_group` = 5 y lotes de 25 dejan un máximo de 125 particiones por grupo y ciclo: el resto espera al siguiente ciclo (aparece en `blocked`).

## 1. Qué se revisó
Análisis estático (`pyflakes`), coherencia de contratos entre componentes, lógica del Planner y del job, seguridad (UI, SQL, IAM) y coherencia de la documentación con el código.

| Verificación | Resultado |
|---|---|
| Pruebas job / Planner / CLI | 27 / 27 / 50 (CLI con moto; 33 sin `boto3`) |
| `cfn-lint infra/bootstrap.yaml` | sin hallazgos |
| `pyflakes` | sin hallazgos |
| Contratos entre piezas | El plan del Planner lo lee el parser del job (prueba); las claves de estado y locks coinciden (`cg3/state/…`, `cg3/locks/…`); el DDL de métricas coincide con los esquemas del job (prueba) |

## 2. Hallazgos corregidos en esta revisión
| # | Hallazgo | Corrección |
|---|---|---|
| 1 | **Reintentos bloqueados por la ventana del cron.** Tras lanzar, la tabla quedaba fuera de ventana hasta el siguiente disparo, así que una falla no se reintentaba el mismo día (la prueba de backoff lo ocultaba con `ignore_gate`) | Bandera `_retry.json`: la tabla sigue evaluable (con su backoff) hasta que la partición se ingesta o se agotan los intentos. Pruebas de regresión |
| 2 | **UI vulnerable a DNS rebinding** (solo validaba el token) | Se valida el encabezado `Host` (solo `127.0.0.1`, `localhost`, `[::1]`). Prueba |
| 3 | Documentación desfasada: rutas `_state/`, ejemplo de manifiesto y de evento, regla de lock vencido, comportamiento del evento de marcador, `schedule` como "derivado" | Corregido en docs 01, 02 y 06 |
| 4 | Imports y f-strings sin uso; descripción del CLI obsoleta | Limpiado |
| 5 | Falta de aviso sobre escritura no atómica de la partición | Documentado en 05 (límite 4) |

### 2b. Revisión de seguridad independiente (hallazgos altos corregidos)
| # | Hallazgo | Corrección | Prueba |
|---|---|---|---|
| A1 | El Planner y el job confiaban en la config: una config podía sobrescribir otras tablas o `logs-qa` | Validación en el Planner (identidad, buckets fijos, prefijos, colisiones: gana la más antigua) y de nuevo en `parse_plan`; `source.bucket`/`target.bucket` eliminados del schema; `cg3 deploy` comprueba solapes | `TestConfigTrust`, `test_rejects_untrusted_config_decisions`, `TestConfigTrustCli` |
| A2 | `tabla` sin sanear en claves de estado y rutas | Regex estricta y coincidencia con la carpeta de la config | ídem |
| A3 | Permisos de Glue del Planner sobre `cg3_ingest_*` de todos los proyectos, con `UpdateJob`/`GetJobRun` sin uso | Condiciones por tags `cg3:project`/`cg3:env`; quitados `UpdateJob` y `GetJobRun` | `TestTemplateHardening` (revisa la plantilla como texto) |
| A4 | El rol de Glue heredaba `AWSGlueServiceRole` (`glue:*` sobre `*`) | Política inline mínima (logs `/aws-glue/*`, métricas `Glue`, S3 acotado) | ídem |
| A5 | Nada impedía escribir `cg3/code/*`, que ejecutan Glue y la Lambda | Política de bucket que deniega escritura en `cg3/code/*`, `cg3/infra/*` y cambios de la propia política, salvo `artifacts_admins` | ídem + `test_bootstrap_explains_denied_code_upload` |

**Verificado en AWS real (caso feliz):** el job corre con el rol de Glue reducido y las condiciones `aws:RequestTag`/`aws:ResourceTag` del Planner se evalúan como se espera. Falta comprobar la política de `artifacts` con un rol no administrador. Los hallazgos **medios y bajos** de esa revisión siguen abiertos (ReDoS en `layout`/`pattern`, validación de `sizing.yaml`, XSS y token de la UI, retención de `rejected/` con buckets existentes, contenido de las alertas, política del topic SNS, permisos de S3 más amplios de lo necesario, cadena de suministro).

## 3. Riesgos abiertos (no corregidos, a conocer)
| Riesgo | Impacto | Mitigación sugerida |
|---|---|---|
| **Probado en AWS real: bootstrap, caso feliz, fallos con alertas, carga de 360 particiones y operación (locks, reintentos, marcadores, rollback, UI)** y la lógica de desinstalación (faltan el asistente gráfico, el bloqueo por cuotas, una carga mayor y un rol no raíz) | Medio |
| **El ciclo del Planner crece con las particiones candidatas** (65 s para 357; sin tope ni paralelismo) | Medio | Acotar candidatas por ciclo, paralelizar las llamadas a S3, o subir el timeout de la Lambda; vigilar `Duration` en CloudWatch | Completar el plan de humo ([08](08-plan-prueba-humo.md)) antes de cualquier uso productivo |
| El Planner lista **todo el prefijo** de cada ingesta en cada ciclo y las tablas en reintento se evalúan fuera de ventana | Medio (costo y tiempo con millones de objetos) | Acotar por fecha en el layout, S3 Inventory, o subir `planner_cycle_minutes` |
| Escritura de partición **no atómica** (`overwrite`) | Medio | Consumidores deben exigir `_CG3_SUCCESS`; el Planner reintenta |
| Los valores de `sizing.yaml` (lote de 25 tablas/20 GB, dedicada >10 GB, workers por escalón) son **supuestos** | Medio (costo/rendimiento) | Calibrar con 1–2 semanas de `runs`/`run_tables` |
| `dpu_seconds` es una estimación que **subestima ~11 %** (no cuenta el arranque y cierre de Glue); el costo real viene de la factura por job (tags) o de `DPUSeconds` de Glue | Bajo | Activar los tags como *cost allocation tags* en Billing (acción de plataforma) |
| Tags distintos → un job Glue por combinación; crecimiento sin gobierno | Bajo-medio | Gobernar los valores permitidos de `centro_costo`, `unidad`, etc.; `cg3 jobs prune` pendiente |
| Si el job se cae a mitad, se pierden las métricas de las tablas ya procesadas de esa ejecución | Bajo | Los datos y manifiestos sí quedan; reproceso con `cg3 run … --force` |
| Sin alertas por SLA de partición que no llegó ni por partición detenida (`max_intentos`) | Medio | Visible con `cg3 status` (detenidas); alerta pendiente |
| Falta una tabla de **pruebas de carga** (cientos de tablas, GB reales) | Medio | Incluir en la prueba de humo |

## 4. Checklist de prueba de humo

El plan completo (comandos, criterios, go/no-go y limpieza) está en [08-plan-prueba-humo.md](08-plan-prueba-humo.md); el de la anonimización, en [14](14-plan-humo-anonimizacion.md).
