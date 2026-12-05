"""Acceso a S3 (boto3) o a un directorio local (pruebas), con la misma interfaz."""
from __future__ import annotations

import shutil
from pathlib import Path


def split_uri(uri: str) -> tuple[str, str]:
    if uri.startswith("s3://"):
        rest = uri[5:]
    elif uri.startswith("file://"):
        rest = uri[7:]
    else:
        raise ValueError(f"URI no soportada: {uri}")
    bucket, _, key = rest.partition("/")
    return bucket, key


class Storage:
    """Si `local_root` está definido, los buckets son subdirectorios de esa raíz."""

    def __init__(self, local_root: str | None = None):
        self.local_root = Path(local_root).resolve() if local_root else None
        self._s3 = None

    @property
    def s3(self):
        if self._s3 is None:
            import boto3
            self._s3 = boto3.client("s3")
        return self._s3

    def uri(self, bucket: str, key: str = "") -> str:
        base = f"file://{self.local_root}" if self.local_root else "s3:/"
        return f"{base}/{bucket}/{key}"

    def _local(self, bucket: str, key: str) -> Path:
        return self.local_root / bucket / key

    def get_text(self, bucket: str, key: str) -> str:
        if self.local_root:
            return self._local(bucket, key).read_text(encoding="utf-8")
        return self.s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")

    def put_text(self, bucket: str, key: str, text: str) -> None:
        if self.local_root:
            p = self._local(bucket, key)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        else:
            self.s3.put_object(Bucket=bucket, Key=key, Body=text.encode("utf-8"))

    def delete(self, bucket: str, key: str) -> None:
        if self.local_root:
            self._local(bucket, key).unlink(missing_ok=True)
        else:
            self.s3.delete_object(Bucket=bucket, Key=key)

    def exists(self, bucket: str, key: str) -> bool:
        if self.local_root:
            return self._local(bucket, key).exists()
        try:
            self.s3.head_object(Bucket=bucket, Key=key)
            return True
        except Exception:
            return False

    def delete_prefix(self, bucket: str, prefix: str) -> None:
        if self.local_root:
            shutil.rmtree(self._local(bucket, prefix), ignore_errors=True)
            return
        pag = self.s3.get_paginator("list_objects_v2")
        # con «/» final: borrar «t/periodo=1» no debe llevarse «t/periodo=10» (el borrado local ya es por carpeta)
        for page in pag.paginate(Bucket=bucket, Prefix=prefix.rstrip("/") + "/"):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objs:
                self.s3.delete_objects(Bucket=bucket, Delete={"Objects": objs})
