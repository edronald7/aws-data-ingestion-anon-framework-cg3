# Framework de Ingesta y Anonimización en AWS - CG3

![AWS](https://img.shields.io/badge/AWS-serverless-232F3E)
![AWS Glue](https://img.shields.io/badge/AWS%20Glue-5.0-8C4FFF)
![Apache Spark](https://img.shields.io/badge/Apache%20Spark-3.5-E25A1C?logo=apachespark&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![AWS Lambda](https://img.shields.io/badge/AWS%20Lambda-Python%203.12-FF9900)
![Amazon S3](https://img.shields.io/badge/Amazon%20S3-lakehouse-569A31)
![Amazon Athena](https://img.shields.io/badge/Amazon%20Athena-m%C3%A9tricas-8C4FFF)
![CloudFormation](https://img.shields.io/badge/CloudFormation-IaC-E7157B)
![Parquet](https://img.shields.io/badge/Apache%20Parquet-salida-50ABF1)
![YAML](https://img.shields.io/badge/YAML-configuraci%C3%B3n-CB171E?logo=yaml&logoColor=white)
![HMAC-SHA256](https://img.shields.io/badge/HMAC--SHA256-seudonimizaci%C3%B3n-15803D)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-1F4E79)](LICENSE)

Ingesta genérica de archivos a un lakehouse en AWS, **configurable por YAML y sin servidores que administrar**, más un **módulo independiente de anonimización** (seudonimización con llaves versionadas) que entrega datos útiles para analizar sin exponer a las personas.

![CG3: visión general](docs/assets/diagramas/generated_images/CG3-vista-general.png)

> **Estado.** El código y las pruebas (Spark local, moto, `cfn-lint`) están completos. En **AWS real, con datos sintéticos**, se verificaron el bootstrap, el caso feliz, los escenarios de fallo con alertas, una carga de 360 particiones, la operación (locks, reintentos, marcadores, rollback, UI) y la anonimización en sus dos caminos, incluida la rotación de llaves. **Aún no** se verificó una carga mayor ni se manejó la ventana del asistente gráfico; la cuenta raíz no queda cubierta por la política del secreto de llave y las denegaciones de los roles de servicio se probaron por simulación de IAM. Pruébelo primero en una cuenta de desarrollo. Detalle: [riesgos abiertos](docs/07-revision-final.md), [evidencia de la ingesta](docs/11-evidencia-pruebas-aws.md) y [de la anonimización](docs/14-plan-humo-anonimizacion.md).

---

## 1. Qué resuelve (Necesidad)

| Dolor | Cómo lo resuelve cg3 |
|---|---|
| Un desarrollo a medida por cada fuente nueva | Una ingesta es **un YAML** que se valida antes de tocar la nube y se despliega con un comando |
| No se sabe a quién cargar el costo | Seis **tags obligatorios** (`centro_costo`, `owner`, `unidad`, `tipo`, `proyecto_global`, `proyecto`): un job por conjunto de tags, facturación exacta aun con ejecuciones en paralelo |
| Los problemas de calidad se descubren tarde | **Métricas por columna** en cada corrida, ocho tipos de reglas, tablas en Athena y alertas SNS |
| Datos personales en claro | Un módulo de **anonimización** aparte: el mismo dato da siempre el mismo token (se pueden cruzar tablas) y no se revierte sin la llave |
| Infraestructura que mantener | Solo servicios gestionados; **configuración y estado en S3**, sin colas ni bases de datos |

Es **seudonimización, no anonimato absoluto**: qué tratamiento legal corresponde lo decide su área legal ([docs/13 §1](docs/13-anonimizacion.md)).

Medido en AWS real con datos sintéticos: 360 particiones en unos 8 minutos, sin filas rechazadas ([docs/11](docs/11-evidencia-pruebas-aws.md)).

## 2. Cómo funciona (Arquitectura)

Los productores suben archivos a `input`. Un **Planner** (Lambda, cada 15 minutos) descubre las particiones nuevas, las agrupa por tags y lanza **jobs de AWS Glue** (`cg3_ingest_<hash8>`) que escriben Parquet en `landing` y dejan estado, métricas y rechazos en `logs-qa`. La **anonimización** lee `landing` (camino 1) o una capa `staging` curada por otro equipo (camino 2) y publica solo en `analytics`.

![Componentes de cg3 en AWS](docs/assets/diagramas/generated_images/CG3-componentes.png)

| Bucket | Contiene | Escribe → lee |
|---|---|---|
| `artifacts` | Código desplegado y config YAML versionada | CLI → Planner y jobs |
| `input` | Archivos de origen por partición | Productores → Planner y jobs |
| `landing` | Parquet con datos originales | Job de ingesta → anonimización |
| `staging` (opcional) | Datos curados externamente | Curación externa → anonimización |
| `analytics` | Datos seudonimizados | Job de anonimización → usuarios |
| `logs-qa` | Estado, locks, rechazos, métricas, resultados de Athena | Planner y jobs → Planner, CLI y Athena |

Principios: **un solo camino de cómputo** (Glue, con workers según el volumen), **carpetas completas** (reingesta idempotente), **estado en S3** (manifiestos y locks con `If-None-Match`), **dos stacks independientes** (ingesta y anonimización, con roles y llaves propios), **nombres propios** por proyecto y ambiente, varios proyectos por cuenta.

Profundice en: [docs/01 arquitectura y decisiones](docs/01-arquitectura.md) · [docs/02 layout de buckets y config](docs/02-modelo-config-s3.md) · [docs/05 job de Glue](docs/05-job-glue.md) · [docs/06 Planner](docs/06-planner.md) · [docs/03 métricas y calidad](docs/03-metricas-calidad.md).

## 3. Anonimización

Cada columna personal se **conserva, descarta, oculta o se convierte en token** (HMAC-SHA256 con una subllave derivada por dominio, en Spark nativo: sin UDF, pandas ni pyarrow). Las llaves son un secreto por versión, cifrado con KMS, que **solo lee el rol del job**; rotar una versión no cambia ningún token hasta que usted lo decida. La publicación es *Write-Audit-Publish*: se escribe aparte, se audita (tokens bien formados, nulos que siguen nulos, escaneo de fugas) y solo entonces se publica.

| Qué es un dato personal | De la llave al token | Publicación auditada |
|---|---|---|
| ![](docs/assets/diagramas/generated_images/CG3-dato-personal.png) | ![](docs/assets/diagramas/generated_images/CG3-llave-token.png) | ![](docs/assets/diagramas/generated_images/CG3-publica-particion-anon.png) |

Los valores se **normalizan** antes de calcular el token, para que «12.345.678-5» y «123456785» coincidan: normalizadores simples, listas de pasos y 19 plantillas versionadas (DNI, RUC, RUT, teléfonos…).

| Ciclo de vida | Normalizar un documento | Plantillas versionadas |
|---|---|---|
| ![](docs/assets/diagramas/generated_images/CG3-ciclo-vida-anon.png) | ![](docs/assets/diagramas/generated_images/CG3-normalizar-dni-ejemplo.png) | ![](docs/assets/diagramas/generated_images/CG3-plantillas-normalizacion.png) |

Profundice en: [docs/13 diseño, llaves y permisos](docs/13-anonimizacion.md) · [docs/17 normalizadores y plantillas](docs/17-normalizacion-y-plantillas.md) · [docs/14 prueba en AWS](docs/14-plan-humo-anonimizacion.md).

## 4. Tres formas de usarlo

| | Para qué | Documento |
|---|---|---|
| **CLI `cg3`** | Todo: `init`, `validate`, `plan`, `deploy`, `run`, `status`, `metrics`, `rollback`, `bootstrap` y el módulo `anon …` | [docs/04](docs/04-cli-config.md), [cli/](cli/README.md) |
| **Asistente gráfico** `cg3 wizard` | Crear `cg3.toml`, verificar permisos, instalar y desinstalar | [docs/10](docs/10-asistente-instalacion.md) |
| **UI web local** `cg3 ui` / `cg3 ui anon` | Crear y editar ingestas y reglas de anonimización desde el navegador, con vista previa y claves | [docs/12](docs/12-ui-web.md) |

<table>
<tr>
<td width="33%"><img src="docs/img/cg3-wizard-install.png" alt="Asistente de instalación, paso Proyecto"><br><sub>Asistente de instalación: componentes y recursos que se crearán.</sub></td>
<td width="33%"><img src="docs/img/cg3-ui-ingest-f2-w5.png" alt="UI web, paso Columnas"><br><sub>UI web de ingestas: columnas y tipos, con diez pasos guiados.</sub></td>
<td width="33%"><img src="docs/img/cg3-ui-anon-f2-w3.png" alt="UI de anonimización, vista previa"><br><sub>UI de anonimización: vista previa con una llave de demostración.</sub></td>
</tr>
<tr>
<td><img src="docs/img/cg3-ui-ingest-f1.png" alt="UI web, conexión con AWS"><br><sub>Conexión obligatoria: sesión activa y proyecto instalado.</sub></td>
<td><img src="docs/img/cg3-ui-ingest-f2-w10.png" alt="UI web, revisión y despliegue"><br><sub>Revisión: YAML generado, validar, plan, simular y desplegar.</sub></td>
<td><img src="docs/img/cg3-ui-anon-f4-w1.png" alt="UI de anonimización, claves"><br><sub>Claves: versiones y rotación; nunca muestra valores.</sub></td>
</tr>
</table>

## 5. Por dónde empezar (según su rol)

| Soy… | Empiezo por | Cuándo |
|---|---|---|
| **Administrador de la nube** | [docs/15 — Guía del administrador](docs/15-guia-administrador.md): instalar, llaves, permisos y entrega | **Una sola vez** por proyecto y ambiente; después, mantenimiento |
| **Data engineer** | [docs/16 — Guía del data engineer](docs/16-guia-data-engineer.md): crear, validar, desplegar, probar y operar una ingesta; reglas de anonimización | **Cada** ingesta nueva o cambio |

Atajo del administrador (el detalle está en la guía):

```bash
git clone https://github.com/edronald7/aws-data-ingestion-anon-framework-cg3.git && cd aws-data-ingestion-anon-framework-cg3
python3 -m venv .venv && . .venv/bin/activate && pip install -e 'cli[aws]'
cp cg3.toml.example cg3.toml          # defina su `project` (prefijo propio de los recursos)
(cd planner && ./build.sh) && (cd job && ./build.sh)
cg3 bootstrap --env dev --yes         # los comandos que escriben en AWS simulan por defecto
```

## 6. Mapa de la documentación

| Capa | Documento | Contenido |
|---|---|---|
| **Guías por rol** | [15 Administrador](docs/15-guia-administrador.md) · [16 Data engineer](docs/16-guia-data-engineer.md) · [17 Normalización y plantillas](docs/17-normalizacion-y-plantillas.md) | Paso a paso, comandos validados por pruebas |
| **Referencia de instalación** | [09 Setup en AWS](docs/09-setup-aws.md) · [10 Asistente gráfico](docs/10-asistente-instalacion.md) | Varios ambientes y proyectos, buckets existentes, actualizar, costos, desinstalar |
| **Referencia técnica** | [01 Arquitectura](docs/01-arquitectura.md) · [02 Config y S3](docs/02-modelo-config-s3.md) · [03 Métricas y calidad](docs/03-metricas-calidad.md) · [04 CLI](docs/04-cli-config.md) · [05 Job](docs/05-job-glue.md) · [06 Planner](docs/06-planner.md) · [12 UI web](docs/12-ui-web.md) · [13 Anonimización](docs/13-anonimizacion.md) | Contratos, garantías y límites |
| **Verificación y riesgos** | [07 Revisión final](docs/07-revision-final.md) · [08 Humo de la ingesta](docs/08-plan-prueba-humo.md) · [11 Evidencia en AWS](docs/11-evidencia-pruebas-aws.md) ([datos crudos](evidencia/aws-2026-11-13/README.md)) · [14 Humo de la anonimización](docs/14-plan-humo-anonimizacion.md) | Qué se probó, qué no, costos y defectos hallados |
| **Proyecto** | [CHANGELOG](CHANGELOG.md) · [CONTRIBUTING](CONTRIBUTING.md) · [SECURITY](SECURITY.md) · [CLAUDE.md](CLAUDE.md) | Historia, cómo contribuir, mapa del repo, contratos y agentes de Claude Code por módulo |

Código: [cli/](cli/README.md) · [job/](job/) · [planner/](planner/) · [anon/](anon/) · [infra/](infra/) · [smoke/](smoke/) · [schema/](schema/) y [examples/](examples/). Pruebas y convenciones: [CONTRIBUTING.md](CONTRIBUTING.md) y [CLAUDE.md](CLAUDE.md).

Licencia [MIT](LICENSE).
