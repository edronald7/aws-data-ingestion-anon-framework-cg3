# 14 — Plan de prueba de humo de la anonimización en AWS dev

Objetivo: comprobar en una cuenta **dev** real lo que hasta ahora solo se verificó en local y con AWS simulado (moto): los permisos de IAM y KMS, la política del secreto, Glue 5.0 con `--extra-py-files`, EventBridge, la latencia y el costo de la publicación, y los **dos caminos** (landing y staging). Mismas reglas que [08](08-plan-prueba-humo.md): si una fase falla, **se detiene** y se corrige. **Nada de este plan se ha ejecutado todavía.** Estado del módulo: [13](13-anonimizacion.md).

```mermaid
flowchart TD
    A0[A0 Ensayo local] --> A1[A1 Bootstrap del stack]
    A1 --> A2[A2 Llaves: init y status]
    A2 --> A3[A3 Camino 2: staging]
    A3 --> A4[A4 Camino 1: landing]
    A4 --> A5[A5 Fallos y seguridad]
    A5 --> A6[A6 Rotación y reproceso]
    A6 --> G{Go / No-go}
    G --> L[A7 Limpieza]
```

## Prerrequisitos
- Lo de [09](09-setup-aws.md) §1–§3 y un rol de plataforma (escribe `cg3/code/*`) distinto de la persona que define reglas.
- **Un proyecto de prueba propio** (p. ej. `datalake-anon1`) y una cuenta dev: no el de la ingesta que ya está en uso.
- Para el camino 1, la ingesta instalada y al menos una partición ingestada; para el camino 2 no hace falta (la curación se simula).
- Java 17/21 y las dependencias de `requirements-dev.txt` para el ensayo local.

## A0 — Ensayo local (sin AWS)
```bash
cd anon && PYTHONPATH=. python -m unittest discover -s tests -t .      # núcleo, job, trigger y los dos caminos de punta a punta
cd ../cli && python -m unittest discover -s tests                         # CLI de anonimización contra moto
cg3 anon preview examples/clientes_360.anon.yaml                          # el efecto de las reglas con datos sintéticos
```
**Criterio:** todo en verde. Las pruebas de moto se ejecutan con credenciales aisladas (`cli/tests/aws_guard.py`).

## A1 — Bootstrap del stack
```bash
cg3 anon bootstrap --env dev --layers landing,staging            # simula: lista los pasos
cg3 anon bootstrap --env dev --layers landing,staging --yes      # construye, sube, crea el stack y las tablas de métricas
```
**Criterio:** stack `cg3-anon-<proyecto>-dev` en `CREATE_COMPLETE`; existen los buckets `staging` y `analytics` (cifrados con la CMK de datos), la Lambda, el schedule, la regla de marcadores, la política de código protegido en `artifacts` (solo si no existía) y las tablas `anon_*` en Athena. **Verificar:** que la política de la CMK del secreto no impida crear secretos (A2).

## A2 — Llaves
```bash
cg3 anon keys init --env dev --yes
cg3 anon keys status --env dev
```
**Criterio:** existe `…/anon-master/1`; `status` muestra `lectura_restringida: sí` y **ningún valor**. Comprobar con otro rol de la cuenta (sin ser el del job) que `GetSecretValue` y un `Decrypt` directo con la CMK **son denegados**.

**Resultado (AWS real, 2026-11-18, dev):** A1 y A2 cumplen. Un rol de Lambda temporal con `secretsmanager:*` y `kms:*` sobre `*` (no se puede asumir un rol con credenciales de la cuenta raíz) recibió `AccessDeniedException` en `GetSecretValue` y en un `Decrypt` directo con la CMK; `DescribeSecret` y `Encrypt` funcionaron, como se diseñó. **La cuenta raíz sí pudo leer el secreto** (la política del secreto no la alcanza; el `Decrypt` directo sí le fue denegado por la CMK). Por eso la garantía es contra usuarios y roles, **no contra la raíz**, que además puede reescribir las políticas: protegerla con MFA, no usarla para operar y revisar CloudTrail. El rol y la función temporales se borraron; no quedó ningún recurso de la prueba.

## A3 — Camino 2 (staging, curación simulada)
1. Generar un dataset sintético con particiones `periodo=…` (algunas filas con nulos, vacíos, el mismo documento en dos formatos, una columna sin regla y una dirección) y subirlo a `staging/<prefijo>/periodo=…/`, **marcador `_SUCCESS` al final**.
2. `cg3 anon init … --layer staging --from-sample …` → revisar → `cg3 anon validate` → `cg3 anon deploy … --yes`.
3. Esperar el evento (o `cg3 anon run <nombre> --env dev`).

**Criterios:**
- El job `cg3_anon_<hash>` termina `SUCCEEDED` y se creó con la UI de Spark desactivada.
- En `analytics/<prefijo>/periodo=…/` hay parquet, `_CG3_SUCCESS` (manifiesto sin valores) y **no** hay `_cg3_work/`.
- La tabla de Athena responde; los tokens del mismo documento en distinto formato **coinciden**; los nulos y vacíos siguen nulos; la dirección y la columna sin regla **no están**.
- `cg3 anon status` y `anon_partitions`/`anon_columns` reflejan la ejecución; el estado queda en `cg3/anon/state/…` y el lock se libera.
- **Búsqueda de fugas:** ningún archivo de `analytics`, `logs-qa` ni los logs de CloudWatch contiene valores de origen de las columnas `hash`, `drop` o `redact` ni material de llave.
- Medir: duración, DPU, y el costo y la latencia de la copia de publicación.

**Resultado (AWS real, 2026-11-18, proyecto de prueba, dataset sintético de 200 + 150 filas, 2 particiones): A3 cumple.**
- **Evento:** el marcador `_SUCCESS` disparó el trigger por EventBridge en ~12 s y lanzó el job (`cg3_anon_<hash8>`, Glue 5.0, 2 × G.1X, UI de Spark desactivada, tags del conjunto). Sin lanzamiento manual.
- **Tiempos:** partición 1: 67 s de procesamiento y 116 s en total (195 DPU·s ≈ 0,02 USD a 0,44 USD/DPU·h); partición 2: 133 s en total, incluido el arranque en frío.
- **Resultado:** parquet + `_CG3_SUCCESS` (manifiesto sin valores) y **sin** `_cg3_work/`. Athena: 200 filas; 193 documentos (7 nulos intactos) con 100 tokens distintos (el mismo documento en dos formatos da el mismo token); correo 188/100; teléfono 191/100 (los vacíos quedaron nulos); todos los tokens son 64 hex minúsculas; `direccion` y la columna nueva sin regla (`canal_nuevo`) no están. Métricas (`anon_runs`, `anon_partitions`) y estado (`cg3 anon status`: 2 particiones, lock liberado) correctos.
- **Fugas:** ningún valor de origen (786 cadenas buscadas, con sus formas normalizadas) ni patrón de llave en `analytics`, `logs-qa`, los logs de Glue de la ejecución ni los de la Lambda; las columnas de salida leídas con Spark tampoco los contienen.
- **No cubierto aún:** la alerta SNS `unlisted_columns` (el tópico no tiene suscriptores en esta prueba), `reconcile` programado, camino 1 (landing).

## A4 — Camino 1 (landing)
Con una partición de la ingesta (`_CG3_SUCCESS` ya escrito por el job de ingesta): `init --from-ingesta`, `deploy`, y comprobar lo mismo que en A3. Comprobar también que **reconcile** lo recoge si el bucket de landing no emite eventos (no tiene EventBridge activo).

**Resultado (AWS real, 2026-11-18): A4 cumple.** Proyecto nuevo `datalake-anon2` con `[buckets] landing` apuntando, **solo para lectura**, a la landing de otro proyecto de prueba (SSE-S3, sin EventBridge) que ya tenía una partición ingestada por el job real (`ventas_diarias/periodo=2025-06-01`, 1 500 filas sintéticas, `_CG3_SUCCESS` de la ingesta). Stack con `--reconcile-minutes 5`; `init --from-ingesta` (+ tags, `cod_cliente` → `hash`, clasificaciones; la columna de auditoría `cg_ingest_date` se dejó sin regla a propósito).
- **Sin lanzamiento manual ni evento:** el **Scheduler real** disparó el reconcile ~4 min después del `deploy`, encontró 1 candidata y lanzó el job (Glue 5.0, 2 × G.1X, UI de Spark desactivada); `SUCCEEDED` en 95 s totales (41 s de proceso).
- **Resultado:** `_CG3_SUCCESS` con `layer: landing` y la huella del marcador de origen; parquet; sin `_cg3_work/`. Athena: 1 500 filas, `id_venta` 1 500 distintos, `monto` y `fecha_venta` con los mismos rangos que el origen, 1 492 `cod_cliente` no nulos (los 8 nulos intactos) con **386 tokens distintos = los 386 códigos distintos del origen**, todos de 64 hex; columnas de salida `id_venta, cod_cliente, monto, fecha_venta, canal, periodo` (sin `cg_ingest_date`).
- **Alerta SNS `unlisted_columns`** capturada con una cola temporal (ya eliminada): primera vez que se ve llegar en AWS real.
- **Fugas:** ninguno de los 386 códigos de origen aparece en `analytics`, `logs-qa`, los logs de Glue ni los de la Lambda; las filas de salida tampoco los contienen.
- **Solo lectura sobre la landing ajena:** 2 versiones, 0 modificadas ese día. Limpieza hecha (desinstalación del asistente; secreto y 2 CMK a 7 días, hasta el 2026-11-25; buckets `datalake-anon2-*` vaciados con sus versiones y borrados tras una confirmación aparte); el proyecto de origen y su stack de ingesta siguen intactos.

## A5 — Fallos y seguridad
| Caso | Esperado |
|---|---|
| El origen pierde una columna con regla | `FAILED`, nada publicado, alerta `item_failed`, la partición anterior intacta |
| El origen cambia el tipo de una columna con `type` | `FAILED` con «el tipo declarado … no coincide» |
| Columna nueva en el origen | se descarta, alerta `unlisted_columns` (o `FAILED` con `on_unlisted_column: fail`) |
| `leak_scan: fail` con un email en una columna `keep` | `FAILED` sin publicar |
| Config inválida / destino solapado | el trigger la rechaza, llega **una** alerta SNS `config_rechazada` (no una por ciclo) y aparece en `cg3 anon status --check` |
| Marcador reescrito | se reprocesa y reemplaza la partición completa |
| Dos disparos a la vez (evento + reconcile) | un solo job; el otro ve el lock |
| El rol del trigger intenta leer el secreto o escribir en `analytics` | denegado |
| El job intenta leer `input` o el estado de la ingesta | denegado |

**Resultado (AWS real, 2026-11-18): A5 cumple.** Se capturaron las alertas con una cola SQS temporal suscrita al tópico (ya eliminada).

| Caso | Resultado observado |
|---|---|
| Falta `email` (con regla) en el origen | `FAILED` «columnas configuradas que no existen en el origen»; `analytics` idéntico a antes; alerta `item_failed` |
| `monto_total` pasa de double a string | `FAILED` «el tipo declarado (double) no coincide con el del origen (string)»; nada publicado; alerta |
| Un email dentro de la columna `keep` `segmento` (`leak_scan: fail`) | `FAILED` «posible dato personal… (patrón email, 13 fila(s))»; el valor no aparece en el mensaje ni en logs; nada publicado |
| Columna nueva con `on_unlisted_column: fail` sobre una partición ya publicada | `FAILED`; la partición anterior quedó **intacta** (mismos objetos y fechas); con `drop` (A3) se descarta y queda registrada |
| Marcador reescrito | Se reprocesó solo y reemplazó la partición completa (nuevo `run_id` y archivo; sin `_cg3_work/`; la otra partición intacta) |
| Evento + `run --force` a la vez sobre la misma partición | Un solo job de Glue; el otro disparo no lanzó nada |
| Config con destino solapado y config inválida | El trigger rechaza ambas; `status --check` las lista; dos reconciles seguidos produjeron **una** alerta SNS `config_rechazada` (huella en `cg3/anon/config_errors.json`) |
| Denegaciones de los roles (simulación de IAM; no se pueden asumir roles de servicio) | El trigger no puede leer el secreto (deny explícito), ni escribir/leer `analytics` ni `staging`, ni `kms:Decrypt`; el job no lee `input`, el estado de la ingesta ni las configs de ingesta, no escribe en `artifacts` ni en `staging` y sí lee el secreto y escribe en `analytics` |

Búsqueda de fugas sobre los logs y artefactos de **todas** las ejecuciones (incluidas las fallidas), 1 374 cadenas de origen: ninguna coincidencia. Observaciones: (1) con dos disparos simultáneos el segundo ciclo informó 0 candidatos y 0 bloqueadas (no `bloqueadas: 1`), pero no hubo duplicado; (2) las alertas incluyen también el evento «Glue Job State Change» de la regla de fallas; (3) las particiones de prueba fallidas se borraron de `staging` para que el reconcile no las reintente.

## A6 — Rotación y reproceso
`cg3 anon keys rotate --env dev --yes` → subir `privacy.key_version` → `deploy` → `run --force`. **Criterio:** la versión 1 no se lee ni se modifica; los tokens nuevos difieren de los viejos; `keys status` avisa de las configs en una versión anterior.

**Resultado (AWS real, 2026-11-18): A6 cumple.** `keys rotate` creó `…/anon-master/2` sin tocar la v1 (mismo `VersionId` y misma fecha de cambio antes y después, también tras el reproceso). Con la config aún en `key_version: 1`, `keys status` avisó «hay una versión más nueva»; `deploy` con `key_version: 3` se rechazó («no existe, hay [1, 2]»). Tras subir a 2, desplegar y `run --force`, las dos particiones (350 filas) se reprocesaron en un solo job (~2 min) y el manifiesto dice `key_version: 2`. Entre los tokens de la v1 y los de la v2 hubo **0 coincidencias** en documento, correo y teléfono (175 distintos en cada columna y versión), con los mismos nulos y todos de 64 hex.

## A8 — UI y asistente contra el stack real
**Resultado (AWS real, 2026-11-18): A8 cumple, con dos defectos hallados y corregidos.** `cg3 ui anon --project datalake-anon1` (perfil `default`) conectó, verificó que la anonimización está instalada y recorrió: lista (columnas por acción, llave v2, 2 particiones), editor (7 columnas; validar, plan y DDL, diff, simular, **desplegar real**: 5→6 versiones; historial), vista previa sintética, un borrador nuevo con el nombre de una config existente (pidió confirmar la sobrescritura y, al decir que no, no escribió), ejecuciones (estado, «qué haría el trigger», simulación, últimas corridas desde Athena) y claves (v1 y v2 con lectura restringida; con el nombre del proyecto mal escrito no creó la v3). Los diálogos muestran ambiente y cuenta. El asistente se ejercitó **solo en su núcleo y solo en lectura** (estado de los dos componentes, permisos, plan de desinstalación, sin ejecutarlo); la ventana Tk no se manejó.
- **Defecto 1 (corregido):** el router podía mostrar «No se pudo cargar la vista» si se navegaba antes de que terminara el render anterior (carrera sobre el mismo contenedor). Ahora cada render lleva su número y trabaja sobre su propio contenedor.
- **Defecto 2 (corregido):** las fechas de «últimas corridas» salían 5 h desplazadas (Athena entrega UTC sin zona).

## Go / No-go (propuesto)
Go si: A3–A6 cumplen sus criterios, **no hay fuga** en ningún archivo ni log, y el costo de la publicación es aceptable. No-go ante cualquier fuga de valores o de llaves, o si la política del secreto/la CMK no se comporta como se diseñó (se corrige primero).

## A7 — Limpieza
Eliminar el stack `cg3-anon-<proyecto>-dev` (los buckets quedan: vaciar y borrar a mano, incluidas las versiones), los jobs `cg3_anon_*`, el grupo de logs de la Lambda y **programar el borrado de los secretos** `…/anon-master/<n>` con plazo de recuperación (sin ellos los datos ya publicados no se pueden reproducir). El asistente aún no desinstala la anonimización (fase 2).

**Resultado de A7 (AWS real, 2026-11-18):** la desinstalación del asistente (`wizard_anon.anon_uninstall`, su primer uso en AWS real) eliminó el stack `cg3-anon-datalake-anon1-dev` a la primera (Lambda, Scheduler, roles, SNS, SQS, reglas, bases de Glue, workgroup), el job `cg3_anon_<hash8>` y el grupo de logs de la Lambda, y **no tocó** buckets, secretos ni CMK, que listó como pendientes. Después se programó el borrado de los secretos `…/anon-master/1` y `/2` y de las dos CMK con el plazo mínimo de 7 días (cancelable hasta entonces). Una barrida de lectura confirmó que no quedan stack, Lambda, roles, jobs, bases, tópicos, colas, reglas, workgroups ni grupos de log del módulo, ni recursos temporales de las pruebas; el proyecto `datalake-test1` y su stack de ingesta siguen intactos. Los 4 buckets `datalake-anon1-*` (artifacts, staging, analytics, logs-qa; datos sintéticos, 140 versiones y marcadores en total) se vaciaron con todas sus versiones y se borraron a mano después de una confirmación aparte. Solo quedan los secretos y las CMK en su plazo de 7 días (hasta el 2026-11-25), que se pueden cancelar antes.

## Veredicto del humo (2026-11-18)
**Go para los dos caminos: camino 2 (staging → analytics) y camino 1 (landing → analytics, A4).** A1–A3, A5, A6 y A8 cumplieron sus criterios, no hubo ninguna fuga de valores ni de llaves en archivos ni logs, y el costo medido es bajo (~0,02 USD por partición de 200 filas en 2 × G.1X; fijos de las CMK y los secretos). Hallazgos que cambian cómo se opera, no el diseño: (1) la cuenta raíz **no** queda cubierta por la política del secreto (A2); (2) la prueba de denegación de los roles de servicio fue por simulación de IAM (A5); (3) dos defectos de la UI hallados y corregidos (A8). Pendiente: manejar la ventana del asistente (Tk) y repetir A5 con un rol de plataforma distinto de la cuenta raíz. La alerta `unlisted_columns` y el `reconcile` programado quedaron verificados en A4.
