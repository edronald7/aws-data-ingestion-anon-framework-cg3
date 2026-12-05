# Cómo contribuir

¡Gracias por ayudar! Este proyecto acepta issues y pull requests.

## Antes de empezar
1. Lea `README.md`, `CLAUDE.md` (mapa del repositorio, contratos y convenciones) y los documentos de `docs/` del módulo que va a tocar.
2. Cree una rama desde `main` y mantenga el cambio acotado a un tema.

## Entorno de desarrollo
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e 'cli[aws]'
# Java 17/21 es necesario para las pruebas del job (Spark)
```

## Pruebas (deben pasar)
```bash
cd cli     && python -m unittest discover -s tests
cd planner && PYTHONPATH=. python -m unittest discover -s tests
cd job     && PYTHONPATH=. python -m unittest discover -s tests
cd smoke   && PYTHONPATH=. python -m unittest test_smoke test_rehearsal_local
cd anon    && PYTHONPATH=. python -m unittest discover -s tests -t .      # requiere pyspark y Java
node --test cli/tests/js/*.test.mjs                                          # front (opcional: también corre dentro de la suite del CLI)
cfn-lint infra/bootstrap.yaml infra/anon.yaml && python -m pyflakes cli/cg3 job/cg3job planner/cg3planner smoke anon/cg3anon anon/cg3_anon.py
```

La CI mide la cobertura y falla por debajo de un mínimo por paquete (`CLAUDE.md`): un cambio con código nuevo debe traer sus pruebas. Si añade un adaptador de S3, un comando del CLI o una función del front, copie el patrón de las pruebas existentes (moto aislado, dobles y `node:test`).

## Pruebas con AWS
Las pruebas con moto deben aislar las credenciales (`cli/tests/aws_guard.py`: moto iniciado en `setUp`, entorno falso y cuenta ficticia `123456789012`). Nunca ejecute pruebas ni comandos que escriban en AWS contra una cuenta que no sea de desarrollo; las pruebas de humo (`docs/08`, `docs/14`) usan datos sintéticos y se limpian al terminar.

## Reglas
- Todo cambio de comportamiento lleva **prueba** y actualiza la **documentación** correspondiente.
- Respete los contratos entre módulos (lista en `CLAUDE.md`); si cambia uno, actualice a todos sus consumidores en el mismo PR y anótelo en `CHANGELOG.md`.
- Los nombres de recursos salen de `cli/cg3/buckets.py` (`Names`); no los escriba a mano.
- Documentación en español; diagramas en **Mermaid**.
- No incluya credenciales, ids de cuenta, correos ni nombres internos reales (use `acme-lake`, `111111111111`, `acme.example`).
- Sea explícito sobre lo que probó: **local** (pruebas, moto) o **AWS real** (indique cuenta de pruebas, región y evidencia).

## Agentes de Claude Code
`.claude/agents/` define un agente por módulo (`cg3-cli`, `cg3-planner`, `cg3-job`, `cg3-calidad`, `cg3-anon`, `cg3-infra`, `cg3-operacion`, `cg3-docs`, `cg3-seguridad`, `cg3-release`). Son opcionales, pero encapsulan las reglas de cada módulo y sirven de guía de revisión.

## Pull requests
Describa el problema, la solución y cómo lo probó. Marque en la plantilla qué contratos toca. Los mantenedores pueden pedir una prueba en una cuenta AWS de pruebas para cambios de infraestructura.
