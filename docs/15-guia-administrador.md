# 15 — Guía del administrador de la nube (se hace una sola vez)

Para quien **instala** cg3 en una cuenta AWS para un proyecto: crea la infraestructura, entrega el acceso a los data engineers y se encarga de lo que cambia poco (versiones, llaves, desinstalación). **No** configura ingestas: eso lo hacen los data engineers con la [guía 16](16-guia-data-engineer.md).

| | |
|---|---|
| **Quién** | Administrador de la plataforma o de la nube, con permisos amplios (rol de plataforma) |
| **Cuándo** | Una vez por **proyecto y ambiente** (`dev`, `prd`…). Después, solo mantenimiento |
| **Cuánto** | Entre 1 y 2 horas la primera vez (la mayor parte es esperar a CloudFormation) |
| **Qué queda** | Un stack por proyecto y ambiente (buckets, Planner, roles, alertas, tablas de métricas), opcionalmente el módulo de anonimización, y a los data engineers con acceso para trabajar solos |

> **Qué está verificado:** la instalación (`bootstrap`), la primera ingesta, los fallos con alertas, una carga de 360 particiones, la operación y la desinstalación se ejecutaron en una cuenta de prueba ([11](11-evidencia-pruebas-aws.md)); la anonimización también ([14](14-plan-humo-anonimizacion.md)). **No** se ha verificado: el asistente gráfico (ventana) en un escritorio real, los permisos de los data engineers (la política de ejemplo no se probó con un rol real, el humo corrió con la cuenta raíz), varios proyectos o ambientes en la misma cuenta en uso real, y producción. Pruébelo primero en `dev`.

## 0. El recorrido

```mermaid
flowchart TD
    D[0. Decidir<br/>proyecto, ambientes, cuentas] --> P[1. Preparar el equipo<br/>repo, credenciales, cg3.toml]
    P --> B[2. Construir artefactos]
    B --> I[3. Instalar la ingesta<br/>asistente o cg3 bootstrap]
    I --> V[4. Verificar]
    V --> A{¿Anonimización?}
    A -->|sí| AN[5. Instalar anonimización<br/>y crear la llave v1]
    A -->|no| IAM
    AN --> IAM[6. Permisos de los data engineers]
    IAM --> E[7. Entregar el paquete a los data engineers]
    E --> PRD[8. Repetir en prd]
    PRD --> M[Mantenimiento<br/>versiones, llaves, desinstalar]
```

| Paso | Se hace | Frecuencia |
|---|---|---|
| 0–4 | Decidir, preparar, construir, instalar y verificar la ingesta | **Una vez** por proyecto y ambiente |
| 5 | Instalar la anonimización y crear la llave v1 | Una vez, solo si se usará |
| 6–7 | Dar permisos y entregar el paquete a los data engineers | Una vez; se repite al sumar personas |
| 8 | Repetir 1–7 con `--env prd` (idealmente otra cuenta) | Una vez por ambiente |
| Mantenimiento | Actualizar la versión, rotar llaves, revisar alertas y cuotas, desinstalar | Cuando haga falta |

## 1. Decisiones previas (antes de tocar AWS)

Anótelas: algunas no se pueden cambiar después sin reinstalar.

| Decisión | Qué elegir | Notas |
|---|---|---|
| **`project`** | Un prefijo único de 3 a 24 caracteres (minúsculas, dígitos y guiones) | Es el prefijo de **todos** los recursos. Los nombres de bucket son únicos en todo AWS: use algo propio (`organizacion-iniciativa`). **No se cambia después** |
| **Ambientes** | `dev` y `prd` (1 a 8 caracteres: minúsculas y dígitos) | Cada uno es un stack independiente |
| **Cuentas** | Una cuenta por ambiente (recomendado) o la misma cuenta | En la misma cuenta los nombres no colisionan, pero se comparten las cuotas de Glue |
| **Región** | Una donde existan Glue 5.0, Lambda (Python 3.12), EventBridge Scheduler y Athena | Verifíquelo; todos los ambientes de un proyecto conviene que usen la misma |
| **Correo de alertas** | Una lista o buzón del equipo, no una persona | Recibirá un correo de confirmación de SNS |
| **¿Buckets que ya existen?** | Por ejemplo, un bucket de entrada donde ya llegan archivos | Se indican en `cg3.toml` (§3); cg3 no los crea ni los modifica |
| **¿Anonimización?** | Sí/no, y desde qué capa: `landing` (directo de la ingesta) o `staging` (curada por otro proceso) | Ver [13](13-anonimizacion.md) |
| **Administradores** | Qué roles pueden instalar y actualizar el código | Van en `artifacts_admins` de `cg3.toml` (§3) |
| **Etiquetas de costos** | Los valores permitidos de `centro_costo`, `unidad`, `tipo`… | Los data engineers los pondrán en cada ingesta; actívelas como *cost allocation tags* en Billing |

## 2. Preparar el equipo

Necesita: Python ≥ 3.10, `pip`, `zip`, AWS CLI v2 y acceso a internet (para que `pip` descargue dependencias).

```bash
git clone https://github.com/edronald7/aws-data-ingestion-anon-framework-cg3.git && cd aws-data-ingestion-anon-framework-cg3
python3 -m venv .venv && . .venv/bin/activate
pip install -e 'cli[aws]'
cg3 --version
```

> Instale **en modo editable desde el repositorio** (`-e`): `cg3 bootstrap` busca la plantilla (`infra/`) y los artefactos (`planner/dist`, `job/dist`, `anon/dist`) relativos a él.

Credenciales: cg3 usa la cadena estándar de AWS (perfil `default` de `~/.aws`, o `--profile`). **Compruebe siempre la cuenta antes de instalar:**

```bash
aws sso login                      # si usa IAM Identity Center
aws sts get-caller-identity        # confirme cuenta y rol: debe ser la de ESTE ambiente
```

No instale con la cuenta raíz: use un rol de plataforma. cg3 no guarda credenciales.

## 3. Configurar el proyecto (`cg3.toml`)

```bash
cp cg3.toml.example cg3.toml
```

```toml
project = "acme-lake"
region = "us-east-1"
alert_email = "datos@acme.example"
cycle_minutes = 15

# Quién puede escribir el CÓDIGO que ejecutan Glue y la Lambda (cg3/code/* en artifacts).
# Por defecto: quien ejecuta bootstrap y la cuenta raíz. Si varios roles instalan, enumérelos:
artifacts_admins = ["arn:aws:iam::111111111111:role/PlatformAdmin"]

# Bucket que ya existe en lugar del nombre derivado (opcional):
# [buckets]
# input = "bucket-donde-ya-llegan-mis-archivos"
```

- `cg3` busca `cg3.toml` en el directorio actual y sus padres. Alternativas: `--settings ruta`, `CG3_CONFIG`, o `--project`/`CG3_PROJECT`.
- El archivo está en `.gitignore`: **no lo suba** a un repositorio.
- Compruebe los nombres que se usarán, sin tocar AWS:

```bash
cg3 plan examples/ventas_diarias.yaml --env dev --project acme-lake    # lista los buckets y las bases de Athena que usaría
```

## 4. Construir los artefactos

```bash
(cd planner && ./build.sh)     # planner/dist/planner.zip (Lambda, Linux x86_64; descarga PyYAML con pip)
(cd job && ./build.sh)         # job/dist/cg3job.zip y cg3_ingest.py (script de Glue)
```

Si instalará la anonimización, `cg3 anon bootstrap --yes` construye sus artefactos solo (descarga PyYAML con `pip`).

## 5. Instalar la ingesta (`dev`)

### Opción A — Con el asistente gráfico

```bash
cg3 wizard
```

![Wizard: Instalacion o desinstalacion ](img/cg3-wizard-install.png)

Cinco pasos: *Conexión* (perfil y región), *Proyecto* (nombre, ambiente, correo, componentes), *Revisión* (qué se creará y los permisos que faltan), *Instalación* y *Listo* (checks y siguientes pasos). Detalle en [10](10-asistente-instalacion.md). Requiere Tkinter (en Linux, el paquete `python3-tk`).

### Opción B — Con el CLI

```bash
cg3 bootstrap --env dev                 # simulación: muestra los pasos, no toca AWS
cg3 bootstrap --env dev --yes           # ejecuta (CloudFormation tarda varios minutos)
```

Opciones útiles: `--alert-email`, `--cycle-minutes` (por defecto 15), `--marker-rule` (regla EventBridge para marcadores `_SUCCESS`; el bucket de entrada necesita notificaciones a EventBridge), `--profile`, `--region`.

Qué hace, en orden: crea el bucket `artifacts` (versionado, cifrado, sin acceso público) → sube `planner.zip`, `cg3job.zip`, `cg3_ingest.py`, la plantilla y `sizing.yaml` → crea o actualiza el stack `cg3-<project>-<env>` → actualiza el código de la Lambda si el stack ya existía → crea las 4 tablas Athena de métricas.

El stack crea (los buckets solo si no existen): `input`, `landing` y `logs-qa`; la Lambda del Planner con concurrencia reservada 1 y su ciclo; roles de mínimo privilegio; el tópico SNS y la regla que avisa si falla un job de Glue; las bases de Glue y el workgroup de Athena.

## 6. Verificar la instalación

```bash
aws cloudformation describe-stacks --stack-name cg3-acme-lake-dev --query 'Stacks[0].StackStatus'   # CREATE_COMPLETE
aws lambda invoke --function-name cg3-planner-acme-lake-dev --payload '{"source":"cg3.cycle"}' \
    --cli-binary-format raw-in-base64-out out.json && cat out.json      # sin ingestas: "runs" vacío
```

Prueba de punta a punta (con la muestra sintética del repositorio; también la harán los data engineers):

```bash
cg3 deploy examples/ventas_diarias.yaml --env dev --yes
aws s3 cp examples/ventas_diarias_20250601.csv.gz s3://acme-lake-input-dev/ventas_diarias/20250601/
printf '' | aws s3 cp - s3://acme-lake-input-dev/ventas_diarias/20250601/_SUCCESS
cg3 run ventas_diarias --env dev
cg3 status ventas_diarias --env dev --runs 1
```

Debe aparecer `s3://acme-lake-landing-dev/ventas_diarias/periodo=2025-06-01/` con un `_CG3_SUCCESS`. Para una verificación completa use el [plan de humo](08-plan-prueba-humo.md). **Borre esa ingesta de prueba** si no la quiere en el ambiente (`aws s3 rm` de la config y de los datos).

Si configuró `alert_email`: **confirme la suscripción SNS** desde el correo que recibirá.

Lista de aceptación del paso 6:
- [ ] El stack está en `CREATE_COMPLETE`.
- [ ] La ejecución de prueba termina y deja datos en `landing`.
- [ ] La suscripción de alertas está confirmada.
- [ ] Los prefijos `cg3/code/*` y `cg3/infra/*` solo los puede escribir un administrador (compruébelo con un rol que no lo sea).

## 7. Instalar la anonimización (opcional)

Módulo independiente: stack propio `cg3-anon-<project>-<env>`, config y roles propios. Detalle de diseño en [13](13-anonimizacion.md).

**Catálogo de plantillas de normalización.** El administrador o arquitecto de datos es quien mantiene `schema/anon.schema.json` → `x-normalizer-templates` (DNI, RUC, RUT, teléfonos…): decide qué plantillas ofrece, las **versiona** (una versión publicada no se modifica) y puede **recortarlas** a los países que use. El método para crear una plantilla, los ejemplos, las reglas de versionado y la lista de verificación están en [17](17-normalizacion-y-plantillas.md) (secciones 8 a 10 y 15.2). Una plantilla nueva no afecta a nadie hasta que un data engineer la elige en su config.

**Con el asistente:** marque *Anonimización* en el paso *Proyecto* y elija las capas (`landing`, `staging`) y si crea la llave v1. Se instala primero la ingesta y después la anonimización.

**Con el CLI:**

```bash
cg3 anon bootstrap --env dev --layers staging              # simulación
cg3 anon bootstrap --env dev --layers staging --yes        # o landing, o landing,staging
cg3 anon keys init --env dev --yes                         # versión 1 de la llave; nadie la ve
cg3 anon keys status --env dev                             # lectura_restringida: sí; los valores NUNCA se muestran
```

- `--layers landing` exige que el bucket de landing ya exista (instale primero la ingesta, o apunte `[buckets] landing` a uno existente).
- `--reconcile-minutes N` fija cada cuánto revisa el trigger las capas de origen (30 por defecto; es la garantía: los eventos solo aceleran).
- Cree las llaves **una persona distinta** de quien define las reglas (ver §8). Rotar: `cg3 anon keys rotate --env dev --yes`, y cada anonimización sube su `key_version` cuando se decida reprocesar.

Límites conocidos ([14](14-plan-humo-anonimizacion.md)): la política del secreto y de su CMK impide que cualquier usuario o rol lea la llave salvo el rol del job, pero **no alcanza a la cuenta raíz**: protéjala con MFA, no opere con ella y revise CloudTrail.

## 8. Permisos de los data engineers

Los data engineers **no necesitan** permisos de instalación. Cree un rol (o un permission set) por persona o por equipo y por ambiente. La política de ejemplo y su explicación están en [04 §5](04-cli-config.md); en resumen:

| Pueden | No pueden |
|---|---|
| Leer y escribir `cg3/config/*` en `artifacts` (con versiones, para `history` y `rollback`) | Escribir `cg3/code/*` ni `cg3/infra/*` (el stack lo deniega a todos salvo a los administradores) |
| Leer `cg3/state/*` y `cg3/locks/*` en `logs-qa` | Instalar, actualizar ni desinstalar (`bootstrap`, `wizard`) |
| Consultar Athena en el workgroup del proyecto | Leer `landing`, `input` ni `analytics` salvo muestras autorizadas |
| Invocar la Lambda del Planner (`run`, `estimate`) | Editar `sizing.yaml` si usted lo restringe a la plataforma |

Para la **anonimización** hay dos personas distintas:
- **Quien define reglas** (data engineer): configs en `cg3/config/anonimizaciones/*`, estado en `cg3/anon/*`, invocar `cg3-anon-trigger-<project>-<env>`, y Athena de la anonimización.
- **Quien custodia las llaves** (administrador): crear versiones en Secrets Manager (`keys init|rotate`). Nadie necesita `GetSecretValue`: solo lo tiene el rol del job.

> **Pendiente de validar:** estas políticas no se han probado con un rol real (el humo se hizo con la cuenta raíz). Pruébelas con un usuario de prueba antes de confiar en ellas: debe poder hacer `cg3 deploy`/`run`/`status` y **no** `cg3 bootstrap`.

## 9. Entregar a los data engineers

Entregue este **paquete** (un correo o una página interna basta):

| Qué | Ejemplo |
|---|---|
| Proyecto, ambiente(s), región y cuenta | `acme-lake`, `dev`, `us-east-1`, cuenta de `dev` |
| Cómo iniciar sesión | Perfil SSO o rol a asumir, y el comando de inicio |
| Un `cg3.toml` listo | `project`, `region` (sin `alert_email` ni `artifacts_admins`) |
| Cómo instalar cg3 | La sección 1 de la [guía 16](16-guia-data-engineer.md) |
| Dónde dejar los datos de entrada | `s3://acme-lake-input-dev/<tabla>/…` y la regla: **primero los archivos, `_SUCCESS` al final** (ver quién produce los datos) |
| Valores de los tags | Catálogo de `centro_costo`, `unidad`, `tipo`, `proyecto_global`, `proyecto` |
| Dónde llegan las alertas y quién las atiende | Buzón del equipo |
| Si hay anonimización | Capas habilitadas y nombre de los datasets |
| A quién escribir | Contacto de la plataforma |

Recomiende que cada equipo guarde sus YAML en **su propio repositorio git** (carpeta `ingestas/` y, si aplica, `anonimizaciones/`), con revisión de cambios: así el YAML es la fuente de verdad y cualquier versión desplegada se puede reconstruir ([04 §3](04-cli-config.md)).

## 10. Producción (`prd`)

El ambiente es solo un valor (`--env prd`): los buckets, el stack y los recursos son independientes de `dev`.

```bash
cg3 bootstrap --env prd --profile produccion --alert-email alertas@acme.example --yes
cg3 anon bootstrap --env prd --profile produccion --layers staging --yes     # si usa anonimización
cg3 anon keys init --env prd --profile produccion --yes
```

- **Cuentas separadas (recomendado):** un perfil por cuenta. Un `cg3.toml` común con el perfil por comando, o uno por cuenta.
- **Misma cuenta:** funciona; comparten las cuotas de Glue.
- Decida **quién despliega en `prd`**: lo más seguro es que los data engineers no tengan permisos de escritura en `prd` y que un pipeline (con su propio rol) ejecute `cg3 deploy --env prd --yes` cuando se apruebe el cambio. Si los data engineers despliegan a mano, asegúrese de que haya revisión previa.
- Un `[envs.prd.buckets]` en `cg3.toml` permite cambiar el nombre de un bucket solo en `prd`.

## 11. Mantenimiento

| Tarea | Cuándo | Cómo |
|---|---|---|
| **Actualizar a una versión nueva** | Al publicar una versión | `git pull`, reconstruir (`planner/build.sh`, `job/build.sh`) y `cg3 bootstrap --env <env> --yes` (y `cg3 anon bootstrap --yes`). Actualiza la plantilla y el código; **no pisa `sizing.yaml`**. Los jobs ya creados toman el script nuevo en su siguiente ejecución |
| **Rotar la llave de anonimización** | Según su política | `cg3 anon keys rotate --env <env> --yes`; cada anonimización sube `privacy.key_version` y se reprocesa. Las versiones anteriores se conservan |
| **Revisar alertas y cuotas** | Continuo | Alertas SNS de fallos; cuotas de Glue (ejecuciones concurrentes, DPU); costos por tag |
| **Revisar locks huérfanos** | Si `cg3 status` los marca | [06 §3](06-planner.md) |
| **Sumar personas** | Al incorporar | Su rol (§8) y el paquete de entrega (§9) |
| **Desinstalar un ambiente** | Al retirar un proyecto | Con el asistente, o `aws cloudformation delete-stack --stack-name cg3-<project>-<env>`; ver más abajo |

### Desinstalar

El asistente (`cg3 wizard`, modo desinstalar) elimina el stack y los jobs de Glue, y **nunca** borra buckets, secretos ni CMK: los lista como pendientes. A mano:
1. Elimine el stack `cg3-<project>-<env>` (y `cg3-anon-<project>-<env>`, primero).
2. Borre los jobs de Glue `cg3_ingest_*` y `cg3_anon_*` (no pertenecen al stack).
3. Programe el borrado de los secretos `…/anon-master/<n>` (plazo de recuperación de 7 días; sin ellos no se podrán reproducir los datos ya publicados) y de las CMK.
4. Vacíe y borre los buckets, **incluidas todas las versiones** (`artifacts` está versionado). Solo después de confirmar que ya no se necesitan los datos.

## 12. Problemas frecuentes (administrador)

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `falta el proyecto` | No hay `project` en `cg3.toml`, `--project` ni `CG3_PROJECT` | Cree `cg3.toml` (§3) |
| `BucketAlreadyExists` | El nombre lo usa otra cuenta (son globales) | Elija otro `project` (no se puede cambiar después de instalar) |
| `AccessDenied` en `bootstrap` | El rol no es de plataforma | Use un rol con los permisos de [09 §2](09-setup-aws.md); revise el evento fallido en CloudFormation |
| `no puede escribir cg3/code/*` | Su rol no está en `artifacts_admins` | Agregue su rol a `cg3.toml` desde un rol ya autorizado |
| `faltan artefactos` | No ejecutó `build.sh` | §4 |
| `la región`… distinta | La región del perfil y la de `cg3.toml` difieren | Orden de prioridad: `--region` > `cg3.toml` > perfil; unifíquelas |
| No llegan alertas | Suscripción SNS sin confirmar | Confirme el correo o suscriba otro destino al tópico |
| `--layers landing` falla: «no existe el bucket de landing» | Aún no instaló la ingesta | Instale la ingesta primero (§5) o use `--layers staging` |
| Nombre de secreto «en borrado» | Se desinstaló hace menos de 7 días | Use otro `project` o restaure el secreto; un nombre en borrado no se reutiliza |

Más casos (cuotas de Glue, locks, reintentos) en [08 §10](08-plan-prueba-humo.md) y [06](06-planner.md). Referencias: [01](01-arquitectura.md) (arquitectura), [09](09-setup-aws.md) (detalle del setup), [10](10-asistente-instalacion.md) (asistente), [13](13-anonimizacion.md) (anonimización).
