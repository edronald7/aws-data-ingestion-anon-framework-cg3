#!/usr/bin/env bash
# Empaqueta la Lambda de trigger de anonimización (python3.12, Linux x86_64): dist/anon_trigger.zip
# Incluye solo los módulos de cg3anon que importa el handler (sin Spark), el subconjunto compartido de cg3 (tags, buckets) y PyYAML.
set -euo pipefail
cd "$(dirname "$0")"
MODULES="__init__ plan keys ref store state alerting discovery configs glue_ops trigger handler"
mkdir -p dist && rm -rf dist/anon_trigger.zip build_trigger && mkdir -p build_trigger/cg3anon build_trigger/cg3
for m in $MODULES; do cp "cg3anon/$m.py" build_trigger/cg3anon/; done
cp ../cli/cg3/__init__.py ../cli/cg3/tags.py ../cli/cg3/buckets.py build_trigger/cg3/
pip install --quiet --target build_trigger --platform manylinux2014_x86_64 --python-version 3.12 \
    --implementation cp --only-binary=:all: "pyyaml>=6"
(cd build_trigger && find . -name '__pycache__' -prune -exec rm -rf {} \; ; zip -qr ../dist/anon_trigger.zip .)
rm -rf build_trigger
echo "Listo: dist/anon_trigger.zip ($(du -h dist/anon_trigger.zip | cut -f1))"
echo "Subir a s3://<project>-artifacts-<env>/cg3/code/anon/ (lo hará 'cg3 anon bootstrap')"
