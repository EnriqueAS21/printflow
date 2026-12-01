"""Presets de ajustes: los incluidos y los que guarda el equipo."""

from pathlib import Path

import pytest

from test_stickers_api import app, bitacora, cliente  # noqa: F401
from test_stickers_trabajos import _como, usuario  # noqa: F401


AJUSTES = {
    "forma": "silueta", "modo": "cubrir", "ajuste_mm": 1.5, "sangrado_mm": 2, "padding_mm": 2,
    "radio_esquina_mm": 0, "color_fondo": "#ff0000", "umbral_alfa": 40, "rellenar_huecos": False,
}


def _lista(cliente):  # noqa: F811
    return cliente.get("/stickers/api/presets").get_json()["presets"]


def _guardar(cliente, nombre="Etiqueta redonda", **cambios):  # noqa: F811
    return cliente.post("/stickers/api/presets",
                        json={"nombre": nombre, "ajustes": {**AJUSTES, **cambios}})


def test_los_incluidos(cliente, usuario):  # noqa: F811
    troquelado, rectangular = _lista(cliente)
    assert troquelado["nombre"] == "Sticker troquelado"
    assert troquelado["ajustes"] == {"forma": "silueta", "ajuste_mm": 2.0}
    assert rectangular["nombre"] == "Sticker rectangular"
    assert rectangular["ajustes"] == {
        "forma": "rectangulo", "ajuste_mm": -1.5, "radio_esquina_mm": 3.0}
    assert not troquelado["puede_eliminar"] and not rectangular["puede_eliminar"]
    for preset in (troquelado, rectangular):
        assert cliente.delete(f"/stickers/api/presets/{preset['id']}").status_code == 404


def test_guardar_conserva_solo_ajustes(cliente, app, usuario):  # noqa: F811
    datos = _guardar(cliente, cantidad=9, ancho_mm=10, candado=False).get_json()
    assert datos["preset"]["ajustes"] == {**AJUSTES, "color_fondo": "#FF0000"}
    assert [p["nombre"] for p in _lista(cliente)][2:] == ["Etiqueta redonda"]
    assert len(list((Path(app.instance_path) / "acomodo" / "presets").glob("*.json"))) == 1


@pytest.mark.parametrize("nombre", ["  ", "x" * 61, "etiqueta REDONDA", "Sticker Troquelado"])
def test_nombre_vacio_largo_o_repetido(cliente, usuario, nombre):  # noqa: F811
    _guardar(cliente)
    respuesta = _guardar(cliente, nombre)
    assert respuesta.status_code == 400 and "preset" in respuesta.get_json()["error"]
    assert len(_lista(cliente)) == 3


@pytest.mark.parametrize("cambio", [
    {"forma": "redondeado"}, {"ajuste_mm": 40}, {"color_fondo": "rojo"}, {"umbral_alfa": None},
])
def test_ajustes_invalidos(cliente, usuario, cambio):  # noqa: F811
    assert _guardar(cliente, **cambio).status_code == 400
    assert len(_lista(cliente)) == 2


def test_solo_elimina_quien_lo_creo_o_un_administrador(cliente, usuario):  # noqa: F811
    primero = _guardar(cliente, "Uno").get_json()["preset"]
    segundo = _guardar(cliente, "Dos").get_json()["preset"]
    _como(usuario, 2, "Beto")
    assert not any(p["puede_eliminar"] for p in _lista(cliente))
    assert cliente.delete(f"/stickers/api/presets/{primero['id']}").status_code == 403
    _como(usuario, 1, "Ana")
    assert cliente.delete(f"/stickers/api/presets/{primero['id']}").status_code == 200
    _como(usuario, 3, "Jefa", "Administrador")
    assert cliente.delete(f"/stickers/api/presets/{segundo['id']}").status_code == 200
    assert len(_lista(cliente)) == 2
