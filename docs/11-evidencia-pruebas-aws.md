# 11 — Evidencia de las pruebas en AWS real

Registro de las pruebas de humo ([08](08-plan-prueba-humo.md), fases F1 a F5 y parte de F6) que se ejecutaron en una cuenta de AWS real el **13–14 de noviembre de 2026 (UTC)**. Los datos crudos exportados están en [`evidencia/aws-2026-11-13/`](../evidencia/aws-2026-11-13/README.md). Sirve como evidencia verificable de qué funciona hoy, qué falló y qué falta, para quien evalúe o reproduzca el proyecto.

> **Alcance de la evidencia.** Es una prueba de una persona, en **una cuenta, una región y con datos sintéticos**, usando el **usuario raíz** de la cuenta (no un rol acotado). Demuestra que el diseño funciona de punta a punta en AWS; **no** demuestra operación en producción, carga real, alta disponibilidad ni seguridad con roles de mínimo privilegio. Las limitaciones están en el [§9](#9-lo-que-no-se-probó).

## 1. Entorno

| | |
|---|---|
| Fecha | 2026-11-13 19:00 a 20:50 (hora local UTC−5) = 2026-11-14 00:00 a 01:50 UTC |
| Cuenta / región | Cuenta de pruebas (id omitido; en los archivos aparece como `111111111111`) / `us-east-1` |
| Credenciales | Perfil `default` de `~/.aws` = **usuario raíz** de la cuenta |
| Proyecto / ambiente | `project = "cg3-humo"`, `env = dev` (buckets `cg3-humo-<rol>-dev`) |
| Cliente | macOS (arm64), Python 3.12.12, boto3 1.44.3, AWS CLI 2.27.38 |
| Servicios en la nube | AWS Glue 5.0 (workers `G.1X`, 2 por ejecución), Lambda Python 3.12 (512 MB), EventBridge, SNS, Athena, S3, CloudFormation |
| Versión del código | Árbol del código con huella `52ecf0d5c7dfc093` (SHA-256 de los archivos de código al terminar las pruebas). Varias correcciones se hicieron **durante** las pruebas (ver [§7](#7-defectos-hallados-solo-en-aws)); no hay historial git en este árbol |
| Datos | Sintéticos, generados por [`smoke/gen_data.py`](../smoke/gen_data.py) con semilla fija |

```mermaid
flowchart LR
    F1[F1 Bootstrap<br/>stack de 15 recursos] --> F2[F2 Caso feliz<br/>1 tabla, 2000 filas]
    F2 --> F3[F3 Fallos y alertas<br/>7 escenarios]
    F3 --> F4[F4 Carga<br/>360 particiones, 15 jobs en paralelo]
    F4 --> F5[F5 Operación<br/>locks, reintentos, marcadores,<br/>rollback, UI]
    F5 --> F6[F6 parcial<br/>evento y marcador hacia<br/>la anonimización]
```

## 2. Resumen de resultados

| Fase | Qué se comprobó | Resultado |
|---|---|---|
| **F1** | `cg3 bootstrap` desde cero; actualización posterior | ✔ Stack `CREATE_COMPLETE` (15 recursos) sin intervención manual; segunda ejecución sin cambios |
| **F2** | Validar, desplegar, subir 3 archivos, estimar, ejecutar, consultar en Athena | ✔ 2000/2000 filas, tipos correctos; ✘→✔ el job quedó `FAILED` por un defecto propio (corregido) |
| **F3** | 7 escenarios de fallo y calidad; alertas SNS; reintento fuera de la ventana del cron | ✔ 8/8 resultados esperados; 3 alertas correctas sin falsos positivos |
| **F4** | 120 tablas × 3 particiones (360), 3 grupos de tags | ✔ 360/360; 15 ejecuciones simultáneas; ciclo del Planner de 65 s |
| **F5** | Archivo nuevo en partición existente; locks; job cortado; intentos agotados; marcadores; `history`/`rollback`; `cg3 ui` | ✔ todo según diseño; 3 defectos de diagnóstico corregidos |
| **F6** (parcial) | Evento `cg3.ingesta.completada` y `_CG3_SUCCESS` | ✔ evento capturado con el contenido esperado; **no** se probó con una anonimización real |

Totales: **29 ejecuciones de Glue** (23 `SUCCEEDED`, 4 `FAILED`, 2 `STOPPED`; los fallos y cortes fueron provocados salvo el defecto de F2), **3,84 DPU-horas** reales, 378 filas en `run_tables`, 372 `SUCCEEDED`. Costo aproximado de Glue: ≈ **$1,70** a $0,44/DPU-hora (precio de lista; verifíquelo). Detalle en el [§8](#8-costos-observados).

## 3. F1 — Bootstrap

```bash
cg3 bootstrap --env dev                 # simulación: lista los pasos
cg3 bootstrap --env dev --yes           # ejecución real
```

- Creó el bucket de artefactos (versioning, cifrado, bloqueo público), subió 5 artefactos, creó el stack `cg3-cg3-humo-dev` y las 4 tablas de métricas de Athena. [`01-stack-recursos.txt`](../evidencia/aws-2026-11-13/01-stack-recursos.txt)
- Verificado con la API: Lambda `python3.12`, timeout 300 s, 512 MB, **concurrencia reservada 1**, ciclo `rate(15 minutes)`, política del bucket de artefactos con `Deny` sobre `cg3/code/*`, `cg3/infra/*` y la propia política, bucket de entrada con EventBridge habilitado. [`02-lambda-ciclo-politicas.json`](../evidencia/aws-2026-11-13/02-lambda-ciclo-politicas.json)
- Invocar el Planner sin ingestas devolvió `runs: []` y `config_errors: []`.
- Repetir `bootstrap`: `stack = SIN_CAMBIOS` y el código del Planner actualizado.

## 4. F2 — Caso feliz (1 tabla)

```bash
python smoke/gen_data.py --out smoke_out --tables 1 --rows 2000 --files 3
cg3 validate smoke_out/configs/smoke_t001.yaml --env dev --sample <part-0001.csv.gz> --path-example 20250601/part-0001.csv.gz
cg3 deploy   smoke_out/configs/smoke_t001.yaml --env dev --yes
aws s3 sync smoke_out/data/smoke_t001 s3://cg3-humo-input-dev/smoke_t001 --exclude "*/_SUCCESS"      # archivos
aws s3 sync smoke_out/data/smoke_t001 s3://cg3-humo-input-dev/smoke_t001 --exclude "*" --include "*/_SUCCESS"   # marcador al final
cg3 estimate smoke_t001 --env dev     # lote, G.1X, 2 workers
cg3 run      smoke_t001 --env dev
```

| Comprobación | Resultado |
|---|---|
| Job `cg3_ingest_<hash8>` creado por el Planner | Con los 6 tags de facturación **y** `cg3:project`/`cg3:env`; permisos acotados por tags funcionaron |
| Ingesta | 3 archivos → **2000 filas**, 2000 ids distintos, `periodo=2025-06-01`, `_CG3_SUCCESS`, manifiesto, métricas |
| Tipos en Athena (sin `MSCK`, *partition projection*) | `bigint`, `decimal(18,2)`, `date`, `timestamp(3)` |
| `cg3 status` / `cg3 metrics` / `cg3 estimate` | Datos reales; `estimate` posterior: `sin_cambios` |
| Reproceso `--force` | 2000 filas otra vez, sin duplicados |
| Duración de Glue | 303 s (primera, con el defecto de salida) y 203 s |

La primera ejecución terminó como `FAILED: SystemExit: 0` aunque la ingesta se había completado: ver defecto 1 del [§7](#7-defectos-hallados-solo-en-aws).

## 5. F3 — Escenarios de fallo y alertas

Siete tablas con resultado esperado definido en `expected.json` (generador y verificador en [`smoke/`](../smoke/)):

| Tabla | Escenario | Esperado | Observado |
|---|---|---|---|
| `smoke_rejects` | 10 % de filas con monto inválido | `SUCCEEDED`, 900 válidas / 100 rechazadas | ✔ y rechazos en `logs-qa/cg3/rejected/` |
| `smoke_quality_warn` | ids duplicados, `on_violation: warn` | `SUCCEEDED` + alerta WARN | ✔ (`unique`, 99 duplicados) |
| `smoke_quality_fail` | regla `row_count` imposible, `on_violation: fail` | `FAILED`, **no publica** | ✔ nada en `landing`; alerta ERROR |
| `smoke_bad_header` | cabecera con una columna menos | `FAILED` | ✔ alerta `item_failed` |
| `smoke_dedicated` | `dedicated_run: true` | ejecución propia | ✔ |
| `smoke_alta` | `priority: alta` | `SUCCEEDED` | ✔ |
| `smoke_sin_marcador` | sin `_SUCCESS` | **no** se ingesta | ✔ `no_lista` |

`python smoke/verify.py --env dev --expected expected.json` → **`OK: 8 comprobaciones coinciden con run_tables`**.

- **Agrupación:** un ciclo creó 1 lote de 5 tablas y 1 ejecución dedicada, ambas en el mismo job (mismo conjunto de tags). `smoke_t001` quedó `fuera_de_ventana`.
- **Alertas SNS**, observadas con una cola SQS temporal suscrita al topic (luego eliminada): llegaron **exactamente 3** alertas de cg3 con severidad, tipo, tags y consulta de detalle correctos (WARN `quality_rule`, ERROR `quality_rule`, ERROR `item_failed`), **sin falsos positivos**, más el evento de EventBridge `Glue Job State Change: FAILED` del lote parcial. [`09-alertas-sns.json`](../evidencia/aws-2026-11-13/09-alertas-sns.json); métricas de SNS: 3 publicados, 3 entregados, 0 fallidos.
- **Reintento fuera de la ventana del cron:** con el backoff acortado temporalmente a 1 minuto, el Planner relanzó **solo** las 2 particiones fallidas (intento 2) aunque su tabla estaba fuera de ventana, y dejó las demás en `sin_cambios`. (El `sizing.yaml` original se restauró de inmediato.)
- Plan y resultado de ese lote: [`10-ejemplo-plan-y-resultado-lote-f3.json`](../evidencia/aws-2026-11-13/10-ejemplo-plan-y-resultado-lote-f3.json) (estado `PARTIAL`: 3 tablas ok, 2 fallidas a propósito).

## 6. F4 y F5

### F4 — Carga

```bash
python smoke/gen_data.py --out smoke_big --tables 120 --days 3 --rows 20000 --files 4     # 1440 archivos, 68 MB
# 120 × cg3 deploy (8 en paralelo) ; aws s3 sync ... ; ciclo programado del Planner
python smoke/verify.py --env dev --expected expected_normal.json
```

| Medida | Valor |
|---|---|
| Despliegue de 120 configs (con DDL de Athena) | 271 s (8 en paralelo); 120/120 correctas |
| Subida de 1440 archivos + 360 marcadores | 101 s + 12 s |
| **Ciclo del Planner con 357 candidatas** | **65 s** (timeout 300 s), 109 MB de memoria, 15 ejecuciones lanzadas, 0 bloqueadas. Sin candidatas (130 configs desplegadas): ~5 s |
| Jobs de Glue creados | 3 (uno por centro de costo); con el de F3 hay 4, **no** uno por tabla |
| Ejecuciones simultáneas | 15 (5 por grupo = `max_runs_per_tag_group`), lotes de hasta 25 particiones |
| Duración | Interna del job 255–385 s (mediana 334 s); `ExecutionTime` de Glue 324–457 s (mediana 411 s) |
| Resultado | **360/360** particiones `SUCCEEDED` y coincidentes con lo esperado (357 en el ciclo; las 3 de `smoke_t001`, fuera de ventana, con `cg3 run`); ~7,2 M de filas, 0 rechazadas |
| Cuotas | No se rozaron (la cuenta permite 2000 ejecuciones concurrentes de Glue) |
| Invocación manual durante un ciclo | Rechazada con `TooManyRequestsException` por la concurrencia reservada 1 (comportamiento previsto) |

Datos: [`03-glue-ejecuciones.csv`](../evidencia/aws-2026-11-13/03-glue-ejecuciones.csv), [`04-planner-ciclos.txt`](../evidencia/aws-2026-11-13/04-planner-ciclos.txt), [`05-metricas-runs.csv`](../evidencia/aws-2026-11-13/05-metricas-runs.csv), [`06-metricas-run_tables.csv`](../evidencia/aws-2026-11-13/06-metricas-run_tables.csv), [`08-resumen-por-tabla.csv`](../evidencia/aws-2026-11-13/08-resumen-por-tabla.csv).

### F5 — Operación

| Prueba | Resultado |
|---|---|
| **Archivo nuevo en una partición ya ingestada** (+1000 filas en `smoke_t002/003/005/007`) | Cambia la huella; se reingesta **solo esa partición** (las otras 2 `sin_cambios`): 21 000 filas y 21 000 ids distintos, sin duplicados |
| Lock **vencido** (de 6 h) en `smoke_t003` | Se reemplazó y la partición se procesó |
| Lock **vigente** en `smoke_t004` | No se lanzó; la partición quedó intacta (20 000 filas) hasta liberar el lock a mano |
| **Job cortado a los ~12 s** (`aws glue batch-stop-job-run`) en `smoke_t007` | Quedó un **lock huérfano** y no se publicó nada; el Planner no relanza mientras dure el lock, ni con `--force`, y el backoff tampoco deja relanzar sin `--force`. **Recuperación verificada:** borrar el lock + `cg3 run <tabla> --partition <pk> --force` → 21 000 filas |
| Corte tardío (`smoke_t005`, a los ~75 s) | Glue tardó ~60 s en detenerse; la ingesta alcanzó a completarse y a liberar el lock |
| **Intentos agotados** (`max_attempts = 3`) | `smoke_quality_fail` y `smoke_bad_header` quedaron **DETENIDAS** en `cg3 status`; el Planner no las relanza (`omitidas: {max_intentos: 1}`) |
| **Marcador `_SUCCESS`** (`bootstrap --marker-rule`) | Tabla de prioridad **alta**: ingesta iniciada ~8 s después del marcador, sin esperar ciclo ni ventana. Prioridad **normal**: evento ignorado (la partición espera a su ventana) |
| **Evento `cg3.ingesta.completada`** (regla temporal de EventBridge → SQS) | 4 eventos con `tabla`, `particion`, `output_bucket`, `output_prefix`, `rows_out`, `run_id` correctos |
| `cg3 history` / `rollback` | Versiones reales de S3; el rollback restauró la config previa como **versión nueva**, historial conservado; id inexistente → error claro |
| `cg3 ui` contra AWS | Cargó una config de S3, validó, mostró el plan, simuló el deploy; 403 sin token y con `Host` ajeno |

Ejemplo de manifiesto de una partición: [`11-ejemplo-manifiesto-particion.json`](../evidencia/aws-2026-11-13/11-ejemplo-manifiesto-particion.json). Resultados de calidad no `OK`: [`07-calidad-resultados.csv`](../evidencia/aws-2026-11-13/07-calidad-resultados.csv).

## 7. Defectos hallados solo en AWS

Todos se corrigieron con prueba de regresión en el mismo trabajo (las suites locales siguen verdes: CLI 107, Planner 38, job 29, humo 8).

| # | Fase | Síntoma | Causa | Corrección |
|---|---|---|---|---|
| 1 | F2 | Job de Glue `FAILED` con `SystemExit: 0` aunque la ingesta terminó bien | El entry point llamaba a `sys.exit(0)`; Glue lo trata como falla | El script termina sin `sys.exit` en éxito y lanza `RuntimeError` solo si hay tablas fallidas |
| 2 | F2 | `cg3 status` mostraba "reintentando" una partición ya ingestada | Los intentos previos no se descartaban al existir el manifiesto | `status` ignora intentos de particiones con manifiesto |
| 3 | F2 | `cg3 estimate` (dry-run) borraba estado de intentos | `clear_attempts` se ejecutaba también en dry-run | No escribe en dry-run |
| 4 | F2 | `validate` avisaba por un `sns_topic` inexistente | Aviso obsoleto (el topic lo define el stack) | Aviso eliminado |
| 5 | F5 | El Planner no decía por qué no lanzaba una partición con lock vigente | Se omitía en silencio | Se informa `lock_vigente` en el resumen |
| 6 | F5 | `status` no distinguía un lock huérfano | Solo mostraba "en curso" | Muestra antigüedad y, pasados 135 min, el procedimiento de recuperación |
| 7 | F5 | `rollback` con un id de versión inexistente mostraba un traceback | No se capturaban los errores de AWS | Mensaje claro sin traceback |
| 8 | Informe | `dpu_seconds` se documentaba como "cota superior" y **subestima ~11 %** | No cuenta el arranque y cierre de Glue (~77 s por ejecución) | Documentación y docstring corregidos (no es cota superior) |

Los defectos 1 a 7 no los detectó ninguna de las pruebas locales (Spark local, moto): aparecieron al ejecutar sobre AWS real. Es la razón principal para conservar esta evidencia.

## 8. Costos observados

Consumo de Glue medido con `DPUSeconds` de `aws glue get-job-runs` ([`03-glue-ejecuciones.csv`](../evidencia/aws-2026-11-13/03-glue-ejecuciones.csv)):

| | DPU-segundos | DPU-horas | Costo a $0,44 (lista, us-east-1) |
|---|---|---|---|
| 29 ejecuciones (todas) | 13 832 | **3,84** | ≈ **$1,69** |
| 15 ejecuciones de la prueba de carga (360 particiones) | 10 895 | 3,03 | ≈ $1,33 (≈ 30 DPU-s por partición de 20 000 filas) |

- Lo demás (Lambda, Scheduler, SNS/SQS, Athena, S3, CloudWatch) quedó en el orden de **centavos**; Cost Explorer no reflejaba aún el uso al exportar (tarda hasta 24 h), así que esa parte es estimación.
- `runs.dpu_seconds` estimó 9 822 DPU-s para las mismas 15 ejecuciones: **~11 % menos** que el consumo real (ver defecto 8).
- El precio es de lista y puede variar; contrástelo con su factura.

## 9. Lo que NO se probó

- **La ventana del asistente gráfico** (`cg3 wizard`) instalando o desinstalando; solo se verificó su lectura de estado (19 componentes ✔) y la estimación de permisos contra la cuenta. La lógica de desinstalación que usa sí se ejecutó ([§12](#12-desinstalación)).
- **Un rol que no sea la cuenta raíz.** La política que protege `cg3/code/*` exime a la raíz, así que esa defensa **no** se ejerció; tampoco los permisos acotados del Planner y de Glue frente a un administrador real distinto, ni la política de ejemplo para data engineers de [04](04-cli-config.md).
- **Bloqueo por cuotas de Glue** (las de la cuenta eran muy altas) y **cargas mayores**: el ciclo del Planner crece ~0,18 s por partición candidata; ~1600 candidatas en un ciclo superarían el timeout de 300 s.
- **Anonimización real**: en esta evidencia solo se comprobó el evento y el marcador. La lectura posterior por el módulo de anonimización se verificó después en [14](14-plan-humo-anonimizacion.md) (A3–A4); la ventana de **no atomicidad** durante un reproceso sigue sin probarse.
- **Varias cuentas o ambientes** (`prd`), varios proyectos en la misma cuenta, otras regiones, datos reales o de gran volumen, `parquet`/`json` de origen, particiones por nombre de archivo o por columna.
- Seguridad: los hallazgos **medios y bajos** de la revisión independiente siguen abiertos (ver [07](07-revision-final.md)).

## 10. Cómo reproducirlo

```bash
cp cg3.toml.example cg3.toml                     # elija su propio `project` (los nombres de bucket son globales)
pip install -e 'cli[aws]' && (cd planner && ./build.sh) && (cd job && ./build.sh)
cg3 bootstrap --env dev --yes                     # F1
python smoke/gen_data.py --out smoke_out --tables 1 --rows 2000 --files 3   # F2 y F3: ver docs/08-plan-prueba-humo.md
python smoke/verify.py --env dev --expected smoke_out/expected.json
```

La secuencia completa, con criterios de paso y limpieza, está en [08](08-plan-prueba-humo.md) y la guía de despliegue en [09](09-setup-aws.md). **Use una cuenta de pruebas y un rol acotado, no el usuario raíz**, y revise los costos antes de F4.

## 11. Privacidad de la evidencia

Los archivos exportados reemplazan el id de la cuenta por `111111111111`; no contienen credenciales, correos ni datos reales (todo es sintético). Se conservan nombres de recursos de prueba (`cg3-humo-*`) y los ids de ejecución, que no dan acceso a nada.

## 12. Desinstalación

Terminadas las pruebas se desinstaló el entorno con la misma función que usa el asistente (`wizard_core.uninstall_plan` y `wizard_core.uninstall`, invocadas desde un script; **no** desde la ventana de Tk). El plan previo listó 4 jobs de Glue, el stack y el grupo de logs de la Lambda.

| Elemento | Resultado |
|---|---|
| Stack `cg3-cg3-humo-dev` (Lambda, Scheduler, SNS, 3 roles IAM, 2 bases de Glue con sus tablas, workgroup de Athena, 2 reglas de EventBridge) | Eliminado (`stack_delete_complete`), sin `DELETE_FAILED` |
| 4 jobs de Glue `cg3_ingest_*` | Eliminados (se identifican por sus tags `cg3:project` y `cg3:env`; el job de otro origen en la cuenta no se tocó) |
| Grupo de logs `/aws/lambda/cg3-planner-…` | Eliminado |
| **Buckets** (`artifacts`, `input`, `landing`, `logs-qa`) | **Conservados**, como está diseñado; se borran a mano |
| Comprobación posterior con la CLI de AWS | Sin stack, Lambda, topics SNS, roles `cg3`, reglas ni jobs de cg3; solo quedan los 4 buckets |

Los buckets contienen datos sintéticos y, mientras existan, almacenamiento de centavos por mes. Con versioning habilitado, vaciarlos requiere borrar también las versiones (consola de S3).

## 13. Prueba de la UI web contra AWS real (2026-11-16)

Prueba adicional de la UI web local (`cg3 ui`, [12](12-ui-web.md)) en una cuenta de pruebas, con un proyecto ya instalado (`dev`) y un perfil `default`. No forma parte de la serie F1–F6 ni usó el `cg3.toml` de esas pruebas: es un entorno instalado aparte.

| Comprobación | Resultado |
|---|---|
| Conexión con el perfil `default` (sesión y proyecto instalado en `dev`) | ✔ Detectó el stack `CREATE_COMPLETE` y habilitó la interfaz |
| Mismo proyecto en `prd` (no instalado) | ✔ Bloqueó y listó los 15 componentes faltantes con los comandos para instalar |
| Lista de ingestas de S3 y edición de una existente (10 pasos sin cambios) | ✔ El borrador resultante fue idéntico al YAML original (0 diferencias) |
| Ingesta **nueva** creada solo con el asistente (muestra de 3 filas, tipos confirmados, `bigint` y `decimal(18,2)` elegidos) | ✔ Validación «config válida» |
| *Simular deploy* | ✔ DDL correcto (`decimal(18,2)`, partición `periodo date` con *partition projection*, columna `cg_ingest_date`) |
| *Desplegar* | ✔ Config versionada en `artifacts` y tabla creada en el catálogo de Glue con las columnas y la partición esperadas |
| `cg3 history`, `cg3 validate` del YAML descargado | ✔ 1 versión; `VÁLIDO` |
| Planner (`cg3 run --dry-run`) sobre la config creada | ✔ `config_errors: []`: acepta la config generada por la UI |
| Limpieza | Se eliminó la versión del objeto de config y la tabla de prueba; solo quedó la ingesta que ya existía |

### Ingesta completa con la config generada por la UI

Segunda parte, con el mismo YAML generado por el asistente (desplegado con `cg3 deploy`, que usa la misma función que el botón de la UI) y la muestra sintética `examples/ventas_diarias_20250601.csv.gz`:

| Paso | Resultado |
|---|---|
| Subir el archivo y un `_SUCCESS` vacío al bucket `input` | ✔ (ver el defecto 9) |
| `cg3 estimate` | Modo lote, `G.1X`, 2 workers, job `cg3_ingest_<hash8>` |
| `cg3 run` | El Planner creó el job y lanzó la ejecución sin errores de config |
| Job de Glue | `SUCCEEDED` en 152 s |
| Landing | `periodo=2025-06-01/` con un parquet (18 KB) y `_CG3_SUCCESS` |
| Athena | 1500 filas, 1500 ids distintos, `monto` como `decimal(18,2)` (5,60 a 899,95), fecha 2025-06-01 |
| `cg3 status --runs 1` y `run_tables` | `SUCCEEDED`, 1500 entradas, 1500 salidas, 0 rechazadas, calidad `OK` |
| Limpieza | Se borraron el job, la tabla, la config, los datos de `input` y `landing`, el estado, el lote y las filas de métricas de esa ejecución; comprobado que no quedó ningún objeto de la tabla |

**Defecto 9 (documentación):** `aws s3 cp /dev/null s3://…/_SUCCESS`, que figuraba en la guía de setup, **no crea el marcador**: la AWS CLI omite `/dev/null` con una advertencia y no sube nada. Se corrigió a `printf '' | aws s3 cp - s3://…/_SUCCESS`. Quien siguiera la guía habría visto que la partición nunca se ingesta.

## 14. Asistente gráfico (`cg3 wizard`) contra AWS real (2026-11-16)

Se recorrió el asistente de cinco pasos (docs/10) con una sesión real de AWS (perfil `default`, cuenta raíz, `us-east-1`) y un proyecto aparte (`datalake-wiz1`, ambiente `dev`) para no tocar el proyecto de trabajo. **Se manejó por código**: se llamó a los mismos métodos que ejecutan los botones (`connect`, `next`, `prev`…) en una ventana real de Tk; **no se hicieron clics con el ratón** ni se capturó la ventana contra AWS.

| Paso | Resultado |
|---|---|
| 1. Conexión | *Siguiente* deshabilitado antes de conectar; tras conectar, credenciales válidas y permisos «cuenta raíz: sin restricciones» |
| 2. Proyecto | Validación sin errores; sin `cg3.toml` previo (se usó uno temporal) |
| 3. Revisión | «No hay nada instalado: se creará todo»; *Instalar* deshabilitado hasta confirmar la cuenta |
| 4. Instalación | Terminó sola en ~100 s: bucket de artefactos, artefactos, stack, tablas de métricas; escribió el `cg3.toml` |
| 5. Listo | «✔ Proyecto instalado: todos los componentes existen» |
| Desinstalación | La revisión listó stack (10 recursos), grupo de logs y 4 buckets que se conservan; el botón exigió escribir el proyecto; terminó en ~100 s: «✔ Desinstalación terminada» y listó los 4 buckets pendientes |

**Limpieza:** tras desinstalar no quedaban stack, grupo de logs ni bases de Glue del proyecto. Los 4 buckets (solo contenían artefactos del instalador y resultados de Athena) se vaciaron, versiones incluidas, y se eliminaron; comprobado. El proyecto de trabajo siguió intacto (`CREATE_COMPLETE`).

**No probado:** clics reales sobre la ventana, apariencia con datos reales, un rol que no sea la cuenta raíz (la estimación de permisos rama «denied»/«unknown» solo se probó con servicios simulados), ni Windows/Linux.
