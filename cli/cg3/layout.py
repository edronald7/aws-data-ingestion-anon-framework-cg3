"""Interpreta source.layout, p. ej. '{periodo:YYYYMMDD}/' o 'year={YYYY}/month={MM}/'."""
from __future__ import annotations

import re
from datetime import date, datetime

_TOKEN = re.compile(r"\{(\w+)(?::([^}]+))?\}")
_FMT = {"YYYY": r"\d{4}", "MM": r"\d{2}", "DD": r"\d{2}"}
_STD = {"YYYY", "MM", "DD"}


def _fmt_to_regex(fmt: str) -> str:
    out, i = "", 0
    while i < len(fmt):
        for tok, rx in _FMT.items():
            if fmt.startswith(tok, i):
                out += rx
                i += len(tok)
                break
        else:
            out += re.escape(fmt[i])
            i += 1
    return out


def layout_groups(layout: str) -> list[str]:
    return [m.group(1) for m in _TOKEN.finditer(layout or "")]


def layout_to_regex(layout: str) -> re.Pattern:
    pos, rx = 0, ""
    for m in _TOKEN.finditer(layout):
        rx += re.escape(layout[pos:m.start()])
        name, fmt = m.group(1), m.group(2)
        if fmt:
            body = _fmt_to_regex(fmt)
        elif name in _STD:
            body = _FMT[name]
        else:
            body = r"[^/]+"
        rx += f"(?P<{name}>{body})"
        pos = m.end()
    rx += re.escape(layout[pos:])
    return re.compile(r"^" + rx)


def _to_iso(value: str, fmt: str | None) -> str:
    if fmt:
        py = fmt.replace("YYYY", "%Y").replace("MM", "%m").replace("DD", "%d")
        return datetime.strptime(value, py).date().isoformat()
    return value


def parse_partition_values(layout: str, partitions: list[dict], rel_path: str) -> dict:
    """Extrae valores de partición de una ruta relativa. Lanza ValueError si no calza."""
    m = layout_to_regex(layout).match(rel_path)
    if not m:
        raise ValueError(f"'{rel_path}' no calza con layout '{layout}'")
    gd = m.groupdict()
    fmts = {t.group(1): t.group(2) for t in _TOKEN.finditer(layout)}
    out = {}
    for p in partitions:
        if p.get("from") != "path":
            continue
        n = p["name"]
        if n in gd:
            val = gd[n]
            out[n] = _to_iso(val, fmts.get(n)) if p["type"] == "date" else val
        elif _STD <= gd.keys():
            out[n] = date(int(gd["YYYY"]), int(gd["MM"]), int(gd["DD"])).isoformat()
    return out
