"""DDL Athena de la tabla de `analytics` de una anonimización (docs/13). Los tipos salen de `type` en la config: `keep` conserva el del
origen; `redact` y `hash` salen como string. La clasificación va como comentario de la columna."""
from __future__ import annotations

from cg3.buckets import Names

PARTITION_TYPES = ("string", "date", "int", "bigint")


def _comment(cls) -> str:
    return f" COMMENT 'clasificacion={cls}'" if cls else ""


def analytics_ddl(cfg: dict, names: Names) -> str:
    parts = list(cfg["source"].get("partitions") or [])
    by_name = {c["name"]: c for c in cfg["columns"]}
    cols, missing = [], []
    for c in cfg["columns"]:
        if c["name"] in parts or c["action"] == "drop":
            continue
        out = c.get("as") or c["name"]
        if c["action"] in ("redact", "hash"):
            typ = "string"
        elif c.get("type"):
            typ = c["type"]
        else:
            missing.append(c["name"])
            continue
        cols.append(f"  `{out}` {typ}{_comment(c.get('classification'))}")
    if missing:
        raise ValueError(f"faltan los tipos (`type`) de las columnas keep {missing}: se obtienen con `cg3 anon init --from-ingesta|"
                         "--from-sample|--from-catalog` o se declaran a mano (hace falta para crear la tabla; use --no-ddl para omitirla)")
    ptypes = {p: (by_name.get(p, {}).get("type") or "string") for p in parts}
    bad = {p: t for p, t in ptypes.items() if t not in PARTITION_TYPES}
    if bad:
        raise ValueError(f"tipo de partición no soportado {bad} (válidos: {', '.join(PARTITION_TYPES)})")
    t = cfg["target"]
    prefix = (t.get("prefix") or cfg["nombre"]).strip("/")
    bucket = names.bucket("analytics")
    table = t["catalog"]["table"]
    lines = [f"CREATE EXTERNAL TABLE IF NOT EXISTS `{names.analytics_db}`.`{table}` (", ",\n".join(cols), ")"]
    if parts:
        lines.append("PARTITIONED BY (\n" + ",\n".join(f"  `{p}` {ptypes[p]}" for p in parts) + "\n)")
    lines += ["STORED AS PARQUET", f"LOCATION 's3://{bucket}/{prefix}/'"]
    props = [f"'parquet.compression'='{t.get('compression', 'snappy').upper()}'"]
    if parts and all(ptypes[p] in ("date", "int", "bigint") for p in parts):
        props.insert(0, "'projection.enabled'='true'")
        for p in parts:
            if ptypes[p] == "date":
                props += [f"'projection.{p}.type'='date'", f"'projection.{p}.range'='2000-01-01,NOW'", f"'projection.{p}.format'='yyyy-MM-dd'"]
            else:
                props += [f"'projection.{p}.type'='integer'", f"'projection.{p}.range'='0,2147483647'"]
        props.append(f"'storage.location.template'='s3://{bucket}/{prefix}/" + "/".join(f"{p}=${{{p}}}" for p in parts) + "/'")
    lines.append("TBLPROPERTIES (\n  " + ",\n  ".join(props) + "\n)")
    out = "\n".join(lines) + ";"
    if parts and not all(ptypes[p] in ("date", "int", "bigint") for p in parts):
        out += "\n-- Particiones de tipo string: ejecutar MSCK REPAIR TABLE tras cada anonimización."
    return out
