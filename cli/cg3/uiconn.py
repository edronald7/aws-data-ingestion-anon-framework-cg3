"""Lógica de conexión de la UI web: perfiles de ~/.aws, sesión de AWS e instalación del proyecto.

Sin HTTP: `ui.py` solo expone estas funciones. Los errores de sesión se traducen a un `ConnError` con un código
estable (la interfaz lo convierte en un mensaje y una acción)."""
from __future__ import annotations

import os
import re
from pathlib import Path

REGION_RE = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
DEFAULT_REGIONS = ["us-east-1", "us-east-2", "us-west-2", "sa-east-1", "eu-west-1"]


class ConnError(Exception):
    """Error de conexión con un código estable, un título, un detalle y (opcional) un comando para resolverlo."""

    def __init__(self, code: str, title: str, detail: str = "", command: str = ""):
        super().__init__(title)
        self.code, self.title, self.detail, self.command = code, title, detail, command

    def as_dict(self) -> dict:
        return {"code": self.code, "title": self.title, "detail": self.detail, "command": self.command}


def list_profiles() -> list[dict]:
    """Perfiles de ~/.aws (config y credentials) con su región y si usan SSO."""
    import botocore.session
    s = botocore.session.Session()
    full = (s.full_config or {}).get("profiles", {})
    out = []
    for name in sorted(s.available_profiles):
        cfg = full.get(name, {})
        out.append({"name": name, "region": cfg.get("region") or "",
                    "sso": any(k.startswith("sso") for k in cfg)})
    return out


def default_profile(profiles: list[dict], settings_profile: str | None = None) -> str:
    names = [p["name"] for p in profiles]
    for cand in (settings_profile, os.environ.get("AWS_PROFILE"), "default"):
        if cand and cand in names:
            return cand
    return names[0] if names else ""


def validate_inputs(profile: str, region: str, profiles: list[dict]) -> None:
    """Perfil dentro de la lista (o vacío = cadena de credenciales por defecto) y región con forma válida."""
    if profile and profile not in {p["name"] for p in profiles}:
        raise ConnError("perfil_inexistente", f"El perfil «{profile}» no existe en ~/.aws",
                        "Elija uno de la lista o créelo con `aws configure`.", f"aws configure --profile {profile}")
    if not region:
        raise ConnError("sin_region", "Falta la región de AWS",
                        "Indique la región (p. ej. us-east-1) o defínala en el perfil.")
    if not REGION_RE.match(region):
        raise ConnError("region_invalida", f"La región «{region}» no es válida", "Use el formato us-east-1.")


def classify(exc: Exception, profile: str = "") -> ConnError:
    """Traduce una excepción de boto3/botocore a un ConnError entendible."""
    from botocore import exceptions as bx
    if isinstance(exc, ConnError):
        return exc
    p = profile or ""
    login = f"aws sso login --profile {p}" if p else "aws sso login"
    sso = tuple(getattr(bx, n) for n in ("SSOTokenLoadError", "UnauthorizedSSOTokenError", "TokenRetrievalError")
                if hasattr(bx, n))
    if isinstance(exc, bx.ProfileNotFound):
        return ConnError("perfil_inexistente", f"El perfil «{p}» no existe en ~/.aws", "Elija otro perfil.",
                         f"aws configure --profile {p}")
    if sso and isinstance(exc, sso):
        return ConnError("sso_caducado", f"La sesión SSO del perfil «{p or 'por defecto'}» caducó o no existe",
                         "Inicie sesión de nuevo y pulse Reintentar.", login)
    if isinstance(exc, (bx.NoCredentialsError, bx.PartialCredentialsError)):
        return ConnError("sin_credenciales", f"El perfil «{p or 'por defecto'}» no tiene credenciales",
                         "Configure el perfil con claves, SSO o un rol.", f"aws configure --profile {p}" if p else "aws configure")
    if isinstance(exc, bx.NoRegionError):
        return ConnError("sin_region", "Falta la región de AWS", "Indique la región (p. ej. us-east-1).")
    if isinstance(exc, (bx.EndpointConnectionError, bx.ConnectTimeoutError, bx.ReadTimeoutError)):
        return ConnError("sin_red", "No se pudo llegar a AWS", "Revise su conexión de red o el proxy y reintente.")
    if isinstance(exc, bx.ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        msg = exc.response.get("Error", {}).get("Message", "") or str(exc)
        if code in {"ExpiredToken", "ExpiredTokenException", "RequestExpired"}:
            return ConnError("credenciales_caducadas", f"Las credenciales del perfil «{p or 'por defecto'}» caducaron",
                             "Renueve las credenciales (o inicie sesión de nuevo) y pulse Reintentar.", login if p else "")
        if code in {"InvalidClientTokenId", "SignatureDoesNotMatch", "UnrecognizedClientException", "InvalidAccessKeyId"}:
            return ConnError("credenciales_invalidas", "AWS rechazó las credenciales", msg, f"aws configure --profile {p}" if p else "")
        if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}:
            return ConnError("sin_permisos", "Su usuario no tiene permiso para esta comprobación", msg)
        return ConnError("error_aws", f"Error de AWS ({code or type(exc).__name__})", msg)
    return ConnError("error", f"{type(exc).__name__}", str(exc))


def open_session(profile: str, region: str):
    """Abre la sesión de boto3 y comprueba que las credenciales funcionan (STS). Devuelve (sesión, identidad)."""
    import boto3
    try:
        sess = boto3.Session(profile_name=profile or None, region_name=region)
        ident = sess.client("sts").get_caller_identity()
    except Exception as e:                                   # noqa: BLE001 - se clasifica y se informa
        raise classify(e, profile) from e
    return sess, {"account": ident["Account"], "arn": ident["Arn"]}


def check_session(sess, profile: str = "") -> dict:
    """Revalida una sesión ya abierta; lanza ConnError si caducó."""
    try:
        ident = sess.client("sts").get_caller_identity()
    except Exception as e:                                   # noqa: BLE001
        raise classify(e, profile) from e
    return {"account": ident["Account"], "arn": ident["Arn"]}


def check_install(names, sess, account: str, toml_path: Path | None = None) -> dict:
    """¿Está instalado el proyecto en este ambiente? Reutiliza las comprobaciones del asistente de instalación."""
    from cg3 import wizard_core as w
    try:
        items, info = w.installed_status(names, w.make_clients(sess), toml_path, account)
    except Exception as e:                                   # noqa: BLE001
        err = classify(e)
        if err.code == "error":                              # no es de sesión: tratarlo como error de comprobación
            err = ConnError("error_instalacion", "No se pudo comprobar la instalación", f"{type(e).__name__}: {e}")
        raise err from e
    required = ("Buckets", "Código", "Stack", "Recursos del stack", "Datos")
    missing = [{"group": i.group, "label": i.label, "detail": i.detail}
               for i in items if i.group in required and not i.ok]
    return {"installed": bool(info["installed"]), "partial": bool(info["partial"]),
            "stack_status": info.get("stack_status"), "missing": missing}


def check_anon_install(names, sess, account: str) -> dict:
    """¿Está instalada la ANONIMIZACIÓN (stack `cg3-anon-…`, buckets, código, tablas de métricas) en este ambiente? Misma forma que
    `check_install`; además informa las capas habilitadas y las versiones de llave (solo números)."""
    from cg3 import wizard_anon as wa
    from cg3 import wizard_core as w
    try:
        items, info = wa.anon_status(names, w.make_clients(sess), account)
    except Exception as e:                                   # noqa: BLE001
        err = classify(e)
        if err.code == "error":
            err = ConnError("error_instalacion", "No se pudo comprobar la instalación de la anonimización", f"{type(e).__name__}: {e}")
        raise err from e
    required = ("Buckets", "Código", "Stack", "Recursos del stack", "Datos")
    missing = [{"group": i.group, "label": i.label, "detail": i.detail} for i in items if i.group in required and not i.ok]
    return {"installed": bool(info["installed"]), "partial": bool(info["partial"]), "stack_status": info.get("stack_status"),
            "missing": missing, "layers": info["layers"], "key_versions": info["key_versions"]}


def install_hint_anon(env: str) -> list[dict]:
    return [{"title": "Con el asistente gráfico (marque «Anonimización»)", "command": "cg3 wizard"},
            {"title": "Con el CLI", "command": f"cg3 anon bootstrap --env {env} --layers landing,staging --yes"}]


def install_hint(env: str) -> list[dict]:
    """Cómo instalar el proyecto cuando falta."""
    return [{"title": "Con el asistente gráfico", "command": "cg3 wizard"},
            {"title": "Con el CLI", "command": f"cg3 bootstrap --env {env} --yes"}]
