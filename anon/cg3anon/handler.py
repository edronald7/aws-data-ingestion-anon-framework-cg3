"""Lambda `cg3-anon-trigger-<proyecto>-<env>`.

Variables: CG3_PROJECT, CG3_ENV, CG3_BUCKETS (JSON rol->bucket, opcional), CG3_ANON_JOB_ROLE_ARN, CG3_ANON_ALERTS_TOPIC_ARN,
CG3_ANON_LAYERS (capas de origen habilitadas, separadas por coma: landing,staging).
Eventos: (1) S3 vía EventBridge `Object Created` de un marcador; (2) `{"source": "cg3.anon.reconcile"}` del schedule;
(3) manual `{"nombre": "...", "partition_key": "...", "force": true, "dry_run": true}` (`cg3 anon run`).
"""
from __future__ import annotations

import json
import os
from urllib.parse import unquote_plus

from cg3anon.trigger import run_cycle


def lambda_handler(event, context=None, *, store=None, glue=None, now=None, publish=None):
    env, project = os.environ["CG3_ENV"], os.environ["CG3_PROJECT"]
    overrides = json.loads(os.environ.get("CG3_BUCKETS") or "{}")
    layers = tuple(x.strip() for x in os.environ.get("CG3_ANON_LAYERS", "landing").split(",") if x.strip())
    if store is None:
        from cg3anon.store import S3Store
        store = S3Store()
    if glue is None:
        import boto3
        glue = boto3.client("glue")
    kw: dict = {}
    event = event or {}
    if str(event.get("detail-type", "")).startswith("Object Created"):      # marcador de partición lista
        d = event["detail"]
        kw["marker_event"] = (d["bucket"]["name"], unquote_plus(d["object"]["key"]))
    elif event.get("nombre"):                                               # ejecución manual
        kw.update(only=event["nombre"], partition_key=event.get("partition_key"), force=bool(event.get("force")))
    if event.get("dry_run"):                                                # `cg3 anon run --dry-run` y `status --check`: nada se escribe
        kw["dry_run"] = True
    topic = os.environ.get("CG3_ANON_ALERTS_TOPIC_ARN") or None
    if publish is None and topic:
        import boto3
        publish = boto3.client("sns").publish
    return run_cycle(project=project, env=env, store=store, glue=glue, role_arn=os.environ["CG3_ANON_JOB_ROLE_ARN"],
                     alerts_topic_arn=topic, bucket_overrides=overrides, enabled_layers=layers, now=now, publish=publish, **kw)
