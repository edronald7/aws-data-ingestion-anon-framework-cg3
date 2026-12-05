"""Nombres de buckets y recursos: todo se deriva de (proyecto, ambiente) con overrides opcionales por rol.

Patrón de buckets: `<proyecto>-<rol>-<env>`, p. ej. `acme-lake-input-dev`. Este módulo no depende de nada más
(el Planner lo empaqueta tal cual en su zip).
"""
from __future__ import annotations

import re

ROLES = {
    "artifacts": "artifacts",  # config, código, plantillas
    "input": "input",          # archivos origen
    "logs_qa": "logs-qa",      # estado, métricas, rechazos, logs
    "landing": "landing",      # parquet ingestado (sin anonimizar)
    "staging": "staging",      # capa curada (la escribe la curación externa; opcional, origen del camino 2 de anonimización)
    "analytics": "analytics",  # datos anonimizados (los escribe el módulo de anonimización, docs/13)
}
ANON_SOURCE_LAYERS = ("landing", "staging")   # capas desde las que puede leer la anonimización (`source.layer`)
PLACEHOLDER_PROJECT = "PROJECT"   # comandos locales sin proyecto definido
PLACEHOLDER_ENV = "ENV"
_PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,22}[a-z0-9]$")   # 3-24 caracteres
_ENV_RE = re.compile(r"^[a-z0-9]{1,8}$")
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")


def check_project(project: str) -> str:
    if project != PLACEHOLDER_PROJECT and not _PROJECT_RE.match(project):
        raise ValueError(f"proyecto inválido '{project}' (3-24 caracteres: minúsculas, dígitos y guiones; "
                         "no empieza ni termina en guion)")
    return project


def check_env(env: str) -> str:
    if env != PLACEHOLDER_ENV and not _ENV_RE.match(env):
        raise ValueError(f"env inválido '{env}' (1-8 caracteres: minúsculas y dígitos, p. ej. dev, prd)")
    return env


class Names:
    """Nombres derivados para un (proyecto, ambiente). `overrides`: {rol: nombre_completo_de_bucket}."""

    def __init__(self, project: str | None, env: str | None, overrides: dict | None = None):
        self.project = check_project(PLACEHOLDER_PROJECT if project is None else project)
        self.env = check_env(PLACEHOLDER_ENV if env is None else env)
        self.overrides = dict(overrides or {})
        for role, name in self.overrides.items():
            if role not in ROLES:
                raise ValueError(f"rol de bucket desconocido '{role}' (válidos: {', '.join(ROLES)})")
            if not _BUCKET_RE.match(name):
                raise ValueError(f"nombre de bucket inválido para '{role}': '{name}'")

    @property
    def slug(self) -> str:
        return self.project.replace("-", "_")

    @property
    def buckets(self) -> dict[str, str]:
        return {k: self.overrides.get(k) or f"{self.project}-{v}-{self.env}" for k, v in ROLES.items()}

    def bucket(self, role: str) -> str:
        return self.buckets[role]

    # recursos derivados (se despliegan con el stack)
    @property
    def stack(self) -> str:
        return f"cg3-{self.project}-{self.env}"

    @property
    def planner_function(self) -> str:
        return f"cg3-planner-{self.project}-{self.env}"

    @property
    def workgroup(self) -> str:
        return f"cg3-{self.project}-{self.env}"

    @property
    def metrics_db(self) -> str:
        return f"cg3_metrics_{self.slug}_{self.env}"

    @property
    def landing_db(self) -> str:
        return f"db_{self.slug}_landing_{self.env}"

    @property
    def alerts_topic(self) -> str:
        return f"cg3-alerts-{self.project}-{self.env}"

    @property
    def schedule(self) -> str:
        return f"cg3-planner-cycle-{self.project}-{self.env}"

    # ---- módulo de anonimización (stack aparte `cg3-anon-<proyecto>-<env>`, docs/13) ----
    @property
    def analytics_db(self) -> str:
        return f"db_{self.slug}_analytics_{self.env}"

    @property
    def anon_metrics_db(self) -> str:
        """Base de Glue de las métricas de anonimización (distinta de `metrics_db` de la ingesta: instalaciones independientes)."""
        return f"cg3_anon_metrics_{self.slug}_{self.env}"

    @property
    def anon_stack(self) -> str:
        return f"cg3-anon-{self.project}-{self.env}"

    @property
    def anon_function(self) -> str:
        return f"cg3-anon-trigger-{self.project}-{self.env}"

    @property
    def anon_job_role(self) -> str:
        return f"cg3-anon-job-{self.project}-{self.env}"

    @property
    def anon_trigger_role(self) -> str:
        return f"cg3-anon-trigger-{self.project}-{self.env}"

    @property
    def anon_schedule(self) -> str:
        return f"cg3-anon-reconcile-{self.project}-{self.env}"

    @property
    def anon_scheduler_role(self) -> str:
        return f"cg3-anon-scheduler-{self.project}-{self.env}"

    @property
    def anon_marker_rule(self) -> str:
        return f"cg3-anon-marker-{self.project}-{self.env}"

    @property
    def anon_workgroup(self) -> str:
        return f"cg3-anon-wg-{self.project}-{self.env}"

    @property
    def anon_dlq(self) -> str:
        return f"cg3-anon-dlq-{self.project}-{self.env}"

    @property
    def anon_secret(self) -> str:
        """Prefijo de los secretos de llave (Secrets Manager): UN secreto por versión, `<prefijo>/<n>`. De cada uno se derivan las
        subllaves por dominio."""
        return f"cg3/{self.project}/{self.env}/anon-master"

    def anon_secret_version(self, version: int) -> str:
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValueError("las versiones de llave son enteros positivos")
        return f"{self.anon_secret}/{version}"

    @property
    def anon_key_alias(self) -> str:
        """CMK que cifra SOLO el secreto maestro (solo el rol del job puede descifrarlo)."""
        return f"alias/cg3-{self.project}-{self.env}-anon"

    @property
    def anon_data_key_alias(self) -> str:
        """CMK de los buckets staging y analytics creados por el stack de anonimización."""
        return f"alias/cg3-{self.project}-{self.env}-anon-data"

    @property
    def anon_alerts_topic(self) -> str:
        return f"cg3-anon-alerts-{self.project}-{self.env}"


def bucket_names(env: str | None, project: str | None = None, overrides: dict | None = None) -> dict[str, str]:
    return Names(project, env, overrides).buckets


def source_bucket(cfg: dict, buckets: dict[str, str]) -> str:
    """Bucket de origen de TODA ingesta: el `input` del proyecto. La config no puede elegir otro bucket
    (una config no confiable no debe poder apuntar a `logs-qa` ni a buckets ajenos)."""
    return buckets["input"]


def target_bucket(cfg: dict, buckets: dict[str, str]) -> str:
    """Bucket de destino de TODA ingesta: el `landing` del proyecto."""
    return buckets["landing"]


# ---- validación de lo que una config puede decidir: nombre de tabla y prefijos de S3 ----
TABLA_RE = re.compile(r"[a-z][a-z0-9_]{1,62}")
_PREFIX_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.=-]*(/[A-Za-z0-9_][A-Za-z0-9_.=-]*)*")
RESERVED_FIRST_SEGMENT = "cg3"          # `cg3/` es el espacio de la plataforma (estado, métricas, código)


def check_tabla(tabla) -> str:
    if not isinstance(tabla, str) or not TABLA_RE.fullmatch(tabla):
        raise ValueError(f"nombre de tabla inválido {tabla!r} (minúscula inicial; minúsculas, dígitos y _; 2-63 caracteres)")
    return tabla


def check_prefix(prefix, what: str = "prefix", reserve: bool = True) -> str:
    """Devuelve el prefijo normalizado (sin '/' sobrantes). Rechaza vacío, '..', '.', '//', '\\', caracteres raros
    y, si `reserve`, el espacio reservado `cg3/`."""
    if not isinstance(prefix, str):
        raise ValueError(f"{what}: debe ser texto")
    p = prefix.strip("/")
    if not p or not _PREFIX_RE.fullmatch(p) or any(seg in (".", "..") for seg in p.split("/")):
        raise ValueError(f"{what} inválido {prefix!r}: no vacío, sin '..', '//' ni caracteres fuera de [A-Za-z0-9_.=-/]")
    if reserve and p.split("/")[0] == RESERVED_FIRST_SEGMENT:
        raise ValueError(f"{what} {prefix!r}: el prefijo 'cg3/' está reservado para la plataforma")
    return p


def prefixes_overlap(a: str, b: str) -> bool:
    a, b = a.strip("/"), b.strip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def substitute_vars(text: str, project: str | None, env: str | None) -> str:
    """Reemplaza ${env} y ${project} en el texto de una config."""
    return text.replace("${env}", env or PLACEHOLDER_ENV).replace("${project}", project or PLACEHOLDER_PROJECT)
