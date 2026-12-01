"""Separar un diseño en silueta en una imagen por contorno de corte."""

import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from servicios.stickers.biblioteca import MAX_NOMBRE
from servicios.stickers.contorno import calcular_silueta
from servicios.stickers.disenos import cargar_diseno
from servicios.stickers.separar import nombre_figura, orden_de_lectura, separar_figuras

from test_stickers_api import _solicitud, _subir, app, bitacora, cliente  # noqa: F401


ROJO = (220, 30, 30, 255)
VERDE = (30, 140, 60, 255)
AZUL = (30, 70, 200, 255)
NADA = (0, 0, 0, 0)


def _png(dibujar, ancho, alto) -> bytes:
    imagen = Image.new("RGBA", (ancho, alto), NADA)
    dibujar(ImageDraw.Draw(imagen))
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    return salida.getvalue()


def _hoja(d):
    """Hoja de 800 × 500 px con dos filas algo desalineadas; 0.1 mm por píxel."""
    d.rectangle((560, 30, 759, 129), fill=AZUL)  # fila 1, derecha (la más alta)
    d.ellipse((40, 50, 189, 199), fill=ROJO)  # fila 1, izquierda
    d.rectangle((300, 40, 399, 219), fill=VERDE)  # fila 1, centro
    d.rectangle((420, 320, 719, 419), fill=ROJO)  # fila 2, derecha
    d.ellipse((60, 300, 179, 459), fill=AZUL)  # fila 2, izquierda


def _diseno(tmp_path, dibujar=_hoja, ancho=800, alto=500):
    return cargar_diseno(_png(dibujar, ancho, alto), "hoja.png", tmp_path)


def _separar(info, ancho, alto, borde=1.0, umbral=20, rellenar=True):
    return separar_figuras(info, ancho, alto, borde, umbral, rellenar)


def _separar_hoja(tmp_path, borde=1.0):
    # El dibujo va de x 40..760 e y 30..460: 72 × 43 mm.
    info = _diseno(tmp_path)
    return info, _separar(info, 72 + 2 * borde, 43 + 2 * borde, borde)


def _imagen(figura) -> np.ndarray:
    return np.array(Image.open(io.BytesIO(figura.png)).convert("RGBA"))


def _colores(figura) -> set:
    pixeles = _imagen(figura).reshape(-1, 4)
    return {tuple(int(v) for v in c) for c in np.unique(pixeles[pixeles[:, 3] > 0], axis=0)}


def _caja(puntos):
    xs = [p[0] for p in puntos]
    ys = [p[1] for p in puntos]
    return min(xs), min(ys), max(xs), max(ys)


def test_orden_por_filas_y_de_izquierda_a_derecha(tmp_path):
    _, figuras = _separar_hoja(tmp_path)
    medidas = [(round(f.dibujo_mm[0]), round(f.dibujo_mm[1])) for f in figuras]
    assert medidas == [(15, 15), (10, 18), (20, 10), (12, 16), (30, 10)]


def test_orden_de_lectura_con_filas_desalineadas():
    cajas = [(200, 0, 260, 60), (0, 25, 60, 85), (100, 10, 160, 70), (0, 100, 60, 160)]
    assert orden_de_lectura(cajas) == [1, 2, 0, 3]


@pytest.mark.parametrize("borde", [0.5, 2.0])
def test_cada_figura_conserva_su_escala(tmp_path, borde):
    _, figuras = _separar_hoja(tmp_path, borde)
    for figura, (ancho, alto) in zip(figuras, [(15, 15), (10, 18), (20, 10), (12, 16), (30, 10)]):
        assert figura.dibujo_mm == pytest.approx((ancho, alto), abs=0.2)
        assert figura.ancho_mm == pytest.approx(figura.dibujo_mm[0] + 2 * borde, abs=0.15)
        assert figura.alto_mm == pytest.approx(figura.dibujo_mm[1] + 2 * borde, abs=0.15)


def test_la_figura_separada_se_corta_igual_que_en_la_hoja(tmp_path):
    info, figuras = _separar_hoja(tmp_path)
    original = calcular_silueta(info, 74, 45, 1)
    medidas = sorted(
        (x1 - x0, y1 - y0)
        for x0, y0, x1, y1 in (_caja(c.exterior) for c in original.contornos)
    )
    nuevas = []
    for figura in figuras:
        recorte = cargar_diseno(figura.png, "figura.png", tmp_path)
        silueta = calcular_silueta(recorte, figura.ancho_mm, figura.alto_mm, 1)
        assert len(silueta.contornos) == 1 and silueta.figuras == 1
        assert silueta.dibujo == pytest.approx(figura.dibujo_mm, abs=0.15)
        nuevas.append((figura.ancho_mm, figura.alto_mm))
    for (ancho, alto), (esperado_ancho, esperado_alto) in zip(sorted(nuevas), medidas):
        assert ancho == pytest.approx(esperado_ancho, abs=0.25)
        assert alto == pytest.approx(esperado_alto, abs=0.25)


def test_misma_resolucion_y_pixeles_originales(tmp_path):
    info, figuras = _separar_hoja(tmp_path)
    original = np.array(Image.open(info.ruta).convert("RGBA"))
    recorte = _imagen(figuras[0])  # círculo en x 40..190, y 50..200
    margen = (recorte.shape[1] - 150) // 2
    assert 9 <= margen <= 11  # 1 mm a 0.1 mm por píxel
    assert recorte.shape[:2] == (150 + 2 * margen, 150 + 2 * margen)
    trozo = original[50 - margen:200 + margen, 40 - margen:190 + margen]
    np.testing.assert_array_equal(recorte, trozo)


def test_el_recorte_no_incluye_vecinas(tmp_path):
    def dibujar(d):
        d.rectangle((20, 20, 59, 379), fill=ROJO)  # una L cuya caja contiene al cuadro
        d.rectangle((20, 340, 379, 379), fill=ROJO)
        d.rectangle((150, 100, 249, 199), fill=AZUL)

    figuras = _separar(_diseno(tmp_path, dibujar, 400, 400), 38, 38)
    assert [_colores(f) for f in figuras] in ([{ROJO}, {AZUL}], [{AZUL}, {ROJO}])


def test_figura_en_el_borde_de_la_imagen(tmp_path):
    def dibujar(d):
        d.rectangle((0, 0, 99, 99), fill=ROJO)
        d.rectangle((200, 0, 299, 99), fill=AZUL)

    figuras = _separar(_diseno(tmp_path, dibujar, 300, 100), 32, 12)
    recorte = _imagen(figuras[0])
    assert recorte.shape[0] > 100 and recorte[0, :, 3].max() == 0  # margen transparente


def test_figuras_unidas_por_el_borde_salen_juntas(tmp_path):
    def dibujar(d):
        d.ellipse((20, 20, 219, 219), fill=ROJO)
        d.ellipse((260, 20, 459, 219), fill=VERDE)  # a 4 mm de la primera
        d.ellipse((610, 20, 809, 219), fill=AZUL)  # a 15 mm de la segunda

    info = _diseno(tmp_path, dibujar, 830, 240)
    figuras = _separar(info, 85, 26, 3)
    assert [_colores(f) for f in figuras] == [{ROJO, VERDE}, {AZUL}]
    junta = cargar_diseno(figuras[0].png, "junta.png", tmp_path)
    silueta = calcular_silueta(junta, figuras[0].ancho_mm, figuras[0].alto_mm, 3)
    assert silueta.figuras == 2 and len(silueta.contornos) == 1
    assert figuras[0].dibujo_mm == pytest.approx((44, 20), abs=0.2)


def test_huecos(tmp_path):
    def dibujar(d):
        d.ellipse((50, 50, 349, 349), fill=VERDE)
        d.ellipse((100, 100, 299, 299), fill=NADA)
        d.ellipse((170, 170, 229, 229), fill=ROJO)

    info = _diseno(tmp_path, dibujar, 400, 400)
    with pytest.raises(ValueError, match="un solo contorno"):
        _separar(info, 32, 32)
    figuras = _separar(info, 32, 32, rellenar=False)
    assert sorted(len(_colores(f)) for f in figuras) == [1, 1]
    assert {c for f in figuras for c in _colores(f)} == {VERDE, ROJO}


def test_figuras_identicas_son_archivos_independientes(tmp_path):
    def dibujar(d):
        for x in (20, 220):
            d.rectangle((x, 20, x + 99, 119), fill=ROJO)

    assert len(_separar(_diseno(tmp_path, dibujar, 340, 140), 32, 12)) == 2


def test_nombre_de_figura_respeta_el_maximo():
    assert nombre_figura("hoja.png", 3) == "hoja.png · figura 3"
    largo = nombre_figura("x" * MAX_NOMBRE, 12)
    assert len(largo) == MAX_NOMBRE and largo.endswith(" · figura 12")


# --- API -------------------------------------------------------------------

AJUSTES = {"ancho_mm": 74, "alto_mm": 45, "ajuste_mm": 1, "umbral_alfa": 20,
           "rellenar_huecos": True}


@pytest.fixture
def hoja(cliente):  # noqa: F811
    return _subir(cliente, (_png(_hoja, 800, 500), "hoja.png")).get_json()["agregados"][0]


def _pedir(cliente, id_diseno, ajustes=AJUSTES):
    return cliente.post(f"/stickers/api/disenos/{id_diseno}/separar", json=ajustes)


def _biblioteca(cliente):
    return cliente.get("/stickers/api/biblioteca").get_json()["disenos"]


def _consultar(cliente, ids):
    return cliente.post("/stickers/api/temporales/consultar", json={"ids": ids}).get_json()["disenos"]


def _trabajo(figuras):
    disenos = [
        {"id": f["id"], "ancho_mm": f["ancho_mm"], "alto_mm": f["alto_mm"], "cantidad": 1,
         "forma": "silueta", "ajuste_mm": 1}
        for f in figuras
    ]
    return _solicitud(figuras[0]["id"], disenos=disenos)


def test_api_separar_crea_temporales_fuera_de_la_biblioteca(cliente, hoja, app):  # noqa: F811
    respuesta = _pedir(cliente, hoja["id"])
    assert respuesta.status_code == 200, respuesta.get_json()
    figuras = respuesta.get_json()["figuras"]
    assert [f["nombre"] for f in figuras] == [f"hoja.png · figura {n}" for n in range(1, 6)]
    assert all(f["temporal"] for f in figuras)
    assert len({f["id"] for f in figuras}) == 5
    assert [d["id"] for d in _biblioteca(cliente)] == [hoja["id"]]
    carpeta = app.instance_path + "/acomodo/temporales"
    assert all(open(f"{carpeta}/{f['id']}.png", "rb").read(4) == b"\x89PNG" for f in figuras)
    assert cliente.get(figuras[0]["url_mini"]).mimetype == "image/png"


def test_api_acomodar_y_exportar_con_temporales(cliente, hoja):  # noqa: F811
    figuras = _pedir(cliente, hoja["id"]).get_json()["figuras"]
    trabajo = _trabajo(figuras)
    datos = cliente.post("/stickers/api/calcular", json=trabajo).get_json()
    assert datos["success"] and datos["total"] == 5, datos
    assert [datos["disenos"][f["id"]]["tarjetas"] for f in figuras] == [1] * 5
    for tipo in ("impresion", "corte?grupo=0"):
        assert cliente.post(f"/stickers/api/exportar/{tipo}", json=trabajo).data.startswith(b"%PDF-")


def test_api_calcular_informa_cuantas_saldrian(cliente, hoja):  # noqa: F811
    solicitud = _solicitud(hoja["id"], diseno={"forma": "silueta", **AJUSTES})
    info = cliente.post("/stickers/api/calcular", json=solicitud).get_json()["disenos"][hoja["id"]]
    assert info["tarjetas"] == 5 and info["figuras_unidas"] == 0 and info["grupos_unidos"] == 0


def test_api_guardar_en_biblioteca_conserva_id_y_medida(cliente, hoja):  # noqa: F811
    figura = _pedir(cliente, hoja["id"]).get_json()["figuras"][4]
    respuesta = cliente.post(f"/stickers/api/temporales/{figura['id']}/guardar")
    guardado = respuesta.get_json()["diseno"]
    assert guardado["id"] == figura["id"]
    assert guardado["temporal"] is False and guardado["duplicado"] is False
    assert (guardado["ancho_mm"], guardado["alto_mm"]) == pytest.approx((30, 10), abs=0.2)
    assert figura["id"] in [d["id"] for d in _biblioteca(cliente)]
    assert _consultar(cliente, [figura["id"]]) == []
    assert cliente.get(figura["url_mini"]).status_code == 200


def test_api_guardar_repetida_no_duplica(cliente, hoja):  # noqa: F811
    primera = _pedir(cliente, hoja["id"]).get_json()["figuras"][0]
    otra = _pedir(cliente, hoja["id"]).get_json()["figuras"][0]
    cliente.post(f"/stickers/api/temporales/{primera['id']}/guardar")
    repetida = cliente.post(f"/stickers/api/temporales/{otra['id']}/guardar").get_json()["diseno"]
    assert repetida["duplicado"] is True and repetida["id"] == primera["id"]
    assert len(_biblioteca(cliente)) == 2
    assert [d["id"] for d in _consultar(cliente, [otra["id"]])] == [otra["id"]]


def test_api_descartar_solo_borra_temporales(cliente, hoja):  # noqa: F811
    figuras = _pedir(cliente, hoja["id"]).get_json()["figuras"]
    ids = [f["id"] for f in figuras] + [hoja["id"], "no-existe"]
    assert cliente.post("/stickers/api/temporales/descartar", json={"ids": ids}).status_code == 200
    assert _consultar(cliente, ids) == []
    assert [d["id"] for d in _biblioteca(cliente)] == [hoja["id"]]


def test_api_separar_una_figura_ya_separada(cliente, tmp_path):  # noqa: F811
    def dibujar(d):
        d.ellipse((20, 20, 219, 219), fill=ROJO)
        d.ellipse((260, 20, 459, 219), fill=VERDE)
        d.ellipse((610, 20, 809, 219), fill=AZUL)

    original = _subir(cliente, (_png(dibujar, 830, 240), "tres.png")).get_json()["agregados"][0]
    ajustes = {**AJUSTES, "ancho_mm": 85, "alto_mm": 26, "ajuste_mm": 3}
    junta = _pedir(cliente, original["id"], ajustes).get_json()["figuras"][0]
    # Con menos borde, la tarjeta que salió junta se puede volver a separar.
    ajustes = {**AJUSTES, "ancho_mm": junta["dibujo_mm"][0] + 2, "alto_mm": junta["dibujo_mm"][1] + 2}
    figuras = _pedir(cliente, junta["id"], ajustes).get_json()["figuras"]
    assert len(figuras) == 2
    assert [f["dibujo_mm"][0] for f in figuras] == pytest.approx([20, 20], abs=0.3)


@pytest.mark.parametrize("ruta, cuerpo, codigo", [
    ("disenos/" + "0" * 32 + "/separar", AJUSTES, 404),
    ("disenos/" + "0" * 32 + "/separar", {}, 400),
    ("temporales/" + "0" * 32 + "/guardar", None, 404),
    ("temporales/consultar", {"ids": "x"}, 400),
    ("temporales/descartar", {}, 400),
])
def test_api_errores(cliente, ruta, cuerpo, codigo):  # noqa: F811
    assert cliente.post(f"/stickers/api/{ruta}", json=cuerpo).status_code == codigo


@pytest.mark.parametrize("forma, ancho, codigo", [
    ("silueta", 3, 200), ("silueta", 0.5, 400), ("rectangulo", 3, 400),
])
def test_api_medida_minima(cliente, forma, ancho, codigo):  # noqa: F811
    logo = _subir(cliente).get_json()["agregados"][0]  # una sola figura rectangular
    solicitud = _solicitud(
        logo["id"], diseno={"forma": forma, "ancho_mm": ancho, "alto_mm": ancho, "ajuste_mm": 0.5}
    )
    assert cliente.post("/stickers/api/calcular", json=solicitud).status_code == codigo
