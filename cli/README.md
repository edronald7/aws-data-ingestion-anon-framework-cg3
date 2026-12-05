# cg3 — CLI

Comandos locales (fase 1, sin AWS): `init`, `validate`, `plan`.
Operación (fase 5): `status`, `metrics`, `history`, `rollback`, `estimate`, `ui`. Todos documentados en [04-cli-config.md](../docs/04-cli-config.md).
Comandos con AWS (fase 3; `bootstrap` también crea las tablas Athena de métricas; requieren `pip install -e .[aws]` y credenciales de `~/.aws`): `bootstrap`, `deploy`, `run`. Ver [06-planner.md](../docs/06-planner.md).

**Anonimización:** `cg3 anon init|validate|plan|preview|bootstrap|deploy|run|status|history|rollback|keys` y la UI `cg3 ui anon` son un módulo aparte; los mantiene `anon*.py`, `uianon.py` y `wizard_anon.py` (referencia en [13](../docs/13-anonimizacion.md)).

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .            # pyyaml + jsonschema
cg3 init ventas --sample muestra.csv.gz --layout "{periodo:YYYYMMDD}/"
cg3 validate ventas.yaml --sample muestra.csv.gz --path-example 20250531/a.csv.gz --env dev
cg3 plan ventas.yaml --env dev            # resumen + DDL Athena
cg3 plan ventas.yaml --ddl-only
python -m unittest discover -s tests      # pruebas
```

**Rutas:** `--sample`, el YAML y `--out` aceptan rutas absolutas o relativas al directorio actual y pueden estar fuera del proyecto; no hace falta copiar archivos. Si una ruta falla, el error explica cómo se resuelven y muestra ejemplos; `cg3 <comando> --help` también los muestra ([04 §2](../docs/04-cli-config.md)).

| Comando | Hace |
|---|---|
| `init` | Infiere codificación, separador, cabecera y tipos desde la muestra y escribe `<tabla>.yaml` (schedule deshabilitado; sin buckets: se derivan del ambiente). |
| `validate` | JSON Schema + reglas semánticas (columnas duplicadas, particiones vs layout, columnas de reglas, min/max workers) + muestra local (cabecera, nº de columnas, tipos, nulos en no-nullable) + prueba de layout. Código de salida 1 si hay errores. |
| `plan` | Muestra tags y el job Glue del grupo (`cg3_ingest_<hash8>`), buckets, origen, regex de particiones, destino, schedule, workers, reglas de calidad y DDL de Athena con partition projection. |

Notas
- **Tags obligatorios** (`centro_costo`, `owner`, `unidad`, `tipo`, `proyecto_global`, `proyecto`): el schema los exige; `init` los crea con `CAMBIAR` y `validate` avisa. El nombre del job se calcula con el hash canónico de los tags (no depende del orden en el YAML).
- `schedule.cron` es la ventana de elegibilidad que evaluará el Planner global; no crea un schedule por tabla.
- El Planner (agrupación/lotes) se implementa en la fase 3; ejemplo de parámetros en `../examples/sizing.yaml`.
- Buckets (`<project>-<rol>-<env>`): `artifacts`, `input`, `logs-qa`, `landing`, `analytics`. Se derivan de `--env` (solo minúsculas/dígitos, p. ej. `dev`, `prd`); `source.bucket` / `target.bucket` son overrides opcionales. `plan` los muestra.
- Formatos de origen: `csv`, `txt` (delimitado), `parquet`, `json`, con `.gz`. Fuera de alcance: `.zip` y `format.skip_rows` (el schema los rechaza). La validación de muestra local en fase 1 cubre texto delimitado (no parquet).
- En esta fase los comandos reciben **la ruta del YAML**, no el nombre de la tabla (el nombre llegará con `deploy`, que lee de S3).
- `${env}` se reemplaza con `--env`; sin él se usa `ENV`.
- El DDL deja las particiones `string` sin projection (requieren `MSCK REPAIR TABLE`).
- Inferencia heurística: revisar siempre `schema` (p. ej. un código con ceros a la izquierda se deja como `string`; decimales quedan `double`, cambiar a `decimal(p,s)` si importa la precisión).
- La validación de la muestra lee hasta 200 000 filas en memoria.
