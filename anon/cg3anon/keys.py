"""Llaves de anonimización: secreto por versión de llave, HKDF-SHA256 y subllaves por dominio (docs/13 §5).

Solo biblioteca estándar. Reglas: ningún valor de llave aparece en `repr`, en mensajes de error ni en logs, y `MasterKeys`
no se puede serializar (así no viaja por accidente dentro de una clausura de Spark).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets

SECRET_SCHEMA = 1
KEY_BYTES = 32
BLOCK = 64                                    # tamaño de bloque de SHA-256 (RFC 2104)
HKDF_SALT = b"cg3-anon-v1"
DOMAIN_RE = re.compile(r"[a-z][a-z0-9_]{1,40}")
TABLE_RE = re.compile(r"[a-z][a-z0-9_]{1,62}")
ISOLATIONS = ("project", "table")


class KeysError(ValueError):
    """Error de llaves. Los mensajes nunca incluyen material de llave ni el texto del secreto."""


# ------------------------------------------------------------------ HKDF (RFC 5869, SHA-256)
def hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt or b"\x00" * 32, ikm, hashlib.sha256).digest()


def hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    if not 0 < length <= 255 * 32:
        raise KeysError("longitud HKDF fuera de rango")
    okm, t, i = b"", b"", 1
    while len(okm) < length:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        okm += t
        i += 1
    return okm[:length]


def hkdf(ikm: bytes, *, salt: bytes, info: bytes, length: int) -> bytes:
    return hkdf_expand(hkdf_extract(salt, ikm), info, length)


# ------------------------------------------------------------------ HMAC-SHA256 (RFC 2104) a partir de bloques
def hmac_pads(key: bytes) -> tuple[bytes, bytes]:
    """(ipad, opad) de 64 bytes: la llave rellenada con ceros y combinada con 0x36 y 0x5c. Con ellos, el HMAC se expresa solo
    con `sha2`, `concat` y `unhex` de Spark (`exprs.token_col`). Solo se admiten llaves de hasta 64 bytes."""
    if not isinstance(key, (bytes, bytearray)) or not 0 < len(key) <= BLOCK:
        raise KeysError(f"la llave debe tener entre 1 y {BLOCK} bytes")
    k = bytes(key).ljust(BLOCK, b"\x00")
    return bytes(b ^ 0x36 for b in k), bytes(b ^ 0x5C for b in k)


def hmac_hex(key: bytes, message: bytes) -> str:
    """Implementación de referencia (hmac de la biblioteca estándar): oráculo de las pruebas y de `preview`."""
    return hmac.new(key, message, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ secreto maestro: UN SECRETO POR VERSIÓN
# `<nombre>/<n>` en Secrets Manager con {"schema": 1, "version": n, "key": "<base64 de 32 bytes>"}. Crear la versión siguiente (rotar)
# no exige LEER las anteriores: nadie, salvo el rol del job, necesita ver una llave. El job lee solo las versiones que usa.
def derive_subkey(key: bytes, domain: str, *, table: str | None = None, isolation: str = "project") -> bytes:
    """Subllave de 32 bytes: HKDF-SHA256(llave, salt, info='domain=<d>' [+ '|table=<t>'])."""
    if not isinstance(domain, str) or not DOMAIN_RE.fullmatch(domain):
        raise KeysError(f"dominio inválido {domain!r}")
    if isolation not in ISOLATIONS:
        raise KeysError(f"isolation inválido {isolation!r} (válidos: {', '.join(ISOLATIONS)})")
    info = b"domain=" + domain.encode()
    if isolation == "table":
        if not isinstance(table, str) or not TABLE_RE.fullmatch(table):
            raise KeysError("isolation=table requiere el nombre de la tabla destino")
        info += b"|table=" + table.encode()
    return hkdf(key, salt=HKDF_SALT, info=info, length=KEY_BYTES)


class MasterKeys:
    """Llaves maestras por versión. No se imprime, no se serializa."""
    __slots__ = ("_keys",)

    def __init__(self, keys: dict[int, bytes]):
        if not keys:
            raise KeysError("no hay ninguna versión de llave")
        for v, k in keys.items():
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                raise KeysError("las versiones de llave son enteros positivos")
            if not isinstance(k, (bytes, bytearray)) or len(k) != KEY_BYTES:
                raise KeysError(f"la versión {v} no tiene {KEY_BYTES} bytes")
        object.__setattr__(self, "_keys", {int(v): bytes(k) for v, k in keys.items()})

    @property
    def versions(self) -> list[int]:
        return sorted(self._keys)

    def has(self, version: int) -> bool:
        return version in self._keys

    def subkey(self, version: int, domain: str, *, table: str | None = None, isolation: str = "project") -> bytes:
        if version not in self._keys:
            raise KeysError(f"no existe la versión {version} de la llave (disponibles: {self.versions})")
        return derive_subkey(self._keys[version], domain, table=table, isolation=isolation)

    def __repr__(self) -> str:
        return f"MasterKeys(versions={self.versions})"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("MasterKeys no se serializa (evita que la llave viaje dentro de una clausura de Spark)")

    def __setattr__(self, name, value):
        raise AttributeError("MasterKeys es inmutable")


class LazyKeys:
    """Mismas `subkey` que `MasterKeys`, pero cada versión se lee (con `load(version) -> bytes`) solo cuando alguien la usa y una sola vez.
    Así una anonimización sin columnas `hash` no toca el secreto, y la falta de UNA versión solo afecta a lo que la usa."""
    __slots__ = ("_load", "_cache", "_lock")

    def __init__(self, load):
        import threading
        object.__setattr__(self, "_load", load)
        object.__setattr__(self, "_cache", {})
        object.__setattr__(self, "_lock", threading.Lock())

    def subkey(self, version: int, domain: str, *, table: str | None = None, isolation: str = "project") -> bytes:
        with self._lock:
            if version not in self._cache:
                key = self._load(version)
                if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_BYTES:
                    raise KeysError(f"la versión {version} no tiene {KEY_BYTES} bytes")
                self._cache[version] = bytes(key)
            key = self._cache[version]
        return derive_subkey(key, domain, table=table, isolation=isolation)

    def __repr__(self) -> str:
        return "LazyKeys()"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("LazyKeys no se serializa")

    def __setattr__(self, name, value):
        raise AttributeError("LazyKeys es inmutable")


def version_secret_name(base: str, version: int) -> str:
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise KeysError("las versiones de llave son enteros positivos")
    return f"{base}/{version}"


def parse_version_secret(text: str) -> tuple[int, bytes]:
    """Lee {"schema": 1, "version": n, "key": "<base64 de 32 bytes>"}. Los errores no citan el contenido."""
    try:
        d = json.loads(text)
        failed = False
    except (ValueError, TypeError):
        d, failed = None, True
    if failed:                                    # fuera del `except`: la excepción no arrastra el texto como contexto
        raise KeysError("el secreto no es JSON válido")
    if not isinstance(d, dict) or d.get("schema") != SECRET_SCHEMA or set(d) != {"schema", "version", "key"}:
        raise KeysError(f"el secreto debe ser {{schema: {SECRET_SCHEMA}, version, key}}")
    v = d["version"]
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise KeysError("la versión del secreto es un entero positivo")
    try:
        key = base64.b64decode(d["key"], validate=True) if isinstance(d["key"], str) else b""
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != KEY_BYTES:
        raise KeysError(f"la llave de la versión {v} no es base64 de {KEY_BYTES} bytes")
    return v, key


def new_version_secret(version: int) -> str:
    """Texto del secreto de la versión `version`, con 32 bytes de `secrets.token_bytes`: nadie las ve ni las elige."""
    version_secret_name("x", version)
    return json.dumps({"schema": SECRET_SCHEMA, "version": version, "key": base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode()},
                      sort_keys=True)
