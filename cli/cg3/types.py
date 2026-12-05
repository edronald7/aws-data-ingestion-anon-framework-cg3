"""Tipos soportados y validación de valores de texto contra ellos."""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

DECIMAL_RE = re.compile(r"^decimal\((\d+),(\d+)\)$")
DEFAULT_DATE = "yyyy-MM-dd"
DEFAULT_TS = "yyyy-MM-dd HH:mm:ss"
_INT32 = (-(2**31), 2**31 - 1)
_INT64 = (-(2**63), 2**63 - 1)


def spark_to_py(fmt: str) -> str:
    """Convierte patrón estilo Spark a strptime (subconjunto común)."""
    for a, b in (("yyyy", "%Y"), ("MM", "%m"), ("dd", "%d"), ("HH", "%H"), ("mm", "%M"), ("ss", "%S")):
        fmt = fmt.replace(a, b)
    return fmt


def check_value(type_: str, value: str, date_fmt: str = DEFAULT_DATE, ts_fmt: str = DEFAULT_TS) -> bool:
    try:
        if type_ == "string":
            return True
        if type_ in ("int", "bigint"):
            lo, hi = _INT32 if type_ == "int" else _INT64
            return lo <= int(value) <= hi
        if type_ == "double":
            float(value)
            return True
        if type_ == "boolean":
            return value.lower() in ("true", "false", "1", "0")
        if type_ == "date":
            datetime.strptime(value, spark_to_py(date_fmt))
            return True
        if type_ == "timestamp":
            datetime.strptime(value, spark_to_py(ts_fmt))
            return True
        m = DECIMAL_RE.match(type_)
        if m:
            p, s = int(m.group(1)), int(m.group(2))
            d = Decimal(value)
            if not d.is_finite():
                return False
            digits = d.as_tuple()
            scale = max(-digits.exponent, 0)
            int_digits = max(len(digits.digits) + digits.exponent, 0)
            return scale <= s and int_digits <= p - s
    except (ValueError, InvalidOperation):
        return False
    return False


def athena_type(type_: str) -> str:
    return type_  # los tipos del schema ya coinciden con los de Athena/Hive
