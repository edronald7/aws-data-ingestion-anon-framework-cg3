import sys
from pathlib import Path

# El trigger usa `cg3.buckets` y `cg3.tags` (módulos de solo biblioteca estándar que el zip de la Lambda incluye)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "cli"))
