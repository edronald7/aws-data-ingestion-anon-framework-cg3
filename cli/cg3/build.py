"""Construcción de los artefactos de despliegue en Python puro (sin bash ni `zip`): equivale a planner/build.sh y job/build.sh.

- planner/dist/planner.zip : cg3planner + subconjunto compartido de cg3 + PyYAML (wheel Linux x86_64, Python 3.12)
- job/dist/cg3job.zip y job/dist/cg3_ingest.py : job de Glue
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

SHARED = ("__init__.py", "layout.py", "tags.py", "buckets.py")      # módulos de cg3 que viajan con el Planner


def _zip_dir(src: Path, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(src.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
                z.write(p, p.relative_to(src).as_posix())


def build_job(repo: Path) -> dict[str, Path]:
    job, dist = repo / "job", repo / "job" / "dist"
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:                      # el zip lleva `cg3job/` en la raíz
        shutil.copytree(job / "cg3job", Path(tmp) / "cg3job", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        _zip_dir(Path(tmp), dist / "cg3job.zip")
    shutil.copy(job / "cg3_ingest.py", dist / "cg3_ingest.py")
    return {"job_zip": dist / "cg3job.zip", "job_script": dist / "cg3_ingest.py"}


def _pip_install_yaml(target: Path) -> None:
    cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--target", str(target),
           "--platform", "manylinux2014_x86_64", "--python-version", "3.12", "--implementation", "cp",
           "--only-binary=:all:", "pyyaml>=6"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("no se pudo descargar PyYAML para la Lambda (¿hay internet?):\n" + (r.stderr or r.stdout)[-800:])


def build_planner(repo: Path, install_deps=_pip_install_yaml) -> dict[str, Path]:
    planner, dist = repo / "planner", repo / "planner" / "dist"
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        build = Path(tmp)
        shutil.copytree(planner / "cg3planner", build / "cg3planner", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (build / "cg3").mkdir()
        for name in SHARED:
            shutil.copy(repo / "cli" / "cg3" / name, build / "cg3" / name)
        install_deps(build)
        _zip_dir(build, dist / "planner.zip")
    return {"planner_zip": dist / "planner.zip"}


TRIGGER_MODULES = ("__init__", "plan", "keys", "ref", "store", "state", "alerting", "discovery", "configs", "glue_ops", "trigger", "handler")
TRIGGER_SHARED = ("__init__.py", "tags.py", "buckets.py")           # módulos de cg3 que viajan con el trigger de anonimización


def build_anon(repo: Path, install_deps=_pip_install_yaml) -> dict[str, Path]:
    """anon/dist/cg3anon.zip + cg3_anon.py (job de Glue) y anon_trigger.zip (Lambda, sin Spark). Equivale a anon/build.sh y
    anon/build_trigger.sh (la lista de módulos del trigger es la misma: una prueba lo verifica)."""
    anon, dist = repo / "anon", repo / "anon" / "dist"
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(anon / "cg3anon", Path(tmp) / "cg3anon", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        _zip_dir(Path(tmp), dist / "cg3anon.zip")
    shutil.copy(anon / "cg3_anon.py", dist / "cg3_anon.py")
    with tempfile.TemporaryDirectory() as tmp:
        build = Path(tmp)
        (build / "cg3anon").mkdir()
        (build / "cg3").mkdir()
        for m in TRIGGER_MODULES:
            shutil.copy(anon / "cg3anon" / f"{m}.py", build / "cg3anon" / f"{m}.py")
        for name in TRIGGER_SHARED:
            shutil.copy(repo / "cli" / "cg3" / name, build / "cg3" / name)
        install_deps(build)
        _zip_dir(build, dist / "anon_trigger.zip")
    return {"job_zip": dist / "cg3anon.zip", "job_script": dist / "cg3_anon.py", "trigger_zip": dist / "anon_trigger.zip"}


def anon_artifact_paths(repo: Path) -> dict[str, Path]:
    d = repo / "anon" / "dist"
    return {"job_zip": d / "cg3anon.zip", "job_script": d / "cg3_anon.py", "trigger_zip": d / "anon_trigger.zip",
            "template": repo / "infra" / "anon.yaml"}


def ensure_anon_artifacts(repo: Path, progress=None, force: bool = False) -> dict[str, Path]:
    say = progress or (lambda m: None)
    paths = anon_artifact_paths(repo)
    if force or not all(paths[k].exists() for k in ("job_zip", "job_script", "trigger_zip")):
        say("Construyendo los artefactos de la anonimización (descarga PyYAML con pip)…")
        build_anon(repo)
    if not paths["template"].exists():
        raise FileNotFoundError(f"falta {paths['template']}")
    return paths


def artifact_paths(repo: Path) -> dict[str, Path]:
    return {"planner_zip": repo / "planner/dist/planner.zip", "job_zip": repo / "job/dist/cg3job.zip",
            "job_script": repo / "job/dist/cg3_ingest.py", "template": repo / "infra/bootstrap.yaml",
            "sizing": repo / "examples/sizing.yaml"}


def ensure_artifacts(repo: Path, progress=None, force: bool = False) -> dict[str, Path]:
    """Devuelve las rutas de despliegue, construyendo lo que falte (o todo con `force`)."""
    say = progress or (lambda m: None)
    paths = artifact_paths(repo)
    if force or not paths["job_zip"].exists() or not paths["job_script"].exists():
        say("Construyendo el artefacto del job de Glue…")
        build_job(repo)
    if force or not paths["planner_zip"].exists():
        say("Construyendo el artefacto del Planner (descarga PyYAML con pip)…")
        build_planner(repo)
    for k in ("template", "sizing"):
        if not paths[k].exists():
            raise FileNotFoundError(f"falta {paths[k]}: ¿el repositorio está completo?")
    return paths
