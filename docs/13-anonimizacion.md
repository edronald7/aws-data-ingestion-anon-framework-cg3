# 13 — Módulo de anonimización

Módulo **nuevo e independiente de la ingesta**: se puede instalar y operar solo, o junto a ella, desde otras interfaces y con otro equipo. No hereda nada de versiones anteriores. Transforma datasets de `landing` (camino 1) o `staging` (camino 2) en datasets seudonimizados en `analytics`.

> **Estado (2026-11-19): implementado y verificado.** Fases 0 a 2 completas y probadas en local (núcleo, job de Spark, trigger, CLI, asistente, UI `cg3 ui anon` y dos revisiones de seguridad independientes, §12 y §12.1). La fase 3 (humo en AWS real, [14](14-plan-humo-anonimizacion.md)) se ejecutó en una cuenta dev con datos sintéticos: bootstrap, llaves, camino 2 (staging) y camino 1 (landing, con el reconcile programado), fallos y seguridad, rotación de llave, UI y limpieza; veredicto **go para los dos caminos**. **Límites:** la cuenta raíz no queda cubierta por la política del secreto (la garantía es contra usuarios y roles); las denegaciones de los roles de servicio se probaron por simulación de IAM; la ventana Tk del asistente no se ha manejado en un escritorio real; los permisos por persona (docs/04) no se validaron porque el humo corrió con la cuenta raíz. Pendiente opcional: fase 4 (`mask`, `generalize`, `encrypt`, Iceberg).

![Qué es un dato personal y qué hace el módulo con él](assets/diagramas/generated_images/CG3-dato-personal.png)

## 1. Principios

1. **Independencia.** No depende de la ingesta en ejecución: se entera del trabajo por un marcador en S3 y lee el schema del propio parquet. La config de una ingesta solo sirve para *precargar* columnas al crear la anonimización.
2. **Una config nunca elige bucket.** La capa de origen (`landing` o `staging`) y el destino (`analytics`) los fija el proyecto, igual que en la ingesta (`docs/02 §7b`).
3. **Lista blanca.** Lo que no figura en `columns` no llega a `analytics`.
4. **Sin secretos en config ni en logs.** La config solo guarda el *dominio* y la *versión* de la llave.
5. **Publicar solo lo auditado** (Write-Audit-Publish).
6. **Honestidad:** esto es **seudonimización**. Sin generalizar los cuasi-identificadores sigue habiendo riesgo de reidentificación.

## 2. Caminos y capas

```mermaid
flowchart LR
  IN[(input)] --> ING[Ingesta cg3]
  ING --> LA[(landing<br/>raw)]
  LA -->|camino 1| ANO[Anonimización cg3]
  LA --> CUR[Curación<br/>externa]
  CUR --> ST[(staging<br/>curado)]
  ST -->|camino 2| ANO
  ANO --> AN[(analytics<br/>gold)]
```

| Capa | Bucket | Quién escribe | Quién lee | Cifrado |
|---|---|---|---|---|
| `landing` | `<proyecto>-landing-<env>` | Job de ingesta | Anonimización, curación | SSE-S3 (lo crea la ingesta) |
| `staging` | `<proyecto>-staging-<env>` | Curación externa | Anonimización | SSE-KMS (CMK de datos), si lo crea `anon.yaml` |
| `analytics` | `<proyecto>-analytics-<env>` | El job de anonimización (**por diseño y por IAM; la política del bucket no lo impone**: un administrador con permisos de S3 puede escribir) | Usuarios de datos | SSE-KMS (CMK de datos) |

`staging` es opcional: se crea únicamente si el equipo usa el camino 2 y el bucket no existe. Los buckets que crea `anon.yaml` quedan con `DeletionPolicy: Retain`: desinstalar nunca los borra.

## 3. Contrato de entrega (productor → anonimización)

El productor (el job de ingesta en `landing`, la curación en `staging`) debe cumplir:

1. Parquet con particiones estilo Hive: `<prefix>/<k>=<v>/.../archivo.parquet`.
2. Escribir el **marcador al final**, dentro de la carpeta de la partición. En `landing` es `_CG3_SUCCESS` (el manifiesto de la ingesta, `docs/02 §5`); en `staging`, `_SUCCESS` o `_CG3_SUCCESS` (se declara en `source.marker`).
3. **Reescribir el marcador** cada vez que la partición se reprocesa. Su ETag y fecha son la *huella de origen*: si cambia, la anonimización reprocesa.
4. No modificar archivos de la partición después del marcador.
5. Mantener las columnas configuradas: si falta una, la partición falla (no se puede garantizar que su regla se aplicó).

Sin marcador (`marker: none`) se usa `quiet_minutes` sin cambios, con el riesgo de leer a medias una partición lenta (la validación lo avisa).

## 4. Config

`cg3/config/anonimizaciones/<nombre>/config.yaml` en `artifacts` (mismo versionado, `history` y `rollback` que la ingesta). Schema formal: [`schema/anon.schema.json`](../schema/anon.schema.json). Ejemplo: [`examples/clientes_360.anon.yaml`](../examples/clientes_360.anon.yaml).

| Sección | Campos |
|---|---|
| `version`, `nombre`, `descripcion`, `owner`, `enabled` | Metadatos. `nombre` identifica la anonimización y es el prefijo de salida por defecto |
| `tags` | Los mismos 6 obligatorios de la ingesta (definen el job `cg3_anon_<hash8>` y la facturación) |
| `source` | `layer` (`landing`\|`staging`), `prefix`, `partitions` (nombres Hive), `marker` (obligatorio en staging), `quiet_minutes` |
| `target` | `prefix` (en `analytics`), `catalog.table`, `compression` |
| `privacy` | `key_version` (obligatoria, entera ≥ 1), `on_unlisted_column` (`drop` por defecto \| `fail`), `require_classification` (`false` por defecto; `cg3 anon init` lo activa: obliga a clasificar cada columna y limita `keep` a `publico`/`interno`) |
| `columns` | Lista de reglas por columna (abajo) |
| `quality` | `leak_scan`: `off` \| `warn` (defecto) \| `fail` |
| `alerts`, `compute` | Como en la ingesta |

### Acciones por columna

| Acción | Efecto | Parámetros |
|---|---|---|
| `keep` | Pasa tal cual (conserva el tipo) | `classification` |
| `drop` | No llega a `analytics` | `classification` |
| `redact` | Reemplaza por un valor fijo (sale como `string`) | `value` |
| `hash` | Token determinista `HMAC-SHA256` (sale como `string`, hex de 64 caracteres) | `domain` (obligatorio), `isolation`, `normalizer`, `as`, `classification` |

Reglas semánticas que la validación aplica (todas con prueba): prefijos seguros y sin `cg3/`; marcador obligatorio en staging; columnas y salidas sin duplicados; las **particiones no se transforman** (son parte de la ruta); una columna clasificada `pii` o `sensible` **no puede quedar en `keep`**; nombres que sugieren datos personales en `keep` sin clasificación y `hash` sin normalizador generan advertencia; patrón `regex` válido; tags como en la ingesta.

### Normalizadores

Se aplican antes del token; sirven para que el mismo dato con distinto formato produzca el mismo token. Se ejecutan con funciones **nativas** de Spark (`trim`, `lower`, `upper`, `regexp_replace`, `length`, `concat`): no hay UDF ni pandas, y por eso tampoco normalización Unicode NFKC (Spark no la trae); un mismo texto con acentos compuestos o descompuestos produce tokens distintos, y se corrige con `regex` o en la curación. **Un nulo, o un valor que queda vacío tras normalizar, sigue siendo nulo: nunca se hashea.**

| Normalizador | Resultado |
|---|---|
| `none` | Sin cambios |
| `trim`, `lower`, `upper` | Quita espacios en los extremos; minúsculas; mayúsculas |
| `digits` | Solo dígitos 0-9 |
| `alnum_upper` | Solo letras y dígitos, en mayúsculas (documentos de identidad) |
| `email` | `trim` + `lower` |
| `{type: phone, default_country_code, national_length}` | Solo dígitos, sin `00` inicial; si hay `default_country_code` y el número tiene exactamente `national_length` dígitos, antepone el código (no se asume un país) |
| `{type: regex, pattern, replace}` | Reemplaza lo que coincida (por defecto, lo elimina) |
| `[paso, paso, …]` (lista) | **Normalizador por pasos**: se aplican en el orden escrito (hasta 12). Ver abajo |

#### Normalizador por pasos

Cuando un solo normalizador no basta (por ejemplo, un identificador que unos sistemas guardan con ceros a la izquierda y otros sin ellos), `normalizer` puede ser una **lista de pasos** que se aplican en orden. Los normalizadores anteriores siguen funcionando igual y **sus tokens no cambian**.

```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii,
   normalizer: [digits, strip_leading_zeros, {pad_left: {width: 8}}, {null_if: {values: ["N/A"], pattern: "^0+$"}}]}
```

Un paso es un nombre o un objeto con **una sola clave**:

| Paso | Efecto |
|---|---|
| `trim`, `lower`, `upper` | Como los normalizadores del mismo nombre |
| `digits` | Solo dígitos 0-9 |
| `alnum` | Solo letras y dígitos, **sin** cambiar mayúsculas (`alnum_upper` las sube) |
| `strip_leading_zeros` | Quita los ceros iniciales; un valor solo de ceros queda `0` (no se vacía) |
| `{pad_left: {width: N, char: "0"}}` | Rellena a la izquierda hasta `N` caracteres (1-64; `char` es una letra o dígito, `0` por defecto). **Nunca recorta** un valor más largo |
| `take_last: N`, `take_first: N` | Se queda con los últimos o los primeros `N` caracteres (1-64) |
| `strip_accents` | Quita acentos y la tilde de las letras latinas (`á→a`, `ñ→n`, `ç→c`); lo que no está en la tabla no se toca. No normaliza Unicode (formas descompuestas) |
| `{replace: {pattern, with}}` | Reemplazo por expresión regular de **Java** (`$1` en `with`; `with` vacío por defecto) |
| `{null_if: [valores]}` o `{null_if: {values, pattern}}` | El valor pasa a **nulo** si coincide exactamente con alguno de `values` (hasta 50) o con `pattern`. Sirve para que `0`, `00000000` o `SIN DATO` no produzcan un token compartido por todas las personas con ese valor |

Reglas:
- **Nulo y vacío siguen siendo nulos después de cada paso**: un valor que queda vacío no se rellena (`pad_left` no convierte un vacío en `00000000`) y nunca se hashea.
- El orden importa: `[strip_leading_zeros, pad_left]` y `[pad_left, strip_leading_zeros]` dan resultados distintos. Trampa frecuente: con `[digits, pad_left 10, {null_if: ["0"]}]` el valor `0` se rellena a `0000000000` y **ya no se anula**; ponga `null_if` antes de `pad_left`.
- Se ejecutan con funciones nativas de Spark (sin UDF) y una referencia en Python que se compara con ellas sobre un corpus de pruebas (paridad).
- `cg3 anon validate` y el job rechazan una lista mal formada con el paso y la columna (`columns.documento.normalizer[1].pad_left: …`); las expresiones regulares se comprueban al validar (la vista previa las evalúa con Python y el job con Java: pruebe los patrones complejos con `cg3 anon preview`).
- **Cambiar los pasos de una columna ya publicada cambia sus tokens**: igual que cambiar la llave, hay que reprocesar (`cg3 anon run <nombre> --force`) y los tokens nuevos no se unen con los viejos. El manifiesto y las métricas guardan los pasos usados.
- **Editor web** (`cg3 ui anon` → Editor → Columnas): en una columna `hash`, el selector *Normalizador* ofrece «por pasos…». Muestra la lista numerada de pasos con selector de tipo, campos de argumentos, subir/bajar/quitar y «Agregar paso» (hasta 12; siempre queda al menos uno: para quitar el normalizador elija `none`). Los campos obligatorios se comprueban al escribir y la validación completa del servidor corre al validar, planificar o desplegar. «Probar con valores de ejemplo» normaliza valores escritos a mano (uno por línea, hasta 20; en memoria, sin tokens ni datos reales) con la ruta local `/api/anon/try-normalizers`; si la columna ya estaba desplegada y cambió, muestra el resultado **desplegado** y el **nuevo** lado a lado. `phone` y `regex` se siguen editando en la pestaña YAML.
- **Edición de un proceso ya desplegado**: el editor recuerda el normalizador desplegado de cada columna `hash`. Si lo cambia (agregar, quitar o reordenar un paso también cuenta), esa columna muestra «Cambia los tokens de esta columna» con el botón *Restaurar el normalizador desplegado*, y la pestaña Despliegue lista las columnas afectadas y **exige marcar «Entiendo que debo reprocesar…»** antes de habilitar *Desplegar*. Es una confirmación de la interfaz, no un bloqueo del servidor (el CLI y la API siguen desplegando sin ella). Tras desplegar, el mensaje recuerda reprocesar con «Forzar» (Ejecuciones). Solo se vigila el normalizador, no `domain`, `isolation` ni `key_version` (que también cambian los tokens).
- Los pasos de prefijos (agregar o quitar) **no existen**: no se incluyeron a propósito. Los formatos por país se resuelven con las **plantillas** (siguiente sección).

#### Plantillas de normalización (catálogo)

> Guía completa, con ejemplos de cada paso, combinaciones, antipatrones y el método para crear plantillas: **[docs/17](17-normalizacion-y-plantillas.md)**. Esta sección es la referencia corta.

Para que **todos** normalicen igual un mismo tipo de dato (DNI, RUC 10 y 20, RUT, teléfono…), el schema trae un catálogo de plantillas con alias. En la config:

```yaml
- {name: documento, action: hash, domain: persona_id, classification: pii, normalizer: {template: dni_pe, version: 1}}
```

- **Alias con versión fija**: `version` es obligatoria. Una versión nueva de una plantilla **nunca** se aplica sola: la config sigue en la que declaró hasta que alguien cambie `version` (y ese cambio altera los tokens: hay que reprocesar con `--force`). Si hay una versión más nueva, `validate` solo avisa.
- **Al desplegar**, `cg3 anon deploy` (y el botón de la UI) expande la plantilla a `{template, version, steps}`: copia fija de los pasos de esa versión en la config de S3. El job, el Planner y el trigger **no leen el catálogo**, y lo desplegado no cambia aunque el catálogo cambie. `validate` rechaza unos `steps` que no coincidan con la plantilla (alterados a mano). El archivo local no se toca; si no hay plantillas, el archivo se sube tal cual.
- **Quién lo edita**: solo el **administrador o arquitecto de datos**, en `schema/anon.schema.json`, sección `x-normalizer-templates`. Reglas: una versión publicada **no se modifica** (un cambio de regla es una versión nueva `"2"` y se sube `current`; las versiones viejas se conservan porque hay configs que las usan); cada versión lleva `examples` (`[entrada, salida]`, `null` = nulo) y las pruebas verifican que los ejemplos, la referencia de Python y Spark den lo mismo (`cli/tests/test_anon_templates.py`, `anon/tests/test_exprs.py`).
- **UI**: el selector *Normalizador* de una columna `hash` lista las plantillas («País · tipo · alias»), muestra su descripción, la versión fija, los pasos y los ejemplos, y ofrece *Pasar a la versión vigente* (explícito) y *Convertir en pasos propios (editable)*. Las plantillas no se editan desde la UI.
- Se pueden probar con valores de ejemplo como cualquier normalizador (UI: «Probar con valores de ejemplo»).

Plantillas de la versión 1 (no validan dígitos verificadores ni el plan de numeración; **revise cada una con el equipo de su país antes de usarla en producción**, porque define los tokens):

| Alias | País | Tipo | Qué hace |
|---|---|---|---|
| `cuit_ar` | Argentina | documento | CUIT/CUIL de Argentina (11 dígitos): solo dígitos, sin guiones. |
| `telefono_ar` | Argentina | telefono | Teléfono de Argentina de 10 dígitos (código de área + número), sin 54, sin 9 de móvil internacional, sin 0 troncal y sin 15. Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos. El 15 local solo se quita en Buenos Aires (11 15); con otros códigos de área hay que usar el formato de 10 dígitos o internacional. |
| `dni_ar` | Argentina | documento | DNI de Argentina (7 u 8 dígitos): solo dígitos, sin puntos ni ceros a la izquierda. |
| `rut_cl` | Chile | documento | RUT de Chile: dígitos y dígito verificador (K en mayúscula), sin puntos ni guion ni ceros a la izquierda. |
| `telefono_cl` | Chile | telefono | Teléfono de Chile de 9 dígitos, sin prefijo de país ni 0 troncal (móvil 9 xxxx xxxx; fijo 2 xxxx xxxx o código regional + 7). Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos. |
| `cc_co` | Colombia | documento | Cédula de ciudadanía de Colombia: solo dígitos, sin puntos ni ceros a la izquierda. |
| `nit_co` | Colombia | documento | NIT de Colombia: solo dígitos. Si el dato trae el dígito de verificación (900.123.456-7) lo conserva: el mismo NIT con y sin él no se unifica. |
| `telefono_co` | Colombia | telefono | Teléfono de Colombia de 10 dígitos, sin prefijo de país (móvil 3xx xxx xxxx; fijo 60X xxx xxxx). Los fijos antiguos de 7 u 8 dígitos no se unifican. Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos. |
| `cedula_ec` | Ecuador | documento | Cédula de Ecuador (10 dígitos; los dos primeros son la provincia y pueden ser 01 a 09). Rellena con ceros a la izquierda por si la hoja de cálculo los perdió. |
| `ruc_ec` | Ecuador | documento | RUC de Ecuador (13 dígitos: cédula o identificación + establecimiento). Rellena con ceros a la izquierda. |
| `telefono_ec` | Ecuador | telefono | Teléfono de Ecuador sin prefijo de país ni 0 troncal: móvil de 9 dígitos y fijo de 8 (código de área de 1 dígito + 7). Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos. |
| `curp_mx` | México | documento | CURP de México (18 caracteres): letras y dígitos en mayúsculas. |
| `rfc_mx` | México | documento | RFC de México (12 o 13 caracteres): mayúsculas, conserva Ñ y &, quita espacios y guiones. |
| `telefono_mx` | México | telefono | Teléfono de México de 10 dígitos, sin prefijo de país (+52, 521) ni prefijos antiguos de celular (044, 045). Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos. |
| `ce_pe` | Perú | documento | Carnet de extranjería de Perú: letras y dígitos en mayúsculas, sin separadores. |
| `dni_pe` | Perú | documento | DNI de Perú (8 dígitos, siempre sin dígito verificador). Quita separadores y rellena con ceros a la izquierda; ceros o texto sin dígitos quedan nulos. |
| `ruc_pe` | Perú | documento | RUC de Perú (11 dígitos; sirve igual para RUC 10 y RUC 20). Solo deja dígitos; no rellena ni valida la longitud. |
| `telefono_pe` | Perú | telefono | Teléfono de Perú sin prefijo de país ni 0 troncal: móvil de 9 dígitos y fijo de 8 (Lima: 1 + 7; provincias: 2 + 6). No valida el plan de numeración. Se espera solo el número, sin anexo ni texto: una extensión quedaría pegada a los dígitos. |
| `doc_alfanumerico` | genérico | documento | Documento genérico alfanumérico (pasaporte, carnet de extranjería y similares de cualquier país): letras y dígitos en mayúsculas, sin separadores. |

Límites conocidos: `nit_co` conserva el dígito de verificación si el dato lo trae (el mismo NIT con y sin él no se unifica); `telefono_co` no unifica los fijos antiguos de 7 u 8 dígitos; `telefono_ar` quita el 15 local solo en Buenos Aires (con otros códigos de área su posición es ambigua); los números fijos de Perú y Ecuador quedan sin el 0 troncal ni el código de país, de 8 dígitos.

## 5. Criptografía y llaves

![De la llave maestra al token](assets/diagramas/generated_images/CG3-llave-token.png)

**Un secreto por versión de llave**, en Secrets Manager: `cg3/<proyecto>/<env>/anon-master/<n>` (`/1`, `/2`…), cifrados con una CMK propia (`alias/cg3-<p>-<e>-anon`). Formato de cada uno: `{"schema": 1, "version": n, "key": "<base64 de 32 bytes>"}`. Los crean `cg3 anon keys init` (versión 1) y `cg3 anon keys rotate` (la siguiente) con bytes aleatorios; **nunca se muestran ni se devuelven**.

Un secreto por versión (y no un solo JSON con todas) es lo que permite **rotar sin que nadie lea las llaves anteriores**: para agregar la versión 2 no hace falta leer la 1. El job lee solo las versiones que sus columnas `hash` usan (`LazyKeys`: una anonimización sin columnas `hash` no toca el secreto, y la falta de una versión solo afecta a lo que la usa). Cada secreto lleva las etiquetas `cg3:project`, `cg3:env` y `cg3:key_version`.

**Derivación y token** (HKDF verificado con los vectores del RFC 5869 y HMAC con los del RFC 4231; hay vectores fijos de las subllaves):

```
subllave = HKDF-SHA256(ikm = llave[key_version], salt = "cg3-anon-v1",
                       info = "domain=<domain>" [+ "|table=<tabla destino>" si isolation = table], L = 32)
token    = hex_minúsculas( HMAC-SHA256(subllave, utf8(valor_normalizado)) )
```

- Mismo `domain` ⇒ mismo token ⇒ se puede hacer `join` entre tablas. `isolation: table` incorpora la tabla destino y rompe esa posibilidad. Por defecto `project`.
- **Nunca** se admite un hash sin llave (validación y job lo rechazan): los identificadores de poca entropía (documentos, teléfonos) se revierten por fuerza bruta.
- `key_version` es **explícita** en la config: una rotación no cambia tokens sin un cambio de config. Rotar = crear versión nueva, subir `key_version`, `cg3 anon run --all --force`. `status` avisa de particiones con versión vieja. Todas las anonimizaciones que deban hacer `join` deben usar la misma versión.

**Endurecimientos** (opción A elegida):
1. Solo el **rol del job** puede leer el secreto: la política de la CMK niega `Decrypt` directo a cualquier otro principal (incluida la cuenta raíz) y la política de recurso del secreto, que aplica `keys init`, niega `GetSecretValue` salvo al rol del job. Quien puede editar esas políticas puede reabrir el acceso: es el límite de KMS y de Secrets Manager.
2. Los custodios de llaves y los consumidores de `analytics` deben ser roles **distintos**. Es una práctica de IAM de la organización (docs/04 §5): la plantilla no puede imponerla.
3. El stack **no crea** los secretos: desinstalar nunca los borra (sin ellos los tokens ya publicados no se pueden reproducir). Se borran solo a mano, con un plazo de recuperación.
4. `keys status` muestra versiones, fechas y si cada secreto tiene la política de lectura restringida, y avisa si una config usa una `key_version` que no existe. Nunca valores. `deploy` rechaza una `key_version` inexistente cuando puede listar los secretos.

## 6. Operación

![Publicación auditada de una partición](assets/diagramas/generated_images/CG3-publica-particion-anon.png)

```mermaid
flowchart LR
  EV[Evento S3: marcador creado] --> TR[Lambda cg3-anon-trigger]
  RC[Reconcile programado] --> TR
  CLI[cg3 anon run] --> TR
  TR -->|lock + huella| J[Job Glue cg3_anon_hash8<br/>por conjunto de tags]
  J --> W[1 escribir en analytics/_cg3_work/run_id]
  W --> A[2 auditar]
  A -->|ok| P[3 publicar la partición + marcador]
  A -->|falla| X[no publica · alerta SNS]
```

- **Eventos = aceleración; `reconcile` = garantía.** El trigger lista los marcadores de cada config, compara su huella con el estado y lanza lo pendiente. Si el bucket no tiene EventBridge activo, funciona igual con la latencia del ciclo.
- **El trigger (corte 1C, probado en local con un almacenamiento de directorio y un Glue simulado):**
  - **Entradas:** evento de S3 por un marcador creado (una sola partición), `reconcile` programado (todas las configs) y ejecución manual `{nombre, partition_key, force, dry_run}`. Una sola regla de EventBridge con sufijo `_SUCCESS` cubre `_SUCCESS` y `_CG3_SUCCESS`; un evento que no corresponde a ninguna config (otra ruta, otro marcador, otra capa) se ignora.
  - **Descubrimiento sin leer datos:** lista carpetas Hive nivel por nivel (`CommonPrefixes`) y hace un `HEAD` del marcador de cada una. La huella de origen es la del marcador (clave, tamaño, ETag y fecha). Con `marker: none` lista los archivos y espera `quiet_minutes` sin cambios. El costo del reconcile crece con el número de particiones (un `HEAD` y una lectura de estado por partición, en paralelo): se medirá en la fase 3.
  - **Qué se lanza:** lo que no coincide con `cg3/anon/state/…` en huella de origen, versión de config (id de versión de S3, o ETag) y versión de llave. Un marcador reescrito, una config nueva o una `key_version` nueva reprocesan; una partición ya hecha limpia sus intentos.
  - **Estado propio:** intentos con backoff (3 intentos, 30 min por defecto) y locks con put condicional en `cg3/anon/{attempts,locks}/…`; el job libera su lock al terminar, y uno vencido (job caído) se recupera. Los límites (`retry`, `batching`, `lock`, `compute`) se pueden ajustar en `cg3/config/anonimizaciones/_settings.yaml`.
  - **Lotes:** una ejecución por conjunto de tags (`cg3_anon_<hash8>`), con un máximo de particiones por ejecución, de ejecuciones por ciclo y por grupo. Los recursos salen de `compute` de cada config (el mayor del lote; hay auto scaling). Si Glue rechaza por concurrencia, se liberan los locks y no se cuenta intento.
  - **Plan v1:** el trigger valida con `parse_plan` lo que va a emitir (no manda al job algo que el job rechazaría) y solo escribe el nombre del secreto.
  - **Configs inválidas** (estructura, capa no habilitada, tags pendientes, nombre distinto de la carpeta, destino solapado con una más antigua) se rechazan y se informan en el resultado de la Lambda y en los logs, sin citar su contenido; las demás siguen. **El reconcile completo avisa por SNS** (WARN `config_rechazada`) cuando cambia el conjunto de configs rechazadas —una sola vez por conjunto, no en cada ciclo— y vuelve a avisar si reaparecen tras resolverse (el estado guarda solo una huella en `cg3/anon/config_errors.json`); `cg3 anon status --check` las muestra en cualquier momento.
  - **Sin Spark:** el zip (`anon/build_trigger.sh`) lleva solo los módulos que importa el handler, el subconjunto de `cg3` y PyYAML; una prueba verifica que la lista de módulos es exactamente la necesaria y que funciona sin `pyspark`.
- **Estado** en `logs-qa`: `cg3/anon/state/<nombre>/<partition_key>.json` (huella de origen, versión de config y de llave), `cg3/anon/locks/…`, `cg3/anon/attempts/…`, `cg3/anon/batches/<run_id>/`, y métricas en `cg3/metrics/anon_runs/…`.
- **Write-Audit-Publish.** Auditoría: mismo número de filas, columnas de salida exactas, columnas `hash` distintas del origen, y (si `leak_scan`) escaneo de patrones de email/teléfono/documento en columnas `keep` de texto. Solo si pasa se publica.
- **El job (corte 1B, probado en local con Spark):** por partición lee el parquet de origen, quita las particiones de los archivos (viven en la ruta), aplica la lista blanca y las acciones y mide todo en **un solo recorrido de agregados**: filas, nulos por columna, tokens iguales al original, tokens mal formados (deben ser 64 hex en minúsculas), nulos que no se conservaron, distintos aproximados y coincidencias de los patrones de fuga. Si algo falla **no se escribe ni se publica nada**; si pasa, escribe en `_cg3_work/<run_id>/…`, **lee de vuelta** lo escrito (filas, columnas y tipos exactos), borra la partición final, copia los archivos y escribe `_CG3_SUCCESS` al final. Después guarda el estado (`cg3/anon/state/…`), libera el lock y borra el área de trabajo. Una partición sin filas de origen **falla** (no se publica un vacío en silencio).
- **Tipos y nombres:** `keep` conserva el tipo; `redact` y `hash` salen como `string`. `hash` solo admite `string`, enteros, `decimal`, `date`, `timestamp` y `boolean` (un `double` no tiene representación estable como texto). Los nombres son exactos (`spark.sql.caseSensitive=true`) y la zona horaria es UTC. Antes de ejecutar, el job verifica que ni la subllave ni sus bloques `ipad/opad` aparezcan en el texto del plan.
- **Escaneo de fugas** (`quality.leak_scan`): en columnas `keep` de texto cuenta filas que parecen un email, un teléfono internacional (`+…`) o un teléfono agrupado (`999 999 999`). Es una heurística: no detecta documentos ni nombres. Reporta columna, patrón y cantidad, nunca el valor.
- **Alertas SNS:** `item_failed` (ERROR), `unlisted_columns` y `leak_scan` (WARN), todas sin valores. Las tablas `anon_runs`, `anon_partitions` y `anon_columns` (`infra/anon_metrics_tables.sql`, base `Names.anon_metrics_db`) solo guardan conteos, nombres y estados.
- **Manifiesto** por partición (`_CG3_SUCCESS` en `analytics`): `config_version_id`, `key_version`, acción y clasificación por columna (sin valores), filas, `run_id`, huella de origen. Evento `cg3.anon.completada`.
- **Tipos preservados** desde el schema del origen. Columna nueva en el origen ⇒ se descarta y alerta (o falla, con `on_unlisted_column: fail`). Columna configurada que falta ⇒ falla la partición (salvo una regla `drop`: no hay nada que ocultar). Los nombres son exactos (distingue mayúsculas): una columna `Documento` no cumple la regla de `documento`, y queda como no listada.
- **Solo Spark y funciones nativas: sin pandas, sin pyarrow y sin UDF** (ni en la ingesta ni aquí). El `HMAC-SHA256` se expresa con `sha2`, `concat` y `unhex`: `HMAC(K, m) = sha2(opad ‖ unhex(sha2(ipad ‖ m, 256)), 256)`, donde `ipad` y `opad` son la subllave rellenada a 64 bytes y combinada con `0x36` y `0x5c` (RFC 2104). Se comprobó en local que coincide con `hmac` de Python (con nulos, vacíos y UTF-8 multibyte).
- **La subllave nunca va como literal en la consulta:** un literal aparece en el texto del plan (se verificó: se ve en hexadecimal en `queryExecution`), y por tanto en la UI de Spark y en los registros de eventos. Se entrega como **columna de un DataFrame de una fila** con `broadcast` (verificado: no aparece en el plan). Además, el job de anonimización va con `--enable-spark-ui false`, y una prueba falla si la subllave aparece en cualquier texto del plan.
- La derivación HKDF de la subllave se hace en el driver con la biblioteca estándar de Python (`hmac`, `hashlib`): son 32 bytes por dominio, no datos.

## 7. Infraestructura y permisos (`infra/anon.yaml`)

Stack propio `cg3-anon-<proyecto>-<env>`: no toca `bootstrap.yaml`. Recibe los nombres de buckets por parámetro (calculados por el CLI desde `Names`).

| Recurso | Notas |
|---|---|
| Buckets `staging`, `analytics`, `logs-qa` | Condicionales (`Create…`), `Retain`, bloqueo de acceso público, solo TLS. `staging` y `analytics`: SSE-KMS, versionado, EventBridge; `analytics` expira `_cg3_work/` a los 3 días |
| CMK del secreto, CMK de datos | Rotación anual; la del secreto con `Deny` de `Decrypt` directo salvo el rol del job |
| `cg3-anon-job-<p>-<e>` | Lee solo las capas habilitadas; escribe solo `analytics`; estado solo en `cg3/anon/*` y `cg3/metrics/anon_*`; es el único con acceso a los secretos (`<prefijo>/*`) |
| `cg3-anon-trigger-<p>-<e>` | Config, marcadores (`*_SUCCESS`), estado `cg3/anon/*`, jobs `cg3_anon_*` del proyecto/ambiente. **Sin acceso directo** al secreto, a las llaves ni a `analytics`; pero puede crear y lanzar jobs con el rol del job (ver §12, hallazgo 4): trátelo, y a quien tenga `glue:StartJobRun` sobre `cg3_anon_*`, con la misma confianza que al rol del job |
| Tópico SNS, regla de fallas de `cg3_anon_*`, cola DLQ, base Glue de `analytics` | Independientes de los de la ingesta |

Roles que cada equipo necesita: quien define reglas escribe `cg3/config/anonimizaciones/*`; quien administra llaves gestiona el secreto y la CMK; quien despliega código es `artifacts_admins` (`cg3/code/*`, `cg3/infra/*`).

## 8. Asistente de instalación

El asistente (`cg3 wizard`, núcleo en `cli/cg3/wizard_anon.py`) instala por componentes —ingesta primero, después anonimización con sus capas y la llave v1 idempotente— y desinstala por componente con el nombre del proyecto escrito; **nunca borra buckets con datos, secretos de llave ni CMK** (quedan como pendientes). Pantallas, pasos y estado de la verificación (la ventana Tk no se ha manejado en un escritorio real): [docs/10 §7](10-asistente-instalacion.md).

## 9. CLI y UI

- **Comandos (corte 1D, probados contra moto y sin AWS según el caso).** Locales: `init`, `validate`, `plan`, `preview`. Con AWS: `bootstrap`, `deploy`, `run`, `status`, `history`, `rollback`, `keys init|status|rotate`. Todo lo que escribe en AWS (`bootstrap`, `deploy`, `rollback`, `keys init|rotate`) **simula por defecto y exige `--yes`**.

| Comando | Qué hace |
|---|---|
| `init <nombre>` | Crea el YAML desde una ingesta (`--from-ingesta`: capa landing, carpeta, particiones y columnas con tipos), una muestra de texto (`--from-sample`; el CLI no usa pandas ni pyarrow, no lee parquet), una tabla de Glue (`--from-catalog base.tabla`) o nombres (`--columns`). Sugiere la acción por el nombre de cada columna (documento, email, teléfono, IMEI/IMSI → `hash`; nombre, dirección → `drop`; tarjeta, cuenta, nacimiento → `drop` sensible), lo dice en el propio YAML y deja los tags en `CAMBIAR` |
| `validate` | Schema + reglas; los errores de una columna dicen QUÉ falta (no «no es válida con ningún esquema»). Con `--sample` compara columnas con la muestra |
| `plan` | Origen, destino, marcador, job `cg3_anon_<hash8>`, llaves (versión y subllaves por dominio), columnas y el DDL de `analytics` |
| `preview` | Aplica las reglas a datos **sintéticos** (quien define reglas no necesita leer PII) o a una muestra local, con una llave de **demostración** aleatoria y solo en memoria: los tokens cambian en cada ejecución y no coinciden con los reales. Usa la referencia en Python (`ref.py`), con paridad contra Spark |
| `bootstrap` | Sube el job, el trigger y la plantilla a `cg3/code/anon/`, aplica la política de código protegido **solo si `artifacts` no tiene ninguna** (y **después** de subir), crea o actualiza el stack, actualiza la Lambda y crea las tablas de métricas en Athena |
| `deploy` | Valida, rechaza tags pendientes, destinos solapados y `key_version` inexistente, sube el YAML tal cual (versionado) y crea la tabla de `analytics` |
| `run` / `status` | Invoca al trigger (manual, `--force`, `--dry-run`). `status` lee solo S3: particiones hechas, reintentando, **detenidas** (3 intentos) y en curso (con aviso de lock huérfano); `--check` muestra las configs que el trigger rechaza; `--runs N` usa Athena |
| `history` / `rollback` | Versiones de la config en S3; restaura una que valide con el schema actual |
| `keys init|status|rotate` | Ver §5 |

- **Tipos declarados.** Cada columna puede llevar `type` (el del **origen**): crea la tabla de `analytics` (`keep` lo conserva; `redact` y `hash` salen como `string`; la clasificación va como comentario de la columna) y **el job falla si el origen cambia de tipo** (cambio de schema aguas arriba). Es opcional, pero sin él `deploy` no puede crear la tabla (`--no-ddl`). La entrada de una partición en `columns` solo declara su tipo para la tabla (`date`/`int`/`bigint` usan partition projection; `string` pide `MSCK REPAIR TABLE`).
- `cg3 ui anon`: mismo servidor, token, CSP y `localhost` que `cg3 ui`, con rutas `/api/anon/*` propias y puerta propia (el stack `cg3-anon-…` instalado). Lo que escribe (`deploy`, `run`, `rollback`, `keys/*`) exige `confirm`, y crear o rotar llaves además el nombre del proyecto escrito; la API nunca devuelve valores de llave. Vistas, API y seguridad: [docs/12 §10](12-ui-web.md).

## 10. Fases

| Fase | Contenido | Estado |
|---|---|---|
| 0 | Rol `staging` y nombres, schema y validación de la config, `infra/anon.yaml`, contratos y este documento | **Hecha (local)** |
| 1 | **1D CLI `cg3 anon` (hecho, contra moto):** `init`/`validate`/`plan`/`preview`, `bootstrap`/`deploy`/`run`/`status`/`history`/`rollback` y `keys`. **1A núcleo (hecho, local):** llaves, plan, manifiesto, normalizadores y HMAC nativos. **1B job Spark (hecho, local):** lista blanca, acciones, Write-Audit-Publish, escaneo de fugas, métricas, alertas y evento. **1C Lambda trigger (hecho, local):** descubrimiento por marcador (evento y reconcile), huella, estado, locks, reintentos, lotes por tags, plantilla con Lambda/schedule/regla y ensayo local de los dos caminos. **1E cierre (hecho, local):** alerta de configs rechazadas, plan de humo ([14](14-plan-humo-anonimizacion.md)), IAM por persona y revisión de seguridad independiente con sus correcciones (§12) | **Hecha (local)** |
| 2 | **2A núcleo del asistente** y **2B pantallas** (hechos, GUI con dobles); **2C servidor `cg3 ui anon`** (hecho, moto) y **2D vistas web** (hecho); **2E revisión de seguridad de la UI** (hecha, §12.1) | **Hecha en local** (falta el smoke en AWS: fase 3) |
| 3 | Smoke en AWS real de los dos caminos (curación simulada) y evidencia (docs/14) | **Hecha (go, 2026-11-18)** en los dos caminos; quedan la ventana Tk del asistente y los casos de denegación con un rol de plataforma |
| 4 | Opcional: `mask`, `generalize`, `encrypt` reversible, Iceberg (borrado por persona), informe de k-anonimidad | Pendiente |

## 11. Pendientes de decisión y límites

- **Protección de `cg3/code/*` en instalaciones solo de anonimización (decidido).** Un bucket solo admite una política y la de la ingesta la crea `bootstrap.yaml`. `cg3 anon bootstrap` aplica una política idéntica **solo si `artifacts` no tiene ninguna**, y lo hace después de subir los artefactos (si no, un error al resolver quién despliega lo dejaría fuera). Si la ingesta se instala después, su stack la reemplaza por la misma.
- Si la curación cifra `staging` con otra CMK, el rol del job necesita permiso sobre esa llave (no previsto aún).
- Activar EventBridge en un bucket **existente** (`landing`) es opcional; el reconcile lo cubre.
- **Medido en AWS (docs/14):** una partición de 1 500 filas tardó 95 s en total (41 s de proceso) con 2 × G.1X, unos 0,02 USD, incluida la copia de publicación; sin cuotas alcanzadas. No medido: particiones grandes ni muchas a la vez.
- **Verificado en AWS (docs/14):** Glue 5.0 con `--extra-py-files`, EventBridge (evento de marcador), EventBridge Scheduler (reconcile), SNS (`item_failed`, `unlisted_columns`, `config_rechazada`), la política del secreto y de la CMK, rotación de llave y reproceso.
- **No verificado:** la ventana Tk del asistente, los permisos por persona de docs/04 (el humo corrió con la cuenta raíz) y las denegaciones de los roles de servicio con llamadas reales (solo simulación de IAM).
- **La cuenta raíz no está cubierta** por la política del secreto: puede leer el valor y reescribir las políticas. Endurecimiento posible (no hecho): quitar de la CMK la excepción «vía Secrets Manager» para `kms:Decrypt`.
- `cg3 anon init` solo sugiere `hash` por el nombre de la columna: un código como `cod_cliente` no se reconoce como dato personal (queda `keep` sin clasificar y `validate` obliga a decidir).
- Las expresiones `regex` se evalúan con la sintaxis de **Java** (Spark `regexp_replace`), no con la de Python: la validación del CLI rechaza lo que es solo de Python (p. ej. grupos `(?P<n>…)`) y avisa de la diferencia.
- Sin borrado por persona hasta la fase 4 (Iceberg). No hay vault de reidentificación: se reidentifica hasheando candidatos, o con `encrypt` reversible (fase 4).
- Los buckets existentes de la ingesta usan SSE-S3; no se modifican.

## 12. Revisión de seguridad independiente

Un revisor sin contexto previo leyó el código (no ejecutó Spark ni AWS) y entregó 10 hallazgos. Cada uno se verificó contra el código. Estado:

| # | Sev. | Hallazgo | Estado |
|---|---|---|---|
| 1 | Alta | Una columna sensible puede llegar en claro con `keep` si la config no la clasifica; la heurística de nombres era débil | **Mitigado, no eliminado.** Heurística con camelCase, dígitos finales e inglés; `validate` avisa de cada `keep` sin `classification` y de particiones que parecen personales; **`privacy.require_classification: true`** hace error toda columna sin clasificar y limita `keep` a `publico`/`interno` (en el CLI y en el job); `cg3 anon init` lo activa, deja `leak_scan: fail` y marca las columnas que no reconoce como «confírmelo». **No cambia las configs existentes** (el valor por defecto sigue en `false`). **Aceptado:** el rol del job lee todo el bucket de la capa y una config elige su carpeta: quien escribe configs (`cg3/config/anonimizaciones/*`) debe ser de confianza; las particiones viajan en claro en rutas, estado, eventos y alertas |
| 2 | Alta/Media | El destino no tiene dueño verificado y el job borra a ciegas | **Corregido.** `_cg3_work` queda reservado (origen y destino, CLI y job). Antes de escribir y de nuevo antes de borrar, el job exige que el destino esté vacío o sea de la misma anonimización (marcador con su `nombre` o estado propio); si no, falla sin tocar nada (`--force` para restos de una publicación interrumpida). **Aceptado:** «gana la config más antigua» sigue basándose en la fecha de modificación (reeditar una config puede cambiar quién gana); lo mitigan la verificación de dueño en ejecución y la alerta de configs rechazadas |
| 3 | Media | Una columna `_cg3_o0` pisa la auxiliar del job y publica el original de un `hash` | **Corregido.** El prefijo `_cg3_` está reservado en el schema, el CLI y el job; una columna del origen con ese prefijo hace fallar la partición |
| 4 | Media | El trigger puede escalar al rol del job (`CreateJob`+`PassRole`; IAM no limita `ScriptLocation` ni `Arguments`) | **Parcial.** El job solo acepta `--plan_uri` de la forma `cg3/anon/batches/<run_id>/plan.json` y un plan cuyo bucket y `run_id` coinciden. **Aceptado y documentado:** los jobs se crean por conjunto de tags, así que no pueden declararse en CloudFormation; el rol del trigger y quien pueda iniciar `cg3_anon_*` equivalen en confianza al rol del job |
| 5 | Media | El secreto queda sin restricción entre crearlo y aplicar la política; nada protege `PutSecretValue` | **Corregido.** Orden: secreto vacío → política de lectura → valor → política que **congela** la versión (`PutSecretValue`, `UpdateSecret`, `PutResourcePolicy`… denegados a todos); si algo falla se borra lo creado. Corregir una versión = crear la siguiente |
| 6 | Media | Carreras: `run_id` sin unicidad, lock borrado sin dueño, lock con el timeout de un ítem, marcador no revalidado | **Corregido.** `run_id` con sufijo aleatorio; el job borra el lock solo si es suyo; el lock usa el mayor timeout del lote; el job vuelve a mirar el marcador antes de leer y antes de publicar y, si cambió, **no publica** (queda para el siguiente ciclo). **Aceptado:** publicar es borrar y copiar, y Athena puede ver la partición incompleta un instante (el marcador marca lo completo) |
| 7 | Media/Baja | Denegación de servicio: `compute` sin validar, `max_workers` sin tope, YAML sin límite, ReDoS | **Mayormente corregido.** `compute` se valida en el job y el trigger (tipos y topes: ≤ 100 workers, ≤ 48 h); configs de más de 256 KB se rechazan; el escaneo de fugas usa expresiones acotadas y mira solo los primeros 2000 caracteres. **Aceptado:** el recorte de espacios (`[ws]+$`) y el `regex` definido por quien escribe la config pueden ser lentos con valores patológicos (≥ cientos de miles de espacios); el autor de configs es de confianza |
| 8 | Baja | Fugas: `persist` guarda originales en los workers; errores sin filtrar; el marcador revela nombres | **Corregido en lo principal.** Se eliminó `persist` (la partición se lee dos veces: auditar y escribir); los errores que van a SNS, `result.json` y métricas se limpian de material de llave y de cadenas hexadecimales largas y ya no se imprime la traza. **Aceptado:** el marcador de `analytics` lista los nombres de columnas descartadas, el prefijo de origen y la huella (sin valores); no se verificó si el *broadcast* de la subllave llega a disco en los workers |
| 9 | Baja | Normalización: `digits`/`alnum_upper` unen documentos distintos; vacíos y «N/A» producen un token constante; dos configs con la misma tabla comparten subllave; el pipeline sirve de oráculo HMAC | **Parcial.** Una tabla de catálogo ya no puede repetirse entre configs (CLI y trigger). **Documentado:** elija normalizadores que distingan los tipos de documento (o use `domain` distintos), no hashee columnas con valores centinela, y trate la capacidad de crear una config + escribir en el origen como la de calcular tokens (oráculo) |
| 10 | Baja | IAM y recursos | **Corregido:** la política del tópico SNS se limita a la regla de fallas (`aws:SourceArn`) y `logs-qa` tiene política de solo TLS. **Aceptado/aclarado:** la CMK de datos permite su uso a cualquier principal de la cuenta a través de S3 (el control real es S3/IAM) y la política del bucket no restringe la escritura de `analytics`; con versionado, un dato publicado por error sigue 30 días en versiones anteriores |

**Verificado como correcto por el revisor:** HKDF y el HMAC nativo; el manejo de la subllave como datos; los mensajes de error de las llaves; path traversal en prefijos, `partition_key` y nombres; el SQL de Athena (validado por patrones); que `delete_prefix` no borre carpetas hermanas; los locks con `IfNoneMatch`; que el plan no lleve material de llave.

**Límites de esta revisión:** fue estática (lectura de código). No se ejecutó nada contra AWS ni se midió el comportamiento real de Spark; el plan de humo ([14](14-plan-humo-anonimizacion.md) A5) debe repetir en AWS los casos de seguridad. Las pruebas de regresión de cada corrección están en `anon/tests/test_runner.py` (`SecurityHardeningTest`), `test_trigger.py` (`RevisionHardeningTest`), `cli/tests/test_anonconfig.py` y `test_anon_aws.py`.

> **Verificado en AWS real (A2):** la política del secreto y la de la CMK deniegan la lectura del valor a roles con permisos amplios, pero **no a la cuenta raíz** (docs/14 A2). La garantía es contra usuarios y roles.

### 12.1 Revisión independiente de la UI (`cg3 ui anon`, corte 2E)

Un segundo revisor sin contexto leyó el servidor, la API y el front, y ejecutó pruebas acotadas (sin AWS). No encontró XSS (todo dato dinámico entra con `textContent`; la CSP bloquea scripts en línea), ni fugas de valores de llave, ni inyección en claves S3, SQL de Athena o rutas, ni problemas de CSRF, rebinding o confusión de modos. Hallazgos y estado (cada uno con prueba en `cli/tests/test_ui_anon.py::SecurityReviewTest`):

| # | Sev. | Hallazgo | Estado |
|---|---|---|---|
| M1 | Media | La conexión es única en el servidor: otra pestaña podía reconectar a `prd` y la pantalla de `dev` ejecutaba allí (deploy, run, rollback, llaves) | **Corregido.** Toda ruta con AWS compara el `env` del pedido con el de la conexión (`ambiente_cambiado`; en anon es obligatorio) y la UI cierra la puerta. Los diálogos muestran ambiente y cuenta |
| M2 | Media | Cualquier proceso o usuario de la misma máquina puede leer el token de `index.html` y controlar la sesión de AWS | **Aceptado y documentado.** `cg3 ui` asume una estación de **un solo usuario** (como el resto de herramientas con credenciales en `~/.aws`). No usarla en equipos compartidos (Cloud9/EC2 multiusuario). Mejora posible: secreto de un solo uso + cookie `HttpOnly` |
| M3 | Media | Una muestra sin cabecera cuya primera fila es solo texto volcaba esos valores (datos personales) como nombres de columna, a la config, al catálogo y al borrador | **Corregido.** Si algún nombre parece dato (arroba, 5+ dígitos, espacios, >40 caracteres) se pide decidir (`cabecera_dudosa`, sin repetir valores) y se puede forzar `header` sí/no |
| B1 | Baja | Bomba de alias YAML y objetos grandes en S3 inflaban la respuesta o la memoria | **Corregido.** Sin alias, tope de 256 KB (como el trigger) y resumen con tipos forzados |
| B2 | Baja | Cuadrático con miles de cabeceras repetidas | **Corregido.** Contador por nombre y máximo de 2000 columnas |
| B3 | Baja | Una regex con retroceso catastrófico en un normalizador bloqueaba el servidor en la vista previa | **Corregido.** Con regex, la vista previa corre en un proceso aparte con 10 s de límite; las celdas se acotan |
| B4 | Baja | `Content-Length` negativo o no numérico colgaba o rompía el hilo; ruta con byte nulo | **Corregido** (400 y 404) |
| B5 | Baja | Confirmaciones sin alcance (`force` sin partición reprocesa todo), `confirm` truthy ("false"), sobrescritura silenciosa de una config existente, `rollback` sin las comprobaciones de `deploy` | **Corregido.** Solo `true` JSON confirma; los diálogos dicen el alcance; sobrescribir un nombre existente desde un borrador nuevo pide confirmación aparte (`ya_existe`); `rollback` comprueba solapes de destino |
| B6 | Baja | Los patrones del schema con `$` aceptaban un salto de línea final (`domain: "doc\n"`) | **Corregido** en el CLI y la UI con coincidencia completa (el job ya usaba `fullmatch`) |

**Límites:** revisión estática más pruebas locales; no se ejecutó nada contra AWS real ni en otros navegadores. La confirmación (`confirm`, `typed_project`) frena errores de una persona, no a un cliente que ya tenga el token (M2).
