# 04 — Configurador `cg3` (CLI portable)

Código en [`cli/`](../cli/). Referencia de uso rápido en [`cli/README.md`](../cli/README.md).

> Guías paso a paso por rol: [15 — administrador](15-guia-administrador.md) (una sola vez) y [16 — data engineer](16-guia-data-engineer.md) (cada ingesta). Este documento es la referencia de comandos y permisos.

## 1. Principios
- Sin servidor, sin base de datos y sin credenciales propias: usa la **cadena por defecto de AWS** (`~/.aws/config` y `credentials`, SSO incluido); `--profile` y `--region` son opcionales.
- Instalación: `pip install -e .` (comandos locales: `pyyaml`, `jsonschema`) o `pip install -e '.[aws]'` (agrega `boto3` para los comandos con AWS). No requiere `pyarrow`.
- Lo que **escribe** en AWS: `bootstrap`, `deploy`, `rollback` y `run` (este último solo invoca al Planner). `bootstrap`, `deploy` y `rollback` **simulan** salvo `--yes`. El resto solo lee.
- **Proyecto y ambiente.** Los buckets y recursos se derivan de `project` (prefijo propio; ver [01 §4.2](01-arquitectura.md)) y de `--env`. El proyecto se resuelve así: `--project` > variable `CG3_PROJECT` > `project` de `cg3.toml` (se busca en el directorio actual y sus padres, o con `--settings`/`CG3_CONFIG`; plantilla en [`cg3.toml.example`](../cg3.toml.example)). `cg3.toml` también acepta `region`, `profile`, `alert_email`, `cycle_minutes` y overrides de buckets por rol.
- Los comandos que tocan AWS **exigen** el proyecto (los nombres de bucket son globales y no hay valor por defecto seguro); los locales (`validate`, `plan`, `init`) usan el marcador `PROJECT` si no hay uno.

## 2. Comandos

| Comando | Toca AWS | Qué hace |
|---|---|---|
| `cg3 init <tabla> --sample f.csv.gz` | no | Crea `<tabla>.yaml` infiriendo codificación, separador, cabecera y tipos; tags en `CAMBIAR`, schedule deshabilitado |
| `cg3 validate <config.yaml> [--sample f] [--path-example p]` | no | JSON Schema (con los 6 tags) + reglas semánticas + muestra local + prueba del layout. Código de salida 1 si hay errores |
| `cg3 plan <config.yaml> --env prd` | no | Buckets, tags y job del grupo (`cg3_ingest_<hash8>`), layout, elegibilidad, calidad y DDL de Athena. `--ddl-only` imprime solo el DDL |
| `cg3 bootstrap --env dev [--yes]` | sí | Infraestructura base del ambiente (ver [06-planner.md](06-planner.md)). Rol de plataforma |
| `cg3 deploy <config.yaml> --env dev [--yes] [--no-ddl]` | sí | Sube la config a `artifacts` (versionada) y crea la tabla en Athena; rechaza tags `CAMBIAR` |
| `cg3 history <tabla> --env dev` | lee | Versiones de la config (`version_id`, fecha, tamaño, cuál es la vigente) |
| `cg3 rollback <tabla> --env dev --version ID [--yes]` | sí | Restaura una versión anterior **como una versión nueva** (el historial se conserva). Antes la valida contra el schema actual y se niega si no valida |
| `cg3 status [<tabla>] --env dev [--runs DIAS]` | lee | Por tabla: particiones ingestadas, último manifiesto y lanzamiento, ejecuciones en curso (locks), reintentando y **detenidas** por máximo de intentos. Solo S3. Con `<tabla>` y `--runs`, agrega las ejecuciones recientes (Athena) |
| `cg3 metrics <tabla> --env dev [--last 7]` | lee | Ingestas por día, violaciones de calidad y columnas con nulos (Athena sobre `cg3_metrics_<slug>_<env>`) |
| `cg3 estimate <tabla> --env dev` | invoca | Ejecuta el Planner en *dry-run* y muestra, para lo pendiente, el modo (dedicada o lote), el tipo y número de workers, los GB estimados y las particiones. No lanza nada ni toma locks |
| `cg3 run <tabla> --env dev [--partition P --force] [--dry-run]` | invoca | Ejecución manual del Planner para una tabla (ignora la ventana del cron) |
| `cg3 wizard` | sí | Asistente gráfico (Tk): crea `cg3.toml`, verifica permisos, instala, muestra el estado con checks y desinstala (no borra buckets). Ver [10](10-asistente-instalacion.md) |
| `cg3 ui` | solo al desplegar o cargar | UI local en `127.0.0.1` (§4); **un solo usuario por equipo** (el token está en la página) |
| `cg3 ui anon` | sí (conexión obligatoria) | Misma UI en modo anonimización: anonimizaciones, editor, ejecuciones y claves (nunca muestra valores) — [12 §10](12-ui-web.md) |
| `cg3 anon …` | según el subcomando | **Anonimización** (módulo aparte): `init`, `validate`, `plan`, `preview` (locales); `bootstrap`, `deploy`, `run`, `status`, `history`, `rollback`, `keys init|status|rotate`. Referencia en [13 §9](13-anonimizacion.md) |

Notas:
- `validate` y `plan` reciben **la ruta del YAML**; los comandos de operación reciben el **nombre de la tabla**.
- `plan` no compara contra la config ya desplegada (no hay *diff*): usa `history` y S3 para eso.
- `metrics`, `status --runs` y `estimate` dependen de que `bootstrap` haya creado el workgroup `cg3-<project>-<env>` y las tablas Athena (solo `estimate` requiere el Planner desplegado).
- Los nombres de tabla y los días se validan antes de armar cualquier consulta SQL.

### Rutas de archivos (`--sample`, `config`, `--out`)
- **No hace falta copiar nada al proyecto.** Toda ruta puede ser **absoluta** (`/datos/muestra.csv.gz`, `~/Descargas/muestra.csv.gz`) o **relativa al directorio donde ejecuta el comando** (no a la raíz del repositorio ni al repositorio): `muestra.csv.gz`, `../otra-carpeta/muestra.csv.gz`.
- `--sample` es un archivo **local** de ejemplo (csv o txt, con o sin `.gz`); se lee solo en su máquina y nunca se sube. `init` lo usa para inferir formato y esquema; `validate` para comprobarlo contra el YAML. Con un archivo grande se leen solo las primeras filas (`init`: 2000; `validate`: hasta 200 000).
- `--path-example` **no** es un archivo local: es un texto con la ruta relativa a `source.prefix` que se usaría en S3 (p. ej. `20250601/a.csv.gz`) para comprobar que el `layout` extrae bien las particiones.
- `--out` es una **carpeta** (se crea si no existe); `init` escribe `<out>/<tabla>.yaml` y no sobrescribe sin `--force`.
- Si una ruta no existe o es una carpeta, el error indica la ruta buscada, el directorio actual y ejemplos del comando. Lo mismo ocurre si falta un argumento obligatorio. `cg3 <comando> --help` muestra los ejemplos.

```bash
cg3 init ventas_diarias --sample ~/Descargas/ventas_20250601.csv.gz --owner mi-equipo --out ../cg3-configs/ingestas/
cg3 validate ../cg3-configs/ingestas/ventas_diarias.yaml --sample /datos/muestra.csv.gz --path-example 20250601/a.csv.gz --env dev
```

### Formas de crear o editar una ingesta
| Forma | Cuándo | Límites |
|---|---|---|
| `cg3 init` + editar el YAML en su editor + `validate` + `deploy` | **Recomendada** para una ingesta nueva: infiere formato y esquema de una muestra | — |
| Copiar [`examples/ventas_diarias.yaml`](../examples/ventas_diarias.yaml) y editarlo | Sin muestra a mano, o formatos que `init` no infiere (parquet, json) | Hay que escribir el esquema |
| [`cg3 ui`](#4-ui-web-local-cg3-ui) | Editar, validar, ver el plan y desplegar desde un navegador; retocar una config ya desplegada | El asistente infiere formato y tipos de una muestra que usted sube (en memoria); el editor YAML no abre archivos de su disco: se pega el YAML o se carga de S3 |

En todos los casos la config **llega a AWS con `deploy`** (CLI o UI): sube el YAML versionado a `artifacts` y crea la tabla en Athena. Subir el archivo a mano a S3 no crea la tabla.

## 3. Estructura del repo de configs (recomendada, en git del equipo)

```
cg3-configs/
├── ingestas/ventas_diarias.yaml
├── ingestas/trafico_red.yaml
└── cg3.toml          # el CLI lo encuentra desde esta carpeta (busca en el directorio actual y sus padres)
```
El repo de configs es opcional (S3 es la fuente de verdad desplegada), pero permite revisión por PR. `cg3 deploy --yes` desde CI funciona con un rol IAM (p. ej. OIDC) sin cambios en la herramienta.

## 4. UI web local (`cg3 ui`)

Servidor HTTP de la biblioteca estándar que escucha solo en `127.0.0.1`, con token por sesión y conexión obligatoria (sesión activa y proyecto instalado). `cg3 ui` abre el asistente de ingestas y `cg3 ui anon` el de anonimización; `--port` cambia el puerto, `--no-browser` no abre el navegador y `--project` funciona como en los demás comandos. Flujo, seguridad, vistas y API: [docs/12](12-ui-web.md).

## 5. Permisos IAM mínimos del usuario
- S3 `<project>-artifacts-<env>`: `Get/Put/List` en `cg3/config/*`, y `ListBucketVersions`/`GetObjectVersion` para `history` y `rollback`.
- S3 `<project>-logs-qa-<env>`: `List/Get` en `cg3/state/*` y `cg3/locks/*` (para `status`).
- Athena: `StartQueryExecution`, `GetQueryExecution`, `GetQueryResults` sobre el workgroup `cg3-<project>-<env>`, y lectura de las bases `db_<slug>_landing_<env>` (crear tablas en `deploy`) y `cg3_metrics_<slug>_<env>`.
- Lambda: `InvokeFunction` sobre `cg3-planner-<project>-<env>` (`run`, `estimate`).
- Sin acceso a `input`, `landing` ni `analytics` salvo lectura de muestras autorizada.
- **Los data engineers NO deben poder escribir `cg3/code/*` ni `cg3/infra/*`** del bucket `artifacts`: lo que hay ahí lo ejecutan Glue y la Lambda con sus roles. El stack lo refuerza con una política de bucket que **deniega** `PutObject`/`DeleteObject` en esos prefijos a todo el mundo salvo a quien ejecutó `bootstrap`, a los ARN de `artifacts_admins` (en `cg3.toml`) y a la cuenta raíz.
- Rol del **Planner** (no del usuario): crea y lanza solo los jobs de Glue de su proyecto y ambiente (tags `cg3:project` y `cg3:env`) e `iam:PassRole` sobre el rol de los jobs.
- `bootstrap`: requiere un rol administrador de plataforma, no data engineers. Si más de un rol ejecuta `bootstrap`, enumérelos en `artifacts_admins`.

Ejemplo de política para un data engineer (sustituya `<project>` y `<env>`; **no se ha validado en una cuenta real**):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:GetObjectVersion", "s3:ListBucketVersions"],
     "Resource": ["arn:aws:s3:::<project>-artifacts-<env>/cg3/config/*"]},
    {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:ListBucketVersions"], "Resource": "arn:aws:s3:::<project>-artifacts-<env>",
     "Condition": {"StringLike": {"s3:prefix": ["cg3/config/*"]}}},
    {"Effect": "Allow", "Action": ["s3:GetObject", "s3:ListBucket"],
     "Resource": ["arn:aws:s3:::<project>-logs-qa-<env>", "arn:aws:s3:::<project>-logs-qa-<env>/cg3/state/*",
                  "arn:aws:s3:::<project>-logs-qa-<env>/cg3/locks/*"]},
    {"Effect": "Allow", "Action": "lambda:InvokeFunction",
     "Resource": "arn:aws:lambda:<region>:<account>:function:cg3-planner-<project>-<env>"},
    {"Effect": "Allow", "Action": ["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults"],
     "Resource": "arn:aws:athena:<region>:<account>:workgroup/cg3-<project>-<env>"}
  ]
}
```
### Anonimización: dos personas distintas (permisos por persona sin validar: el humo en AWS corrió con la cuenta raíz)

- **Quien define reglas** (config): `Get/Put/GetObjectVersion` en `artifacts` `cg3/config/anonimizaciones/*` (y `ListBucket`/`ListBucketVersions` con ese prefijo); `List/Get` en `logs-qa` `cg3/anon/*` (para `status`); `lambda:InvokeFunction` sobre `cg3-anon-trigger-<project>-<env>`; Athena en el workgroup `cg3-anon-wg-<project>-<env>` y las bases `db_<slug>_analytics_<env>` y `cg3_anon_metrics_<slug>_<env>`; y, para `deploy`/`keys status`, `secretsmanager:ListSecrets` (no admite recurso) y `DescribeSecret`/`GetResourcePolicy` sobre `arn:aws:secretsmanager:<region>:<account>:secret:cg3/<project>/<env>/anon-master/*`. **Sin** `GetSecretValue`: nadie puede leer una llave salvo el rol del job.
- **Quien custodia las llaves** (`keys init|rotate`): `secretsmanager:CreateSecret`, `PutResourcePolicy`, `TagResource`, `DescribeSecret` y `ListSecrets` sobre el prefijo `…/anon-master/*`, y `kms:GenerateDataKey`, `kms:Decrypt` y `kms:DescribeKey` sobre la CMK `alias/cg3-<project>-<env>-anon` (solo a través de Secrets Manager: `kms:ViaService`). Tampoco `GetSecretValue`: crear una versión no exige leer las anteriores.
- **Quien despliega código** (`anon bootstrap`): un administrador de plataforma (`artifacts_admins`), igual que `bootstrap`.
- Los consumidores de `analytics` solo leen `analytics` y su base; no deben poder leer `landing`, `staging` ni `logs-qa`.

(Falta, según lo que haga cada persona, acceso a las bases de Glue para `deploy` y a los resultados de Athena en `logs-qa`: `cg3/athena-results/*`. Quien edita `sizing.yaml` en `cg3/config/` afecta a todo el Planner: restrinja ese objeto a la plataforma si es necesario.)

## 6. Límites conocidos
1. En AWS real se probaron `bootstrap`, `validate`, `deploy`, `estimate`, `run`, `status` y `metrics` (caso feliz, [07 §0](07-revision-final.md)). `history`, `rollback` y `ui` también se probaron contra AWS. **No** se ha probado `wizard` instalando ni desinstalando (solo su lectura de estado).
2. `status` no muestra "particiones pendientes": para eso use `cg3 estimate` (calcula lo pendiente con las reglas reales del Planner).
3. `metrics` y `status --runs` leen vía Athena (con costo mínimo por consulta y la latencia de Athena); la versión "sin Athena" del diseño original se descartó para no depender de `pyarrow` en cada máquina.
4. `rollback` restaura la config, pero no vuelve atrás tablas Athena ni datos ya ingestados.
5. La UI no tiene control de concurrencia: si dos personas editan la misma config, gana el último `deploy` (recuperable con `history`/`rollback`).
