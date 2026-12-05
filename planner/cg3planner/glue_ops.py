"""Glue: crear el job del grupo de tags bajo demanda y lanzar ejecuciones."""
from __future__ import annotations

from botocore.exceptions import ClientError

CONCURRENCY_CODES = {"ConcurrentRunsExceededException", "ResourceNumberLimitExceededException",
                     "ThrottlingException", "TooManyRequestsException"}


class LaunchBlocked(Exception):
    """Cuota o concurrencia agotada: reintentar en el siguiente ciclo."""


OWNER_TAGS = ("cg3:project", "cg3:env")


def ensure_job(glue, job_name: str, tags: dict, *, role_arn: str, artifacts_bucket: str, logs_bucket: str,
               max_concurrent: int, owner_tags: dict | None = None) -> bool:
    """Crea el job si no existe. Devuelve True si lo creó.

    `owner_tags` (cg3:project, cg3:env) se suman a los tags de facturación: permiten saber a qué proyecto y
    ambiente pertenece el job (p. ej. para desinstalar solo los suyos). No afectan al grupo de ejecución."""
    try:
        glue.get_job(JobName=job_name)
        return False
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityNotFoundException":
            raise
    code = f"s3://{artifacts_bucket}/cg3/code/glue"
    glue.create_job(
        Name=job_name,
        Description="cg3_ingest: ingesta multi-tabla (un job por conjunto de tags)",
        Role=role_arn,
        Command={"Name": "glueetl", "ScriptLocation": f"{code}/cg3_ingest.py", "PythonVersion": "3"},
        GlueVersion="5.0",
        WorkerType="G.1X",
        NumberOfWorkers=2,
        ExecutionProperty={"MaxConcurrentRuns": max_concurrent},
        DefaultArguments={
            "--extra-py-files": f"{code}/cg3job.zip",
            "--conf": "spark.scheduler.mode=FAIR",
            "--enable-auto-scaling": "true",
            "--enable-metrics": "true",
            "--enable-spark-ui": "true",
            "--spark-event-logs-path": f"s3://{logs_bucket}/cg3/spark-ui/",
            "--job-language": "python",
        },
        Tags={**tags, **(owner_tags or {})},
    )
    return True


def start_run(glue, job_name: str, *, plan_uri: str, run_id: str, env: str, worker_type: str, workers: int,
              timeout_min: int, flex: bool) -> str:
    kw = dict(JobName=job_name, Arguments={"--plan_uri": plan_uri, "--run_id": run_id, "--env": env},
              WorkerType=worker_type, NumberOfWorkers=workers, Timeout=timeout_min)
    if flex and worker_type in ("G.1X", "G.2X"):
        kw["ExecutionClass"] = "FLEX"
    try:
        return glue.start_job_run(**kw)["JobRunId"]
    except ClientError as e:
        if e.response["Error"]["Code"] in CONCURRENCY_CODES:
            raise LaunchBlocked(e.response["Error"]["Code"]) from e
        raise
