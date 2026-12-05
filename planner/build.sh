#!/usr/bin/env bash
# Empaqueta el Planner para Lambda (python3.12, Linux x86_64): dist/planner.zip
# Incluye: cg3planner, el subconjunto compartido de cg3 (layout, tags, buckets) y PyYAML.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf dist build && mkdir -p dist build/cg3
cp -r cg3planner build/
cp ../cli/cg3/__init__.py ../cli/cg3/layout.py ../cli/cg3/tags.py ../cli/cg3/buckets.py build/cg3/
pip install --quiet --target build --platform manylinux2014_x86_64 --python-version 3.12 \
    --implementation cp --only-binary=:all: "pyyaml>=6"
(cd build && find . -name '__pycache__' -prune -exec rm -rf {} \; ; zip -qr ../dist/planner.zip .)
rm -rf build
echo "Listo: dist/planner.zip ($(du -h dist/planner.zip | cut -f1))"
