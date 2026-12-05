"""Acceso del CLI al núcleo de la anonimización (`anon/cg3anon`): referencia de normalizadores y tokens, llaves y plan.

El CLI trabaja desde el repositorio (igual que `aws.REPO`, que localiza `infra/` y los artefactos), así que el núcleo se importa de
`<repo>/anon`. Las reglas que DEBEN coincidir con las del job tienen pruebas de paridad (`tests/test_anon_parity.py`).
"""
from __future__ import annotations

import sys

from cg3.aws import REPO


def core():
    """Devuelve (cg3anon.ref, cg3anon.keys, cg3anon.plan)."""
    p = str(REPO / "anon")
    if p not in sys.path:
        sys.path.append(p)
    from cg3anon import keys, plan, ref
    return ref, keys, plan
