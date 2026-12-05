# 02 — Modelo de configuración y estado en S3

## 1. Layout por bucket

Los 5 buckets y sus roles están en [01-arquitectura.md §4.1](01-arquitectura.md). Aquí el detalle de lo que cg3 guarda en cada uno.

### `<project>-artifacts-<env>` (versioning activado)
```
cg3/
├── config/
│   ├── sizing.yaml                        # umbrales de dimensionamiento global
│   └── ingestas/<tabla>/config.yaml       # una config por ingesta
├── code/
│   ├── glue/cg3_ingest.py                 # script del job Glue
│   └── planner/planner.zip                # código del Planner
└── infra/bootstrap.yaml                   # plantilla CloudFormation
```

### `<project>-logs-qa-<env>`
```
cg3/
├── state/<tabla>/
│   ├── _retry.json                        # presente mientras haya un reintento pendiente (mantiene la tabla evaluable)
│   ├── <partition_key>.json               # manifiesto de la última ingesta exitosa (lo escribe el job)
│   ├── _last_launch.json                  # última vez que el Planner lanzó trabajo de la tabla (ventana cron)
│   └── _attempts/<partition_key>.json     # intentos y backoff (lo escribe el Planner)
├── locks/<tabla>/<particion>.lock         # lock optimista (ver §4)
├── rejected/<tabla>/<particion>/<run_id>/ # registros corruptos o inválidos (parquet)
├── batches/<run_id>/                      # plan.json (Planner), launch.json (Planner), result.json (job)
├── metrics/
│   ├── ingesta_metrics/fecha=<yyyy-mm-dd>/   # una fila por columna y partición
│   ├── quality_results/fecha=<yyyy-mm-dd>/   # una fila por regla evaluada
│   ├── runs/fecha=<yyyy-mm-dd>/              # una fila por ejecución (job)
│   └── run_tables/fecha=<yyyy-mm-dd>/        # una fila por tabla y partición dentro de una ejecución
├── athena-results/
└── spark-ui/
```

### `<project>-input-<env>`
Carpetas por tabla y partición según `source.layout`, p. ej. `ventas_diarias/20250531/part-0001.csv.gz`. cg3 solo **lee** este bucket.

### `<project>-landing-<env>`
`<tabla>/<particion>=<valor>/*.parquet` más `_CG3_SUCCESS` por partición (ver §5).

### `<project>-staging-<env>` (opcional)
Capa curada por un proceso externo (`<prefix>/<k>=<v>/*.parquet` + marcador por partición). La ingesta no la usa: es el origen del camino 2 del módulo de anonimización ([13](13-anonimizacion.md)).

### `<project>-analytics-<env>`
Salida del módulo de anonimización ([13](13-anonimizacion.md)): `<prefix>/<k>=<v>/*.parquet` + `_CG3_SUCCESS`, más el área de trabajo `_cg3_work/`. La ingesta no escribe aquí.

Estado de la anonimización en `logs-qa` (contrato propio, no se mezcla con el de la ingesta): `cg3/anon/state|locks|attempts/<nombre>/…`, `cg3/anon/batches/<run_id>/` y `cg3/metrics/anon_*`. Su config vive en `artifacts`: `cg3/config/anonimizaciones/<nombre>/config.yaml`.

## 2. Config de ingesta (`config.yaml`)

Esquema formal: [`schema/ingesta.schema.json`](../schema/ingesta.schema.json). Ejemplo: [`examples/ventas_diarias.yaml`](../examples/ventas_diarias.yaml).

Secciones:

| Sección | Campos clave |
|---|---|
| `version`, `tabla`, `descripcion`, `owner` | Metadatos |
| `tags` (**obligatorio**) | `centro_costo`, `owner`, `unidad`, `tipo`, `proyecto_global`, `proyecto` (todos no vacíos). Definen el grupo de ejecución y el job Glue (ver §8) |
| `source` | `prefix` (el bucket es siempre el `input` del proyecto), `layout` (patrón de carpetas con variables), `formats` (`csv`, `txt` [delimitado], `parquet`, `json`; admite `.gz`; `.zip` fuera de alcance), `include_glob`, `exclude_glob`, `ready_marker`, `quiet_minutes` |
| `format` | `separator`, `encoding`, `header`, `compression` (`auto`, `none`, `gzip`), `quote`, `null_values`, `date_format`, `timestamp_format` |
| `schema` | lista de `{name, type, nullable, source_name?, default?}`; tipos: `string,int,bigint,double,decimal(p,s),date,timestamp,boolean` |
| `schema_drift` | `fail` (default), `warn`, `evolve` (columnas nuevas se agregan como string) |
| `partitions` | lista de `{name, type, from: path|filename|column, pattern}` |
| `target` | `prefix` (el bucket es siempre el `landing` del proyecto), `format: parquet`, `compression: snappy`, `mode: overwrite_partition`, `add_ingest_date`, `catalog: {database, table}` |
| `quality` | reglas de calidad y umbrales (ver doc 03) |
| `alerts` | `sns_topic`, `on_failure`, `on_rule_violation` |
| `schedule` | `cron` (ventana de elegibilidad evaluada por el Planner global), `timezone`, `enabled` |
| `compute` | `max_workers` (solo ejecuciones dedicadas), `min_workers`, `worker_type` (override), `execution_class` (`STANDARD|FLEX`), `timeout_min`, `dedicated_run` (fuerza ejecución propia), `priority` (`alta|normal|baja`) |

### Variables en `layout`
`source.layout: "{tabla}/{periodo:YYYYMMDD}/"` o `"year={YYYY}/month={MM}/day={DD}/"`. Cada variable se convierte en partición de destino vía `partitions[].from: path`.

## 3. Manifiesto de estado (`state/<tabla>/<particion>.json`)

```json
{
  "tabla": "ventas_diarias",
  "particion": {"periodo": "20250531"},
  "run_id": "jr_abc123",
  "fingerprint": "sha256:…",
  "files": [{"key": "…/part-0001.csv.gz", "size": 1048576, "etag": "…"}],
  "rows_in": 1200000, "rows_out": 1199990, "rows_rejected": 10,
  "partition_key": "20250531",
  "output_prefixes": ["ventas_diarias/periodo=2025-05-31"],
  "quality": {"status": "OK", "violations": []},
  "drift": {"missing": [], "extra": []},
  "completed_at": "2026-11-13T10:00:00Z"
}
```

`fingerprint` = hash de (key, size, etag) ordenados. El Planner compara contra el listado actual: igual → omite; distinto → reingesta.

## 4. Concurrencia
- Antes de lanzar, el Planner crea `locks/<tabla>/<particion>.lock` con `If-None-Match: *` (escritura condicional de S3). Si existe y tiene menos de `compute.timeout_min` + `lock.stale_margin_minutes` (15), omite; si es más antiguo se considera caído y se reemplaza. El job borra el lock al terminar; un lock vencido se sobreescribe.

## 5. Contrato hacia anonimización (proceso separado)
Al terminar con éxito el job:
1. Escribe `_CG3_SUCCESS` (copia del manifiesto) en el prefijo de la partición en `<project>-landing-<env>`.
2. Publica evento en EventBridge: `source: cg3`, `detail-type: cg3.ingesta.completada`, `detail: {tabla, particion, output_bucket, output_prefix, rows_out, run_id}` (un evento por partición escrita).

El módulo de anonimización ([13](13-anonimizacion.md)) **no depende del evento**: se entera por el marcador `_CG3_SUCCESS` (o `_SUCCESS` en `staging`) y **no** lee particiones sin él. Lee de `landing` o `staging` y escribe en `<project>-analytics-<env>`; su configuración y su estado son propios (§1).

## 6. Versionado y despliegue de config
- `cg3 deploy` valida contra el JSON Schema y sube a `<project>-artifacts-<env>` el YAML **tal cual** (con `${env}`): el Planner lo lee con PyYAML y resuelve `${env}` y `${project}` con sus variables `CG3_ENV` y `CG3_PROJECT`; Versioning conserva el historial (`cg3 history <tabla>`, `cg3 rollback <tabla> --version <id>`).
- `config.yaml` es la única fuente de verdad: el DDL de Athena se **deriva** de él (idempotente). El `schedule` no crea nada en AWS: es la ventana de elegibilidad que evalúa el Planner.
- Ambientes: un juego de 5 buckets por ambiente (`<project>-<rol>-dev|prd`); se selecciona con `--env` o `CG3_ENV`. El mismo YAML sirve a ambos mediante variables `${env.*}` resueltas por el CLI.

## 7. Cuándo SÍ se necesitaría DynamoDB/RDS
Solo si se requiere (a) concurrencia masiva con locks transaccionales a escala de miles de particiones/hora, o (b) consultas relacionales sobre el catálogo de ingestas. Con el volumen actual, S3 + manifiestos es suficiente; la vista de catálogo se obtiene con Athena sobre `runs/`.

## 7b. Límites de confianza de una config
Quien puede escribir en `cg3/config/ingestas/` define qué se lee, qué se sobrescribe y dónde, así que el Planner **valida cada config antes de usarla** (y el job vuelve a validar el plan) y rechaza —sin detener a las demás tablas— lo siguiente:

| Regla | Motivo |
|---|---|
| `tabla` = `^[a-z][a-z0-9_]{1,62}$` **y** igual al nombre de su carpeta `cg3/config/ingestas/<tabla>/` | La tabla es la identidad de su estado, locks y rechazos: una config no puede suplantar a otra |
| Los buckets los fija el proyecto (`input` para leer, `landing` para escribir); `source.bucket`/`target.bucket` ya no existen en el schema | Una config no puede apuntar al bucket de logs, al de otro equipo ni a la raíz de landing |
| `target.prefix`/`source.prefix` no vacíos, sin `..`, `.`, `//`, espacios ni caracteres fuera de `[A-Za-z0-9_.=-/]`; `target.prefix` no puede empezar por `cg3/` | Evita salir del prefijo o tocar el espacio de la plataforma |
| `target.prefix` no puede solaparse (igual o anidado) con el de otra tabla; si hay conflicto **gana la config más antigua** | Dos tablas no deben pisarse con `overwrite`. `cg3 deploy` lo comprueba antes de subir |
| Los archivos del plan deben colgar de `source.prefix` y no tener `..` | El job solo lee lo que corresponde a la tabla |
| `tags` completos y sin valores `CAMBIAR` | Identifican el job y la facturación |

Las reglas viven en `cli/cg3/buckets.py` (compartidas por el CLI y el Planner) y `job/cg3job/plan.py`; una prueba verifica que ambas implementaciones coinciden.

## 8. Tags obligatorios, grupos de ejecución y facturación
- Claves obligatorias: `centro_costo`, `owner`, `unidad`, `tipo`, `proyecto_global`, `proyecto`. Sin otras claves por ahora; claves adicionales se permiten pero **también** forman parte del grupo.
- Restricciones AWS: clave ≤ 128 y valor ≤ 256 caracteres; caracteres `letras, dígitos, espacio y . : / = + - @ _`; sin prefijo `aws:`. `cg3 validate` lo comprueba.
- **Forma canónica**: claves ordenadas, valores sin espacios sobrantes; `hash8 = sha256(json canónico)[:8]`; job = `cg3_ingest_<hash8>`. El orden de claves en el YAML no cambia el grupo.
- El valor `CAMBIAR` (que escribe `cg3 init`) se considera pendiente: `validate` avisa y `deploy` lo rechazará.
- Los tags del job deben activarse como *cost allocation tags* en Billing para que aparezcan en Cost Explorer (acción de plataforma, única por cuenta).
- Cada fila de `runs` y `run_tables` guarda los tags, de modo que el showback por tabla/proyecto se puede consultar con Athena sin depender de la facturación.
