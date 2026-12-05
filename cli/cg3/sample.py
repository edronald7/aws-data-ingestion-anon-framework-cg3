"""Lectura de muestras locales (texto delimitado, opcionalmente .gz)."""
from __future__ import annotations

import csv
import gzip
import io
from pathlib import Path


def read_bytes(path: str | Path, limit: int | None = None) -> bytes:
    p = Path(path)
    if p.suffix == ".gz":
        with gzip.open(p, "rb") as f:
            return f.read(limit) if limit else f.read()
    with open(p, "rb") as f:
        return f.read(limit) if limit else f.read()


def iter_rows(path: str | Path, encoding: str, sep: str, quote: str = '"', max_rows: int | None = None):
    data = read_bytes(path)
    text = io.StringIO(data.decode(encoding))
    reader = csv.reader(text, delimiter=sep, quotechar=quote)
    for i, row in enumerate(reader):
        if max_rows is not None and i >= max_rows:
            break
        yield row
