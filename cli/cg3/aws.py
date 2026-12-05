"""Comandos que tocan AWS (bootstrap, deploy, run). Usan la cadena de credenciales por defecto (~/.aws)."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from cg3.buckets import Names, substitute_vars

REPO = Path(__file__).resolve().parents[2]            # raíz del repositorio
CODE = "cg3/code"


def session(profile: str | None = None, region: str | None = None):
    import boto3
    s = boto3.Session(profile_name=profile, region_name=region)
    if not s.region_name:
        s = boto3.Session(profile_name=profile, region_name="us-east-1")
        print("AVISO: sin región en ~/.aws/config; se usa us-east-1 (use --region)")
    return s


def bucket_exists(s3, name: str) -> bool:
    from botocore.exceptions import ClientError
    try:
        s3.head_bucket(Bucket=name)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchBucket", "NotFound"):
            return False
        raise


def ensure_artifacts_bucket(s3, name: str, region: str) -> bool:
    """Crea el bucket de artefactos (versioning, cifrado, sin acceso público). True si lo creó."""
    created = False
    if not bucket_exists(s3, name):
        kw = {} if region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": region}}
        s3.create_bucket(Bucket=name, **kw)
        created = True
    s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
    s3.put_bucket_encryption(Bucket=name, ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
    s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    return created


def artifact_files(planner_zip: Path, job_zip: Path, job_script: Path, template: Path, sizing: Path) -> dict[str, Path]:
    return {f"{CODE}/planner/planner.zip": planner_zip, f"{CODE}/glue/cg3job.zip": job_zip,
            f"{CODE}/glue/cg3_ingest.py": job_script, "cg3/infra/bootstrap.yaml": template,
            "cg3/config/sizing.yaml": sizing}


def upload_artifacts(s3, bucket: str, files: dict[str, Path], keep_existing: tuple[str, ...] = ("cg3/config/sizing.yaml",)) -> list[str]:
    """Sube artefactos. `sizing.yaml` no se pisa si ya existe (puede estar calibrado)."""
    done = []
    for key, path in files.items():
        if key in keep_existing:
            try:
                s3.head_object(Bucket=bucket, Key=key)
                continue
            except Exception:
                pass
        s3.upload_file(str(path), bucket, key)
        done.append(key)
    return done


def stack_exists(cfn, name: str) -> dict | None:
    from botocore.exceptions import ClientError
    try:
        return cfn.describe_stacks(StackName=name)["Stacks"][0]
    except ClientError as e:
        if "does not exist" in e.response["Error"]["Message"]:
            return None
        raise


def caller_principal_arn(sess) -> tuple[str, str, str]:
    """(arn del rol o usuario que despliega, cuenta, partición). Un rol asumido (SSO, etc.) se resuelve a su ARN de rol
    real (con path), que es el que aparece en `aws:PrincipalArn`."""
    ident = sess.client("sts").get_caller_identity()
    arn, account = ident["Arn"], ident["Account"]
    partition = arn.split(":")[1]
    if ":assumed-role/" in arn:
        role = arn.split(":assumed-role/")[1].split("/")[0]
        try:
            arn = sess.client("iam").get_role(RoleName=role)["Role"]["Arn"]
        except Exception:
            arn = f"arn:{partition}:iam::{account}:role/{role}"
    return arn, account, partition


def admin_arn_list(caller: str, account: str, partition: str, extra: list[str] | None = None) -> list[str]:
    """Quién puede escribir cg3/code/* y cg3/infra/*: quien despliega, los de `artifacts_admins` y la cuenta raíz."""
    out: list[str] = []
    for a in [caller, *(extra or []), f"arn:{partition}:iam::{account}:root"]:
        if a not in out:
            out.append(a)
    return out


def stack_parameters(names: Names, existing: dict | None, s3, *, alert_email: str, cycle_minutes: int,
                     marker_rule: bool, admin_arns: list[str]) -> list[dict]:
    """Si el stack ya existe se conservan los 'Create*' (si no, CFN intentaría borrar buckets que él creó)."""
    b = names.buckets
    prev = {p["ParameterKey"]: p["ParameterValue"] for p in (existing or {}).get("Parameters", [])}
    params = [{"ParameterKey": "Project", "ParameterValue": names.project},
              {"ParameterKey": "Env", "ParameterValue": names.env},
              {"ParameterKey": "ArtifactsBucketName", "ParameterValue": b["artifacts"]},
              {"ParameterKey": "InputBucketName", "ParameterValue": b["input"]},
              {"ParameterKey": "LandingBucketName", "ParameterValue": b["landing"]},
              {"ParameterKey": "LogsBucketName", "ParameterValue": b["logs_qa"]},
              {"ParameterKey": "LandingDbName", "ParameterValue": names.landing_db},
              {"ParameterKey": "MetricsDbName", "ParameterValue": names.metrics_db}]
    for key, role in (("CreateInputBucket", "input"), ("CreateLandingBucket", "landing"), ("CreateLogsBucket", "logs_qa")):
        val = prev[key] if key in prev else ("false" if bucket_exists(s3, b[role]) else "true")
        params.append({"ParameterKey": key, "ParameterValue": val})
    params.append({"ParameterKey": "ArtifactsAdminArns", "ParameterValue": ",".join(admin_arns)})
    params += [{"ParameterKey": "PlannerCycleMinutes", "ParameterValue": str(cycle_minutes)},
               {"ParameterKey": "AlertEmail", "ParameterValue": alert_email},
               {"ParameterKey": "EnableReadyMarkerRule", "ParameterValue": "true" if marker_rule else "false"}]
    return params


def metrics_statements(names: Names) -> list[str]:
    sql = (REPO / "infra" / "metrics_tables.sql").read_text(encoding="utf-8")
    sql = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))
    sql = sql.replace("{metrics_db}", names.metrics_db).replace("{logs_bucket}", names.bucket("logs_qa"))
    return [s.strip() for s in sql.split(";") if s.strip()]


def create_metrics_tables(athena, names: Names) -> int:
    """Crea (si faltan) las 4 tablas de métricas en la base de métricas. Devuelve cuántas sentencias corrió."""
    stm = metrics_statements(names)
    for s in stm:
        run_athena(athena, s, names.workgroup, names.metrics_db)
    return len(stm)


def deploy_stack(cfn, name: str, template_body: str, params: list[dict], exists: bool, wait: bool = True) -> str:
    kw = dict(StackName=name, TemplateBody=template_body, Parameters=params, Capabilities=["CAPABILITY_NAMED_IAM"])
    from botocore.exceptions import ClientError
    if exists:
        try:
            cfn.update_stack(**kw)
            waiter = "stack_update_complete"
        except ClientError as e:
            if "No updates are to be performed" in e.response["Error"]["Message"]:
                return "SIN_CAMBIOS"
            raise
    else:
        cfn.create_stack(**kw)
        waiter = "stack_create_complete"
    if wait:
        cfn.get_waiter(waiter).wait(StackName=name, WaiterConfig={"Delay": 10, "MaxAttempts": 90})
    return "CREADO" if not exists else "ACTUALIZADO"


def bootstrap(names: Names, *, profile=None, region=None, dist: dict[str, Path], alert_email: str = "",
              cycle_minutes: int = 15, marker_rule: bool = False, dry_run: bool = True, progress=None,
              session_obj=None, artifacts_admins: list[str] | None = None) -> dict:
    missing = [str(p) for p in dist.values() if not p.exists()]
    if missing:
        raise FileNotFoundError("faltan artefactos (ejecute planner/build.sh y job/build.sh): " + ", ".join(missing))
    b = names.buckets
    steps = [f"crear/asegurar bucket {b['artifacts']} (versioning, cifrado, sin acceso público)",
             f"subir {len(dist)} artefactos a s3://{b['artifacts']}/cg3/",
             f"crear/actualizar stack {names.stack} (Planner, roles, SNS, ciclo cada {cycle_minutes} min, DBs Glue, Athena); "
             f"buckets: {', '.join(b[r] for r in ('input', 'landing', 'logs_qa'))}",
             f"actualizar el código de la Lambda {names.planner_function}",
             f"crear las tablas Athena de métricas en {names.metrics_db} (ingesta_metrics, quality_results, run_tables, runs)"]
    if dry_run:
        return {"dry_run": True, "steps": steps}
    say = progress or (lambda msg: None)
    sess = session_obj or session(profile, region)
    s3, cfn, lam = sess.client("s3"), sess.client("cloudformation"), sess.client("lambda")
    say(f"Creando/asegurando el bucket {b['artifacts']}…")
    created = ensure_artifacts_bucket(s3, b["artifacts"], sess.region_name)
    files = artifact_files(dist["planner_zip"], dist["job_zip"], dist["job_script"], dist["template"], dist["sizing"])
    caller, account, partition = caller_principal_arn(sess)
    admins = admin_arn_list(caller, account, partition, artifacts_admins)
    say("Subiendo artefactos (Planner, job de Glue, plantilla)…")
    try:
        uploaded = upload_artifacts(s3, b["artifacts"], files)
    except Exception as e:
        if "AccessDenied" in str(e):
            raise PermissionError(
                f"no puede escribir cg3/code/* en {b['artifacts']}: ese prefijo está protegido por la política del bucket y solo "
                f"lo escriben los administradores de la plataforma. Ejecute `bootstrap` con uno de ellos o agregue su rol "
                f"({caller}) a `artifacts_admins` en cg3.toml (con un rol ya autorizado)") from e
        raise
    name = names.stack
    existing = stack_exists(cfn, name)
    params = stack_parameters(names, existing, s3, alert_email=alert_email, cycle_minutes=cycle_minutes, marker_rule=marker_rule,
                              admin_arns=admins)
    say(f"{'Actualizando' if existing else 'Creando'} el stack {name} (puede tardar varios minutos)…")
    result = deploy_stack(cfn, name, dist["template"].read_text(encoding="utf-8"), params, existing is not None)
    if existing is not None:
        say("Actualizando el código de la Lambda del Planner…")
        lam.update_function_code(FunctionName=names.planner_function, S3Bucket=b["artifacts"],
                                 S3Key=f"{CODE}/planner/planner.zip")
    outs = {o["OutputKey"]: o["OutputValue"] for o in stack_exists(cfn, name).get("Outputs", [])}
    say("Creando las tablas Athena de métricas…")
    tablas = create_metrics_tables(sess.client("athena"), names)
    return {"dry_run": False, "artifacts_bucket_creado": created, "subidos": uploaded, "stack": result, "outputs": outs,
            "tablas_metricas": tablas}


# ---------------------------------------------------------------- deploy de una ingesta
def check_target_conflicts(s3, names: Names, cfg: dict) -> None:
    """Antes de subir una config: su destino (target.prefix) no puede solaparse con el de otra tabla ya desplegada."""
    import yaml

    from cg3.buckets import check_prefix, prefixes_overlap
    mine = check_prefix(cfg["target"]["prefix"], "target.prefix")
    art = names.bucket("artifacts")
    pag = s3.get_paginator("list_objects_v2")
    for page in pag.paginate(Bucket=art, Prefix="cg3/config/ingestas/"):
        for o in page.get("Contents", []):
            parts = o["Key"].split("/")
            if len(parts) != 5 or parts[-1] != "config.yaml" or parts[3] == cfg["tabla"]:
                continue
            try:
                other = yaml.safe_load(substitute_vars(
                    s3.get_object(Bucket=art, Key=o["Key"])["Body"].read().decode("utf-8"), names.project, names.env))
                theirs = check_prefix(other["target"]["prefix"], "target.prefix")
            except Exception:
                continue                                        # una config ajena rota no impide desplegar la propia
            if prefixes_overlap(mine, theirs):
                raise ValueError(f"target.prefix '{mine}' se solapa con el de la tabla '{parts[3]}' ('{theirs}'): "
                                 "dos tablas no pueden escribir en el mismo destino")


def deploy_config(cfg_path: Path, cfg: dict, names: Names, *, profile=None, region=None, with_ddl: bool = True,
                  dry_run: bool = True) -> dict:
    from cg3.ddl import athena_ddl
    from cg3.tags import PLACEHOLDER
    pend = [k for k, v in cfg["tags"].items() if v == PLACEHOLDER]
    if pend:
        raise ValueError(f"tags pendientes ({PLACEHOLDER}): {pend}")
    art = names.bucket("artifacts")
    key = f"cg3/config/ingestas/{cfg['tabla']}/config.yaml"
    ddl = athena_ddl(cfg, names) if with_ddl else None
    out = {"bucket": art, "key": key, "ddl": ddl, "dry_run": dry_run}
    if dry_run:
        return out
    sess = session(profile, region)
    s3 = sess.client("s3")
    if not bucket_exists(s3, art):
        raise RuntimeError(f"no existe {art}: ejecute `cg3 bootstrap --env {names.env}`")
    check_target_conflicts(s3, names, cfg)
    r = s3.put_object(Bucket=art, Key=key, Body=cfg_path.read_bytes())
    out["version_id"] = r.get("VersionId")
    if ddl:
        db = cfg["target"].get("catalog", {}).get("database") or names.landing_db
        out["ddl_estado"] = run_athena(sess.client("athena"), ddl, names.workgroup, db)
    return out


def run_athena(athena, sql: str, workgroup: str, database: str, timeout_s: int = 60) -> str:
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=workgroup,
                                       QueryExecutionContext={"Database": database})["QueryExecutionId"]
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        st = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            if st["State"] != "SUCCEEDED":
                raise RuntimeError(f"Athena {st['State']}: {st.get('StateChangeReason', '')}")
            return st["State"]
        time.sleep(1)
    raise TimeoutError("Athena no terminó a tiempo")


# ---------------------------------------------------------------- run manual
def invoke_planner(names: Names, tabla: str, *, profile=None, region=None, partition_key=None, force=False,
                   dry_run=False) -> dict:
    payload = {"tabla": tabla, "dry_run": dry_run}
    if partition_key:
        payload.update(partition_key=partition_key, force=force)
    lam = session(profile, region).client("lambda")
    r = lam.invoke(FunctionName=names.planner_function, Payload=json.dumps(payload).encode())
    body = json.loads(r["Payload"].read())
    if r.get("FunctionError"):
        raise RuntimeError(f"el Planner falló: {body}")
    return body


# ---------------------------------------------------------------- operación: history / rollback
import re as _re

_TABLA = _re.compile(r"^[a-z][a-z0-9_]{1,62}$")


def _check_tabla(tabla: str) -> str:
    if not _TABLA.match(tabla):
        raise ValueError(f"nombre de tabla inválido: '{tabla}'")
    return tabla


def config_key(tabla: str) -> str:
    return f"cg3/config/ingestas/{_check_tabla(tabla)}/config.yaml"


def config_history(s3, names: Names, tabla: str, limit: int = 20) -> list[dict]:
    key = config_key(tabla)
    r = s3.list_object_versions(Bucket=names.bucket("artifacts"), Prefix=key)
    vs = [v for v in r.get("Versions", []) if v["Key"] == key]
    vs.sort(key=lambda v: v["LastModified"], reverse=True)
    return [{"version_id": v["VersionId"], "last_modified": v["LastModified"].isoformat(), "size": v["Size"],
             "is_latest": v["IsLatest"]} for v in vs[:limit]]


def rollback_config(s3, names: Names, tabla: str, version_id: str, *, dry_run: bool = True) -> dict:
    """Restaura una versión anterior de la config (crea una versión nueva; el historial se conserva)."""
    import yaml

    from cg3.config import schema_errors, semantic_checks
    bucket, key = names.bucket("artifacts"), config_key(tabla)
    body = s3.get_object(Bucket=bucket, Key=key, VersionId=version_id)["Body"].read().decode("utf-8")
    cfg = yaml.safe_load(substitute_vars(body, names.project, names.env))
    errs = schema_errors(cfg) if isinstance(cfg, dict) else ["YAML inválido"]
    if not errs:
        errs = semantic_checks(cfg)[0]
    if errs:
        raise ValueError("la versión indicada no valida con el schema actual: " + "; ".join(errs))
    out = {"bucket": bucket, "key": key, "restaurada": version_id, "dry_run": dry_run}
    if not dry_run:
        r = s3.copy_object(Bucket=bucket, Key=key, CopySource={"Bucket": bucket, "Key": key, "VersionId": version_id})
        out["version_nueva"] = r.get("VersionId")
    return out


# ---------------------------------------------------------------- operación: status (solo S3)
def status_data(s3, names: Names, tabla: str | None = None, max_attempts: int = 3) -> list[dict]:
    """Resumen por tabla leyendo estado en S3 (sin Athena): 3 listados + los objetos de intentos y locks."""
    b = names.buckets
    pag = lambda bucket, prefix: (o for p in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)  # noqa: E731
                                  for o in p.get("Contents", []))
    tablas = set()
    for o in pag(b["artifacts"], "cg3/config/ingestas/"):
        parts = o["Key"].split("/")
        if len(parts) >= 5 and parts[-1] == "config.yaml":
            tablas.add(parts[3])
    if tabla:
        _check_tabla(tabla)
        tablas &= {tabla} if tabla in tablas else set()
    info = {t: {"tabla": t, "particiones": 0, "ultimo_manifiesto": None, "ultimo_lanzamiento": None,
                "en_curso": [], "detenidas": [], "reintentando": []} for t in sorted(tablas)}

    def get(key):
        return json.loads(s3.get_object(Bucket=b["logs_qa"], Key=key)["Body"].read())
    state_objs = list(pag(b["logs_qa"], "cg3/state/"))
    ingested = {(o["Key"].split("/")[2], o["Key"].split("/")[-1][:-5]) for o in state_objs
                if len(o["Key"].split("/")) == 4 and not o["Key"].split("/")[-1].startswith("_")}   # (tabla, partition_key) con manifiesto
    for o in state_objs:
        parts = o["Key"].split("/")                       # cg3/state/<tabla>/<archivo> | .../_attempts/<pk>.json
        if len(parts) < 4 or parts[2] not in info:
            continue
        rec, name = info[parts[2]], parts[-1]
        if len(parts) == 4 and name == "_last_launch.json":
            rec["ultimo_lanzamiento"] = get(o["Key"]).get("at")
        elif len(parts) == 4 and not name.startswith("_"):
            rec["particiones"] += 1
            lm = o["LastModified"].isoformat()
            rec["ultimo_manifiesto"] = max(rec["ultimo_manifiesto"] or "", lm)
        elif len(parts) == 5 and parts[3] == "_attempts":
            if (parts[2], name[:-5]) in ingested:
                continue                                    # ya se ingestó: los intentos previos están obsoletos (el Planner los limpia)
            a = get(o["Key"])
            (rec["detenidas"] if a["attempts"] >= max_attempts else rec["reintentando"]).append(
                {"partition_key": name[:-5], "intentos": a["attempts"], "ultimo": a["last_attempt"]})
    for o in pag(b["logs_qa"], "cg3/locks/"):
        parts = o["Key"].split("/")
        if len(parts) == 4 and parts[2] in info:
            desde = get(o["Key"]).get("created_at")
            try:
                edad = int((datetime.now(timezone.utc) - datetime.strptime(desde, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() // 60)
            except (TypeError, ValueError):
                edad = None
            info[parts[2]]["en_curso"].append({"partition_key": parts[3][:-5], "desde": desde, "minutos": edad})
    return list(info.values())


# ---------------------------------------------------------------- operación: consultas Athena (metrics / runs recientes)
def athena_rows(athena, sql: str, workgroup: str, database: str, timeout_s: int = 90) -> list[dict]:
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=workgroup,
                                       QueryExecutionContext={"Database": database})["QueryExecutionId"]
    t0 = time.time()
    while True:
        st = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if st["State"] == "SUCCEEDED":
            break
        if st["State"] in ("FAILED", "CANCELLED"):
            raise RuntimeError(f"Athena {st['State']}: {st.get('StateChangeReason', '')}")
        if time.time() - t0 > timeout_s:
            raise TimeoutError("Athena no terminó a tiempo")
        time.sleep(1)
    rows, header = [], None
    for page in athena.get_paginator("get_query_results").paginate(QueryExecutionId=qid):
        for r in page["ResultSet"]["Rows"]:
            vals = [c.get("VarCharValue") for c in r["Data"]]
            if header is None:
                header = vals
            else:
                rows.append(dict(zip(header, vals)))
    return rows


def metrics_queries(tabla: str, days: int) -> dict[str, str]:
    """SQL de resumen para `cg3 metrics`. `tabla` y `days` están validados (sin interpolación libre)."""
    _check_tabla(tabla)
    days = int(days)
    if not 1 <= days <= 365:
        raise ValueError("--last debe estar entre 1 y 365 días")
    since = f"fecha >= date_add('day', -{days}, current_date)"
    return {
        "ingestas": f"SELECT fecha, count(*) AS ingestas, sum(rows_in) AS filas_leidas, sum(rows_out) AS filas_validas, "
                    f"sum(rows_rejected) AS rechazadas, count_if(estado <> 'SUCCEEDED') AS fallidas "
                    f"FROM run_tables WHERE tabla = '{tabla}' AND {since} GROUP BY fecha ORDER BY fecha DESC",
        "violaciones": f"SELECT fecha, particion, rule, \"column\" AS columna, value, threshold, severity "
                       f"FROM quality_results WHERE tabla = '{tabla}' AND status = 'VIOLATION' AND {since} "
                       f"ORDER BY fecha DESC, particion LIMIT 30",
        "nulos": f"SELECT columna, max(null_pct) AS max_null_pct, max(empty_count) AS max_vacios "
                 f"FROM ingesta_metrics WHERE tabla = '{tabla}' AND {since} GROUP BY columna "
                 f"HAVING max(null_pct) > 0 ORDER BY 2 DESC LIMIT 15",
    }


def recent_runs(athena, names: Names, tabla: str, days: int = 3, limit: int = 15) -> list[dict]:
    _check_tabla(tabla)
    sql = (f"SELECT created_at, particion, estado, rows_out, rows_rejected, quality_status, error FROM run_tables "
           f"WHERE tabla = '{tabla}' AND fecha >= date_add('day', -{int(days)}, current_date) "
           f"ORDER BY created_at DESC LIMIT {int(limit)}")
    return athena_rows(athena, sql, names.workgroup, names.metrics_db)
