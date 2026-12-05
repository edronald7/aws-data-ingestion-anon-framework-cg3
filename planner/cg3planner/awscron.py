"""Evaluador mínimo de cron de EventBridge: cron(min hora dia-mes mes dia-semana año).

Soporta *, ?, listas, rangos, pasos y nombres (JAN, MON). No soporta L, W ni #.
Se usa para saber cuál fue el último disparo del cron (ventana de elegibilidad).
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

_MONTHS = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
_DOW = {d: i + 1 for i, d in enumerate("SUN MON TUE WED THU FRI SAT".split())}  # AWS: 1=SUN..7=SAT


class CronError(ValueError):
    pass


def _field(text: str, lo: int, hi: int, names: dict | None = None) -> set[int] | None:
    """None = cualquier valor ('*' o '?'); si no, el conjunto permitido."""
    if text in ("*", "?"):
        return None
    out: set[int] = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            a, b = (_val(x, names) for x in part.split("-", 1))
        else:
            a = _val(part, names)
            b = hi if step != 1 else a
        if a < lo or b > hi or a > b or step < 1:
            raise CronError(f"valor fuera de rango: {text}")
        out.update(range(a, b + 1, step))
    return out


def _val(x: str, names: dict | None) -> int:
    x = x.upper()
    if names and x in names:
        return names[x]
    if re.fullmatch(r"\d+", x):
        return int(x)
    raise CronError(f"valor no soportado: {x}")


class Cron:
    def __init__(self, expr: str):
        m = re.fullmatch(r"\s*cron\((.*)\)\s*", expr)
        if not m:
            raise CronError(f"expresión no soportada (use cron(...)): {expr}")
        f = m.group(1).split()
        if len(f) != 6:
            raise CronError("cron necesita 6 campos: min hora dia-mes mes dia-semana año")
        self.minutes = _field(f[0], 0, 59) or set(range(60))
        self.hours = _field(f[1], 0, 23) or set(range(24))
        self.dom = _field(f[2], 1, 31, None)
        self.month = _field(f[3], 1, 12, _MONTHS)
        dow = _field(f[4], 1, 7, _DOW)
        self.dow = {(d - 2) % 7 for d in dow} if dow is not None else None  # a weekday() de Python (lunes=0)
        self.year = _field(f[5], 1970, 2199)
        if f[2] not in ("?", "*") and f[4] not in ("?", "*"):
            raise CronError("dia-mes y dia-semana: uno de los dos debe ser '?'")

    def _day_ok(self, d: date) -> bool:
        if self.year is not None and d.year not in self.year:
            return False
        if self.month is not None and d.month not in self.month:
            return False
        if self.dom is not None and d.day not in self.dom:
            return False
        if self.dow is not None and d.weekday() not in self.dow:
            return False
        return True

    def last_fire(self, now: datetime, tz: str = "UTC", lookback_days: int = 800) -> datetime | None:
        zone = ZoneInfo(tz)
        local = now.astimezone(zone)
        for off in range(lookback_days):
            d = local.date() - timedelta(days=off)
            if not self._day_ok(d):
                continue
            for h in sorted(self.hours, reverse=True):
                for mi in sorted(self.minutes, reverse=True):
                    cand = datetime.combine(d, time(h, mi), tzinfo=zone)
                    if cand <= local:
                        return cand.astimezone(timezone.utc)
        return None


def is_due(schedule: dict, last_launch: datetime | None, now: datetime) -> bool:
    """True si el cron disparó después de la última vez que se lanzó trabajo para la tabla."""
    if not schedule.get("enabled", True):
        return False
    fire = Cron(schedule["cron"]).last_fire(now, schedule.get("timezone", "UTC"))
    if fire is None:
        return False
    return last_launch is None or fire > last_launch
