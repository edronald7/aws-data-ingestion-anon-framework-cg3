"""Generación de DDL Athena para la tabla de landing."""
from __future__ import annotations

from cg3.buckets import Names, target_bucket
from cg3.types import athena_type


def athena_ddl(cfg: dict, names: Names) -> str:
    t = cfg["target"]
    bucket = target_bucket(cfg, names.buckets)
    cat = t.get("catalog", {})
    db = cat.get("database") or names.landing_db
    table = cat.get("table", cfg["tabla"])
    parts = cfg.get("partitions", [])
    part_names = {p["name"] for p in parts}

    cols = [f"  `{c['name']}` {athena_type(c['type'])}" for c in cfg["schema"] if c["name"] not in part_names]
    if t.get("add_ingest_date"):
        cols.append("  `cg_ingest_date` timestamp")
    pcols = [f"  `{p['name']}` {p['type']}" for p in parts]

    lines = [f"CREATE EXTERNAL TABLE IF NOT EXISTS `{db}`.`{table}` (", ",\n".join(cols), ")"]
    if pcols:
        lines.append("PARTITIONED BY (\n" + ",\n".join(pcols) + "\n)")
    lines.append("STORED AS PARQUET")
    lines.append(f"LOCATION 's3://{bucket}/{t['prefix'].strip('/')}/'")

    props = [f"'parquet.compression'='{t.get('compression', 'snappy').upper()}'"]
    for p in parts:
        n = p["name"]
        if p["type"] == "date":
            props += [f"'projection.{n}.type'='date'", f"'projection.{n}.range'='2000-01-01,NOW'",
                      f"'projection.{n}.format'='yyyy-MM-dd'"]
        elif p["type"] == "int":
            props += [f"'projection.{n}.type'='integer'", f"'projection.{n}.range'='0,2147483647'"]
    if parts and all(p["type"] in ("date", "int") for p in parts):
        props.insert(0, "'projection.enabled'='true'")
        props.append(f"'storage.location.template'='s3://{bucket}/{t['prefix'].strip('/')}/"
                     + "/".join(f"{p['name']}=${{{p['name']}}}" for p in parts) + "/'")
    lines.append("TBLPROPERTIES (\n  " + ",\n  ".join(props) + "\n)")
    out = "\n".join(lines) + ";"
    if parts and not all(p["type"] in ("date", "int") for p in parts):
        out += "\n-- Particiones de tipo string: ejecutar MSCK REPAIR TABLE tras cada ingesta."
    return out
