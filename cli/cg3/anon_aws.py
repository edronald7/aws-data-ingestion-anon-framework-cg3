"""Operaciones de `cg3 anon` que tocan AWS: bootstrap del stack, deploy de configs, llaves, ejecución manual y estado.

Usan la cadena de credenciales por defecto (~/.aws). Nada de aquí LEE valores de llave: los secretos se crean con bytes aleatorios y
solo el rol del job puede leerlos.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from cg3 import aws
from cg3.anonconfig import validate as validate_config
from cg3.anonddl import analytics_ddl
from cg3.anonlib import core
from cg3.buckets import Names, check_tabla, prefixes_overlap, substitute_vars
from cg3.tags import PLACEHOLDER

CODE = "cg3/code/anon"
CONFIG_PREFIX = "cg3/config/anonimizaciones/"
MAX_ATTEMPTS = 3
ORPHAN_LOCK_MIN = 130        # timeout por defecto (120) + margen del lock (10)


def config_key(nombre: str) -> str:
    return f"{CONFIG_PREFIX}{check_tabla(nombre)}/config.yaml"


ARTIFACT_KEYS = ("job_zip", "job_script", "trigger_zip", "template")


def artifact_files(dist: dict[str, Path]) -> dict[str, Path]:
    return {f"{CODE}/cg3anon.zip": dist["job_zip"], f"{CODE}/cg3_anon.py": dist["job_script"],
            f"{CODE}/anon_trigger.zip": dist["trigger_zip"], "cg3/infra/anon.yaml": dist["template"]}


# ---------------------------------------------------------------- política de `artifacts` (si nadie la creó todavía)
def artifacts_policy(bucket: str, admin_arns: list[str], partition: str = "aws") -> dict:
    """Idéntica a la de `infra/bootstrap.yaml`: cg3/code/* y cg3/infra/* solo los escriben los administradores de la plataforma."""
    cond = {"ArnNotLike": {"aws:PrincipalArn": admin_arns}}
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "ProtectCodeAndTemplates", "Effect": "Deny", "Principal": "*",
         "Action": ["s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"],
         "Resource": [f"arn:{partition}:s3:::{bucket}/cg3/code/*", f"arn:{partition}:s3:::{bucket}/cg3/infra/*"], "Condition": cond},
        {"Sid": "ProtectThisPolicy", "Effect": "Deny", "Principal": "*", "Action": ["s3:PutBucketPolicy", "s3:DeleteBucketPolicy"],
         "Resource": f"arn:{partition}:s3:::{bucket}", "Condition": cond}]}


def ensure_artifacts_policy(s3, bucket: str, admin_arns: list[str], partition: str = "aws") -> str:
    """Crea la política solo si el bucket no tiene ninguna (si la creó `cg3 bootstrap`, se respeta). Devuelve 'creada' o 'existente'."""
    from botocore.exceptions import ClientError
    try:
        s3.get_bucket_policy(Bucket=bucket)
        return "existente"
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchBucketPolicy":
            raise
    s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps(artifacts_policy(bucket, admin_arns, partition)))
    return "creada"


# ---------------------------------------------------------------- bootstrap del stack
def stack_parameters(names: Names, existing: dict | None, s3, *, layers: tuple[str, ...], alert_email: str,
                     reconcile_minutes: int) -> list[dict]:
    """Si el stack ya existe se conservan los 'Create*' (si no, CFN intentaría borrar buckets que él creó)."""
    b = names.buckets
    prev = {p["ParameterKey"]: p["ParameterValue"] for p in (existing or {}).get("Parameters", [])}
    params = [{"ParameterKey": "Project", "ParameterValue": names.project}, {"ParameterKey": "Env", "ParameterValue": names.env},
              {"ParameterKey": "ArtifactsBucketName", "ParameterValue": b["artifacts"]},
              {"ParameterKey": "LandingBucketName", "ParameterValue": b["landing"]},
              {"ParameterKey": "StagingBucketName", "ParameterValue": b["staging"]},
              {"ParameterKey": "AnalyticsBucketName", "ParameterValue": b["analytics"]},
              {"ParameterKey": "LogsBucketName", "ParameterValue": b["logs_qa"]},
              {"ParameterKey": "AnalyticsDbName", "ParameterValue": names.analytics_db},
              {"ParameterKey": "AnonMetricsDbName", "ParameterValue": names.anon_metrics_db},
              {"ParameterKey": "SecretName", "ParameterValue": names.anon_secret},
              {"ParameterKey": "EnableLandingSource", "ParameterValue": "true" if "landing" in layers else "false"},
              {"ParameterKey": "EnableStagingSource", "ParameterValue": "true" if "staging" in layers else "false"}]
    for key, role, wanted in (("CreateStagingBucket", "staging", "staging" in layers), ("CreateAnalyticsBucket", "analytics", True),
                              ("CreateLogsBucket", "logs_qa", True)):
        if key in prev:
            val = prev[key]
        else:
            val = "true" if wanted and not aws.bucket_exists(s3, b[role]) else "false"
        params.append({"ParameterKey": key, "ParameterValue": val})
    params += [{"ParameterKey": "AlertEmail", "ParameterValue": alert_email},
               {"ParameterKey": "ReconcileMinutes", "ParameterValue": str(reconcile_minutes)}]
    return params


def metrics_statements(names: Names) -> list[str]:
    sql = (aws.REPO / "infra" / "anon_metrics_tables.sql").read_text(encoding="utf-8")
    sql = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))
    sql = sql.replace("{anon_metrics_db}", names.anon_metrics_db).replace("{logs_bucket}", names.bucket("logs_qa"))
    return [s.strip() for s in sql.split(";") if s.strip()]


def bootstrap(names: Names, *, profile=None, region=None, dist: dict[str, Path], layers: tuple[str, ...] = ("landing",),
              alert_email: str = "", reconcile_minutes: int = 30, dry_run: bool = True, progress=None, session_obj=None,
              artifacts_admins: list[str] | None = None) -> dict:
    if not layers or set(layers) - {"landing", "staging"}:
        raise ValueError("--layers: use landing, staging o ambas (separadas por coma)")
    b = names.buckets
    steps = [f"crear/asegurar el bucket {b['artifacts']} (versioning, cifrado, sin acceso público) y su política de código protegido si no existe",
             f"subir {len(ARTIFACT_KEYS)} artefactos a s3://{b['artifacts']}/{CODE}/ y cg3/infra/",
             f"crear/actualizar el stack {names.anon_stack}: capas de origen {', '.join(layers)}; buckets que crea si faltan: "
             f"{', '.join(b[r] for r in ('staging', 'analytics', 'logs_qa') if r != 'staging' or 'staging' in layers)}",
             f"actualizar el código de la Lambda {names.anon_function}",
             f"crear las tablas Athena de métricas en {names.anon_metrics_db} (anon_runs, anon_partitions, anon_columns)",
             f"siguiente paso: `cg3 anon keys init --env {names.env} --yes` (crea la versión 1 de la llave; nadie la ve)"]
    if dry_run:
        return {"dry_run": True, "steps": steps}
    missing = [str(dist.get(k, k)) for k in ARTIFACT_KEYS if k not in dist or not Path(dist[k]).exists()]
    if missing:
        raise FileNotFoundError("faltan artefactos (se construyen con anon/build.sh y anon/build_trigger.sh): " + ", ".join(missing))
    say = progress or (lambda m: None)
    sess = session_obj or aws.session(profile, region)
    s3, cfn, lam = sess.client("s3"), sess.client("cloudformation"), sess.client("lambda")
    if "landing" in layers and not aws.bucket_exists(s3, b["landing"]):
        raise RuntimeError(f"no existe el bucket de landing {b['landing']}: instale la ingesta o use --layers staging")
    say(f"Creando/asegurando el bucket {b['artifacts']}…")
    created = aws.ensure_artifacts_bucket(s3, b["artifacts"], sess.region_name)
    caller, account, partition = aws.caller_principal_arn(sess)
    admins = aws.admin_arn_list(caller, account, partition, artifacts_admins)
    say("Subiendo artefactos (job, trigger, plantilla)…")
    try:
        uploaded = aws.upload_artifacts(s3, b["artifacts"], artifact_files(dist), keep_existing=())
    except Exception as e:
        if "AccessDenied" in str(e):
            raise PermissionError(f"no puede escribir cg3/code/* en {b['artifacts']}: solo los administradores de la plataforma "
                                  f"(artifacts_admins). Rol actual: {caller}") from e
        raise
    # la política de código protegido se aplica DESPUÉS de subir: si no existía y la lista de administradores no incluyera a quien
    # despliega, el propio despliegue quedaría bloqueado a medias (la cuenta raíz y `artifacts_admins` siempre están incluidos)
    policy = ensure_artifacts_policy(s3, b["artifacts"], admins, partition)
    existing = aws.stack_exists(cfn, names.anon_stack)
    params = stack_parameters(names, existing, s3, layers=layers, alert_email=alert_email, reconcile_minutes=reconcile_minutes)
    say(f"{'Actualizando' if existing else 'Creando'} el stack {names.anon_stack} (puede tardar varios minutos)…")
    result = aws.deploy_stack(cfn, names.anon_stack, dist["template"].read_text(encoding="utf-8"), params, existing is not None)
    if existing is not None:
        say("Actualizando el código de la Lambda del trigger…")
        lam.update_function_code(FunctionName=names.anon_function, S3Bucket=b["artifacts"], S3Key=f"{CODE}/anon_trigger.zip")
    say("Creando las tablas Athena de métricas…")
    athena = sess.client("athena")
    for st in metrics_statements(names):
        aws.run_athena(athena, st, names.anon_workgroup, names.anon_metrics_db)
    outs = {o["OutputKey"]: o["OutputValue"] for o in aws.stack_exists(cfn, names.anon_stack).get("Outputs", [])}
    return {"dry_run": False, "artifacts_bucket_creado": created, "politica_artifacts": policy, "subidos": uploaded, "stack": result,
            "outputs": outs, "tablas_metricas": len(metrics_statements(names))}


# ---------------------------------------------------------------- llaves: un secreto por versión, nadie los lee
def key_versions(sm, names: Names) -> list[dict]:
    """Versiones existentes (solo nombres y fechas: ListSecrets no devuelve valores)."""
    prefix = names.anon_secret + "/"
    out = []
    for page in sm.get_paginator("list_secrets").paginate(Filters=[{"Key": "name", "Values": [prefix]}]):
        for s in page.get("SecretList", []):
            m = re.fullmatch(re.escape(prefix) + r"(\d+)", s["Name"])
            if m:
                out.append({"version": int(m.group(1)), "name": s["Name"], "created": s.get("CreatedDate"),
                            "kms": s.get("KmsKeyId")})
    return sorted(out, key=lambda x: x["version"])


def _read_deny(job_role_arn: str) -> dict:
    return {"Sid": "OnlyTheAnonJobReadsTheValue", "Effect": "Deny", "Principal": "*", "Action": "secretsmanager:GetSecretValue",
            "Resource": "*", "Condition": {"ArnNotEquals": {"aws:PrincipalArn": job_role_arn}}}


def secret_policy(job_role_arn: str, immutable: bool = False) -> dict:
    """Solo el rol del job puede LEER el valor: ni administradores de IAM ni la cuenta raíz (el límite lo pone quien edita la política).
    Con `immutable` además NADIE puede cambiar el valor ni la política: una versión de llave nunca se modifica (rotar = crear otra), así
    que reemplazar una llave por otra a escondidas no es posible sin borrar el secreto."""
    st = [_read_deny(job_role_arn)]
    if immutable:
        st.append({"Sid": "VersionsNeverChange", "Effect": "Deny", "Principal": "*",
                   "Action": ["secretsmanager:PutSecretValue", "secretsmanager:UpdateSecret", "secretsmanager:PutResourcePolicy",
                              "secretsmanager:DeleteResourcePolicy", "secretsmanager:RestoreSecret", "secretsmanager:ReplicateSecretToRegions"],
                   "Resource": "*"})
    return {"Version": "2012-10-17", "Statement": st}


def create_key_version(sess, names: Names, version: int) -> dict:
    """Crea el secreto de la versión con 32 bytes aleatorios. El valor NO se imprime ni se devuelve.

    Orden seguro: (1) secreto VACÍO, (2) política que restringe la lectura, (3) valor, (4) política que lo vuelve inmutable. Así nunca
    existe un instante con el valor y sin restricción de lectura. Si algo falla a medias, se borra el secreto recién creado."""
    _, keys, _ = core()
    ident = sess.client("sts").get_caller_identity()
    partition = ident["Arn"].split(":")[1]
    job_role = f"arn:{partition}:iam::{ident['Account']}:role/{names.anon_job_role}"
    sm = sess.client("secretsmanager")
    name = keys.version_secret_name(names.anon_secret, version)
    sm.create_secret(Name=name, KmsKeyId=names.anon_key_alias,
                     Description=f"cg3 anonimizacion {names.project}-{names.env}: llave version {version} (no se muestra)",
                     Tags=[{"Key": "cg3:project", "Value": names.project}, {"Key": "cg3:env", "Value": names.env},
                           {"Key": "cg3:key_version", "Value": str(version)}])
    try:
        sm.put_resource_policy(SecretId=name, ResourcePolicy=json.dumps(secret_policy(job_role)), BlockPublicPolicy=True)
        sm.put_secret_value(SecretId=name, SecretString=keys.new_version_secret(version))
        sm.put_resource_policy(SecretId=name, ResourcePolicy=json.dumps(secret_policy(job_role, immutable=True)), BlockPublicPolicy=True)
    except Exception:
        try:
            sm.delete_secret(SecretId=name, ForceDeleteWithoutRecovery=True)       # el secreto recién creado, sin valor útil o a medias
        except Exception:
            pass
        raise
    return {"version": version, "secreto": name, "kms": names.anon_key_alias}


def keys_plan(sess, names: Names, rotate: bool) -> tuple[int, list[dict]]:
    """(versión a crear, versiones existentes). `init` exige que no haya ninguna; `rotate`, que haya al menos una."""
    ex = key_versions(sess.client("secretsmanager"), names)
    if rotate and not ex:
        raise ValueError("no hay versiones de llave: use `cg3 anon keys init`")
    if not rotate and ex:
        raise ValueError(f"ya existen versiones de llave {[e['version'] for e in ex]}: use `cg3 anon keys rotate` para agregar la siguiente")
    return (ex[-1]["version"] + 1 if ex else 1), ex


def key_policy_ok(sm, names: Names, name: str) -> bool | None:
    """True si el secreto tiene la política que restringe la lectura (None si no se puede consultar)."""
    try:
        text = sm.get_resource_policy(SecretId=name).get("ResourcePolicy")
    except Exception:
        return None
    return bool(text) and "OnlyTheAnonJobReadsTheValue" in text


# ---------------------------------------------------------------- deploy de una config
def check_target_conflicts(s3, names: Names, cfg: dict) -> None:
    """Su destino no puede solaparse con el de otra anonimización ya desplegada."""
    import yaml
    _, _, plan = core()
    mine = plan.target_root(cfg)
    art = names.bucket("artifacts")
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=art, Prefix=CONFIG_PREFIX):
        for o in page.get("Contents", []):
            parts = o["Key"].split("/")
            if len(parts) != 5 or parts[-1] != "config.yaml" or parts[3] == cfg["nombre"]:
                continue
            try:
                other = yaml.safe_load(substitute_vars(s3.get_object(Bucket=art, Key=o["Key"])["Body"].read().decode("utf-8"),
                                                       names.project, names.env))
                theirs = plan.target_root(other)
            except Exception:
                continue                                        # una config ajena rota no impide desplegar la propia
            if prefixes_overlap(mine, theirs):
                raise ValueError(f"target.prefix '{mine}' se solapa con el de '{parts[3]}' ('{theirs}'): "
                                 "dos anonimizaciones no pueden escribir en el mismo destino")
            if other.get("target", {}).get("catalog", {}).get("table") == cfg["target"]["catalog"]["table"]:
                raise ValueError(f"la tabla '{cfg['target']['catalog']['table']}' ya la usa '{parts[3]}': cada anonimización necesita la suya")


def deploy_config(cfg_path: Path, cfg: dict, names: Names, *, profile=None, region=None, with_ddl: bool = True,
                  dry_run: bool = True, session_obj=None) -> dict:
    errs, _ = validate_config(cfg)
    if errs:
        raise ValueError("la config no valida: " + "; ".join(errs))
    pend = [k for k, v in cfg["tags"].items() if v == PLACEHOLDER]
    if pend:
        raise ValueError(f"tags pendientes ({PLACEHOLDER}): {pend}")
    art, key = names.bucket("artifacts"), config_key(cfg["nombre"])
    ddl = analytics_ddl(cfg, names) if with_ddl else None
    out = {"bucket": art, "key": key, "ddl": ddl, "dry_run": dry_run, "key_version": cfg["privacy"]["key_version"]}
    if dry_run:
        return out
    sess = session_obj or aws.session(profile, region)
    s3 = sess.client("s3")
    if not aws.bucket_exists(s3, art):
        raise RuntimeError(f"no existe {art}: ejecute `cg3 anon bootstrap --env {names.env} --yes`")
    check_target_conflicts(s3, names, cfg)
    try:
        have = [v["version"] for v in key_versions(sess.client("secretsmanager"), names)]
        out["versiones_de_llave"] = have
        if have and cfg["privacy"]["key_version"] not in have:
            raise ValueError(f"privacy.key_version {cfg['privacy']['key_version']} no existe (hay {have}): "
                             "cree la versión con `cg3 anon keys rotate`")
    except ValueError:
        raise
    except Exception:
        out["versiones_de_llave"] = None                       # sin permiso para listar secretos: no se puede comprobar
    from cg3 import anontemplates
    body = anontemplates.expand_text(cfg_path.read_text(encoding="utf-8")).encode("utf-8")      # plantillas → pasos fijos de su versión
    r = s3.put_object(Bucket=art, Key=key, Body=body)
    out["version_id"] = r.get("VersionId")
    if ddl:
        out["ddl_estado"] = aws.run_athena(sess.client("athena"), ddl, names.anon_workgroup, names.analytics_db)
    return out


# ---------------------------------------------------------------- history / rollback
def config_history(s3, names: Names, nombre: str, limit: int = 20) -> list[dict]:
    key = config_key(nombre)
    r = s3.list_object_versions(Bucket=names.bucket("artifacts"), Prefix=key)
    vs = sorted((v for v in r.get("Versions", []) if v["Key"] == key), key=lambda v: v["LastModified"], reverse=True)
    return [{"version_id": v["VersionId"], "last_modified": v["LastModified"].isoformat(), "size": v["Size"],
             "is_latest": v["IsLatest"]} for v in vs[:limit]]


def rollback_config(s3, names: Names, nombre: str, version_id: str, *, dry_run: bool = True) -> dict:
    import yaml
    bucket, key = names.bucket("artifacts"), config_key(nombre)
    body = s3.get_object(Bucket=bucket, Key=key, VersionId=version_id)["Body"].read().decode("utf-8")
    cfg = yaml.safe_load(substitute_vars(body, names.project, names.env))
    errs = validate_config(cfg)[0] if isinstance(cfg, dict) else ["YAML inválido"]
    if errs:
        raise ValueError("la versión indicada no valida con el schema actual: " + "; ".join(errs))
    out = {"bucket": bucket, "key": key, "restaurada": version_id, "dry_run": dry_run}
    check_target_conflicts(s3, names, cfg)                      # como `deploy`: una versión vieja puede solaparse con un destino creado después
    if not dry_run:
        r = s3.copy_object(Bucket=bucket, Key=key, CopySource={"Bucket": bucket, "Key": key, "VersionId": version_id})
        out["version_nueva"] = r.get("VersionId")
    return out


# ---------------------------------------------------------------- run manual y estado
def invoke_trigger(names: Names, payload: dict, *, profile=None, region=None, session_obj=None) -> dict:
    lam = (session_obj or aws.session(profile, region)).client("lambda")
    r = lam.invoke(FunctionName=names.anon_function, Payload=json.dumps(payload).encode())
    body = json.loads(r["Payload"].read())
    if r.get("FunctionError"):
        raise RuntimeError(f"el trigger falló: {body}")
    return body


def status_data(s3, names: Names, nombre: str | None = None, now: datetime | None = None) -> list[dict]:
    """Estado por anonimización leyendo solo S3: configs, estados de éxito, intentos y locks."""
    now = now or datetime.now(timezone.utc)
    art, logs = names.bucket("artifacts"), names.bucket("logs_qa")

    def objs(bucket, prefix):
        return [o for p in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix) for o in p.get("Contents", [])]

    def get(bucket, key):
        try:
            return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        except Exception:
            return None
    nombres = sorted({o["Key"].split("/")[3] for o in objs(art, CONFIG_PREFIX)
                      if len(o["Key"].split("/")) == 5 and o["Key"].endswith("/config.yaml")})
    if nombre:
        check_tabla(nombre)
        nombres = [nombre] if nombre in nombres else []
    info = {n: {"nombre": n, "particiones": 0, "ultimo": None, "en_curso": [], "reintentando": [], "detenidas": []} for n in nombres}
    for o in objs(logs, "cg3/anon/state/"):
        parts = o["Key"].split("/")                                   # cg3/anon/state/<n>/<pk>.json
        if len(parts) == 5 and parts[3] in info:
            r = info[parts[3]]
            r["particiones"] += 1
            r["ultimo"] = max(r["ultimo"] or "", o["LastModified"].isoformat())
    for o in objs(logs, "cg3/anon/attempts/"):
        parts = o["Key"].split("/")                                   # cg3/anon/attempts/<n>/<pk>.json
        if len(parts) != 5 or parts[3] not in info:
            continue
        pk, a = parts[4][:-5], get(logs, o["Key"])
        st = get(logs, f"cg3/anon/state/{parts[3]}/{pk}.json")
        if not a or (st and st.get("fingerprint") == a.get("fingerprint")):
            continue                                                  # ya se anonimizó: intentos obsoletos
        (info[parts[3]]["detenidas"] if a["attempts"] >= MAX_ATTEMPTS else info[parts[3]]["reintentando"]).append(
            {"partition_key": pk, "intentos": a["attempts"], "ultimo": a["last_attempt"]})
    for o in objs(logs, "cg3/anon/locks/"):
        parts = o["Key"].split("/")
        if len(parts) == 5 and parts[3] in info:
            d = get(logs, o["Key"]) or {}
            try:
                edad = int((now - datetime.strptime(d["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() // 60)
            except (KeyError, TypeError, ValueError):
                edad = None
            info[parts[3]]["en_curso"].append({"partition_key": parts[4][:-5], "desde": d.get("created_at"), "minutos": edad})
    return list(info.values())


def recent_runs(athena, names: Names, nombre: str, days: int = 3, limit: int = 15) -> list[dict]:
    check_tabla(nombre)
    sql = (f"SELECT created_at, particion, estado, rows_in, rows_out, audit, unlisted_dropped, leak_findings, error FROM anon_partitions "
           f"WHERE nombre = '{nombre}' AND fecha >= date_add('day', -{int(days)}, current_date) ORDER BY created_at DESC LIMIT {int(limit)}")
    return aws.athena_rows(athena, sql, names.anon_workgroup, names.anon_metrics_db)
