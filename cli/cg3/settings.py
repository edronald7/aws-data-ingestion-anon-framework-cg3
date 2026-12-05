"""Configuración del proyecto (cg3.toml) y resolución de nombres para el CLI.

Orden de resolución del proyecto: `--project` > variable CG3_PROJECT > `project` de cg3.toml.
cg3.toml se busca en `--config`, en CG3_CONFIG, o en el directorio actual y sus padres.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from cg3.buckets import ROLES, Names

try:                                   # Python >= 3.11
    import tomllib
except ModuleNotFoundError:            # pragma: no cover
    import tomli as tomllib

FILENAME = "cg3.toml"
_ADMIN_ARN = re.compile(r"^arn:aws[a-z-]*:iam::\d{12}:(root|(role|user)/[\w+=,.@/-]+)$")


class SettingsError(ValueError):
    pass


@dataclass
class Settings:
    project: str | None = None
    region: str | None = None
    profile: str | None = None
    alert_email: str = ""
    cycle_minutes: int = 15
    buckets: dict = field(default_factory=dict)            # {rol: nombre} para todos los ambientes
    env_buckets: dict = field(default_factory=dict)        # {env: {rol: nombre}}
    artifacts_admins: list = field(default_factory=list)   # ARNs que pueden escribir cg3/code/* (además de quien despliega)
    path: Path | None = None

    def overrides(self, env: str | None) -> dict:
        return {**self.buckets, **self.env_buckets.get(env or "", {})}


def find_config(explicit: str | None = None, start: Path | None = None) -> Path | None:
    cand = explicit or os.environ.get("CG3_CONFIG")
    if cand:
        p = Path(cand)
        if not p.is_file():
            raise SettingsError(f"no existe el archivo de configuración: {p}")
        return p
    cur = (start or Path.cwd()).resolve()
    for d in [cur, *cur.parents]:
        if (d / FILENAME).is_file():
            return d / FILENAME
    return None


def load(explicit: str | None = None, start: Path | None = None) -> Settings:
    path = find_config(explicit, start)
    if path is None:
        return Settings()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(f"{path}: TOML inválido: {e}") from e
    known = {"project", "region", "profile", "alert_email", "cycle_minutes", "buckets", "envs", "artifacts_admins"}
    extra = set(raw) - known
    if extra:
        raise SettingsError(f"{path}: claves desconocidas {sorted(extra)} (válidas: {sorted(known)})")
    s = Settings(project=raw.get("project"), region=raw.get("region"), profile=raw.get("profile"),
                 alert_email=raw.get("alert_email", ""), cycle_minutes=int(raw.get("cycle_minutes", 15)),
                 buckets=dict(raw.get("buckets", {})), artifacts_admins=list(raw.get("artifacts_admins", [])), path=path)
    for arn in s.artifacts_admins:
        if not isinstance(arn, str) or not _ADMIN_ARN.match(arn):
            raise SettingsError(f"{path}: artifacts_admins contiene un ARN inválido: {arn!r} (use arn:aws:iam::<cuenta>:role/<nombre>)")
    for env, body in (raw.get("envs") or {}).items():
        s.env_buckets[env] = dict((body or {}).get("buckets", {}))
    for role in [*s.buckets, *[r for b in s.env_buckets.values() for r in b]]:
        if role not in ROLES:
            raise SettingsError(f"{path}: rol de bucket desconocido '{role}' (válidos: {', '.join(ROLES)})")
    return s


def names_for(env: str | None, *, project: str | None = None, config: str | None = None,
              required: bool = False, settings: Settings | None = None) -> Names:
    """Names para un ambiente. `required=True` (comandos que tocan AWS) exige que el proyecto esté definido."""
    st = settings or load(config)
    proj = project or os.environ.get("CG3_PROJECT") or st.project
    if required and not proj:
        raise SettingsError("falta el proyecto: use --project, la variable CG3_PROJECT o `project` en cg3.toml "
                            "(copie cg3.toml.example). El proyecto es el prefijo de los buckets y recursos")
    return Names(proj, env, st.overrides(env))
