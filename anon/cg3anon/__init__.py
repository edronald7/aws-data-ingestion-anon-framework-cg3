"""Módulo de anonimización de cg3 (docs/13). Núcleo compartido por el job de Glue y la Lambda de trigger.

Todo salvo `exprs.py` usa solo la biblioteca estándar (la Lambda no tiene Spark). Nada aquí usa pandas, pyarrow ni UDF.
"""
TOOL = "cg3-anon"
