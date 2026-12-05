# Política de seguridad

## Reportar una vulnerabilidad
**No abra un issue público** para vulnerabilidades. Use el reporte privado de GitHub (*Security → Report a vulnerability*) del repositorio, o contacte a los mantenedores por el canal indicado en el repositorio. Incluya: versión, descripción, pasos para reproducir e impacto estimado.

Respondemos con un acuse de recibo y un plan de corrección; no hay SLA formal.

## Alcance y consideraciones
- cg3 procesa datos **sin anonimizar** en `input`, `landing` y `logs-qa/…/rejected/`. La responsabilidad del control de acceso a esos buckets es de quien despliega.
- cg3 usa la cadena estándar de credenciales de AWS y **no almacena credenciales**. Nunca suba a un repositorio su `cg3.toml` con datos sensibles, ni claves o ids de cuenta reales.
- La UI local (`cg3 ui`) solo escucha en `127.0.0.1`, exige un token y valida el encabezado `Host`; no la exponga a la red.
- Los roles IAM del stack siguen mínimo privilegio, pero revíselos contra las políticas de su organización antes de usarlos en producción.
- **Anonimización:** la política del secreto de llave y la de su CMK impiden que cualquier usuario o rol (aun con `secretsmanager:*` y `kms:*`) lea el valor, salvo el rol del job; **no alcanzan a la cuenta raíz**, que además puede reescribir las políticas: protéjala con MFA, no opere con ella y revise CloudTrail ([docs/14](docs/14-plan-humo-anonimizacion.md) A2).
- **UI local (`cg3 ui`, `cg3 ui anon`):** asume un equipo de un solo usuario; el token viaja en la página que sirve el servidor, así que otro usuario o proceso de la misma máquina podría usar su sesión de AWS. No la ejecute en equipos compartidos ([docs/12](docs/12-ui-web.md)).

Consulte `docs/09-setup-aws.md` §10 para las recomendaciones de seguridad del despliegue.
