#!/usr/bin/env bash
# Empaqueta el job para Glue: dist/cg3job.zip (--extra-py-files) y cg3_ingest.py (script principal).
set -euo pipefail
cd "$(dirname "$0")"
rm -rf dist && mkdir dist
zip -qr dist/cg3job.zip cg3job -x '*/__pycache__/*'
cp cg3_ingest.py dist/
echo "Listo: dist/cg3job.zip y dist/cg3_ingest.py"
echo "Subir a s3://<project>-artifacts-<env>/cg3/code/glue/ (lo hará 'cg3 bootstrap' en la fase 3)"
