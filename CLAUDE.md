# cg3 — guía para agentes y colaboradores

Ingesta genérica a un lakehouse en AWS: **Planner** (Lambda) → **jobs Glue** (PySpark, uno por conjunto de tags, multi-tabla) → `landing` + métricas/calidad en `logs-qa`. Configuración y estado solo en S3. La anonimización es un **módulo independiente** (`docs/13`: implementado, probado en local y verificado en una cuenta dev real con datos sintéticos, evidencia en `docs/14`) que lee de `landing` o `staging` y escribe en `analytics`. Documentación en `docs/` (empiece por `README.md` y `docs/01-arquitectura.md`; las guías paso a paso son `docs/15` —administrador, una sola vez— y `docs/16` —data engineer, cada ingesta—).

## Mapa del repositorio y agentes
| Carpeta | Contenido | Agente |
|---|---|---|
| `cli/` | CLI `cg3`: config, validación, DDL, `cg3.toml`, despliegue, operación, UI web local (`ui.py`, `uiconn.py`, `web/`; docs/12; modos `cg3 ui` y `cg3 ui anon`), asistente gráfico (`wizard*.py`, `build.py`) | `cg3-cli` |
| `planner/` | Lambda Planner: descubrimiento, lotes por tags, locks, reintentos | `cg3-planner` |
| `job/` | Job Glue PySpark: lectura, tipado, rechazos, escritura por partición | `cg3-job` |
| `job/cg3job/{metrics,quality,alerts,reporting}.py`, `infra/metrics_tables.sql` | Métricas, reglas de calidad, alertas SNS | `cg3-calidad` |
| `infra/bootstrap.yaml`, IAM, nombres, desinstalación (`wizard_core.uninstall`) | Infraestructura (CloudFormation) y permisos | `cg3-infra` |
| `anon/`, `infra/anon.yaml`, `infra/anon_metrics_tables.sql`, `schema/anon.schema.json`, `cli/cg3/anonconfig.py`, `docs/13`, `docs/14` | Módulo de anonimización: stack propio, schema y validación de su config, núcleo compartido (llaves, plan, manifiesto, expresiones de Spark), job de Glue (`anon/cg3_anon.py`, `runner`, `transform`, `audit`), Lambda de trigger (`trigger`, `discovery`, `configs`, `state`, `handler`), CLI `cg3 anon` (`cli/cg3/anon{cli,local,_aws,ddl,suggest,lib}.py`), su UI (`cg3 ui anon`: `cli/cg3/uianon.py`, rutas `/api/anon/*` y vistas en `cli/cg3/web/`) y su componente del asistente (`cli/cg3/wizard_anon.py`: nunca borra datos, secretos ni CMK). Infra → `cg3-infra`; llaves, permisos y UI → `cg3-seguridad` | `cg3-anon` |
| `smoke/`, `docs/08-*` | Prueba de humo, ensayo local, runbook | `cg3-operacion` |
| `docs/`, `README.md` | Documentación (guías por rol: `docs/15` y `docs/16`; `docs/17` = normalización y plantillas, generado por `docs/tools/generar_17_normalizacion.py` y verificado por `cli/tests/test_docs_normalization.py`; los comandos de las guías los valida `cli/tests/test_docs_commands.py`). Imágenes en `docs/assets/diagramas/` y capturas en `docs/img/`, sin datos personales (el repositorio es público); `docs/articulo/` es local y no se publica | `cg3-docs` |
| todo | Revisión de seguridad | `cg3-seguridad` |
| CI, licencia, versiones | Publicación | `cg3-release` |

Los agentes viven en `.claude/agents/` (uno por módulo; `cg3-anon` es el de la anonimización). Para tareas que cruzan módulos, empiece por el agente del módulo que **define el contrato** (ver abajo) y luego el de quien lo consume.

## Contratos que no se rompen sin actualizar a todos los consumidores
1. **`plan.json` v1** (Planner → job): `job/cg3job/plan.py` (`parse_plan`) y `planner/cg3planner/planner.py`. Una prueba carga el plan del Planner con el parser del job.
2. **Claves de estado en `logs-qa`**: `cg3/state/<tabla>/<partition_key>.json`, `_last_launch.json`, `_retry.json`, `_attempts/<pk>.json`, `cg3/locks/<tabla>/<pk>.lock`, `cg3/batches/<run_id>/`, `cg3/metrics/<tabla_métrica>/fecha=…`, `cg3/rejected/…`. Las escribe/lee el Planner y el job.
3. **Tablas de métricas**: esquemas en `job/cg3job/reporting.py` ↔ `infra/metrics_tables.sql`, y los de la anonimización en `anon/cg3anon/reporting.py` ↔ `infra/anon_metrics_tables.sql` (una prueba verifica cada paridad).
4. **Nombres de recursos**: todo sale de `cli/cg3/buckets.py` (`Names`: proyecto + ambiente + overrides). Prohibido escribir nombres de bucket, stack, función o base de datos a mano; en CloudFormation llegan como parámetros que calcula el CLI.
5. **Manifiesto y `_CG3_SUCCESS`** por partición en `landing`, y el evento `cg3.ingesta.completada`. La anonimización **no depende del evento**: se entera por el marcador (`_CG3_SUCCESS` en `landing`; `_SUCCESS` o `_CG3_SUCCESS` en `staging`, escrito por la curación al final y reescrito al reprocesar; `docs/13 §3`).
6. **Tags obligatorios**: `centro_costo, owner, unidad, tipo, proyecto_global, proyecto` (`cli/cg3/tags.py`). El nombre del job Glue es `cg3_ingest_<hash8>` del conjunto de tags **y** de `proyecto/ambiente`.
7. **Límites de confianza de la config** (`docs/02 §7b`): el Planner valida cada config (`planner/cg3planner/config_check.py` + `cli/cg3/buckets.py`) y el job revalida el plan (`job/cg3job/plan.py`): tabla = carpeta, buckets fijos por proyecto, prefijos seguros y sin solapes. Las dos implementaciones de las reglas deben coincidir (prueba de paridad). Una config nunca elige bucket.
8. **Código protegido**: `cg3/code/*` y `cg3/infra/*` en `artifacts` solo los escriben los `artifacts_admins` (política de bucket); los roles de Glue y del Planner son de mínimo privilegio y no deben ampliarse sin revisión.
9. **Schema de config**: `schema/ingesta.schema.json` (única fuente) + `semantic_checks` en `cli/cg3/config.py`.
10. **Anonimización** (`docs/13`): config en `artifacts/cg3/config/anonimizaciones/<nombre>/config.yaml`, schema `schema/anon.schema.json` + `cli/cg3/anonconfig.py`; estado propio en `logs-qa` (`cg3/anon/{state,locks,batches}/…`, `cg3/metrics/anon_*`), que **no se mezcla** con el de la ingesta; nombres en `Names` (`anon_*`, rol `staging`); job `cg3_anon_<hash8>`. Normalizadores: simples, `phone`/`regex`, lista de pasos y **plantillas** (`{template, version}`): el catálogo vive en `schema/anon.schema.json` (`x-normalizer-templates`, lo edita solo el administrador; una versión publicada no se modifica), `deploy` lo expande a pasos fijos en la config de S3 y el job no lo lee. Reglas que no se rompen: lista blanca de columnas, `hash` solo con HMAC y llave versionada (nunca hash sin llave), nulos siguen nulos, `pii`/`sensible` nunca en `keep`, **ningún secreto en config, logs ni docs**, el prefijo `_cg3_` (columnas auxiliares) y `_cg3_work` (área de trabajo) reservados, el job solo publica sobre un destino vacío o propio, nada de `persist` de datos originales, y solo el rol del job lee los secretos de llave (un secreto por versión: `<prefijo>/<n>`) (`infra/anon.yaml` lo prueba en `cli/tests/test_anon_template.py`; en AWS real no alcanza a la cuenta raíz, `docs/14` A2). La UI `cg3 ui anon` exige `confirm === true` para escribir, compara el `env` del pedido con el de la conexión, no devuelve nunca valores de llave y asume un equipo de un solo usuario.

## Restricciones de empaquetado
- El CLI de anonimización (`cli/cg3/anon*.py`) importa el núcleo desde `<repo>/anon` (`anonlib.core()`): no usa pandas ni pyarrow. Pruebas con moto: copie el patrón de `cli/tests/test_anon_aws.py` (mock en `setUp`, entorno aislado y comprobación de la cuenta ficticia 123456789012): una vez tocaron la cuenta real por no hacerlo.
- `anon/cg3anon/`: todo es biblioteca estándar salvo `exprs.py`, `transform.py`, `audit.py`, `runner.py` y `reporting.py` (PySpark; la Lambda de trigger no los importa: su zip la arma `anon/build_trigger.sh` con la lista exacta de módulos y una prueba la verifica). **Sin pandas, pyarrow ni UDF** en ningún job: HMAC y normalizadores van con funciones nativas de Spark, y la subllave viaja como datos (`broadcast`), nunca como literal (aparecería en el plan y en la UI de Spark). `MasterKeys` no se serializa a propósito.
- El zip del Planner incluye solo `cg3planner/`, `cg3/{__init__,layout,tags,buckets}.py` y PyYAML (`planner/build.sh`). Esos cuatro módulos de `cg3` **no deben importar** nada fuera de la biblioteca estándar.
- El job no depende de PyYAML: la config viaja ya parseada dentro de `plan.json`.
- Python ≥ 3.10 (CLI), Lambda en 3.12, Glue 5.0 (Spark 3.5).

## Pruebas (todas deben pasar antes de proponer un cambio)
```bash
cd cli     && python -m unittest discover -s tests            # con boto3+moto instalados corre también test_aws/test_ops
cd planner && PYTHONPATH=. python -m unittest discover -s tests
cd job     && PYTHONPATH=. python -m unittest discover -s tests   # requiere pyspark==3.5.3 y Java 17/21
cd smoke   && PYTHONPATH=. python -m unittest test_smoke test_rehearsal_local
cd anon    && PYTHONPATH=. python -m unittest discover -s tests -t .   # núcleo de anonimización; requiere pyspark y Java
cfn-lint infra/bootstrap.yaml infra/anon.yaml && python -m pyflakes cli/cg3 job/cg3job planner/cg3planner smoke anon/cg3anon anon/cg3_anon.py cli/tests job/tests anon/tests
node --test cli/tests/js/*.test.mjs                  # front sin navegador (también corre dentro de la suite del CLI si hay node)
```
Dependencias de desarrollo: `requirements-dev.txt`. La CI exige cobertura mínima (cli 90 %, planner 88 %, job 90 %, anon 92 %; medido: 94, 91, 95 y 97): `coverage run --source=<paquete> -m unittest discover …` y `coverage report --fail-under=N`. Las pruebas de adaptadores de S3 y de comandos usan moto y dobles (`cli/tests/test_cli_commands.py`, `test_aws_branches.py`, `anon/tests/test_s3_adapters.py`, `job/tests/test_storage.py`): nunca AWS real. En la CI del CLI no hay pantalla: las pruebas de la ventana Tk se omiten y `wizard.py` y `wizard_theme.py` quedan fuera del mínimo (`--omit`; sin ellos, 95); **córralas en local** al tocar el asistente.

## Convenciones
- Documentación y mensajes de usuario en **español**; identificadores de código en el idioma que ya use el módulo.
- **Diagramas siempre en Mermaid** (bloques ```` ```mermaid ````); nunca arte ASCII. Los árboles de directorios no son diagramas.
- Todo cambio de comportamiento lleva prueba y actualiza el documento correspondiente de `docs/`.
- Sea honesto sobre lo verificado: casi todo está probado **en local** (Spark, moto, `cfn-lint`). En AWS real se verificaron el bootstrap, el caso feliz, los escenarios de fallo con alertas, una carga de 360 particiones y la operación: locks, reintentos, marcadores, rollback y UI (`docs/07 §0`, evidencia en `docs/11` y `evidencia/`); la anonimización tiene su propia evidencia en AWS real en `docs/14` (bootstrap, llaves, caminos landing y staging, fallos, rotación, UI, limpieza); sus límites: la cuenta raíz no queda cubierta por la política del secreto, las denegaciones de los roles de servicio se probaron por simulación de IAM y la ventana Tk del asistente no se ha manejado. Todo lo demás debe tratarse como no verificado hasta que un documento lo diga.
- Nunca incluya credenciales, ids de cuenta reales, ni nombres internos de organizaciones en código, ejemplos, docs ni pruebas (use `acme-lake`, `111111111111`, `acme.example`).
- Comandos que escriben en AWS (`bootstrap`, `deploy`, `rollback`) simulan por defecto y requieren `--yes`; mantenga ese patrón.
