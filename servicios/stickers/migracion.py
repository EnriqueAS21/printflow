"""Cambios en lo que se guarda de cada tarjeta, para usar lo hecho con versiones anteriores.

Versión 2: la forma "redondeado" desaparece; es un rectángulo con radio de esquina.
La pantalla aplica la misma regla en static/stickers/migracion.js.
"""

from __future__ import annotations


VERSION = 2
RADIO_V1_MM = 3.0  # radio que tenía un "redondeado" si no se indicaba


def es_antigua(datos: dict) -> bool:
    version = datos.get("version")
    return not (isinstance(version, (int, float)) and version >= VERSION)


def migrar_diseno(diseno):
    """Una tarjeta de la versión 1 pasada a la actual, sin cambiar lo que mide ni lo que corta."""
    if not isinstance(diseno, dict):
        return diseno
    migrado = dict(diseno)
    if migrado.get("forma") == "redondeado":
        migrado["forma"] = "rectangulo"
        migrado.setdefault("radio_esquina_mm", RADIO_V1_MM)
    else:
        migrado["radio_esquina_mm"] = 0  # antes se ignoraba en las demás formas
    return migrado
