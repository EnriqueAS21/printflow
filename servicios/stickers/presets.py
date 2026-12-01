"""Presets de ajustes de una tarjeta: dos incluidos y los que guarda el equipo.

Un preset cambia ajustes; nunca cantidad, medidas ni candado.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from . import biblioteca, solicitud


MAX_NOMBRE = 60

# Los incluidos cambian solo estos valores; los guardados llevan todos los ajustes.
PREDEFINIDOS = (
    {"id": "troquelado", "nombre": "Sticker troquelado",
     "ajustes": {"forma": "silueta", "ajuste_mm": 2.0}},
    {"id": "rectangular", "nombre": "Sticker rectangular",
     "ajustes": {"forma": "rectangulo", "ajuste_mm": -1.5, "radio_esquina_mm": 3.0}},
)


def _ruta(raiz: Path, id_preset) -> Path:
    if not biblioteca.es_id(id_preset):
        raise LookupError("El preset no existe.")
    ruta = raiz / f"{id_preset}.json"
    if not ruta.is_file():
        raise LookupError("El preset no existe.")
    return ruta


def leer(raiz, id_preset: str) -> dict:
    return json.loads(_ruta(Path(raiz), id_preset).read_text(encoding="utf-8"))


def _guardados(raiz: Path) -> list[dict]:
    if not raiz.is_dir():
        return []
    registros = []
    for ruta in raiz.glob("*.json"):
        if not biblioteca.es_id(ruta.stem):
            continue
        try:
            registros.append(json.loads(ruta.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return registros


def listar(raiz) -> list[dict]:
    """Los incluidos y después los guardados, por nombre."""
    propios = sorted(_guardados(Path(raiz)), key=lambda r: biblioteca._normalizar(r.get("nombre", "")))
    return [*({**p, "incluido": True} for p in PREDEFINIDOS), *propios]


def guardar(raiz, nombre, ajustes, id_usuario, nombre_usuario) -> dict:
    raiz = Path(raiz)
    if not isinstance(nombre, str) or not 1 <= len(nombre.strip()) <= MAX_NOMBRE:
        raise ValueError(f"Escribe el nombre del preset (hasta {MAX_NOMBRE} caracteres).")
    nombre = nombre.strip()
    limpios = solicitud.parsear_ajustes(ajustes)
    with biblioteca.CANDADO:
        buscado = biblioteca._normalizar(nombre)
        if any(biblioteca._normalizar(p.get("nombre", "")) == buscado for p in listar(raiz)):
            raise ValueError(f"Ya existe un preset llamado «{nombre}».")
        registro = {
            "id": uuid.uuid4().hex, "nombre": nombre, "ajustes": limpios,
            "creado_por": id_usuario, "creado_por_nombre": nombre_usuario,
            "creado": biblioteca._ahora(),
        }
        raiz.mkdir(parents=True, exist_ok=True)
        biblioteca._escribir_json(raiz / f"{registro['id']}.json", registro)
    return registro


def eliminar(raiz, id_preset: str) -> None:
    _ruta(Path(raiz), id_preset).unlink()
