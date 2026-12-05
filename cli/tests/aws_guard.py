"""Aislamiento de credenciales para las pruebas con moto.

Un día las pruebas de `cg3 anon` corrieron SIN el mock (una clase base decorada, subclases no) y, con el perfil por defecto de
`~/.aws`, crearon secretos en una cuenta real. Defensa en dos capas, para cualquier módulo que use moto:

1. `isolate()` (en `setUpModule`) anula perfiles, SSO y archivos de credenciales: aunque el mock fallara, boto3 solo tendría claves
   ficticias y AWS respondería «credenciales inválidas» en vez de actuar;
2. `assert_moto()` (en `setUp`) aborta si la cuenta que responde no es la ficticia de moto.
"""
from __future__ import annotations

import os

MOTO_ACCOUNT = "123456789012"
_ENV = {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull}
_DROP = ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "AWS_ENDPOINT_URL", "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE")


def isolate() -> dict:
    """Aplica el entorno aislado y devuelve lo anterior para `restore`."""
    saved = {k: os.environ.get(k) for k in (*_ENV, *_DROP)}
    for k in _DROP:
        os.environ.pop(k, None)
    os.environ.update(_ENV)
    return saved


def restore(saved: dict) -> None:
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def assert_moto() -> None:
    import boto3
    account = boto3.client("sts", region_name="us-east-1").get_caller_identity()["Account"]
    if account != MOTO_ACCOUNT:
        raise RuntimeError("las pruebas NO están hablando con moto: se aborta para no tocar una cuenta real")
