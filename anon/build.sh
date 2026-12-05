#!/usr/bin/env bash
# Empaqueta el job de anonimización para Glue: dist/cg3anon.zip (--extra-py-files) y cg3_anon.py (script principal).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p dist && rm -f dist/cg3anon.zip dist/cg3_anon.py
zip -qr dist/cg3anon.zip cg3anon -x '*/__pycache__/*'
cp cg3_anon.py dist/
echo "Listo: dist/cg3anon.zip y dist/cg3_anon.py"
echo "Subir a s3://<project>-artifacts-<env>/cg3/code/anon/ (lo hará 'cg3 anon bootstrap')"
