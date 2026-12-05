"""Sugerencias por nombre de columna y datos sintéticos para `cg3 anon init` y `cg3 anon preview`.

Son HEURÍSTICAS: ayudan a empezar, no sustituyen la revisión de quien define las reglas (el YAML generado lo dice).
"""
from __future__ import annotations

import re

HASHABLE = ("string", "tinyint", "smallint", "int", "bigint", "date", "timestamp", "boolean")
_RULES = [
    ({"rut", "dni", "documento", "cedula", "ruc", "curp", "pasaporte", "passport", "nif", "nit", "ssn", "taxid", "document"},
     {"action": "hash", "domain": "persona_id", "normalizer": "alnum_upper", "classification": "pii"}),
    ({"email", "correo", "mail"}, {"action": "hash", "domain": "email", "normalizer": "email", "classification": "pii"}),
    ({"telefono", "fono", "celular", "movil", "phone", "mobile", "msisdn", "tel"},
     {"action": "hash", "domain": "telefono", "normalizer": {"type": "phone"}, "classification": "pii"}),
    ({"imei"}, {"action": "hash", "domain": "imei", "normalizer": "digits", "classification": "pii"}),
    ({"imsi"}, {"action": "hash", "domain": "imsi", "normalizer": "digits", "classification": "pii"}),
    ({"nombre", "nombres", "apellido", "apellidos", "name", "firstname", "lastname", "surname", "fullname"},
     {"action": "drop", "classification": "pii"}),
    ({"direccion", "domicilio", "address", "street", "calle"}, {"action": "drop", "classification": "pii"}),
    ({"tarjeta", "cuenta", "iban", "nacimiento", "card", "account", "birth", "birthdate", "salary", "sueldo", "password", "clave"},
     {"action": "drop", "classification": "sensible"}),
]
PII_WORDS = frozenset(w for words, _ in _RULES for w in words)


def _tokens(name: str) -> set[str]:
    """Palabras del nombre: separa `_`, `-`, camelCase y dígitos finales (`telefono1`, `NombreCliente`, `mailContacto`)."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    words = {w for w in re.split(r"[^a-zA-Z0-9]+", spaced.lower()) if w}
    return words | {re.sub(r"\d+$", "", w) for w in words if re.sub(r"\d+$", "", w)}


def is_pii_name(name: str) -> bool:
    """Heurística: el nombre sugiere datos personales (se usa para avisar; no reemplaza a `classification`)."""
    return bool(PII_WORDS & _tokens(name))


def suggest(name: str, type_: str | None = None) -> dict | None:
    """Regla sugerida para una columna (sin `name` ni `type`), o None si no parece dato personal."""
    t = _tokens(name)
    for words, rule in _RULES:
        if words & t:
            rule = dict(rule)
            if rule["action"] == "hash" and type_ and type_.split("(")[0] not in HASHABLE:
                return {"action": "drop", "classification": rule["classification"]}      # un double no es estable como texto
            return rule
    return None


# ---- datos sintéticos (no son datos reales de nadie)
def synthetic(name: str, type_: str | None, i: int):
    """Valor de ejemplo para la fila `i`. Cada tercera fila repite la persona de la anterior con OTRO formato, para que se vea cómo
    el normalizador hace que el mismo dato produzca el mismo token."""
    j = i - 1 if i % 3 == 2 else i
    t = _tokens(name)
    base = type_ or "string"
    if t & {"rut", "dni", "documento", "cedula", "ruc", "curp", "pasaporte", "passport", "nif", "nit"}:
        n = 10_000_000 + j * 7919
        return f"{n:08d}-K" if i % 3 != 2 else f"{n // 1_000_000}.{(n // 1000) % 1000:03d}.{n % 1000:03d}-k"
    if t & {"email", "correo", "mail"}:
        return f"persona{j}@ejemplo.example" if i % 3 != 2 else f"  Persona{j}@Ejemplo.EXAMPLE "
    if t & {"telefono", "fono", "celular", "movil", "phone", "msisdn"}:
        n = 900_000_000 + j * 31
        return f"{n}" if i % 3 != 2 else f"+51 {str(n)[:3]} {str(n)[3:6]} {str(n)[6:]}"
    if t & {"imei", "imsi"}:
        return f"35{j:013d}" if i % 3 != 2 else f"35-{j:013d}"
    if t & {"nombre", "nombres", "apellido", "apellidos"}:
        return f"Nombre{j} Apellido{j}"
    if t & {"direccion", "domicilio"}:
        return f"Calle Ficticia {100 + j}"
    if base in ("int", "bigint", "smallint", "tinyint"):
        return 100 + i * 10
    if base == "double" or base == "float" or base.startswith("decimal"):
        return round(10 + i * 3.5, 2)
    if base == "boolean":
        return i % 2 == 0
    if base == "date":
        return f"2025-06-{1 + i % 28:02d}"
    if base == "timestamp":
        return f"2025-06-{1 + i % 28:02d} 10:00:00"
    return f"valor_{i}"
