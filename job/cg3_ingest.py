"""Entry point del job Glue `cg3_ingest_<hash8>`.

Argumentos: --plan_uri s3://<logs-qa>/cg3/batches/<run_id>/plan.json  [--storage_root DIR] [--emit_events true|false]
Glue pasa además --JOB_NAME etc. (se ignoran). Conf recomendada del job: --conf spark.scheduler.mode=FAIR
"""
from __future__ import annotations

import argparse

from pyspark.sql import SparkSession

from cg3job.plan import parse_plan
from cg3job.runner import run_plan
from cg3job.storage import Storage, split_uri


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--plan_uri", required=True)
    p.add_argument("--storage_root", help="solo pruebas locales: buckets como subdirectorios")
    p.add_argument("--emit_events", default="true")
    a, _ = p.parse_known_args(argv)

    storage = Storage(a.storage_root)
    bucket, key = split_uri(a.plan_uri)
    plan = parse_plan(storage.get_text(bucket, key))

    spark = SparkSession.builder.appName(f"cg3-{plan.run_id}").getOrCreate()
    put_events = None
    if a.emit_events.lower() == "true" and not a.storage_root:
        import boto3
        client = boto3.client("events")
        put_events = lambda entries: client.put_events(Entries=entries)  # noqa: E731

    publish = None
    if plan.alerts_topic_arn and not a.storage_root:
        import boto3
        publish = boto3.client("sns").publish
    summary = run_plan(spark, plan, storage, put_events, publish)
    print(f"cg3: {summary['estado']} {summary['tables_ok']}/{summary['tables_total']} tablas")
    # Si algo falló el job termina con error para que alerte (detalle en batches/<run_id>/result.json)
    return 0 if summary["estado"] == "SUCCEEDED" else 1


def finish(code: int) -> None:
    """Glue marca como FALLIDO un script que llama a sys.exit(0) ("SystemExit: 0"): en éxito el script debe simplemente
    terminar. Solo en falla se lanza una excepción (el detalle por tabla está en batches/<run_id>/result.json)."""
    if code:
        raise RuntimeError("cg3: la ejecución terminó con tablas fallidas (PARTIAL o FAILED); ver batches/<run_id>/result.json")


if __name__ == "__main__":
    finish(main())
