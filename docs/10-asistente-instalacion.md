# 10 — Asistente de instalación y desinstalación (`cg3 wizard`)

Aplicación de escritorio (Python + Tkinter) que lleva de cero a una solución instalada en AWS —y la desinstala— sin escribir comandos. Es un **asistente de cinco pasos con *Anterior* y *Siguiente***: no se puede avanzar sin una conexión válida a AWS, cada paso valida lo que escribe mientras lo escribe y, al final, muestra con **checks verdes** qué componentes existen. Los buckets nunca se borran: se listan para que usted los elimine a mano.

Usa el mismo logo y los mismos colores que la UI web ([12](12-ui-web.md)); la ventana es solo en tema claro. Botones, campos, tarjeta, paneles, avisos y comandos tienen esquinas redondeadas con los mismos radios que la web (las dibuja `cli/cg3/wizard_theme.py`, sin archivos ni librerías); la barra de desplazamiento, la barra de progreso y la lista que abre un desplegable conservan la forma del sistema o de Tk.

> **Estado:** la lógica y la ventana están probadas con servicios simulados (fakes) y una ventana real de Tk (`cli/tests/test_wizard_gui.py`, incluida una prueba de que ningún paso necesita más alto del que tiene la ventana); los cinco pasos se revisaron visualmente en macOS con esos servicios simulados. Además, el flujo completo (instalar y desinstalar) se recorrió contra una cuenta AWS real manejando la ventana por código ([11 §14](11-evidencia-pruebas-aws.md)); **no** se probó con clics reales ni con un rol que no sea la cuenta raíz. Pruébelo primero en una cuenta de desarrollo ([08](08-plan-prueba-humo.md)).

```bash
pip install -e 'cli[aws]'
cg3 wizard
```

Requiere Tkinter (viene con Python en Windows y macOS; en Linux: `sudo apt install python3-tk`). Todo lo que hace el asistente también se puede hacer con el CLI ([09](09-setup-aws.md)).

## 1. Flujo

```mermaid
flowchart TD
    A[1. Conexión<br/>perfil de ~/.aws y región] --> B{Credenciales<br/>válidas?}
    B -->|no| E[Error en el mismo paso<br/>con el comando para resolverlo]
    E --> A
    B -->|sí| C[Permisos estimados<br/>y elección: instalar o desinstalar]
    C --> D[2. Proyecto<br/>validación mientras se escribe]
    D --> F[3. Revisión<br/>resumen y estado actual en AWS]
    F -->|instalar: confirma la cuenta| G[4. Instalación<br/>progreso y registro]
    F -->|desinstalar: escribe el proyecto| H[4. Desinstalación<br/>progreso y registro]
    G --> I[5. Listo<br/>checks y siguientes pasos]
    H --> J[5. Listo<br/>buckets para borrar a mano]
```

*Anterior* conserva lo escrito y la conexión. Si cambia el perfil o la región, la conexión se invalida y hay que verificarla de nuevo. Un error de AWS nunca abre un cuadro modal: se muestra en el propio paso, con un botón para reintentar.

## 2. Paso a paso

![Asistente de instalación: paso Proyecto](img/cg3-wizard-install.png)

**1. Conexión.** Elija el perfil de `~/.aws` (la lista sale de su configuración; también puede escribirlo) y la región, y pulse *Conectar y verificar*. Muestra la cuenta, el ARN y la región, y estima los permisos con `iam:SimulatePrincipalPolicy`. Si hay un error se explica y, cuando existe, se ofrece el comando para resolverlo con un botón *Copiar* (por ejemplo `aws sso login --profile <perfil>` si caducó la sesión SSO). Con la conexión válida aparece la elección **Instalar o actualizar** / **Desinstalar**, que decide los pasos 3 a 5.

| Permisos | Significa | Efecto |
|---|---|---|
| ✔ ok | Las acciones necesarias están permitidas (estimación) | Se puede avanzar |
| ✘ denied | Faltan acciones (se listan) | *Siguiente* queda bloqueado salvo que marque «Continuar aunque falten permisos» (la simulación no ve SCP ni límites de permisos y puede equivocarse) |
| ? unknown | No se pudo simular (falta `iam:SimulatePrincipalPolicy`) | Se puede avanzar; los permisos se comprobarán al ejecutar |

Acciones comprobadas (resumen): S3 (crear bucket, versioning, cifrado, bloqueo público, objetos, notificaciones), CloudFormation, IAM (roles y políticas, `PassRole`), Lambda, Glue (bases, jobs, tags), Athena, EventBridge Scheduler y reglas, SNS y CloudWatch Logs. La lista exacta está en `REQUIRED_ACTIONS` de `cli/cg3/wizard_core.py`.

**2. Proyecto.** El paso se ve entero en la ventana mínima (880 × 680): las ayudas de *Ambiente* y *Minutos* van al lado del campo y el cuadro de recursos se acorta lo necesario (solo con varios campos erróneos a la vez puede quedar tapado el final de la columna izquierda). En todo el asistente las casillas se marcan con ✔ y sus textos pasan a otra línea si no caben. Campos: proyecto (prefijo de los recursos), ambiente, correo para alertas (opcional) y minutos entre ciclos del Planner (1–1440). Cada campo muestra su ayuda y, si es inválido, el error debajo; *Siguiente* no se habilita hasta que todo sea válido. El cuadro **Recursos que se crearán** (columna derecha, al menos 10 líneas, crece con la ventana y tiene una barra de desplazamiento siempre visible) muestra los nombres reales de buckets, stack, Lambda, topic, Scheduler, workgroup y bases. Debajo, el `cg3.toml`: si ya existe se leen sus valores (y los *overrides* de buckets se respetan); el asistente indica si el archivo **no existe**, **coincide** con el formulario, **difiere** o **no es válido** (esto último bloquea el avance).

**3. Revisión.** Las casillas de confirmación quedan abajo, junto al botón, y nunca se tapan: en ventanas bajas se encoge la tabla de buckets, que tiene su barra de desplazamiento. Muestra cuenta, región, perfil, proyecto/ambiente, correo y ciclo, y consulta el estado actual en AWS («no hay nada instalado: se creará todo», «ya está instalado: se actualizará» o «instalación parcial: se completará»).
- *Instalar:* hay que marcar «Confirmo que la cuenta … y la región … son las correctas». Si el `cg3.toml` no existe o difiere, una casilla (marcada por defecto) permite crearlo o actualizarlo con estos valores; si la desmarca no se toca el archivo. El botón *Instalar* se habilita al confirmar.
- *Desinstalar:* lista **qué se eliminará y qué no** y exige escribir el nombre del proyecto; el botón *Desinstalar* (en rojo) se habilita solo cuando coincide.

**4. Instalación / Desinstalación.** Arranca sola al llegar y muestra una barra de progreso y el registro. Instalar construye los artefactos si faltan (en Python puro, sin `bash` ni `zip`; descarga PyYAML con `pip`) y ejecuta los pasos de `cg3 bootstrap`; es idempotente: instalar de nuevo actualiza la plantilla y el código del Planner. Mientras corre no se puede retroceder. Si falla, el error queda en pantalla con *Reintentar* y *Anterior*. Al terminar, *Ver resultado* abre el último paso.

**5. Listo.** Para una instalación: un banner (**✔ Proyecto instalado**, **⚠ Instalación parcial o en curso** o **✘ El proyecto no está instalado**), un resumen por grupo (Local, Buckets, Código, Stack, Recursos del stack, Datos) y los siguientes pasos con comandos copiables (`cg3 ui` para configurar la primera ingesta y `cg3 status --env <env>`). *Ver detalle* abre el árbol completo, con **✔** (verde) existe, **✘** (rojo) no existe o falló, **…** informativo.

| Grupo | Componentes |
|---|---|
| Local | `cg3.toml` |
| Buckets | artifacts, input, landing, logs-qa |
| Código | artefactos subidos (Planner y job de Glue) |
| Stack | estado de CloudFormation |
| Recursos del stack | Lambda del Planner, ciclo (Scheduler), topic SNS, 2 bases de Glue, workgroup de Athena, 3 roles IAM, regla de fallas |
| Datos | las 4 tablas de métricas |
| Jobs | jobs de Glue que creó el Planner (informativo) |

Para una desinstalación muestra la lista de buckets que quedan y cómo borrarlos, con un botón para copiar los nombres. *Empezar de nuevo* vuelve al paso 1 conservando la conexión.

## 3. Desinstalar

En el paso 1 elija *Desinstalar*; el paso 3 muestra primero **qué se eliminará y qué no** y exige escribir el nombre del proyecto para habilitar el botón.

```mermaid
flowchart LR
    S[Se elimina] --> S1[Stack CloudFormation:<br/>Lambda, ciclo, SNS, roles IAM,<br/>bases de Glue con sus tablas,<br/>workgroup de Athena, reglas]
    S --> S2[Jobs de Glue cg3_ingest_* del proyecto]
    S --> S3[Grupo de logs de la Lambda]
    K[NO se elimina] --> K1[Buckets: artifacts, input,<br/>landing, logs-qa y analytics]
    K --> K2[Datos dentro de los buckets]
    K --> K3[Su archivo cg3.toml]
```

Orden: primero comprueba que ningún job tenga ejecuciones activas (si las hay, se niega); luego elimina el **stack** —así el Planner deja de existir y no puede recrear jobs—, después los **jobs de Glue** del proyecto y por último el grupo de logs. Si el stack no se puede eliminar, se informa el recurso que falló y los jobs no se tocan.

Los jobs se reconocen por los tags `cg3:project` y `cg3:env` que el Planner pone al crearlos: **un job creado antes de este cambio, o por otra herramienta, no se detecta** y debe borrarse a mano (`aws glue list-jobs`, prefijo `cg3_ingest_`).

**Buckets:** cg3 **nunca** los borra (los del stack tienen `DeletionPolicy: Retain` y `artifacts` lo crea el CLI). Al terminar, el último paso muestra la lista de buckets y cómo eliminarlos (consola de S3: *Vaciar* y *Eliminar*, incluidas las versiones del bucket versionado), con un botón para copiar los nombres. `staging` y `analytics` se listan aparte porque no los gestiona el stack de la ingesta (son del módulo de anonimización, [docs/13](13-anonimizacion.md); el asistente aún no lo instala).

## 4. Seguridad
- El asistente usa **su** perfil de AWS; no pide ni guarda claves. No añade permisos: si usted no puede crear algo, falla.
- Escribe solo `cg3.toml` (donde usted indique) y recursos en AWS; los datos en buckets no se tocan.
- Las acciones destructivas piden confirmación explícita (escribir el nombre del proyecto). La instalación exige confirmar la cuenta. Sin conexión válida no se puede avanzar.
- Los trabajos corren en un hilo aparte y la ventana solo se actualiza desde el hilo principal.

## 5. Límites conocidos
1. No probado en AWS real. La ventana se revisó visualmente solo en macOS y con servicios simulados; no se ha visto en Windows ni Linux (la apariencia de Tk varía). Solo tema claro. Las pruebas de la ventana se omiten en CI sin pantalla.
2. La estimación de permisos puede dar falsos positivos o negativos (políticas con condiciones, SCP, límites de permisos).
3. Un solo proyecto y ambiente a la vez; para otro, use *Empezar de nuevo*. No incluye las opciones `--marker-rule` ni overrides de buckets (edite `cg3.toml`: el asistente respeta los overrides del archivo existente).
4. No elimina `cg3.toml`, buckets, datos, ni los grupos de logs de los jobs de Glue (`/aws-glue/jobs/*`, compartidos).
5. Los jobs de Glue de este proyecto solo se reconocen si llevan los tags `cg3:project`/`cg3:env`.
6. La política del bucket de artefactos impide eliminar su propia política a quien no sea administrador (`artifacts_admins`, quien instaló, o la cuenta raíz): desinstalar con otro rol puede dejar la política y marcar `DELETE_FAILED` en ese recurso; use un rol autorizado.

## 6. Problemas frecuentes
| Síntoma | Qué hacer |
|---|---|
| «el asistente necesita Tkinter» | Instale Tk (`python3-tk` en Linux) |
| Credenciales inválidas | `aws sso login` o revise `~/.aws/config`; el perfil debe tener región (o indíquela) |
| Permisos «denied» pero usted sí puede | Marque «Continuar aunque falten permisos»: la simulación no considera todas las políticas |
| El stack queda en `ROLLBACK_COMPLETE` | Desinstale (elimina el stack fallido) y vuelva a instalar; revise el evento fallido en CloudFormation |
| La desinstalación falla con `DELETE_FAILED` | El registro muestra el recurso; corrija (p. ej. permisos) y repita |
| Nombre de bucket ya en uso | Los nombres de bucket son globales: cambie el proyecto |

## 7. Componentes: ingesta y anonimización
El paso *Proyecto* ofrece dos componentes: **Ingesta** y **Anonimización** (con sus capas de origen `landing` y/o `staging` y la creación de la llave v1). La *Revisión* muestra una tabla por bucket (rol, qué se hará, quién escribe y quién lee), el estado por componente y bloquea si faltan permisos (con una anulación explícita). Se instala primero la ingesta y después la anonimización; la llave v1 es idempotente y, si faltan permisos, no aborta: muestra el comando. Desinstalar es por componente (anonimización primero) y **nunca** borra buckets, secretos ni CMK: los lista como pendientes. Con solo la ingesta el flujo no cambia.

Estado de la verificación: la lógica (`wizard_core`, `wizard_anon`) se ejecutó contra una cuenta dev real (estado, permisos, plan de desinstalación y la desinstalación de la anonimización); la **ventana Tk** y sus pantallas se probaron con dobles, no manejándola en un escritorio real. Detalle en [14](14-plan-humo-anonimizacion.md).
