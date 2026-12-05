"""Render de `cg3 plan`: resumen legible de lo que se desplegaría."""
from __future__ import annotations

from cg3.buckets import Names, source_bucket, target_bucket
from cg3.ddl import athena_ddl
from cg3.tags import canonical_tags, job_name
from cg3.layout import layout_to_regex, parse_partition_values


def build_plan(cfg: dict, names: Names, path_example: str | None = None) -> str:
    b = names.buckets
    s, t, sch = cfg["source"], cfg["target"], cfg.get("schedule", {})
    comp = cfg.get("compute", {})
    q = cfg.get("quality", {})
    out = [
        f"# Plan de ingesta: {cfg['tabla']}",
        "",
        "## Tags y grupo de ejecución",
        *[f"- {k}: {v}" for k, v in canonical_tags(cfg["tags"]).items()],
        f"- job Glue del grupo: {job_name(cfg['tags'], f'{names.project}/{names.env}')}  (se crea bajo demanda; mismas tags = mismo job y lotes compartidos)",
        "- ejecución: " + ("dedicada (forzada)" if comp.get("dedicated_run") else "en lote, o dedicada si la partición supera el umbral de sizing.yaml")
        + f"  prioridad: {comp.get('priority', 'normal')}",
        "",
        "## Buckets",
        f"- proyecto: {names.project}  ambiente: {names.env}",
        *[f"- {k}: {v}" for k, v in b.items()],
        f"- config se desplegará en: s3://{b['artifacts']}/cg3/config/ingestas/{cfg['tabla']}/config.yaml",
        f"- estado, métricas y rechazos en: s3://{b['logs_qa']}/cg3/",
        f"- base Athena de landing: {t.get('catalog', {}).get('database') or names.landing_db}  métricas: {names.metrics_db}",
        "",
        "## Origen",
        f"- s3://{source_bucket(cfg, b)}/{s['prefix']}  layout: {s['layout']}  formatos: {', '.join(s['formats'])}",
        f"- patrón de partición (regex): {layout_to_regex(s['layout']).pattern}",
        "- partición completa cuando: " + (f"existe '{s['ready_marker']}'" if s.get("ready_marker")
                                           else f"sin cambios durante {s.get('quiet_minutes', 15)} min"),
    ]
    if path_example:
        try:
            vals = parse_partition_values(s["layout"], cfg.get("partitions", []), path_example)
            out.append(f"- ejemplo '{path_example}' -> particiones {vals}")
        except ValueError as e:
            out.append(f"- ejemplo '{path_example}': ERROR {e}")
    out += [
        "",
        "## Destino",
        f"- s3://{target_bucket(cfg, b)}/{t['prefix']}  {t.get('format', 'parquet')}/{t.get('compression', 'snappy')}  modo {t.get('mode', 'overwrite_partition')}",
        "",
        "## Ejecución",
        f"- elegibilidad (cron evaluado por el Planner global): {sch.get('cron')} ({sch.get('timezone', 'UTC')}) habilitado={sch.get('enabled', True)}",
        f"- workers: min {comp.get('min_workers', 2)} / max {comp.get('max_workers', 'según sizing')}  "
        f"tipo {comp.get('worker_type', 'dinámico')}  clase {comp.get('execution_class', 'STANDARD')}",
        "",
        "## Calidad",
        f"- perfil: {q.get('profile', 'full')}  on_violation: {q.get('on_violation', 'warn')}  reglas: {len(q.get('rules', []))}",
    ]
    out += [f"  - {r['type']}" + (f" ({r['column']})" if r.get("column") else "") for r in q.get("rules", [])]
    out += ["", "## DDL Athena (landing)", "```sql", athena_ddl(cfg, names), "```"]
    return "\n".join(out)
