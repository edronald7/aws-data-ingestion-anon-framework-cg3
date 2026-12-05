# Evidencia en bruto — pruebas de humo en AWS (2026-11-13)

Exportaciones sin editar (salvo lo indicado en la última sección) de la prueba de humo real descrita en [docs/11-evidencia-pruebas-aws.md](../../docs/11-evidencia-pruebas-aws.md). Cuenta de pruebas, `us-east-1`, proyecto `cg3-humo`, ambiente `dev`, datos sintéticos. Horas en **UTC**.

| Archivo | Contenido | Fuente |
|---|---|---|
| [01-stack-recursos.txt](01-stack-recursos.txt) | Estado del stack y los 15 recursos que creó `cg3 bootstrap` | CloudFormation `describe-stacks` / `list-stack-resources` |
| [02-lambda-ciclo-politicas.json](02-lambda-ciclo-politicas.json) | Configuración del Planner (timeout, memoria, concurrencia reservada), ciclo y política del bucket de artefactos | Lambda, EventBridge Scheduler, S3 |
| [03-glue-ejecuciones.csv](03-glue-ejecuciones.csv) | 29 ejecuciones de Glue: inicio, estado, `ExecutionTime`, `DPUSeconds`, workers | `aws glue get-job-runs` |
| [04-planner-ciclos.txt](04-planner-ciclos.txt) | 32 ciclos del Planner: candidatas, lanzadas, omitidas, duración y memoria | Logs de CloudWatch del Planner |
| [05-metricas-runs.csv](05-metricas-runs.csv) | Una fila por ejecución (`runs`): duración, filas, `dpu_seconds` estimado | Athena (`cg3_metrics_*.runs`) |
| [06-metricas-run_tables.csv](06-metricas-run_tables.csv) | Una fila por tabla y partición (`run_tables`): 378 filas | Athena |
| [07-calidad-resultados.csv](07-calidad-resultados.csv) | Reglas de calidad que **no** dieron `OK` | Athena (`quality_results`) |
| [08-resumen-por-tabla.csv](08-resumen-por-tabla.csv) | Resumen por tabla (filas, particiones, estados) | Athena |
| [09-alertas-sns.json](09-alertas-sns.json) | Las 3 alertas SNS recibidas en una cola SQS temporal | SQS |
| [10-ejemplo-plan-y-resultado-lote-f3.json](10-ejemplo-plan-y-resultado-lote-f3.json) | `plan.json` y `result.json` de un lote con fallos provocados (`PARTIAL`) | S3 `logs-qa/cg3/batches/` |
| [11-ejemplo-manifiesto-particion.json](11-ejemplo-manifiesto-particion.json) | Manifiesto de una partición publicada | S3 `landing` |

Las sumas de verificación están en [SHA256SUMS](SHA256SUMS):

```bash
shasum -a 256 -c SHA256SUMS
```

## Cómo leerlos

- Cifras clave del informe, recalculables desde estos archivos: 29 ejecuciones = 23 `SUCCEEDED` + 4 `FAILED` + 2 `STOPPED` (`03`), suma de `DPUSeconds` = 13 832 (`03`), 378 filas en `run_tables` con 372 `SUCCEEDED` y 6 `FAILED` (`06`).
- Las 4 ejecuciones `FAILED` y las 2 `STOPPED` fueron provocadas (escenarios de F3 y cortes de F5), salvo el primer `FAILED: SystemExit: 0` de F2, que fue un defecto real (corregido).
- `runs.dpu_seconds` (`05`) es una **estimación** que subestima ~11 % el `DPUSeconds` real de Glue (`03`); ver [docs/03](../../docs/03-metricas-calidad.md).

## Qué se modificó antes de publicarlos

- El id de la cuenta de AWS se reemplazó por `111111111111`.
- Las horas de `03` y `04` se convirtieron a UTC.
- No se tocó ningún otro valor. No hay credenciales, correos ni datos reales.
