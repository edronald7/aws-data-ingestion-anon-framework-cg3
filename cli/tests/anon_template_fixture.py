"""Catálogo de plantillas de PRUEBA, fijo e independiente del real (`schema/anon.schema.json`): cada equipo puede borrar de ese catálogo las
plantillas de los países que no usa sin que fallen las pruebas de la lógica. Las pruebas que sí miran el catálogo real solo comprueban su
consistencia (ejemplos, pasos, versiones), nunca qué plantillas contiene."""
from unittest import mock

from cg3 import anontemplates

FIX = {
    "doc_demo": {"pais": "", "tipo": "documento", "descripcion": "Documento de prueba de 8 dígitos.", "current": 1,
                 "versions": {"1": {"steps": ["trim", "digits", {"pad_left": {"width": 8}}, {"null_if": {"pattern": "^0+$"}}],
                                    "examples": [["1234567", "01234567"], [" 12.345.678 ", "12345678"], ["0", None], ["N/A", None]]}}},
    "tel_demo": {"pais": "", "tipo": "telefono", "descripcion": "Teléfono de prueba de 9 dígitos sin prefijo 51.", "current": 1,
                 "versions": {"1": {"steps": ["trim", "digits", {"replace": {"pattern": "^(00)?51(?=[0-9]{9}$)", "with": ""}}],
                                    "examples": [["+51 987 654 321", "987654321"], ["987-654-321", "987654321"]]}}},
}
ALIAS = "doc_demo"


def patched(fixture=None):
    """Decorador / administrador de contexto que sustituye el catálogo por el de prueba (o el que se indique)."""
    data = FIX if fixture is None else fixture
    return mock.patch.object(anontemplates, "catalog", new=lambda: data)          # `new=`: el decorador no añade argumentos a la prueba
