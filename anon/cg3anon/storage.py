"""Acceso a S3 (boto3) o a un directorio local (pruebas), con la misma interfaz. Copia de la del job de ingesta más `list_keys`
y `copy_prefix` (publicación): el job de anonimización no importa `cg3job`."""
from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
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

    def head(self, bucket: str, key: str) -> dict | None:
        """{key, size, etag, last_modified} (misma forma que la del trigger) o None si no existe."""
        from datetime import datetime, timezone
        if self.local_root:
            p = self._local(bucket, key)
            if not p.is_file():
                return None
            import hashlib
            st = p.stat()
            return {"key": key, "size": st.st_size, "etag": hashlib.md5(p.read_bytes()).hexdigest(),
                    "last_modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)}
        try:
            r = self.s3.head_object(Bucket=bucket, Key=key)
        except Exception as e:
            if getattr(e, "response", {}).get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return {"key": key, "size": r["ContentLength"], "etag": r["ETag"].strip('"'), "last_modified": r["LastModified"].astimezone(timezone.utc)}

    def list_keys(self, bucket: str, prefix: str) -> list[str]:
        """Claves (rutas completas dentro del bucket) bajo `prefix/`, ordenadas."""
        prefix = prefix.strip("/") + "/"
        if self.local_root:
            base = self._local(bucket, prefix)
            if not base.exists():
                return []
            return sorted(f"{prefix}{p.relative_to(base).as_posix()}" for p in base.rglob("*") if p.is_file())
        out = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            out += [o["Key"] for o in page.get("Contents", [])]
        return sorted(out)

    def delete_prefix(self, bucket: str, prefix: str) -> None:
        if self.local_root:
            shutil.rmtree(self._local(bucket, prefix), ignore_errors=True)
            return
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix.strip("/") + "/"):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objs:
                self.s3.delete_objects(Bucket=bucket, Delete={"Objects": objs})

    def copy_prefix(self, bucket: str, src_prefix: str, dst_prefix: str, workers: int = 8) -> list[str]:
        """Copia (dentro del mismo bucket) los archivos de datos de `src_prefix` a `dst_prefix`, omitiendo los que empiezan por
        '_' o '.' (marcadores de Spark). Devuelve las claves destino."""
        src, dst = src_prefix.strip("/") + "/", dst_prefix.strip("/") + "/"
        pairs = []
        for k in self.list_keys(bucket, src_prefix):
            rel = k[len(src):]
            if rel.split("/")[-1].startswith(("_", ".")):
                continue
            pairs.append((k, dst + rel))

        def one(p):
            s, d = p
            if self.local_root:
                dp = self._local(bucket, d)
                dp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self._local(bucket, s), dp)
            else:
                self.s3.copy({"Bucket": bucket, "Key": s}, bucket, d)
            return d

        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            return list(ex.map(one, pairs))
