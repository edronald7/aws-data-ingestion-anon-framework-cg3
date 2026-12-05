"""Entry point del job Glue `cg3_anon_<hash8>`.

Argumentos: --plan_uri s3://<logs-qa>/cg3/anon/batches/<run_id>/plan.json  [--emit_events true|false]
Solo pruebas locales: --storage_root DIR (buckets como subdirectorios) y --keys_file PREFIJO (secretos de prueba <prefijo>.<versión>).
El job debe ejecutarse con --enable-spark-ui false (la UI y los registros de eventos guardan el plan de cada consulta).
Glue pasa además --JOB_NAME etc. (se ignoran).
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from pyspark.sql import SparkSession

from cg3anon import keys as K
from cg3anon.plan import parse_plan
from cg3anon.runner import run_plan
from cg3anon.storage import Storage, split_uri


def secrets_manager_keys(secret_name: str) -> K.LazyKeys:
    """Llaves que se leen de Secrets Manager (`<nombre>/<versión>`) solo cuando una columna `hash` las usa. El valor nunca se imprime."""
    def load(version: int) -> bytes:
        import boto3
        text = boto3.client("secretsmanager").get_secret_value(SecretId=K.version_secret_name(secret_name, version))["SecretString"]
        v, key = K.parse_version_secret(text)
        if v != version:
            raise K.KeysError(f"el secreto de la versión {version} declara la versión {v}")
        return key
    return K.LazyKeys(load)


def file_keys(path: str) -> K.LazyKeys:
    """Solo pruebas locales: un archivo por versión, `<path>.<n>` con el mismo formato que el secreto."""
    def load(version: int) -> bytes:
        return K.parse_version_secret(Path(f"{path}.{version}").read_text(encoding="utf-8"))[1]
    return K.LazyKeys(load)


def main(argv=None, keys=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--plan_uri", required=True)
    p.add_argument("--storage_root", help="solo pruebas locales: buckets como subdirectorios")
    p.add_argument("--keys_file", help="solo pruebas locales (con --storage_root): prefijo de los archivos <prefijo>.<versión> con los secretos de prueba")
    p.add_argument("--emit_events", default="true")
    a, _ = p.parse_known_args(argv)
    if a.keys_file and not a.storage_root:
        raise SystemExit("--keys_file solo se admite con --storage_root (pruebas locales)")

    storage = Storage(a.storage_root)
    bucket, key = split_uri(a.plan_uri)
    if not re.fullmatch(r"cg3/anon/batches/(?!\.+/)[\w.\-]{1,128}/plan\.json", key):          # el trigger solo escribe planes ahí
        raise SystemExit("--plan_uri debe apuntar a cg3/anon/batches/<run_id>/plan.json de logs-qa")
    plan = parse_plan(storage.get_text(bucket, key))
    if plan.logs_bucket != bucket or plan.run_id != key.split("/")[3]:                    # el plan debe ser el de SU ejecución y su bucket
        raise SystemExit("el plan no corresponde al bucket o a la ejecución de --plan_uri")
    spark = SparkSession.builder.appName(f"cg3-anon-{plan.run_id}").getOrCreate()

    if keys is None:
        keys = file_keys(a.keys_file) if a.keys_file else secrets_manager_keys(plan.secret_name)
    put_events = publish = None
    if not a.storage_root:
        import boto3
        if a.emit_events.lower() == "true":
            client = boto3.client("events")
            put_events = lambda entries: client.put_events(Entries=entries)  # noqa: E731
        if plan.alerts_topic_arn:
            publish = boto3.client("sns").publish
    summary = run_plan(spark, plan, storage, keys, put_events, publish)
    print(f"cg3-anon: {summary['estado']} ok={summary['items_ok']} omitidos={summary['items_skipped']} total={summary['items_total']}")
    return 0 if summary["estado"] == "SUCCEEDED" else 1


def finish(code: int) -> None:
    """Glue marca como FALLIDO un script que llama a sys.exit(0) ("SystemExit: 0"): en éxito simplemente termina."""
    if code:
        raise RuntimeError("cg3-anon: la ejecución terminó con particiones fallidas; ver cg3/anon/batches/<run_id>/result.json")


if __name__ == "__main__":
    finish(main())
