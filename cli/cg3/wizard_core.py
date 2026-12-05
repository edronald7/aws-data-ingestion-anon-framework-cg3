"""Lógica del asistente de instalación (sin interfaz): requisitos, estado, instalación y desinstalación.

La GUI (`cg3.wizard`) solo orquesta estas funciones. Todo recibe un objeto `Clients` para poder probarse con fakes.
Los buckets **nunca** se borran: el asistente solo los lista para que el usuario los elimine manualmente.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from cg3 import aws, build
from cg3.buckets import ROLES, Names, check_project
from cg3.settings import tomllib

# Acciones que necesita quien instala/desinstala (se comprueban por simulación de políticas cuando es posible)
REQUIRED_ACTIONS = [
    "s3:CreateBucket", "s3:PutBucketVersioning", "s3:PutEncryptionConfiguration", "s3:PutBucketPublicAccessBlock",
    "s3:PutObject", "s3:GetObject", "s3:ListBucket", "s3:PutLifecycleConfiguration", "s3:PutBucketNotification",
    "cloudformation:CreateStack", "cloudformation:UpdateStack", "cloudformation:DeleteStack",
    "cloudformation:DescribeStacks", "cloudformation:ListStackResources",
    "iam:CreateRole", "iam:DeleteRole", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:AttachRolePolicy",
    "iam:DetachRolePolicy", "iam:PassRole", "iam:GetRole",
    "lambda:CreateFunction", "lambda:UpdateFunctionCode", "lambda:DeleteFunction", "lambda:PutFunctionConcurrency",
    "lambda:AddPermission", "lambda:InvokeFunction",
    "glue:CreateDatabase", "glue:DeleteDatabase", "glue:CreateJob", "glue:DeleteJob", "glue:GetJobs", "glue:GetTags",
    "athena:CreateWorkGroup", "athena:DeleteWorkGroup", "athena:StartQueryExecution",
    "scheduler:CreateSchedule", "scheduler:DeleteSchedule",
    "events:PutRule", "events:DeleteRule", "events:PutTargets", "events:RemoveTargets",
    "sns:CreateTopic", "sns:DeleteTopic", "sns:SetTopicAttributes", "sns:Subscribe",
    "logs:DeleteLogGroup",
]

# Recursos que crea el stack (id lógico de infra/bootstrap.yaml -> etiqueta); se muestran aunque aún no existan
EXPECTED_STACK_RESOURCES = [
    ("PlannerFunction", "Lambda del Planner"),
    ("PlannerCycle", "Ciclo del Planner (EventBridge Scheduler)"),
    ("AlertsTopic", "Topic de alertas (SNS)"),
    ("LandingDatabase", "Base de Glue de landing"),
    ("MetricsDatabase", "Base de Glue de métricas"),
    ("AthenaWorkGroup", "Workgroup de Athena"),
    ("GlueJobRole", "Rol IAM del job de Glue"),
    ("PlannerRole", "Rol IAM del Planner"),
    ("SchedulerRole", "Rol IAM del Scheduler"),
    ("GlueFailureRule", "Regla de fallas de Glue (EventBridge)"),
    ("ArtifactsBucketPolicy", "Política que protege el código en el bucket de artefactos"),
]
_LABELS = {"AWS::Lambda::Function": "Lambda", "AWS::Scheduler::Schedule": "Ciclo (Scheduler)", "AWS::SNS::Topic": "Topic SNS",
           "AWS::Glue::Database": "Base de Glue", "AWS::Athena::WorkGroup": "Workgroup Athena",
           "AWS::IAM::Role": "Rol IAM", "AWS::Events::Rule": "Regla EventBridge"}
STACK_OK = {"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"}
_RUNNING = {"STARTING", "RUNNING", "STOPPING", "WAITING"}


class WizardError(RuntimeError):
    pass


@dataclass
class Clients:
    sts: object
    iam: object
    s3: object
    cfn: object
    glue: object
    athena: object
    logs: object
    region: str = ""
    partition: str = "aws"
    sm: object = None            # Secrets Manager (solo lo usa la anonimización: versiones de llave, nunca valores)


def make_clients(sess) -> Clients:
    return Clients(sts=sess.client("sts"), iam=sess.client("iam"), s3=sess.client("s3"), cfn=sess.client("cloudformation"),
                   glue=sess.client("glue"), athena=sess.client("athena"),
                   logs=sess.client("logs"), region=sess.region_name or "", sm=sess.client("secretsmanager"))


# ------------------------------------------------------------------ requisitos
def whoami(c: Clients) -> dict:
    r = c.sts.get_caller_identity()
    return {"account": r["Account"], "arn": r["Arn"]}


def _policy_source_arn(c: Clients, arn: str) -> str | None:
    if arn.endswith(":root"):
        return None
    if ":assumed-role/" in arn:
        name = arn.split(":assumed-role/")[1].split("/")[0]
        try:
            return c.iam.get_role(RoleName=name)["Role"]["Arn"]          # incluye el path real (p. ej. roles de SSO)
        except Exception:
            return f"arn:{arn.split(':')[1]}:iam::{arn.split(':')[4]}:role/{name}"
    return arn


def check_permissions(c: Clients, arn: str, actions: list[str] | None = None) -> dict:
    """Estimación por simulación de políticas. state: ok | denied | unknown (no se pudo simular)."""
    actions = actions or REQUIRED_ACTIONS
    src = _policy_source_arn(c, arn)
    if src is None:
        return {"state": "ok", "missing": [], "detail": "Cuenta raíz: sin restricciones de IAM"}
    missing: list[str] = []
    try:
        for i in range(0, len(actions), 40):
            chunk = actions[i:i + 40]
            r = c.iam.simulate_principal_policy(PolicySourceArn=src, ActionNames=chunk, ResourceArns=["*"])
            missing += [e["EvalActionName"] for e in r["EvaluationResults"] if e["EvalDecision"] != "allowed"]
    except Exception as e:
        return {"state": "unknown", "missing": [], "detail": "No se pudo simular la política (¿falta iam:SimulatePrincipalPolicy?): "
                f"{type(e).__name__}. Los permisos se comprobarán al ejecutar."}
    if missing:
        return {"state": "denied", "missing": missing,
                "detail": f"Faltan {len(missing)} de {len(actions)} acciones (la simulación no considera SCP ni límites de permisos)"}
    return {"state": "ok", "missing": [], "detail": f"Las {len(actions)} acciones necesarias están permitidas (estimación)"}


# ------------------------------------------------------------------ cg3.toml
def render_toml(example_text: str, *, project: str, region: str = "", profile: str = "", alert_email: str = "",
                cycle_minutes: int | None = None) -> str:
    """Genera cg3.toml a partir de la plantilla `cg3.toml.example`, ajustando solo los valores indicados."""
    check_project(project)
    text = re.sub(r'(?m)^project\s*=.*$', f'project = "{project}"', example_text, count=1)
    if region:
        text = re.sub(r'(?m)^#?\s*region\s*=.*$', f'region = "{region}"', text, count=1)
    if profile:
        text = re.sub(r'(?m)^#\s*profile\s*=.*$', f'profile = "{profile}"', text, count=1)
    if alert_email:
        text = re.sub(r'(?m)^#\s*alert_email\s*=.*$', f'alert_email = "{alert_email}"', text, count=1)
    if cycle_minutes:
        text = re.sub(r'(?m)^#\s*cycle_minutes\s*=.*$', f'cycle_minutes = {int(cycle_minutes)}', text, count=1)
    parsed = tomllib.loads(text)                                      # valida que el resultado sea TOML correcto
    if parsed.get("project") != project:
        raise WizardError("la plantilla cg3.toml.example no tiene la línea `project = ...`")
    return text


def write_toml(path: Path, text: str, overwrite: bool = False) -> Path:
    if path.exists() and not overwrite:
        raise WizardError(f"{path} ya existe")
    path.write_text(text, encoding="utf-8")
    return path


# ------------------------------------------------------------------ estado
@dataclass
class Item:
    group: str
    label: str
    ok: bool | None          # True = ✔, False = ✘, None = informativo / en curso
    detail: str = ""


def owned_jobs(c: Clients, names: Names, account: str) -> list[str]:
    """Jobs de Glue creados por el Planner para este proyecto y ambiente (por sus tags cg3:project / cg3:env)."""
    out = []
    for page in c.glue.get_paginator("list_jobs").paginate():
        for name in page.get("JobNames", []):
            if not name.startswith("cg3_ingest_"):
                continue
            arn = f"arn:{c.partition}:glue:{c.region}:{account}:job/{name}"
            tags = c.glue.get_tags(ResourceArn=arn).get("Tags", {})
            if tags.get("cg3:project") == names.project and tags.get("cg3:env") == names.env:
                out.append(name)
    return out


def _stack_resources(c: Clients, name: str) -> list[dict]:
    out = []
    for page in c.cfn.get_paginator("list_stack_resources").paginate(StackName=name):
        out += page.get("StackResourceSummaries", [])
    return out


def installed_status(names: Names, c: Clients, toml_path: Path | None, account: str = "") -> tuple[list[Item], dict]:
    items: list[Item] = []
    b = names.buckets
    items.append(Item("Local", "Archivo cg3.toml", bool(toml_path and toml_path.exists()),
                      str(toml_path) if toml_path and toml_path.exists() else "aún no creado"))
    for role in ("artifacts", "input", "landing", "logs_qa"):
        ok = aws.bucket_exists(c.s3, b[role])
        items.append(Item("Buckets", b[role], ok, "existe" if ok else "no existe"))
    code = [f"{aws.CODE}/planner/planner.zip", f"{aws.CODE}/glue/cg3job.zip", f"{aws.CODE}/glue/cg3_ingest.py"]
    have = 0
    if aws.bucket_exists(c.s3, b["artifacts"]):
        for k in code:
            try:
                c.s3.head_object(Bucket=b["artifacts"], Key=k)
                have += 1
            except Exception:
                pass
    items.append(Item("Código", "Artefactos subidos (Planner y job de Glue)", have == len(code), f"{have}/{len(code)}"))

    stack = aws.stack_exists(c.cfn, names.stack)
    st = stack["StackStatus"] if stack else None
    items.append(Item("Stack", f"Stack CloudFormation {names.stack}", None if (st and st.endswith("IN_PROGRESS")) else (st in STACK_OK),
                      st or "no existe"))
    live = {r["LogicalResourceId"]: r for r in (_stack_resources(c, names.stack) if stack else [])}
    for logical, label in EXPECTED_STACK_RESOURCES:
        r = live.get(logical)
        if r:
            ok = r["ResourceStatus"].endswith("_COMPLETE") and not r["ResourceStatus"].startswith("DELETE")
            items.append(Item("Recursos del stack", f"{label}: {r.get('PhysicalResourceId', '')}", ok, r["ResourceStatus"]))
        else:
            items.append(Item("Recursos del stack", label, False, "no existe"))
    n_tables = 0
    try:
        for page in c.glue.get_paginator("get_tables").paginate(DatabaseName=names.metrics_db):
            n_tables += len(page.get("TableList", []))
    except Exception:
        n_tables = 0
    items.append(Item("Datos", f"Tablas de métricas en {names.metrics_db}", n_tables >= 4, f"{n_tables}/4"))
    jobs = owned_jobs(c, names, account) if account else []
    items.append(Item("Jobs", "Jobs de Glue creados por el Planner", None, f"{len(jobs)}" + (": " + ", ".join(jobs[:5]) if jobs else "")))

    required = [i for i in items if i.group in ("Buckets", "Código", "Stack", "Recursos del stack", "Datos")]
    installed = all(i.ok for i in required)
    partial = (not installed) and any(i.ok for i in required)
    return items, {"installed": installed, "partial": partial, "stack_status": st}


# ------------------------------------------------------------------ instalar
def install(names: Names, sess, repo: Path, *, alert_email: str = "", cycle_minutes: int = 15, marker_rule: bool = False,
            progress: Callable[[str], None] | None = None, build_force: bool = False) -> dict:
    say = progress or (lambda m: None)
    dist = build.ensure_artifacts(repo, say, force=build_force)
    res = aws.bootstrap(names, dist=dist, alert_email=alert_email, cycle_minutes=cycle_minutes, marker_rule=marker_rule,
                        dry_run=False, progress=say, session_obj=sess)
    say("Instalación terminada.")
    return res


# ------------------------------------------------------------------ desinstalar
def pending_buckets(names: Names, c: Clients) -> list[dict]:
    """Buckets que cg3 NO elimina. `managed`: lo creó cg3 (los demás los gestiona otro proceso)."""
    out = []
    for role in ROLES:
        n = names.buckets[role]
        if aws.bucket_exists(c.s3, n):
            out.append({"role": role, "name": n, "managed": role not in ("staging", "analytics")})
    return out


def manual_bucket_instructions(buckets: list[dict]) -> str:
    lines = ["Los buckets NO se eliminan automáticamente. Para borrarlos hágalo usted, tras copiar lo que necesite:", ""]
    for b in buckets:
        lines.append(f"  • {b['name']}" + ("" if b["managed"] else "   (no lo gestiona cg3: capa de staging o analytics, fuera del stack de ingesta)"))
    lines += ["", "En la consola de S3: seleccione el bucket → «Vaciar» → «Eliminar» (si tiene versioning, vacíe también las versiones).",
              "Con la AWS CLI (irreversible):", "  aws s3 rb s3://<bucket> --force      # no borra versiones: en buckets versionados use la consola"]
    return "\n".join(lines)


def uninstall_plan(names: Names, c: Clients, account: str) -> dict:
    stack = aws.stack_exists(c.cfn, names.stack)
    return {"jobs": owned_jobs(c, names, account), "stack": names.stack if stack else None,
            "stack_resources": [f"{_LABELS.get(r['ResourceType'], r['ResourceType'])}: {r.get('PhysicalResourceId', '')}"
                                for r in (_stack_resources(c, names.stack) if stack else [])
                                if r["ResourceType"] in _LABELS],
            "log_group": f"/aws/lambda/{names.planner_function}", "buckets": pending_buckets(names, c)}


def uninstall(names: Names, c: Clients, account: str, progress: Callable[[str], None] | None = None) -> dict:
    """Elimina jobs de Glue del proyecto, el stack (Lambda, Scheduler, SNS, roles, bases de Glue con sus tablas, workgroup,
    reglas) y el log group de la Lambda. NO toca ningún bucket."""
    say = progress or (lambda m: None)
    for j in owned_jobs(c, names, account):                       # no se desinstala con ejecuciones en curso
        runs = c.glue.get_job_runs(JobName=j, MaxResults=10).get("JobRuns", [])
        active = [r for r in runs if r.get("JobRunState") in _RUNNING]
        if active:
            raise WizardError(f"el job {j} tiene {len(active)} ejecución(es) activa(s); espere a que terminen y reintente")

    # 1) el stack primero: así el ciclo del Planner deja de existir y no puede volver a crear jobs
    deleted_stack = False
    if aws.stack_exists(c.cfn, names.stack):
        say(f"Eliminando el stack {names.stack} (Lambda, Scheduler, SNS, roles, bases de Glue, Athena)… puede tardar unos minutos")
        c.cfn.delete_stack(StackName=names.stack)
        try:
            c.cfn.get_waiter("stack_delete_complete").wait(StackName=names.stack, WaiterConfig={"Delay": 10, "MaxAttempts": 90})
        except Exception as e:
            failed = [f"{r['LogicalResourceId']}: {r.get('ResourceStatusReason', '')}" for r in _stack_resources(c, names.stack)
                      if r["ResourceStatus"] == "DELETE_FAILED"]
            raise WizardError("la eliminación del stack falló: " + ("; ".join(failed) or f"{type(e).__name__}")) from e
        deleted_stack = True
    else:
        say("El stack no existe; nada que eliminar en CloudFormation.")

    # 2) los jobs de Glue creados por el Planner (se vuelven a listar: pudo crearse alguno durante la espera)
    jobs = owned_jobs(c, names, account)
    for j in jobs:
        say(f"Eliminando el job de Glue {j}…")
        c.glue.delete_job(JobName=j)

    log_group = f"/aws/lambda/{names.planner_function}"
    try:
        c.logs.delete_log_group(logGroupName=log_group)
        say(f"Eliminado el grupo de logs {log_group}.")
    except Exception:
        pass
    buckets = pending_buckets(names, c)
    say("Desinstalación terminada. Los buckets NO se eliminaron.")
    return {"jobs_deleted": jobs, "stack_deleted": deleted_stack, "buckets_pending": buckets}
