# 16 — Guía del data engineer (se hace en cada ingesta)

Para quien **configura, prueba y pone en producción ingestas** (y, si el proyecto la usa, reglas de anonimización) en un proyecto que el administrador ya instaló. **No** instala nada: si algo de la infraestructura falta o falla, escriba a la plataforma ([guía 15](15-guia-administrador.md)).

| | |
|---|---|
| **Quién** | Data engineer con acceso a `dev` (y, según su equipo, a `prd`) |
| **Una vez por persona** | §1: instalar `cg3`, iniciar sesión y probar la conexión (~15 min) |
| **Cada ingesta nueva** | §2–§3: de la muestra al dato en `landing` (de media horas, la mayor parte esperando datos) |
| **Cada cambio** | §5: editar el YAML, redeploy, y volver atrás si algo sale mal |
| **Qué produce** | Tablas Parquet en `landing` (`<tabla>/periodo=…/`), tabla en Athena, métricas y calidad por ejecución |

> **Qué está verificado:** el ciclo completo (config → deploy → ingesta → métricas), los fallos con alertas y `rollback` se probaron en AWS real ([11](11-evidencia-pruebas-aws.md)); también las reglas de anonimización ([14](14-plan-humo-anonimizacion.md)). **No** se probó con un rol de data engineer real (con permisos restringidos): si un comando de esta guía le da `AccessDenied`, pida el permiso a la plataforma antes de buscar otro camino. La UI web se revisó en navegador, no en todos.

## 0. El ciclo de una ingesta

```mermaid
flowchart TD
    A[1. Entender la fuente<br/>formato, layout, contrato de entrega] --> B[2. cg3 init<br/>YAML desde una muestra]
    B --> C[3. Completar el YAML<br/>tags, tipos, calidad, schedule]
    C --> D[4. cg3 validate + plan<br/>sin AWS]
    D --> E[5. cg3 deploy a dev<br/>sube y crea la tabla]
    E --> F[6. Entregar un lote de prueba<br/>archivos y _SUCCESS al final]
    F --> G[7. cg3 estimate / run / status]
    G --> H{¿Resultado correcto?}
    H -->|no| I[Ajustar el YAML<br/>y volver a 4]
    I --> D
    H -->|sí| J[8. Habilitar schedule<br/>y promover a prd]
    J --> K[9. Operar<br/>status, metrics, alertas]
```

## 1. Una sola vez: dejar su equipo listo

Lo que debe haberle entregado el administrador: proyecto, ambiente, región, cómo iniciar sesión, un `cg3.toml` y el catálogo de valores de los tags. Si falta algo, pídalo antes de seguir.

```bash
git clone https://github.com/edronald7/aws-data-ingestion-anon-framework-cg3.git && cd aws-data-ingestion-anon-framework-cg3        # solo para instalar la herramienta
python3 -m venv .venv && . .venv/bin/activate
pip install -e 'cli[aws]'
cg3 --version
```

Cree **su propio repositorio de configs** (separado del de la herramienta), con la carpeta `ingestas/` y el `cg3.toml` que le dieron:

```
mis-ingestas/
├── cg3.toml
└── ingestas/
    └── ventas_diarias.yaml
```

```toml
# cg3.toml (el que entregó el administrador)
project = "acme-lake"
region = "us-east-1"
```

Inicie sesión y compruebe que llega al ambiente correcto:

```bash
aws sso login                                  # o el método que le indicó la plataforma
aws sts get-caller-identity                    # cuenta y rol: deben ser los de dev
cg3 status --env dev                           # lista lo desplegado; "Sin ingestas desplegadas" también es una respuesta válida
```

| Si ve… | Significa | Qué hacer |
|---|---|---|
| `Error de AWS (ClientError): … AccessDenied` | Su rol no puede leer el estado | Pida a la plataforma el permiso de lectura del estado (`cg3/state/*`) |
| `falta el proyecto` | No encuentra `cg3.toml` | Ejecute desde `mis-ingestas/` o use `--project` / `--settings` |
| `ExpiredToken` / SSO caducado | Sesión vencida | Vuelva a iniciar sesión |

Todos los comandos de las siguientes secciones se ejecutan desde `mis-ingestas/`. Las rutas (muestra, YAML) pueden ser absolutas o relativas al directorio actual y estar fuera del proyecto.

## 2. Crear la config de una ingesta nueva

### 2.1 Antes de empezar: lo que debe saber de la fuente

| Pregunta | Dónde se usa |
|---|---|
| ¿Qué formato tienen los archivos? (`csv`, `txt` delimitado, `parquet`, `json`; admite `.gz`) | `source.formats`, `format` |
| ¿Cómo llegan organizados? (una carpeta por día con N archivos, por ejemplo `20250601/…`) | `source.layout` y `partitions` |
| ¿Cómo se sabe que un lote terminó de llegar? | `source.ready_marker` o `quiet_minutes` |
| ¿Cuál es el esquema (nombre y tipo de cada columna) y qué columnas no admiten nulos? | `schema` |
| ¿Qué es un resultado «sano»? (mínimo de filas, % de nulos, unicidad) | `quality.rules` |
| ¿Quién paga? (`centro_costo`, `unidad`, `tipo`…) | `tags` |

**Contrato de entrega para quien produce los datos:** dejar **primero los archivos** y **al final** un archivo vacío `_SUCCESS` en la misma carpeta (`s3://<project>-input-<env>/<tabla>/<carpeta-del-layout>/`). Sin marcador, la partición se considera lista cuando no cambia durante `quiet_minutes` (15 por defecto): funciona, pero un productor lento puede entregar a medias.

### 2.2 Generar el YAML desde una muestra

Tome un archivo representativo (puede ser parte del real) y genere la config:

```bash
cg3 init ventas_diarias --sample ~/Descargas/ventas_20250601.csv.gz --owner equipo-analytics --out ingestas/
```

```
Creado ingestas/ventas_diarias.yaml (5 columnas, 1500 filas muestreadas)
Completa los tags (valor CAMBIAR): centro_costo, owner, unidad, tipo, proyecto_global, proyecto
Revisa: layout, partición, base de datos del catálogo y schedule (deshabilitado por defecto).
```

`init` infiere codificación, separador, cabecera y tipos. Es un **punto de partida**: revíselo siempre. No toca AWS ni necesita `--project`.

Sin muestra a mano, o con `parquet`/`json`, copie [`examples/ventas_diarias.yaml`](../examples/ventas_diarias.yaml) y edítelo. También puede usar la UI web (§2.5).

### 2.3 Completar y corregir el YAML

Abra `ingestas/ventas_diarias.yaml`. Lo mínimo que **debe** tocar:

| Sección | Qué revisar | Ejemplo / regla |
|---|---|---|
| `tags` | Los 6 valores en `CAMBIAR`. `deploy` los rechaza hasta que los complete | Use el catálogo que le dio el administrador. Caracteres permitidos: letras, dígitos, espacio y `. : / = + - @ _` |
| `source.layout` | Que calce con cómo llegan las carpetas | `"{periodo:YYYYMMDD}/"` o `"year={YYYY}/month={MM}/day={DD}/"` |
| `source.ready_marker` | `init` no lo escribe: agregue `ready_marker: _SUCCESS` si el productor deja el marcador | Si no, rige `quiet_minutes` |
| `source.include_glob` | Qué archivos cuentan | `"*.csv.gz"` |
| `schema` | Tipos reales. `init` infiere `int`/`double`: cámbielos si hace falta | `id_venta` → `bigint`; `monto` → `decimal(18,2)` (dinero **no** en `double`); códigos con ceros a la izquierda → `string`; `nullable: false` solo si de verdad nunca es nulo |
| `schema_drift` | Qué hacer si cambia el esquema de origen | `fail` (por defecto, recomendado), `warn` o `evolve` |
| `partitions` | Qué columna(s) particionan el destino | `{name: periodo, type: date, from: path}` |
| `quality.rules` | Reglas con sentido para esta tabla | Ver la tabla de abajo |
| `schedule` | Cuándo es elegible (`cron`, `timezone`) | Déjelo `enabled: false` hasta que la prueba salga bien (§4) |
| `compute` | Solo si la ingesta es muy grande o urgente | Por defecto el Planner decide los workers |

Reglas de calidad más usadas (detalle en [03](03-metricas-calidad.md)):

| Regla | Para qué |
|---|---|
| `row_count` (`min`/`max`) | Detectar cargas vacías o truncadas |
| `row_count_delta` (`max_pct`, `window`) | Variación de volumen frente a los últimos días |
| `rejected_pct` (`max`) | Tope de filas rechazadas por tipo o formato |
| `null_pct` (`column`, `max`) | Columna que no debería venir vacía |
| `range` (`column`, `min`/`max`) | Valores fuera de rango |
| `unique` (`column`) | Llave duplicada |
| `schema_match` | Que las columnas coincidan con la cabecera |

`quality.on_violation`: `warn` (publica y avisa) o `fail` (no publica nada). Empiece con `warn`.

### 2.4 Validar y ver el plan (no tocan AWS)

```bash
cg3 validate ingestas/ventas_diarias.yaml --env dev \
    --sample ~/Descargas/ventas_20250601.csv.gz --path-example 20250601/ventas_20250601.csv.gz
```

```
Config ingestas/ventas_diarias.yaml: OK
  AVISO  tags.centro_costo: valor pendiente 'CAMBIAR' (deploy lo rechazará)
Muestra …/ventas_20250601.csv.gz: 1500 filas leídas
Ruta de ejemplo -> particiones {'periodo': '2025-06-01'}
Resultado: VÁLIDO
```

- `--sample` comprueba cabecera, número de columnas, tipos y nulos contra su esquema.
- `--path-example` prueba el `layout`: la ruta es **relativa a `source.prefix`**, no un archivo local.
- Salida con código 1 si hay errores: corríjalos y repita.

```bash
cg3 plan ingestas/ventas_diarias.yaml --env dev
```

El plan muestra: los tags y el job de Glue del grupo (`cg3_ingest_<hash8>`; las ingestas con los mismos tags comparten job y lotes), los buckets reales de su proyecto, dónde se desplegará la config, el patrón de partición, el destino, la ejecución, las reglas de calidad y el **DDL de Athena**. Revise especialmente:
- `s3://<project>-input-<env>/<tabla>/` + el layout: es donde el productor debe dejar los datos.
- `patrón de partición (regex)`: que sea el esperado.
- `job Glue del grupo`: si dos ingestas deberían pagar lo mismo, deben compartir tags.

### 2.5 Alternativa: la UI web

```bash
cg3 ui                    # abre http://127.0.0.1:8765 (--no-browser para no abrirlo; --port N)
```

1. **Conexión:** elija el perfil, la región y el ambiente. Se comprueba la sesión y que el proyecto esté instalado; si no lo está, la UI le dice qué pedir al administrador.
2. **Ingestas:** lista lo desplegado. *Nueva ingesta* abre un asistente por pasos (identidad, tags, origen, formato y tipos con una muestra que usted sube, particiones, destino, calidad, alertas y revisión). *Editar* carga la config desplegada.
3. **Revisión:** *Validar*, *Plan*, *Simular deploy* y *Desplegar*.

La muestra se procesa en memoria y no sale de su equipo. La UI escucha solo en `127.0.0.1` y asume una sola persona por equipo: no la ejecute en un equipo compartido. Detalle en [12](12-ui-web.md).

![UI web: paso Conexion](img/cg3-ui-ingest-f1.png)

![UI web: paso Identidad de una ingesta](img/cg3-ui-ingest-f2-w1.png)

![UI web: paso Tags de una ingesta](img/cg3-ui-ingest-f2-w2.png)

![UI web: paso Origen de una ingesta](img/cg3-ui-ingest-f2-w3.png)

![UI web: paso Formato de archivos de datos de una ingesta](img/cg3-ui-ingest-f2-w4.png)

![UI web: columnas y tipos](img/cg3-ui-ingest-f2-w5.png)

![UI web: paso Particiones de una ingesta](img/cg3-ui-ingest-f2-w6.png)

![UI web: paso Destino de una ingesta](img/cg3-ui-ingest-f2-w7.png)

![UI web: paso Reglas de calidad de una ingesta](img/cg3-ui-ingest-f2-w8.png)

![UI web: paso Alertas y capacidad de una ingesta](img/cg3-ui-ingest-f2-w9.png)

![UI web: revisión y despliegue](img/cg3-ui-ingest-f2-w10.png)

## 3. Desplegar a `dev`, probar y leer el resultado

### 3.1 Desplegar

```bash
cg3 deploy ingestas/ventas_diarias.yaml --env dev          # simula: muestra dónde subiría y el DDL
cg3 deploy ingestas/ventas_diarias.yaml --env dev --yes    # sube la config (versionada) y crea la tabla en Athena
```

`deploy` rechaza tags en `CAMBIAR` y destinos que se solapen con otra tabla. `--no-ddl` sube la config sin crear la tabla. **Siempre** corre simulado salvo `--yes`.

### 3.2 Entregar un lote de prueba

Use un lote pequeño pero real (un día), con el contrato de §2.1:

```bash
aws s3 cp lote/ s3://acme-lake-input-dev/ventas_diarias/20250601/ --recursive --exclude "_SUCCESS"
printf '' | aws s3 cp - s3://acme-lake-input-dev/ventas_diarias/20250601/_SUCCESS     # marcador vacío, AL FINAL
```

(Su rol quizá no pueda escribir en `input`; en ese caso, pida a quien produce los datos que lo deje, o a la plataforma un permiso acotado.)

### 3.3 Lanzar y seguir

```bash
cg3 estimate ventas_diarias --env dev        # qué lanzaría el Planner: modo, workers, GB, particiones
cg3 run ventas_diarias --env dev             # no espera el ciclo (15 min por defecto)
cg3 status ventas_diarias --env dev --runs 1
```

| Comando | Qué responde |
|---|---|
| `cg3 estimate <tabla>` | Si no hay nada pendiente lo dice y explica por qué se omite cada partición (sin marcador, sin cambios, fuera de ventana, en backoff…). Si hay, muestra modo (lote o dedicada), tipo y número de workers, GB estimados y particiones |
| `cg3 run <tabla>` | Invoca al Planner ahora (ignora la ventana del cron). `--dry-run` muestra qué lanzaría sin lanzarlo |
| `cg3 status [<tabla>]` | Por tabla: particiones ingestadas, último manifiesto, **en curso**, **reintentando** y **detenidas** (agotaron los intentos) |
| `cg3 status <tabla> --runs N` | Además, las ejecuciones de los últimos N días (estado, filas, rechazos, calidad) |

Un job de Glue tarda de uno a varios minutos (arranque incluido). Mientras tanto, `status` muestra la partición «en curso».

### 3.4 Leer el resultado

| Dónde | Qué mirar |
|---|---|
| `s3://<project>-landing-<env>/<tabla>/periodo=2025-06-01/` | Archivos Parquet y un `_CG3_SUCCESS` (manifiesto: filas, huella, calidad). Es la señal de «partición lista» para quien consume |
| Athena, base `db_<slug>_landing_<env>` | La tabla `ventas_diarias`; consúltela: `SELECT count(*) FROM ventas_diarias WHERE periodo = DATE '2025-06-01'` |
| `cg3 metrics <tabla> --env dev --last 7` | Ingestas por día, violaciones de calidad y columnas con nulos |
| `s3://<project>-logs-qa-<env>/cg3/rejected/…` | Filas rechazadas (por tipo o formato) con el motivo. Contienen datos **sin anonimizar**: manéjelas con cuidado |
| Correo/alertas | Una falla de job o una violación de calidad envía un aviso al tópico del proyecto |

Verifique: filas leídas = válidas + rechazadas; tipos correctos en Athena; particiones esperadas; y que el volumen se parezca a lo que espera.

### 3.5 Si algo falla

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `cg3 estimate` dice que no hay nada pendiente | Falta `_SUCCESS`, la carpeta no calza con el `layout`, el archivo no cumple `include_glob`, o ya se ingestó (sin cambios) | Revise la razón que imprime; pruebe el layout con `validate --path-example` |
| La partición queda «reintentando» o «detenida» | El job falló (3 intentos con espera de 60 min) | Mire `batches/<run_id>/result.json` en `logs-qa` y los logs del job en CloudWatch; corrija y use `cg3 run <tabla> --partition <partition_key> --force` |
| «en curso» por muchas horas | Lock huérfano (un job se cortó) | `cg3 status` lo marca; el procedimiento está en [06 §3.1](06-planner.md); avise a la plataforma si no tiene permiso para borrar el lock |
| Muchas filas rechazadas | Tipo mal inferido, separador, formato de fecha, nulos | Ajuste `schema`, `format.date_format`, `null_values`; revise `rejected/` |
| `schema_drift` falla | Llegó una columna nueva o falta una | Decida: ajustar el `schema` o `schema_drift: evolve` |
| La calidad falla (`on_violation: fail`) y no publica | Una regla no se cumplió | `cg3 metrics`; ajuste umbrales o corrija el origen |
| `AccessDenied` al desplegar o lanzar | Falta un permiso | Pídalo a la plataforma con el mensaje exacto |

`partition_key` es el nombre de la carpeta de origen que muestra `cg3 status` (por ejemplo `20250601`).

## 4. Del ensayo a producción

1. **Reprocese de punta a punta** en `dev` con al menos dos lotes y revise métricas y calidad.
2. **Habilite el schedule:** en el YAML, `schedule.enabled: true` con el `cron` y el `timezone` adecuados (es una *ventana de elegibilidad* que evalúa el Planner global; no crea un schedule por tabla). Redespliegue.
3. **Promueva a `prd`** desplegando el **mismo YAML** con `--env prd` (las configs pueden usar `${env}` y `${project}`):

```bash
cg3 plan   ingestas/ventas_diarias.yaml --env prd                       # buckets de prd
cg3 deploy ingestas/ventas_diarias.yaml --env prd --profile produccion  # simula
cg3 deploy ingestas/ventas_diarias.yaml --env prd --profile produccion --yes
```

- **Quién despliega en `prd`:** según lo que haya decidido la plataforma. Lo habitual y más seguro es que lo haga un pipeline tras la revisión de su cambio en el repositorio de configs, no cada persona a mano. Pregunte cuál es su caso.
- Despliegue siempre la versión que revisó (el YAML del repositorio), no una editada a mano.
- Tras el primer ciclo en `prd`, revise `cg3 status` y `cg3 metrics --env prd`.

## 5. Cambiar una ingesta que ya existe

```mermaid
flowchart LR
    A[cg3 history<br/>ver versiones] --> B[Editar el YAML<br/>en su repositorio]
    B --> C[validate + plan]
    C --> D[deploy a dev --yes]
    D --> E[Probar un lote]
    E -->|bien| F[deploy a prd]
    E -->|mal| G[rollback a la versión anterior]
```

Si no tiene el YAML a mano, **cárguelo** con la UI (`cg3 ui` → *Ingestas* → *Editar*) o recupérelo de S3 (`history` lista las versiones; la vigente está en `s3://<project>-artifacts-<env>/cg3/config/ingestas/<tabla>/config.yaml`).

```bash
cg3 history ventas_diarias --env dev                      # versiones: version_id, fecha, tamaño, vigente
cg3 rollback ventas_diarias --env dev --version <version_id>          # simula
cg3 rollback ventas_diarias --env dev --version <version_id> --yes    # restaura COMO UNA VERSIÓN NUEVA (el historial se conserva)
```

`rollback` valida la versión contra el schema actual y se niega si ya no es válida.

Qué hacer según el cambio:

| Cambio | Qué pasa | Qué hacer |
|---|---|---|
| Umbral de calidad, alertas, `schedule`, `compute` | Rige desde la siguiente ejecución | Despliegue |
| Columna nueva en el origen | Con `schema_drift: fail` la ingesta falla | Agréguela al `schema` (o use `evolve`), despliegue y reprocese las particiones afectadas |
| Cambio de tipo de una columna | Las particiones ya ingestadas conservan el tipo anterior | Reprocese con `cg3 run <tabla> --partition <pk> --force`; la tabla de Athena puede requerir recrearse: consulte a la plataforma |
| Cambio de `layout` o `source.prefix` | Cambia dónde busca los datos | Pruébelo con `validate --path-example`; las particiones antiguas ya ingestadas no se mueven |
| Reprocesar un día | Ya se ingestó con esa huella | `cg3 run <tabla> --partition <pk> --force`. Si el productor **reescribe** los archivos, la huella cambia y el Planner reingesta solo |
| Ingesta que ya no se usa | — | Quite `schedule.enabled` (`false`) y avise a la plataforma; borrar una config de S3 no borra datos |

## 6. Anonimización (si el proyecto la tiene)

![Ciclo de vida de una anonimización](assets/diagramas/generated_images/CG3-ciclo-vida-anon.png)

Aplica cuando hay que entregar datos sin información personal a `analytics`. Usted **define las reglas** (qué columna se conserva, se descarta, se oculta o se convierte en un token irreversible y consistente). **No** maneja llaves ni secretos: eso es de la plataforma (el módulo y su llave ya existen). Diseño y garantías en [13](13-anonimizacion.md).

```mermaid
flowchart LR
    A[cg3 anon init<br/>desde ingesta, muestra o catálogo] --> B[Revisar cada columna<br/>acción y clasificación]
    B --> C[cg3 anon validate<br/>y preview]
    C --> D[cg3 anon deploy --yes]
    D --> E[Esperar al marcador<br/>o cg3 anon run]
    E --> F[cg3 anon status]
```

```bash
cg3 anon init clientes_360 --from-ingesta ingestas/clientes.yaml --owner equipo-datos --out anonimizaciones/ --env dev
#   otras fuentes de columnas: --from-sample muestra.csv  |  --from-catalog base.tabla  |  --columns a,b,c
#   --layer landing|staging (con --from-ingesta, landing), --partitions periodo, --marker _SUCCESS
cg3 anon validate anonimizaciones/clientes_360.yaml --env dev [--sample muestra.csv]
cg3 anon plan     anonimizaciones/clientes_360.yaml --env dev        # origen, destino, job, columnas y DDL
cg3 anon preview  anonimizaciones/clientes_360.yaml --env dev        # con datos SINTÉTICOS; --sample muestra.csv usa una muestra local
cg3 anon deploy   anonimizaciones/clientes_360.yaml --env dev --yes
cg3 anon run clientes_360 --env dev --dry-run                        # o sin --dry-run; --partition periodo=… --force para reprocesar
cg3 anon status clientes_360 --env dev --runs 3 [--check]
```

Qué revisar **columna por columna** (las acciones que sugiere `init` salen del nombre: son sugerencias):

| Acción | Efecto | Cuándo |
|---|---|---|
| `hash` | Token HMAC-SHA256 de 64 hex, igual para el mismo valor normalizado (permite unir tablas) | Identificadores: documento, correo, teléfono, códigos de cliente. Elija `domain` (mismo dominio = mismo token) y `normalizer` (para que `12.345.678-k` y `12345678K` den el mismo token). Si el mismo identificador llega con y sin ceros a la izquierda, o trae valores basura (`0`, `N/A`), use un normalizador **por pasos** (lista; ver [13 §4](13-anonimizacion.md)); para documentos y teléfonos use una **plantilla** del catálogo (`normalizer: {template: dni_pe, version: 1}`, [13 §4](13-anonimizacion.md): todos normalizan igual, con versión fija); en la UI (`cg3 ui anon` → Columnas) se elige de la lista, o se arma con «por pasos…», y se prueba con valores de ejemplo. Si cambia el normalizador de una columna ya publicada, hay que reprocesar con `--force` |
| `redact` | Reemplaza por un valor fijo | Datos que no deben salir pero cuya columna se necesita |
| `drop` | La columna no llega a `analytics` | Direcciones, nombres, datos sensibles sin uso |
| `keep` | Pasa igual | Solo datos que **no** son personales; con `require_classification` debe declarar `classification: publico` o `interno` |

- Cada columna lleva `classification` (`publico`, `interno`, `pii`, `sensible`); `pii` y `sensible` **nunca** pueden quedar en `keep`.
- Lo que no figura en `columns` **no llega** a `analytics` (lista blanca): una columna nueva en el origen se descarta y se avisa (o falla, con `on_unlisted_column: fail`).
- Un código como `cod_cliente` no se reconoce solo como dato personal: decídalo usted.
- Complete los tags (`CAMBIAR`) y verifique que `key_version` exista (`cg3 anon keys status` lo ve quien tenga permiso; si no, pregunte a la plataforma).
- **No** ponga llaves ni secretos en la config. **No** suba a un repositorio muestras con datos personales.
- Con `landing` como origen, el dato original pasa por `landing`; con `staging`, por la curación externa. La anonimización lee de la capa que declare `source.layer`.

La UI equivalente: `cg3 ui anon` (*Anonimizaciones*, *Editor* con vista previa sintética, *Ejecuciones*; *Claves* es de la plataforma: usted solo la consulta, no cree ni rote llaves).


![UI web Anon: paso Origen y destino de una anonimización](img/cg3-ui-anon-f2-w1.png)

![UI web Anon: paso Columnas a anonimizar](img/cg3-ui-anon-f2-w2.png)

![UI web Anon: paso Vista previa de anonimización](img/cg3-ui-anon-f2-w3.png)

![UI web Anon: paso Despliegue de una anonimización](img/cg3-ui-anon-f2-w4.png)


## 7. Operar lo que ya está en producción

| Quiero saber… | Comando |
|---|---|
| ¿Qué hay desplegado y cómo va? | `cg3 status --env prd` |
| ¿Cómo fue la última semana de una tabla? | `cg3 status <tabla> --env prd --runs 7` y `cg3 metrics <tabla> --env prd --last 7` |
| ¿Por qué no se ingestó un día? | `cg3 estimate <tabla> --env prd` |
| ¿Cómo vuelvo a ingestar un día? | `cg3 run <tabla> --env prd --partition <pk> --force` |
| ¿Qué versión de la config está vigente y quién la cambió? | `cg3 history <tabla> --env prd` |
| ¿Cuánto cuesta una ingesta? | Las tablas de ejecuciones (`runs`, `run_tables`) guardan DPU-segundos y tags; consúltelas por Athena ([03](03-metricas-calidad.md)) |

## 8. Lista de verificación por ingesta nueva

- [ ] Tengo el contrato de entrega acordado con quien produce los datos (carpeta, layout, `_SUCCESS` al final).
- [ ] `cg3 init` desde una muestra real y revisé **todos** los tipos (dinero en `decimal`, códigos como `string`).
- [ ] Los 6 tags están completos y son los del catálogo.
- [ ] `ready_marker` o `quiet_minutes` coincide con cómo llegan los datos.
- [ ] `cg3 validate --sample --path-example` da `VÁLIDO`.
- [ ] Revisé `cg3 plan` (buckets, partición, DDL, grupo de job).
- [ ] `cg3 deploy --env dev --yes` y un lote de prueba: filas, tipos, rechazos y calidad correctos.
- [ ] Las reglas de calidad tienen sentido (empecé con `on_violation: warn`).
- [ ] Dos lotes seguidos ingestan bien; `cg3 status` sin «detenidas».
- [ ] `schedule.enabled: true`, YAML en el repositorio de configs, cambio revisado, despliegue a `prd` por el camino acordado.
- [ ] Si lleva datos personales: reglas de anonimización revisadas y desplegadas (§6).

## 9. Referencias

| Documento | Para qué |
|---|---|
| [02](02-modelo-config-s3.md) | Todos los campos de la config y los límites de confianza (qué puede y no puede decir una config) |
| [03](03-metricas-calidad.md) | Métricas por columna, reglas de calidad, tablas Athena y alertas |
| [04](04-cli-config.md) | Todos los comandos y permisos |
| [06](06-planner.md) | Cómo decide el Planner qué lanzar; locks, reintentos y backoff |
| [12](12-ui-web.md) | La UI web |
| [13](13-anonimizacion.md) | Anonimización: diseño, config y garantías |
| [15](15-guia-administrador.md) | Lo que hace la plataforma (instalación, permisos, llaves) |
