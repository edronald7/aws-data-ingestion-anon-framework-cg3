# 09 — Guía de setup en AWS

Cómo desplegar cg3 en una cuenta AWS usando las credenciales del perfil `default` de `~/.aws`, con nombres de buckets y recursos propios, para uno o varios ambientes (`dev`, `prd`…) y proyectos.

> **Recorrido por rol:** esta es la **referencia detallada** del setup. Para seguir los pasos en orden, use la [guía del administrador (15)](15-guia-administrador.md) —lo que se hace una sola vez— y la [guía del data engineer (16)](16-guia-data-engineer.md) —lo que se hace en cada ingesta—.

> **Atajo:** si prefiere una interfaz gráfica, `cg3 wizard` hace todo esto (crear `cg3.toml`, verificar permisos, instalar y desinstalar) con un asistente: ver [10-asistente-instalacion.md](10-asistente-instalacion.md). Esta guía describe los mismos pasos con el CLI.

> **Estado:** el bootstrap y la primera ingesta se ejecutaron con éxito en una cuenta de pruebas ([evidencia, docs/11](11-evidencia-pruebas-aws.md)); producción y la desinstalación completa siguen sin verificar en AWS real. Pruebe primero en una cuenta de desarrollo.

## 1. Qué se despliega

```mermaid
flowchart LR
    subgraph Local[Su equipo]
        CLI[cg3 CLI<br/>+ cg3.toml]
    end
    subgraph AWS[Cuenta AWS - un stack por proyecto y ambiente]
        ART[(artifacts<br/>config y código)]
        IN[(input)]
        LZ[(landing)]
        LG[(logs-qa<br/>estado y métricas)]
        PL[Lambda Planner<br/>+ ciclo EventBridge]
        GJ[Jobs Glue<br/>cg3_ingest_hash]
        AT[Athena<br/>tablas de métricas]
        SNS[SNS alertas]
    end
    CLI -- bootstrap / deploy --> ART
    CLI -- bootstrap --> PL
    PL -- lee config --> ART
    PL -- lista --> IN
    PL -- lanza --> GJ
    GJ -- lee --> IN
    GJ -- escribe --> LZ
    GJ -- métricas y estado --> LG
    GJ --> SNS
    AT -.-> LG
    CLI -. status / metrics .-> AT
```

Todo lo que cg3 crea se nombra a partir de dos valores que usted elige: el **proyecto** y el **ambiente** (ver [01 §4.2](01-arquitectura.md)). Con `project = "acme-lake"` y ambiente `dev`:

| Recurso | Nombre |
|---|---|
| Buckets | `acme-lake-artifacts-dev`, `acme-lake-input-dev`, `acme-lake-logs-qa-dev`, `acme-lake-landing-dev` (y `acme-lake-staging-dev` y `acme-lake-analytics-dev`, que usa el módulo de anonimización, [docs/13](13-anonimizacion.md)) |
| Stack CloudFormation | `cg3-acme-lake-dev` |
| Lambda del Planner | `cg3-planner-acme-lake-dev` |
| Bases de Glue / Athena | `db_acme_lake_landing_dev`, `cg3_metrics_acme_lake_dev`; workgroup `cg3-acme-lake-dev` |
| Topic de alertas | `cg3-alerts-acme-lake-dev` |

## 2. Prerrequisitos

| Qué | Detalle |
|---|---|
| Cuenta AWS | Una cuenta por ambiente es lo recomendado; también funciona `dev` y `prd` en la misma cuenta y región (los nombres no colisionan) |
| Región | Una donde estén disponibles AWS Glue 5.0, Lambda (Python 3.12), EventBridge Scheduler y Athena. Verifíquelo antes |
| Herramientas | Python ≥ 3.10, `pip`, `zip`, AWS CLI v2 (para `aws sts` y las comprobaciones), acceso a internet para `pip` |
| Permisos de quien ejecuta `bootstrap` | CloudFormation; IAM (crear roles con nombre); Lambda; Glue; Athena; EventBridge (Scheduler y reglas); SNS; S3 (crear y configurar buckets). Es un rol de plataforma/administrador |
| Permisos de los data engineers | Los de [04 §5](04-cli-config.md): leer/escribir `cg3/config/*` en `artifacts`, leer el estado en `logs-qa`, consultar Athena en el workgroup del proyecto e invocar el Planner |

## 3. Credenciales: perfil `default`

cg3 usa la cadena estándar de credenciales de AWS: si no indica nada, toma el perfil **`default`** de `~/.aws/config` y `~/.aws/credentials`. Debe tener una región (en el perfil o con `region` en `cg3.toml`).

```ini
# ~/.aws/config  (ejemplo con IAM Identity Center / SSO)
[default]
sso_session = mi-sso
sso_account_id = 111111111111
sso_role_name = PlatformAdmin
region = us-east-1

[sso-session mi-sso]
sso_start_url = https://mi-portal.awsapps.com/start
sso_region = us-east-1
sso_registration_scopes = sso:account:access
```

```bash
aws sso login                      # si usa SSO
aws sts get-caller-identity        # confirme cuenta y rol ANTES de desplegar
```

- Para otro perfil: `--profile nombre` o `profile = "nombre"` en `cg3.toml`. Si la variable `AWS_PROFILE` está definida, tiene prioridad sobre `default` (comportamiento de AWS).
- cg3 **no guarda ni pide credenciales**; las claves nunca van en `cg3.toml` ni en las configs.

## 4. Qué hace el bootstrap

Los pasos para instalar —el CLI, `cg3.toml` (`project`, `region`, `alert_email`; también `--settings`, `CG3_CONFIG`, `--project` o `CG3_PROJECT`), los artefactos y `cg3 bootstrap --env dev --yes`— están en la [guía del administrador (15 §3–§6)](15-guia-administrador.md); con interfaz gráfica, en el [asistente (10)](10-asistente-instalacion.md). La primera ingesta está en la [guía del data engineer (16 §2–§3)](16-guia-data-engineer.md). Aquí queda lo que esas guías no repiten.

En orden:

```mermaid
flowchart TD
    A[Crear el bucket artifacts<br/>versioning, cifrado, sin acceso público] --> B[Subir planner.zip, cg3job.zip,<br/>cg3_ingest.py, plantilla y sizing.yaml]
    B --> C[Crear o actualizar el stack<br/>cg3-project-env]
    C --> D[Actualizar el código de la Lambda<br/>si el stack ya existía]
    D --> E[Crear las 4 tablas Athena de métricas]
```

El stack crea: los buckets `input`, `landing` y `logs-qa` **solo si no existen** (los existentes se respetan y no los gestiona CloudFormation), la Lambda del Planner con concurrencia reservada 1, el ciclo de EventBridge (cada 15 min por defecto), los roles con permisos mínimos, el topic SNS y la regla que avisa si un job de Glue falla, las bases de Glue y el workgroup de Athena.

Comprobaciones rápidas:

```bash
aws cloudformation describe-stacks --stack-name cg3-acme-lake-dev --query 'Stacks[0].StackStatus'
aws lambda invoke --function-name cg3-planner-acme-lake-dev --payload '{"source":"cg3.cycle"}' \
    --cli-binary-format raw-in-base64-out out.json && cat out.json      # sin ingestas: runs vacío
```

Si configuró `alert_email`, confirme la suscripción SNS desde el correo recibido.

## 5. Producción y otros ambientes

El ambiente es solo un valor (`--env prd`): los buckets, el stack y los recursos son independientes de `dev`.

```bash
cg3 bootstrap --env prd --profile produccion --alert-email alertas@acme.example --yes
cg3 deploy ingestas/mi_tabla.yaml --env prd --profile produccion --yes
```

- **Misma cuenta:** funciona; use el mismo `cg3.toml`. Los jobs de Glue incluyen proyecto y ambiente en su identidad, así que no se pisan.
- **Cuentas separadas (recomendado para `prd`):** un perfil por cuenta (`--profile`). Mantenga un `cg3.toml` común y pase el perfil por comando, o un `cg3.toml` por cuenta.
- **Ambiente-específico:** `[envs.prd.buckets]` en `cg3.toml` permite cambiar el nombre de un bucket solo en `prd`.
- Promueva una ingesta de `dev` a `prd` desplegando el **mismo YAML** con `--env prd`; las configs pueden usar `${env}` y `${project}`.

## 6. Varios proyectos o iniciativas

Use un `project` distinto por iniciativa (otro `cg3.toml`, o `--project`). Cada proyecto tiene sus propios buckets, stack, Lambda, roles, topic y bases de datos.

```bash
cg3 bootstrap --project ventas-lake --env dev --yes
cg3 bootstrap --project riesgo-lake --env dev --yes
```

Se comparten entre proyectos de una misma cuenta y región: las **cuotas de AWS Glue** (ejecuciones concurrentes, DPU, nº de jobs), por lo que conviene revisarlas ([08](08-plan-prueba-humo.md) §2). Para la facturación por centro de costo use los tags de cada ingesta y actívelos como *cost allocation tags* en Billing.

## 7. Usar buckets que ya existen

Si ya tiene un bucket de entrada (o de landing, etc.), indíquelo en `cg3.toml` en lugar de usar el nombre derivado:

```toml
[buckets]
input = "bucket-donde-ya-llegan-mis-archivos"
```

`cg3 bootstrap` no crea ni modifica un bucket que ya existe. Dos consideraciones:
- Debe otorgar a los roles de cg3 acceso a ese bucket (el stack concede permisos sobre los nombres que usted configura, pero no cambia políticas de bucket ni claves KMS de terceros).
- Para la regla opcional de marcadores (`--marker-rule`), el bucket de entrada necesita notificaciones a EventBridge. **Fusione** esa opción con la configuración de notificaciones existente: `put-bucket-notification-configuration` reemplaza la actual.

## 8. Actualizar a una versión nueva

```bash
git pull
(cd planner && ./build.sh) && (cd job && ./build.sh)
cg3 bootstrap --env dev --yes      # actualiza la plantilla y el código del Planner; no pisa sizing.yaml
```

Los jobs de Glue ya creados leen el script y `cg3job.zip` de `artifacts`, así que toman la versión nueva en la siguiente ejecución.

## 9. Costos y desinstalación

> `cg3 wizard` también desinstala (stack y jobs de Glue) y le lista los buckets para borrarlos a mano; ver [10](10-asistente-instalacion.md) §3.

- **Qué genera costo:** ejecuciones de Glue (el principal), la Lambda del Planner cada ciclo, consultas de Athena, almacenamiento S3 y CloudWatch Logs. Las tablas `runs`/`run_tables` estiman DPU-segundos por ingesta.
- **Desinstalar un ambiente:** `aws cloudformation delete-stack --stack-name cg3-<project>-<env>`; los buckets tienen `DeletionPolicy: Retain` (vacíelos y bórrelos a mano; `artifacts` está versionado: elimine también las versiones); borre los jobs `cg3_ingest_*` que creó el Planner (no pertenecen al stack) y el bucket `artifacts`. Detalle en [08](08-plan-prueba-humo.md) §11.

## 10. Seguridad básica

- Todos los buckets creados tienen cifrado SSE-S3 y bloqueo de acceso público. `input`, `landing` y `rejected/` contienen datos **sin anonimizar**: restrinja su acceso a los roles de cg3 y al proceso de anonimización.
- Los registros rechazados expiran a los 30 días por defecto (`RejectedRetentionDays`).
- Use un rol de plataforma para `bootstrap` y roles más acotados (solo `deploy`, `status`, `run`) para los data engineers. El código que ejecutan Glue y la Lambda (`cg3/code/*` en `artifacts`) está protegido por una política de bucket: solo lo escriben quien ejecutó `bootstrap`, los `artifacts_admins` de `cg3.toml` y la cuenta raíz. Si otro rol de plataforma necesita actualizarlo, agréguelo a `artifacts_admins` (desde un rol ya autorizado).
- Una config de ingesta no puede elegir buckets ni salir de su `target.prefix`; el Planner rechaza las que lo intenten ([02 §7b](02-modelo-config-s3.md)).
- No suba a ningún repositorio su `cg3.toml` con datos sensibles ni credenciales (el `.gitignore` lo excluye por defecto).

## 11. Problemas frecuentes

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `falta el proyecto` | No hay `project` en `cg3.toml`, `--project` ni `CG3_PROJECT` | Cree `cg3.toml` ([15 §3](15-guia-administrador.md)) |
| `BucketAlreadyExists` / `already exists` en un bucket de otro dueño | El nombre ya lo usa otra cuenta (los nombres son globales) | Elija otro `project` |
| `AccessDenied` en `bootstrap` | El rol no tiene permisos de plataforma | Use un rol con los permisos de §2; revise el evento fallido en CloudFormation |
| `faltan artefactos` | No ejecutó `build.sh` | [15 §4](15-guia-administrador.md) |
| El Planner no encuentra datos | Falta `_SUCCESS`, no calza el `layout`/`include_glob`, o la tabla está fuera de su ventana | `cg3 estimate <tabla>` muestra por qué se omitió cada partición |
| Región distinta en el perfil y en `cg3.toml` | Se usa `--region` > `cg3.toml` > perfil | Unifique la región; los recursos deben estar donde despliega |
| No llegan alertas | Suscripción SNS sin confirmar | Confirme el correo o suscriba otro destino al topic |

Más casos (cuotas de Glue, locks, reintentos) en [08](08-plan-prueba-humo.md) §10 y [06](06-planner.md).

## 12. Anonimización (opcional)

Es un módulo aparte, con stack (`cg3-anon-<project>-<env>`), config y roles propios. Instalación: [15 §7](15-guia-administrador.md); reglas por tabla: [16 §6](16-guia-data-engineer.md); diseño: [13](13-anonimizacion.md); lo verificado en AWS real: [14](14-plan-humo-anonimizacion.md). Las cuentas de prueba deben usar **datos sintéticos**.
