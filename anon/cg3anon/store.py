"""Acceso a S3 (o a un directorio local para pruebas) para la Lambda de trigger: listado por prefijos, HEAD, lectura con versión y
lock atómico. Solo lo que el rol del trigger puede hacer (listar, leer marcadores y config, escribir su estado): nunca lee datos."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


class S3Store:
    def __init__(self, client=None):
        if client is None:
            import boto3
            client = boto3.client("s3")
        self.c = client

    def list(self, bucket: str, prefix: str) -> Iterator[dict]:
        for page in self.c.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            for o in page.get("Contents", []):
                yield {"key": o["Key"], "size": o["Size"], "etag": o["ETag"].strip('"'),
                       "last_modified": o["LastModified"].astimezone(timezone.utc)}

    def list_prefixes(self, bucket: str, prefix: str) -> list[str]:
        """Subcarpetas inmediatas (CommonPrefixes con delimitador '/'), con '/' final."""
        out: list[str] = []
        for page in self.c.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix, Delimiter="/"):
            out += [p["Prefix"] for p in page.get("CommonPrefixes", [])]
        return sorted(out)

    def head(self, bucket: str, key: str) -> dict | None:
        from botocore.exceptions import ClientError
        try:
            r = self.c.head_object(Bucket=bucket, Key=key)
        except ClientError as e:
            if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return {"key": key, "size": r["ContentLength"], "etag": r["ETag"].strip('"'),
                "last_modified": r["LastModified"].astimezone(timezone.utc)}

    def get_text(self, bucket: str, key: str) -> str | None:
        return (self.get_text_versioned(bucket, key) or (None, None))[0]

    def get_text_versioned(self, bucket: str, key: str) -> tuple[str, str] | None:
        """(texto, id de versión o ETag) o None si no existe."""
        try:
            r = self.c.get_object(Bucket=bucket, Key=key)
        except self.c.exceptions.NoSuchKey:
            return None
        return r["Body"].read().decode("utf-8"), (r.get("VersionId") or r["ETag"].strip('"'))

    def put_text(self, bucket: str, key: str, text: str) -> None:
        self.c.put_object(Bucket=bucket, Key=key, Body=text.encode("utf-8"))

    def delete(self, bucket: str, key: str) -> None:
        self.c.delete_object(Bucket=bucket, Key=key)

    def put_if_absent(self, bucket: str, key: str, text: str) -> bool:
        """Crea el objeto solo si no existe (escritura condicional de S3)."""
        from botocore.exceptions import ClientError, ParamValidationError
        try:
            self.c.put_object(Bucket=bucket, Key=key, Body=text.encode("utf-8"), IfNoneMatch="*")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] in ("PreconditionFailed", "ConditionalRequestConflict"):
                return False
            raise
        except ParamValidationError:
            print("AVISO: boto3 sin IfNoneMatch; lock no atómico")
            if self.get_text(bucket, key) is not None:
                return False
            self.put_text(bucket, key, text)
            return True


class LocalStore:
    """Buckets como subdirectorios de `root` (pruebas)."""

    def __init__(self, root: str):
        self.root = Path(root)

    def _p(self, bucket, key) -> Path:
        return self.root / bucket / key

    def _meta(self, base: Path, p: Path) -> dict:
        st = p.stat()
        return {"key": p.relative_to(base).as_posix(), "size": st.st_size, "etag": hashlib.md5(p.read_bytes()).hexdigest(),
                "last_modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)}

    def list(self, bucket: str, prefix: str) -> Iterator[dict]:
        base = self.root / bucket
        if not base.exists():
            return
        for p in sorted(base.rglob("*")):
            if p.is_file() and p.relative_to(base).as_posix().startswith(prefix):
                yield self._meta(base, p)

    def list_prefixes(self, bucket: str, prefix: str) -> list[str]:
        base = self._p(bucket, prefix)
        if not base.is_dir():
            return []
        return sorted(f"{prefix}{d.name}/" for d in base.iterdir() if d.is_dir())

    def head(self, bucket, key):
        p = self._p(bucket, key)
        return self._meta(self.root / bucket, p) if p.is_file() else None

    def get_text(self, bucket, key):
        p = self._p(bucket, key)
        return p.read_text(encoding="utf-8") if p.exists() else None

    def get_text_versioned(self, bucket, key):
        t = self.get_text(bucket, key)
        return None if t is None else (t, hashlib.md5(t.encode()).hexdigest())

    def put_text(self, bucket, key, text):
        p = self._p(bucket, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def delete(self, bucket, key):
        self._p(bucket, key).unlink(missing_ok=True)

    def put_if_absent(self, bucket, key, text) -> bool:
        p = self._p(bucket, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return True
