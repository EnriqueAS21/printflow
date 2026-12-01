"""Al unir "redondeado" con "rectángulo" no cambia ninguna medida ni corte.

tests/fixtures/stickers_cortes_v1.json se generó con la versión anterior: cada
tarjeta tal como se guardaba y las medidas y trazos que producía.
"""

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from servicios.stickers import migracion, solicitud
from servicios.stickers.disenos import cargar_diseno
from servicios.stickers.exportar import ubicar
from servicios.stickers.geometria import Colocacion
from servicios.stickers.trazos import obtener_trazo, trazo_fondo, trazo_recorte


RAIZ = Path(__file__).resolve().parents[1]
ANTES = json.loads((RAIZ / "tests" / "fixtures" / "stickers_cortes_v1.json").read_text())
# Un "redondeado" con radio 0 redondeaba las esquinas de lo que sale del corte;
# como rectángulo recto ahora son rectas. Su línea de corte es la misma.
SOLO_CAMBIAN_ESQUINAS_DEL_SANGRADO = {"redondeado_radio_cero"}


def _imagen(carpeta):
    """La misma imagen con la que se generó la referencia."""
    imagen = Image.new("RGBA", (600, 300), (0, 0, 0, 0))
    imagen.paste((200, 30, 30, 255), (10, 10, 590, 290))
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    return cargar_diseno(salida.getvalue(), "caso.png", carpeta)


def _sin_tramos_nulos(trazo):
    """Quita rectas y curvas de longitud cero, que no dibujan nada."""
    limpio, actual = [], None
    for comando in trazo:
        if comando[0] == "Z":
            limpio.append(["Z"])
            continue
        puntos = [tuple(round(v, 3) + 0.0 for v in comando[i:i + 2])
                  for i in range(1, len(comando), 2)]
        if comando[0] != "M" and all(p == actual for p in puntos):
            continue
        actual = puntos[-1]
        limpio.append([comando[0], *(v for p in puntos for v in p)])
    return limpio


def _extremos(trazo):
    xs = [v for c in trazo for v in c[1::2]]
    ys = [v for c in trazo for v in c[2::2]]
    return min(xs), min(ys), max(xs), max(ys)


def _comprobar(info, nombre, tarjeta, version):
    datos = {"tipo": "sin_corte", "hoja": {"ancho_mm": 215.9, "alto_mm": 279.4},
             "disenos": [{**tarjeta, "id": info.id, "ancho_mm": tarjeta.get("ancho_mm", 50),
                          "cantidad": 1}]}
    if version:
        datos["version"] = version
    _, _, stickers, ajustes, *_ = solicitud.parsear(datos, {info.id: info})
    sticker, ajuste = stickers[0], ajustes[info.id]
    antes = ANTES[nombre]
    assert [sticker.ancho_mm, sticker.alto_mm] == antes["medidas"]
    ubic = ubicar(info, sticker.ancho_mm, sticker.alto_mm, sticker.forma, ajuste)
    assert [ubic.x, ubic.y, ubic.ancho, ubic.alto, *ubic.dibujo] == pytest.approx(
        antes["imagen"], abs=1e-3)
    col = Colocacion(info.id, 0.0, 0.0, sticker.ancho_mm, sticker.alto_mm, sticker.forma)
    trazos = {
        "corte": obtener_trazo(col, ajuste, info),
        "recorte": trazo_recorte(col, ajuste, info),
        "fondo": trazo_fondo(col, ajuste, info) if ajuste.color_fondo else None,
    }
    for parte, trazo in trazos.items():
        if antes[parte] is None:
            assert trazo is None
            continue
        nuevo, viejo = _sin_tramos_nulos(trazo), _sin_tramos_nulos(antes[parte])
        if parte != "corte" and nombre in SOLO_CAMBIAN_ESQUINAS_DEL_SANGRADO:
            assert _extremos(nuevo) == pytest.approx(_extremos(viejo), abs=1e-3), parte
            continue
        assert [c[0] for c in nuevo] == [c[0] for c in viejo], parte
        for a, b in zip(nuevo, viejo):
            assert a[1:] == pytest.approx(b[1:], abs=2e-3), parte


@pytest.mark.parametrize("nombre", list(ANTES))
def test_una_pantalla_anterior_produce_lo_mismo(tmp_path, nombre):
    _comprobar(_imagen(tmp_path), nombre, ANTES[nombre]["tarjeta"], None)


@pytest.mark.parametrize("nombre", list(ANTES))
def test_la_tarjeta_migrada_produce_lo_mismo(tmp_path, nombre):
    migrada = migracion.migrar_diseno(ANTES[nombre]["tarjeta"])
    assert migrada.get("forma", "rectangulo") in solicitud.FORMAS
    _comprobar(_imagen(tmp_path), nombre, migrada, migracion.VERSION)


@pytest.mark.skipif(shutil.which("node") is None, reason="se necesita Node para probar la pantalla")
def test_la_migracion_del_navegador_produce_lo_mismo(tmp_path):
    guion = (
        "const m = require(process.argv[1]); const casos = JSON.parse(process.argv[2]);"
        "const r = {}; for (const [n, d] of Object.entries(casos)) {"
        " r[n] = m.migrarDiseno(d, undefined);"
        " if (JSON.stringify(m.migrarDiseno(r[n], m.VERSION)) !== JSON.stringify(r[n])) throw new Error(n); }"
        "console.log(JSON.stringify({version: m.VERSION, casos: r}));"
    )
    casos = {nombre: caso["tarjeta"] for nombre, caso in ANTES.items()}
    proceso = subprocess.run(
        ["node", "-e", guion, str(RAIZ / "static" / "stickers" / "migracion.js"), json.dumps(casos)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert proceso.returncode == 0, proceso.stderr
    salida = json.loads(proceso.stdout)
    assert salida["version"] == migracion.VERSION
    info = _imagen(tmp_path)
    for nombre, migrada in salida["casos"].items():
        servidor = migracion.migrar_diseno(casos[nombre])
        assert migrada["forma"] == servidor.get("forma", "rectangulo"), nombre
        assert migrada["radio_esquina_mm"] == servidor["radio_esquina_mm"], nombre
        # Se envía como la pantalla: sin los campos que quedaron vacíos.
        enviada = {k: v for k, v in migrada.items() if v is not None}
        _comprobar(info, nombre, enviada, migracion.VERSION)


def test_lo_actual_no_se_migra(tmp_path):
    info = _imagen(tmp_path)
    datos = {"version": 2, "tipo": "sin_corte", "hoja": {"ancho_mm": 215.9, "alto_mm": 279.4},
             "disenos": [{"id": info.id, "ancho_mm": 50, "alto_mm": 25, "cantidad": 1,
                          "forma": "rectangulo", "radio_esquina_mm": 4}]}
    assert solicitud.parsear(datos, {info.id: info})[3][info.id].radio_esquina_mm == 4
    del datos["disenos"][0]["radio_esquina_mm"]  # un diseño nuevo empieza recto
    assert solicitud.parsear(datos, {info.id: info})[3][info.id].radio_esquina_mm == 0
    datos["disenos"][0]["forma"] = "redondeado"
    with pytest.raises(ValueError, match="forma debe ser uno de"):
        solicitud.parsear(datos, {info.id: info})
