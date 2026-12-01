import io
import re
import time
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from PIL import Image, ImageDraw

from servicios.stickers.contorno import calcular_silueta
from servicios.stickers.corte import generar_svg_corte
from servicios.stickers.disenos import cargar_diseno, colocar
from servicios.stickers.exportar import Ajuste
from servicios.stickers.geometria import Colocacion, Hoja, Marcas, Sticker, acomodar
from servicios.stickers.solicitud import avisos, info_disenos
from servicios.stickers.trazos import obtener_trazo


NEGRO = (0, 0, 0, 255)
SIN_ALFA = (0, 0, 0, 0)


def _png(dibujar, ancho=400, alto=400) -> bytes:
    imagen = Image.new("RGBA", (ancho, alto), SIN_ALFA)
    dibujar(ImageDraw.Draw(imagen))
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    return salida.getvalue()


def _diseno(tmp_path, dibujar, ancho=400, alto=400):
    return cargar_diseno(_png(dibujar, ancho, alto), "prueba.png", tmp_path)


def _circulo(tmp_path):
    return _diseno(tmp_path, lambda d: d.ellipse((50, 50, 349, 349), fill=(255, 0, 0, 255)))


def _rectangulo(tmp_path):
    return _diseno(tmp_path, lambda d: d.rectangle((40, 100, 359, 299), fill=(0, 0, 255, 255)))


def _tres_circulos(tmp_path):
    """Tres círculos de 200 px; huecos de 40 px y 150 px entre ellos (790 × 200 px)."""
    def dibujar(d):
        for x in (20, 260, 610):
            d.ellipse((x, 20, x + 199, 219), fill=NEGRO)
    return _diseno(tmp_path, dibujar, 830, 240)


def _tres(info, borde, **opciones):
    # El dibujo mide siempre 79 × 20 mm (0.1 mm por píxel): la caja crece con el borde.
    return calcular_silueta(info, 79 + 2 * borde, 20 + 2 * borde, borde, **opciones)


def _dona(tmp_path, centro=False):
    def dibujar(d):
        d.ellipse((50, 50, 349, 349), fill=NEGRO)
        d.ellipse((120, 120, 279, 279), fill=SIN_ALFA)
        if centro:
            d.ellipse((170, 170, 229, 229), fill=NEGRO)
    return _diseno(tmp_path, dibujar)


def _caja(puntos):
    xs = [p[0] for p in puntos]
    ys = [p[1] for p in puntos]
    return min(xs), min(ys), max(xs), max(ys)


def _caja_silueta(silueta):
    return _caja([p for c in silueta.contornos for p in c.exterior])


def test_tres_circulos_separados(tmp_path):
    silueta = _tres(_tres_circulos(tmp_path), 1)
    assert silueta.figuras == 3
    assert len(silueta.contornos) == 3
    assert silueta.figuras_unidas == 0 and silueta.contornos_unidos == 0
    for contorno, izquierda in zip(sorted(silueta.contornos, key=lambda c: _caja(c.exterior)[0]),
                                   (0, 24, 59)):
        x0, y0, x1, y1 = _caja(contorno.exterior)
        assert x0 == pytest.approx(izquierda, abs=0.2)
        assert x1 - x0 == pytest.approx(22, abs=0.2)
        assert y1 - y0 == pytest.approx(22, abs=0.2)


@pytest.mark.parametrize("borde, contornos, unidas, grupos", [(3, 2, 2, 1), (8.5, 1, 3, 1)])
def test_borde_grande_une_figuras(tmp_path, borde, contornos, unidas, grupos):
    silueta = _tres(_tres_circulos(tmp_path), borde)
    assert silueta.figuras == 3
    assert len(silueta.contornos) == contornos
    assert silueta.figuras_unidas == unidas
    assert silueta.contornos_unidos == grupos


def test_aviso_de_figuras_unidas(tmp_path):
    info = _tres_circulos(tmp_path)
    ajustes = {info.id: Ajuste(ajuste_mm=3)}
    stickers = [Sticker(info.id, 85, 26, 1, "silueta")]
    datos = info_disenos(stickers, ajustes, {info.id: info})[info.id]
    assert datos["figuras"] == 3 and datos["contornos"] == 2
    assert datos["dibujo_mm"] == pytest.approx([79, 20], abs=0.2)
    assert "2 figuras se unieron en 1 contorno" in datos["avisos"][0]
    assert any("se unieron" in a for a in avisos(ajustes, 3.0, {info.id: info}, stickers))


def test_sin_aviso_si_no_se_unen(tmp_path):
    info = _tres_circulos(tmp_path)
    stickers = [Sticker(info.id, 81, 22, 1, "silueta")]
    datos = info_disenos(stickers, {info.id: Ajuste(ajuste_mm=1)}, {info.id: info})[info.id]
    assert datos["avisos"] == []


@pytest.mark.parametrize("borde", [0.5, 2, 6])
def test_la_caja_es_el_tamano_final(tmp_path, borde):
    silueta = calcular_silueta(_rectangulo(tmp_path), 80, 50, borde)
    assert _caja_silueta(silueta) == pytest.approx((0, 0, 80, 50), abs=1e-6)
    assert silueta.dibujo == pytest.approx((80 - 2 * borde, 50 - 2 * borde), abs=0.2)


def test_imagen_alineada_con_el_contorno(tmp_path):
    info = _rectangulo(tmp_path)  # dibujo en x 40..360, y 100..300 de 400 × 400
    ubic = colocar(info, 80, 50, "silueta", "cubrir", ajuste_mm=3)
    assert ubic.x + 40 * ubic.ancho / 400 == pytest.approx(3, abs=0.2)
    assert ubic.x + 360 * ubic.ancho / 400 == pytest.approx(77, abs=0.2)
    assert ubic.y + 100 * ubic.alto / 400 == pytest.approx(3, abs=0.2)
    assert ubic.y + 300 * ubic.alto / 400 == pytest.approx(47, abs=0.2)


def test_circulo_radio(tmp_path):
    silueta = calcular_silueta(_circulo(tmp_path), 50, 50, 2)
    assert silueta.figuras == 1 and len(silueta.contornos) == 1
    p = np.array(silueta.contornos[0].exterior)
    distancia = np.hypot(p[:, 0] - 25, p[:, 1] - 25)
    assert np.all(np.abs(distancia - 25) <= 0.3)
    assert len(p) < 400


def test_baja_resolucion_sin_escalones(tmp_path):
    info = _diseno(tmp_path, lambda d: d.ellipse((0, 0, 39, 39), fill=NEGRO), 40, 40)
    silueta = calcular_silueta(info, 50, 50, 1)  # 1.2 mm por píxel
    p = np.array(silueta.contornos[0].exterior)
    distancia = np.hypot(p[:, 0] - 25, p[:, 1] - 25)
    assert distancia.max() - distancia.min() < 1.0


def test_ruido_se_descarta(tmp_path):
    def dibujar(d):
        d.rectangle((40, 100, 359, 299), fill=NEGRO)
        d.rectangle((2, 2, 9, 9), fill=NEGRO)  # menos de 2 mm²
        d.rectangle((390, 390, 391, 391), fill=NEGRO)  # lo quita la apertura
    silueta = calcular_silueta(_diseno(tmp_path, dibujar), 34, 22, 1)  # 0.1 mm por píxel
    assert silueta.figuras == 1 and len(silueta.contornos) == 1
    assert silueta.dibujo == pytest.approx((32, 20), abs=0.2)


def test_umbral_de_transparencia(tmp_path):
    def dibujar(d):
        d.rectangle((50, 50, 149, 149), fill=NEGRO)
        d.rectangle((250, 50, 349, 149), fill=(0, 0, 0, 15))
    info = _diseno(tmp_path, dibujar, 400, 200)
    assert calcular_silueta(info, 40, 40, 1).figuras == 1
    assert calcular_silueta(info, 40, 20, 1, umbral_alfa=10).figuras == 2


def test_rellenar_huecos(tmp_path):
    info = _dona(tmp_path)  # 0.1 mm por píxel: radio exterior 15 mm, interior 8 mm
    con_relleno = calcular_silueta(info, 32, 32, 1)
    assert len(con_relleno.contornos) == 1 and con_relleno.contornos[0].huecos == ()
    sin_relleno = calcular_silueta(info, 32, 32, 1, rellenar_huecos=False)
    assert len(sin_relleno.contornos) == 1
    (hueco,) = sin_relleno.contornos[0].huecos
    x0, _, x1, _ = _caja(hueco)
    assert x1 - x0 == pytest.approx(2 * (8 - 1), abs=0.3)


def test_figura_dentro_de_un_hueco(tmp_path):
    info = _dona(tmp_path, centro=True)
    assert calcular_silueta(info, 32, 32, 0.5).figuras == 1
    sin_relleno = calcular_silueta(info, 32, 32, 0.5, rellenar_huecos=False)
    assert sin_relleno.figuras == 2
    assert len(sin_relleno.contornos) == 2 and sin_relleno.figuras_unidas == 0


def test_trazo_con_un_subtrazo_por_contorno(tmp_path):
    info = _tres_circulos(tmp_path)
    col = Colocacion(info.id, 10, 20, 81, 22, "silueta")
    trazo = obtener_trazo(col, Ajuste(ajuste_mm=1), info)
    assert [c[0] for c in trazo].count("M") == 3
    assert [c[0] for c in trazo].count("Z") == 3
    puntos = [(c[1], c[2]) for c in trazo if c[0] != "Z"]
    assert _caja(puntos) == pytest.approx((10, 20, 91, 42), abs=1e-6)


def test_cache(tmp_path):
    info = _circulo(tmp_path)
    assert calcular_silueta(info, 50, 50, 2) is calcular_silueta(info, 50, 50, 2)
    assert calcular_silueta(info, 50, 50, 2) is not calcular_silueta(info, 50, 50, 3)


def test_jpg_error(tmp_path):
    salida = io.BytesIO()
    Image.new("RGB", (100, 100), (200, 0, 0)).save(salida, "JPEG")
    info = cargar_diseno(salida.getvalue(), "foto.jpg", tmp_path)
    with pytest.raises(ValueError, match="transparencia"):
        calcular_silueta(info, 50, 50, 2)


def test_borde_sin_espacio(tmp_path):
    with pytest.raises(ValueError, match="ajuste de corte no deja espacio"):
        calcular_silueta(_circulo(tmp_path), 10, 10, 5)


def test_svg_corte_silueta(tmp_path):
    info = _circulo(tmp_path)
    resultado = acomodar(Hoja.carta(), Marcas(), [Sticker(info.id, 40, 40, 4, "silueta")], 3.0)
    pliego = resultado.pliegos[0]
    ajustes = {info.id: Ajuste(ajuste_mm=2.0)}
    svg = generar_svg_corte(Hoja.carta(), Marcas(), pliego, ajustes, True, {info.id: info})
    raiz = ET.fromstring(svg)
    capa = next(
        g for g in raiz.iter("{http://www.w3.org/2000/svg}g") if g.get("id") == "CORTE"
    )
    paths = capa.findall("{http://www.w3.org/2000/svg}path")
    assert len(paths) == len(pliego.colocaciones)
    for path, col in zip(paths, pliego.colocaciones):
        numeros = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", path.get("d"))]
        x0, y0, x1, y1 = _caja(list(zip(numeros[0::2], numeros[1::2])))
        assert x0 == pytest.approx(col.x_mm, abs=0.3)
        assert y0 == pytest.approx(col.y_mm, abs=0.3)
        assert x1 == pytest.approx(col.x_mm + col.ancho_mm, abs=0.3)
        assert y1 == pytest.approx(col.y_mm + col.alto_mm, abs=0.3)


def test_rendimiento(tmp_path):
    info = _rectangulo(tmp_path)
    inicio = time.perf_counter()
    calcular_silueta(info, 70, 45, 2.5)
    assert time.perf_counter() - inicio < 1.5
