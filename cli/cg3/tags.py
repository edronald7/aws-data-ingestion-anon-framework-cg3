"""Tags de facturación: validación y nombre canónico del job Glue por conjunto de tags."""
from __future__ import annotations

import hashlib
import json
import re

REQUIRED_TAGS = ["centro_costo", "owner", "unidad", "tipo", "proyecto_global", "proyecto"]
PLACEHOLDER = "CAMBIAR"
_CHARS = re.compile(r"^[\w .:/=+\-@]+$")


def canonical_tags(tags: dict) -> dict[str, str]:
    """Claves ordenadas y valores sin espacios sobrantes (el orden del YAML no cambia el grupo)."""
    return {str(k).strip(): str(v).strip() for k, v in sorted(tags.items(), key=lambda kv: str(kv[0]).strip())}


def tag_group_hash(tags: dict, scope: str = "") -> str:
    """Hash de los tags en forma canónica. `scope` ("proyecto/env") separa jobs de distintos proyectos o
    ambientes que comparten cuenta y región (los nombres de job de Glue son únicos por cuenta y región)."""
    payload = json.dumps({"scope": scope, "tags": canonical_tags(tags)}, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")) if scope else json.dumps(canonical_tags(tags), sort_keys=True,
                                                                          ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]


def job_name(tags: dict, scope: str = "") -> str:
    return f"cg3_ingest_{tag_group_hash(tags, scope)}"


def anon_job_name(tags: dict, scope: str = "") -> str:
    """Job Glue de anonimización: mismo conjunto de tags y proyecto/ambiente => mismo job (prefijo distinto al de ingesta)."""
    return f"cg3_anon_{tag_group_hash(tags, scope)}"


def tag_issues(tags: dict) -> tuple[list[str], list[str]]:
    """Devuelve (errores, avisos) sobre los tags de una ingesta."""
    errors: list[str] = []
    warns: list[str] = []
    for k, v in canonical_tags(tags).items():
        if k.lower().startswith("aws:"):
            errors.append(f"tags.{k}: el prefijo 'aws:' está reservado")
        if not _CHARS.match(k) or not _CHARS.match(v or "x"):
            errors.append(f"tags.{k}: caracteres no permitidos por AWS (permitidos: letras, dígitos, espacio y . : / = + - @ _)")
        if v == PLACEHOLDER:
            warns.append(f"tags.{k}: valor pendiente '{PLACEHOLDER}' (deploy lo rechazará)")
    dup = [k for k in tags if str(k).strip() != k]
    if dup:
        warns.append(f"tags: claves con espacios sobrantes {dup} (se normalizan)")
    return errors, warns
