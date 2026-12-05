"""Asistente de instalación: componentes (ingesta y anonimización), capas y estado de cada uno (sin interfaz).

Complementa `wizard_core` (que no cambia para la ingesta): aquí viven el modelo de componentes, la tabla de buckets (crear o usar),
el estado, la instalación y la desinstalación de la ANONIMIZACIÓN. Reglas que no se rompen:
- desinstalar NUNCA borra buckets, secretos de llave ni CMK (sin ellos los datos ya publicados no se pueden reproducir ni leer);
- los valores de las llaves nunca pasan por aquí: solo nombres, versiones y si el secreto tiene la política de lectura restringida;
- instalar la ingesta sola se comporta exactamente como antes.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from cg3 import anon_aws, aws, build
from cg3 import wizard_core as core
from cg3.buckets import Names
from cg3.wizard_core import Clients, Item, WizardError

LAYERS = ("landing", "staging")

# Recursos del stack `infra/anon.yaml` (id lógico -> etiqueta). Los que dependen de un parámetro se omiten si no aplican.
EXPECTED_ANON_RESOURCES = [
    ("AnonTriggerFunction", "Lambda del trigger"),
    ("AnonReconcile", "Reconcile (EventBridge Scheduler)"),
    ("AnonJobRole", "Rol IAM del job de Glue"),
    ("AnonTriggerRole", "Rol IAM del trigger"),
    ("AnonSchedulerRole", "Rol IAM del Scheduler"),
    ("SecretKey", "CMK de los secretos de llave"),
    ("DataKey", "CMK de los buckets staging y analytics"),
    ("AlertsTopic", "Tópico de alertas (SNS)"),
    ("GlueFailureRule", "Regla de fallas de Glue (EventBridge)"),
    ("TriggerDlq", "Cola de eventos fallidos (SQS)"),
    ("AnalyticsDatabase", "Base de Glue de analytics"),
    ("AnonMetricsDatabase", "Base de Glue de métricas de anonimización"),
    ("AnonWorkGroup", "Workgroup de Athena de la anonimización"),
]
OPTIONAL_RESOURCES = {"AnonMarkerRule": ("EnableMarkerRule", "Regla de marcadores de S3 (EventBridge)")}

# Acciones que se SUMAN a `core.REQUIRED_ACTIONS` cuando se instala o desinstala la anonimización
ANON_REQUIRED_ACTIONS = [
    "kms:CreateKey", "kms:CreateAlias", "kms:DeleteAlias", "kms:PutKeyPolicy", "kms:EnableKeyRotation", "kms:DescribeKey",
    "kms:TagResource", "kms:GenerateDataKey", "kms:Decrypt",
    "secretsmanager:CreateSecret", "secretsmanager:PutSecretValue", "secretsmanager:PutResourcePolicy",
    "secretsmanager:TagResource", "secretsmanager:DescribeSecret", "secretsmanager:ListSecrets",
    "sqs:CreateQueue", "sqs:DeleteQueue", "sqs:SetQueueAttributes", "sqs:GetQueueAttributes",
    "s3:PutBucketPolicy", "s3:GetBucketPolicy", "s3:PutBucketNotification",
    "glue:CreateTable", "glue:DeleteTable", "athena:GetQueryExecution",
]

_WRITERS = {   # rol -> (quién escribe, quién lee)
    "artifacts": ("administradores de plataforma (código) y equipos de datos (configs)", "Planner, trigger y jobs de Glue"),
    "input": ("productores externos", "Planner y job de ingesta"),
    "landing": ("job de ingesta", "ingesta, anonimización (camino 1) y curación"),
    "staging": ("curación externa", "anonimización (camino 2)"),
    "analytics": ("job de anonimización", "usuarios de datos"),
    "logs_qa": ("Planner, trigger y jobs", "equipos de datos (estado y métricas)"),
}


@dataclass(frozen=True)
class Components:
    ingesta: bool = True
    anon: bool = False
    layers: tuple[str, ...] = ("landing",)          # capas de origen de la anonimización
    create_key: bool = True                          # crear la versión 1 de la llave si no hay ninguna

    def __post_init__(self):
        if self.anon and (not self.layers or set(self.layers) - set(LAYERS)):
            raise ValueError("la anonimización necesita al menos una capa de origen: landing, staging o ambas")
        if not (self.ingesta or self.anon):
            raise ValueError("elija al menos un componente")


def required_actions(comp: Components) -> list[str]:
    out = list(core.REQUIRED_ACTIONS) if comp.ingesta else []
    out += [a for a in (core.REQUIRED_ACTIONS if comp.anon else []) if a not in out]
    if comp.anon:
        out += [a for a in ANON_REQUIRED_ACTIONS if a not in out]
    return out


# ------------------------------------------------------------------ buckets: crear o usar
def bucket_table(names: Names, c: Clients, comp: Components) -> list[dict]:
    """Una fila por bucket que usa la selección: nombre, si existe, qué ocurrirá y quién escribe y lee."""
    b = names.buckets
    roles = ["artifacts"]
    if comp.ingesta:
        roles += ["input", "landing"]
    elif comp.anon and "landing" in comp.layers:
        roles.append("landing")
    if comp.anon and "staging" in comp.layers:
        roles.append("staging")
    if comp.anon:
        roles.append("analytics")
    roles.append("logs_qa")
    creators = {"artifacts": "el CLI", "input": "la ingesta", "landing": "la ingesta", "logs_qa": "la ingesta" if comp.ingesta else "la anonimización",
                "staging": "la anonimización", "analytics": "la anonimización"}
    rows = []
    for role in roles:
        exists = aws.bucket_exists(c.s3, b[role])
        if exists:
            action = "usar"
        elif role == "landing" and not comp.ingesta:
            action = "falta"                         # la anonimización lo lee pero no lo crea
        else:
            action = "crear"
        w, r = _WRITERS[role]
        rows.append({"role": role, "name": b[role], "exists": exists, "action": action, "created_by": creators[role], "writer": w, "reader": r})
    return rows


def install_problems(names: Names, c: Clients, comp: Components) -> list[str]:
    """Motivos por los que la selección no se puede instalar tal cual (vacío = adelante)."""
    out = []
    if comp.anon and "landing" in comp.layers and not comp.ingesta and not aws.bucket_exists(c.s3, names.bucket("landing")):
        out.append(f"No existe el bucket de landing ({names.bucket('landing')}): instale también la ingesta o use solo la capa staging.")
    return out


# ------------------------------------------------------------------ estado
def owned_anon_jobs(c: Clients, names: Names, account: str) -> list[str]:
    out = []
    for page in c.glue.get_paginator("list_jobs").paginate():
        for name in page.get("JobNames", []):
            if not name.startswith("cg3_anon_"):
                continue
            arn = f"arn:{c.partition}:glue:{c.region}:{account}:job/{name}"
            tags = c.glue.get_tags(ResourceArn=arn).get("Tags", {})
            if tags.get("cg3:project") == names.project and tags.get("cg3:env") == names.env:
                out.append(name)
    return out


def _stack_info(c: Clients, name: str) -> tuple[dict | None, dict, dict]:
    st = aws.stack_exists(c.cfn, name)
    params = {p["ParameterKey"]: p["ParameterValue"] for p in (st or {}).get("Parameters", [])}
    outs = {o["OutputKey"]: o["OutputValue"] for o in (st or {}).get("Outputs", [])}
    return st, params, outs


def anon_status(names: Names, c: Clients, account: str = "", layers: tuple[str, ...] | None = None) -> tuple[list[Item], dict]:
    """Estado de la anonimización: buckets, código, stack y sus recursos, llaves (solo versiones) y tablas de métricas."""
    b = names.buckets
    stack, params, _ = _stack_info(c, names.anon_stack)
    enabled = tuple(x for x, k in (("landing", "EnableLandingSource"), ("staging", "EnableStagingSource")) if params.get(k) == "true") \
        or tuple(layers or ("landing",))
    items: list[Item] = []
    for role in ["artifacts", "analytics", "logs_qa", *enabled]:
        ok = aws.bucket_exists(c.s3, b[role])
        items.append(Item("Buckets", b[role], ok, "existe" if ok else "no existe"))
    code = [f"{anon_aws.CODE}/cg3anon.zip", f"{anon_aws.CODE}/cg3_anon.py", f"{anon_aws.CODE}/anon_trigger.zip", "cg3/infra/anon.yaml"]
    have = 0
    if aws.bucket_exists(c.s3, b["artifacts"]):
        for k in code:
            try:
                c.s3.head_object(Bucket=b["artifacts"], Key=k)
                have += 1
            except Exception:
                pass
    items.append(Item("Código", "Artefactos subidos (job, trigger y plantilla)", have == len(code), f"{have}/{len(code)}"))
    status = stack["StackStatus"] if stack else None
    items.append(Item("Stack", f"Stack CloudFormation {names.anon_stack}",
                      None if (status and status.endswith("IN_PROGRESS")) else (status in core.STACK_OK), status or "no existe"))
    live = {r["LogicalResourceId"]: r for r in (core._stack_resources(c, names.anon_stack) if stack else [])}
    expected = list(EXPECTED_ANON_RESOURCES) + [(lid, lbl) for lid, (param, lbl) in OPTIONAL_RESOURCES.items()
                                                if params.get(param, "true") == "true"]
    for logical, label in expected:
        r = live.get(logical)
        if r:
            ok = r["ResourceStatus"].endswith("_COMPLETE") and not r["ResourceStatus"].startswith("DELETE")
            items.append(Item("Recursos del stack", f"{label}: {r.get('PhysicalResourceId', '')}", ok, r["ResourceStatus"]))
        else:
            items.append(Item("Recursos del stack", label, False, "no existe"))
    versions: list[int] = []
    if c.sm is not None:
        try:
            vs = anon_aws.key_versions(c.sm, names)
            versions = [v["version"] for v in vs]
            restricted = [anon_aws.key_policy_ok(c.sm, names, v["name"]) for v in vs]
            items.append(Item("Llaves", f"Versiones de llave ({names.anon_secret}/<n>; los valores nunca se muestran)", bool(vs),
                              ", ".join(map(str, versions)) if vs else "ninguna: cree la versión 1 con `cg3 anon keys init`"))
            if vs:
                bad = [v for v, r in zip(versions, restricted) if r is False]
                items.append(Item("Llaves", "Lectura restringida al rol del job", None if any(r is None for r in restricted) else not bad,
                                  "todas" if not bad and None not in restricted else (f"SIN política en {bad}" if bad else "no se pudo consultar")))
        except Exception as e:
            items.append(Item("Llaves", "Versiones de llave", None, f"no se pudieron listar ({type(e).__name__})"))
    n_tables = 0
    try:
        for page in c.glue.get_paginator("get_tables").paginate(DatabaseName=names.anon_metrics_db):
            n_tables += len(page.get("TableList", []))
    except Exception:
        n_tables = 0
    items.append(Item("Datos", f"Tablas de métricas en {names.anon_metrics_db}", n_tables >= 3, f"{n_tables}/3"))
    jobs = owned_anon_jobs(c, names, account) if account else []
    items.append(Item("Jobs", "Jobs de Glue creados por el trigger", None, f"{len(jobs)}" + (": " + ", ".join(jobs[:5]) if jobs else "")))
    required = [i for i in items if i.group in ("Buckets", "Código", "Stack", "Recursos del stack", "Datos")]
    installed = all(i.ok for i in required)
    return items, {"installed": installed, "partial": (not installed) and any(i.ok for i in required), "stack_status": status,
                   "layers": list(enabled), "key_versions": versions, "has_key": bool(versions)}


def components_status(names: Names, c: Clients, toml_path: Path | None, account: str = "", comp: Components | None = None) -> dict:
    """{'ingesta': (items, info), 'anon': (items, info)}. La anonimización solo se evalúa si está seleccionada o ya hay stack."""
    out = {"ingesta": core.installed_status(names, c, toml_path, account)}
    if (comp and comp.anon) or aws.stack_exists(c.cfn, names.anon_stack):
        out["anon"] = anon_status(names, c, account, comp.layers if comp else None)
    return out


# ------------------------------------------------------------------ instalar
def ensure_first_key(sess, names: Names, say: Callable[[str], None]) -> dict:
    """Crea la versión 1 de la llave si no hay ninguna. Idempotente. Si la persona no puede (permisos), NO aborta la instalación:
    informa el comando. Nunca devuelve ni imprime el valor."""
    try:
        existing = anon_aws.key_versions(sess.client("secretsmanager"), names)
        if existing:
            return {"estado": "existente", "versiones": [v["version"] for v in existing]}
        say("Creando la versión 1 de la llave (32 bytes aleatorios; no se muestra)…")
        version, _ = anon_aws.keys_plan(sess, names, rotate=False)
        res = anon_aws.create_key_version(sess, names, version)
        return {"estado": "creada", "version": res["version"], "secreto": res["secreto"]}
    except Exception as e:
        msg = getattr(e, "response", {}).get("Error", {}).get("Message") or str(e)
        return {"estado": "omitida", "motivo": f"{type(e).__name__}: {msg}"[:300],
                "comando": f"cg3 anon keys init --env {names.env} --yes"}


def install_anon(names: Names, sess, repo: Path, *, layers: tuple[str, ...], alert_email: str = "", reconcile_minutes: int = 30,
                 create_key: bool = True, progress: Callable[[str], None] | None = None, build_force: bool = False,
                 artifacts_admins: list[str] | None = None) -> dict:
    say = progress or (lambda m: None)
    dist = build.ensure_anon_artifacts(repo, say, force=build_force)
    res = anon_aws.bootstrap(names, dist=dist, layers=tuple(layers), alert_email=alert_email, reconcile_minutes=reconcile_minutes,
                             dry_run=False, progress=say, session_obj=sess, artifacts_admins=artifacts_admins)
    res["llave"] = ensure_first_key(sess, names, say) if create_key else {"estado": "no_solicitada"}
    say("Anonimización instalada.")
    return res


def install_components(names: Names, sess, repo: Path, comp: Components, *, alert_email: str = "", cycle_minutes: int = 15,
                       marker_rule: bool = False, reconcile_minutes: int = 30, progress: Callable[[str], None] | None = None,
                       build_force: bool = False, artifacts_admins: list[str] | None = None) -> dict:
    """La ingesta primero (crea `landing`), luego la anonimización. Si la ingesta falla, la anonimización NO se intenta."""
    say = progress or (lambda m: None)
    out: dict = {}
    if comp.ingesta:
        say("== Ingesta ==")
        out["ingesta"] = core.install(names, sess, repo, alert_email=alert_email, cycle_minutes=cycle_minutes, marker_rule=marker_rule,
                                      progress=say, build_force=build_force)
    if comp.anon:
        say("== Anonimización ==")
        out["anonimizacion"] = install_anon(names, sess, repo, layers=comp.layers, alert_email=alert_email,
                                            reconcile_minutes=reconcile_minutes, create_key=comp.create_key, progress=say,
                                            build_force=build_force, artifacts_admins=artifacts_admins)
    return out


# ------------------------------------------------------------------ desinstalar
def anon_pending(names: Names, c: Clients, outputs: dict | None = None) -> dict:
    """Lo que la desinstalación NO borra: buckets con datos, secretos de llave y CMK retenidas."""
    b = names.buckets
    buckets = [{"role": r, "name": b[r]} for r in ("staging", "analytics", "logs_qa") if aws.bucket_exists(c.s3, b[r])]
    secrets = [v["name"] for v in anon_aws.key_versions(c.sm, names)] if c.sm is not None else []
    keys = [outputs[k] for k in ("SecretKeyArn", "DataKeyArn") if outputs and outputs.get(k)]
    return {"buckets": buckets, "secrets": secrets, "kms_keys": keys}


def anon_uninstall_plan(names: Names, c: Clients, account: str) -> dict:
    stack, _, outs = _stack_info(c, names.anon_stack)
    return {"jobs": owned_anon_jobs(c, names, account), "stack": names.anon_stack if stack else None,
            "stack_resources": [f"{core._LABELS.get(r['ResourceType'], r['ResourceType'])}: {r.get('PhysicalResourceId', '')}"
                                for r in (core._stack_resources(c, names.anon_stack) if stack else []) if r["ResourceType"] in core._LABELS],
            "log_group": f"/aws/lambda/{names.anon_function}", **anon_pending(names, c, outs)}


def anon_uninstall(names: Names, c: Clients, account: str, progress: Callable[[str], None] | None = None) -> dict:
    """Elimina el stack de anonimización (Lambda, Scheduler, roles, SNS, SQS, bases de Glue, Athena, reglas), sus jobs `cg3_anon_*` y el
    grupo de logs. NO toca buckets, secretos de llave ni las CMK (el stack las retiene)."""
    say = progress or (lambda m: None)
    for j in owned_anon_jobs(c, names, account):
        runs = c.glue.get_job_runs(JobName=j, MaxResults=10).get("JobRuns", [])
        active = [r for r in runs if r.get("JobRunState") in core._RUNNING]
        if active:
            raise WizardError(f"el job {j} tiene {len(active)} ejecución(es) activa(s); espere a que terminen y reintente")
    _, _, outs = _stack_info(c, names.anon_stack)             # antes de borrar: las CMK que quedarán retenidas
    deleted_stack = False
    if aws.stack_exists(c.cfn, names.anon_stack):
        say(f"Eliminando el stack {names.anon_stack} (Lambda, Scheduler, roles, SNS, SQS, bases de Glue, Athena)… puede tardar unos minutos")
        c.cfn.delete_stack(StackName=names.anon_stack)
        try:
            c.cfn.get_waiter("stack_delete_complete").wait(StackName=names.anon_stack, WaiterConfig={"Delay": 10, "MaxAttempts": 90})
        except Exception as e:
            failed = [f"{r['LogicalResourceId']}: {r.get('ResourceStatusReason', '')}" for r in core._stack_resources(c, names.anon_stack)
                      if r["ResourceStatus"] == "DELETE_FAILED"]
            raise WizardError("la eliminación del stack falló: " + ("; ".join(failed) or f"{type(e).__name__}")) from e
        deleted_stack = True
    else:
        say("El stack de anonimización no existe; nada que eliminar en CloudFormation.")
    jobs = owned_anon_jobs(c, names, account)
    for j in jobs:
        say(f"Eliminando el job de Glue {j}…")
        c.glue.delete_job(JobName=j)
    log_group = f"/aws/lambda/{names.anon_function}"
    try:
        c.logs.delete_log_group(logGroupName=log_group)
        say(f"Eliminado el grupo de logs {log_group}.")
    except Exception:
        pass
    pending = anon_pending(names, c, outs)
    say("Desinstalación de la anonimización terminada. Buckets, secretos y CMK NO se eliminaron.")
    return {"jobs_deleted": jobs, "stack_deleted": deleted_stack, **{f"{k}_pending": v for k, v in pending.items()}}


def manual_anon_instructions(pending: dict) -> str:
    lines = ["La desinstalación NO elimina datos ni llaves. Para borrarlos hágalo usted, sabiendo que:", ""]
    for b in pending.get("buckets", []):
        lines.append(f"  • bucket {b['name']} (datos publicados o estado)")
    for s in pending.get("secrets", []):
        lines.append(f"  • secreto {s} (una versión de llave)")
    for k in pending.get("kms_keys", []):
        lines.append(f"  • CMK {k} (retenida: cifra los secretos y/o los buckets)")
    lines += ["",
              "SIN las versiones de llave NO se pueden reproducir los tokens ya publicados, y sin la CMK no se pueden leer ni los secretos ni",
              "los buckets cifrados con ella. Si reinstala, el stack crea una CMK NUEVA: cree versiones nuevas de llave (`cg3 anon keys rotate`)",
              "y reprocese; las anteriores siguen cifradas con la CMK retenida.",
              "Secretos: `aws secretsmanager delete-secret --secret-id <nombre> --recovery-window-in-days 30` (reversible durante 30 días).",
              "CMK: `aws kms schedule-key-deletion --key-id <arn> --pending-window-in-days 30`. Buckets: consola de S3 (vaciar, incluidas las versiones, y eliminar)."]
    return "\n".join(lines)


def components_uninstall_plan(names: Names, c: Clients, account: str, *, ingesta: bool, anon: bool) -> dict:
    out: dict = {}
    if anon:
        out["anonimizacion"] = anon_uninstall_plan(names, c, account)
    if ingesta:
        out["ingesta"] = core.uninstall_plan(names, c, account)
    return out


def components_uninstall(names: Names, c: Clients, account: str, *, ingesta: bool, anon: bool,
                         progress: Callable[[str], None] | None = None) -> dict:
    """La anonimización primero (es la que consume), luego la ingesta. Cada una por separado."""
    out: dict = {}
    if anon:
        out["anonimizacion"] = anon_uninstall(names, c, account, progress)
    if ingesta:
        out["ingesta"] = core.uninstall(names, c, account, progress)
    return out
