"""Lambda handler. Variables: CG3_PROJECT, CG3_ENV, CG3_GLUE_ROLE_ARN, CG3_ALERTS_TOPIC_ARN, CG3_BUCKETS (JSON rol->bucket)."""
from __future__ import annotations

import json
import os
from urllib.parse import unquote_plus

from cg3planner.planner import load_configs, run_cycle
from cg3.buckets import Names, source_bucket


def _tables_for_s3_event(store, env, project, overrides, bucket, key):
    names = Names(project, env, overrides)
    cfgs, _ = load_configs(store, names.bucket("artifacts"), env, project, names.buckets)
    out = set()
    for c in cfgs:
        pre = c["source"].get("prefix", "")
        if source_bucket(c, names.buckets) == bucket and key.startswith(pre) and c.get("compute", {}).get("priority") == "alta":
            out.add(c["tabla"])
    return out


def lambda_handler(event, context=None, *, store=None, glue=None):
    env, project = os.environ["CG3_ENV"], os.environ["CG3_PROJECT"]
    overrides = json.loads(os.environ.get("CG3_BUCKETS") or "{}")
    if store is None:
        from cg3planner.store import S3Store
        store = S3Store()
    if glue is None:
        import boto3
        glue = boto3.client("glue")
    role = os.environ["CG3_GLUE_ROLE_ARN"]
    topic = os.environ.get("CG3_ALERTS_TOPIC_ARN") or None
    event = event or {}
    kw: dict = {}
    if event.get("detail-type", "").startswith("Object Created"):       # S3 -> EventBridge (marcador de partición lista)
        d = event["detail"]
        tables = _tables_for_s3_event(store, env, project, overrides, d["bucket"]["name"], unquote_plus(d["object"]["key"]))
        if not tables:
            return {"accion": "diferido", "motivo": "tabla sin priority alta; se atiende en el próximo ciclo"}
        kw = {"only_tables": tables, "ignore_gate": True}
    elif event.get("tabla"):                                              # ejecución manual: cg3 run
        kw = {"only_tables": {event["tabla"]}, "ignore_gate": True, "dry_run": bool(event.get("dry_run"))}
        if event.get("partition_key") and event.get("force"):
            kw["force_partitions"] = {(event["tabla"], event["partition_key"])}
    return run_cycle(env=env, project=project, bucket_overrides=overrides, store=store, glue=glue, role_arn=role,
                     alerts_topic_arn=topic, **kw)
