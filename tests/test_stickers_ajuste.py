"""Ajuste de corte: positivo hacia afuera del dibujo, negativo hacia adentro (mm)."""

import io
from math import cos, pi, sin

import pytest
from PIL import Image, ImageDraw

from servicios.stickers.contorno import calcular_silueta
from servicios.stickers.disenos import cargar_diseno, colocar
from servicios.stickers.exportar import Ajuste, generar_pdf_impresion, ubicar
from servicios.stickers.geometria import (
    Colocacion, Hoja, Marcas, Sticker, acomodar, agrupar_pliegos_identicos,
)
from servicios.stickers.separar import separar_figuras
from servicios.stickers.solicitud import avisos, info_disenos, parsear
from servicios.stickers.trazos import caja_trazo, obtener_trazo, trazo_fondo, trazo_recorte

from test_stickers_api import _solicitud, _subir, app, bitacora, cliente  # noqa: F401


NEGRO = (0, 0, 0, 255)
AJUSTES = [2.0, 0.0, -1.0]


def _png(dibujar, ancho, alto) -> bytes:
    imagen = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
    dibujar(ImageDraw.Draw(imagen))
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    return salida.getvalue()


def _diseno(tmp_path, dibujar, ancho, alto):
    return cargar_diseno(_png(dibujar, ancho, alto), "prueba.png", tmp_path)


def _rectangulo(tmp_path):
    """Dibujo de 400 × 200 px (2:1) con margen transparente de 20 px."""
    return _diseno(tmp_path, lambda d: d.rectangle((20, 20, 419, 219), fill=NEGRO), 440, 240)


def _estrella(d, cx=260, cy=260, r_mayor=250, r_menor=110):
    puntos = []
    for i in range(10):
        r = r_mayor if i % 2 == 0 else r_menor
        puntos.append((cx + r * cos(-pi / 2 + i * pi / 5), cy + r * sin(-pi / 2 + i * pi / 5)))
    d.polygon(puntos, fill=NEGRO)


def _baston(d):
    d.rectangle((20, 20, 37, 469), fill=NEGRO)  # 18 × 450 px


def _cuernos(d):
    d.ellipse((60, 200, 359, 499), fill=NEGRO)
    for x in (110, 296):
        d.rectangle((x, 20, x + 13, 250), fill=NEGRO)  # 14 px de ancho


def _pesa(d):
    d.ellipse((20, 20, 219, 219), fill=NEGRO)
    d.ellipse((420, 20, 619, 219), fill=NEGRO)
    d.rectangle((200, 113, 440, 126), fill=NEGRO)  # unión de 14 px


def _tamano(trazo):
    x0, y0, x1, y1 = caja_trazo(trazo)
    return x1 - x0, y1 - y0


def _dibujo_en_caja(ubic, info):
    """Caja del dibujo (x0, y0, x1, y1) relativa a la caja de corte."""
    sx, sy = ubic.ancho / info.ancho_px, ubic.alto / info.alto_px
    x0, y0, x1, y1 = info.contenido_px
    return ubic.x + x0 * sx, ubic.y + y0 * sy, ubic.x + x1 * sx, ubic.y + y1 * sy


# --- Rectángulo y círculo ---------------------------------------------------

@pytest.mark.parametrize("forma, radio", [("rectangulo", 0), ("rectangulo", 3), ("circulo", 0)])
@pytest.mark.parametrize("a", AJUSTES)
def test_formas_geometricas(tmp_path, forma, radio, a):
    info = _rectangulo(tmp_path)
    ancho, alto = (50, 50) if forma == "circulo" else (100, 50)
    ajuste = Ajuste(ajuste_mm=a, radio_esquina_mm=radio)
    col = Colocacion(info.id, 10, 10, ancho, alto, forma)
    # El corte mide exactamente la caja; el ajuste cambia el dibujo respecto a ella.
    assert _tamano(obtener_trazo(col, ajuste, info)) == pytest.approx((ancho, alto))
    assert _tamano(trazo_recorte(col, ajuste, info)) == pytest.approx((ancho - 2 * a, alto - 2 * a))
    ubic = ubicar(info, ancho, alto, forma, ajuste)
    assert ubic.dibujo == pytest.approx((ancho - 2 * a, alto - 2 * a))
    x0, y0, x1, y1 = _dibujo_en_caja(ubic, info)
    # "Cubrir" llena el área del dibujo sin deformar.
    assert x0 <= a + 1e-9 and y0 <= a + 1e-9
    assert x1 >= ancho - a - 1e-9 and y1 >= alto - a - 1e-9
    assert ubic.ancho / info.ancho_px == pytest.approx(ubic.alto / info.alto_px)


@pytest.mark.parametrize("a, radio", [(2.0, 1.0), (0.0, 3.0), (-1.0, 4.0)])
def test_radio_de_esquina_con_ajuste(a, radio):
    col = Colocacion("a", 0, 0, 40, 20, "rectangulo")
    ajuste = Ajuste(ajuste_mm=a, radio_esquina_mm=3)
    assert obtener_trazo(col, ajuste, None)[0] == ("M", 3.0, 0.0)  # el corte no cambia
    # El área impresa va separada "a" del corte y su radio cambia en la misma medida.
    comando, x, y = trazo_recorte(col, ajuste, None)[0]
    assert comando == "M"
    assert (x, y) == pytest.approx((a + radio, a))


@pytest.mark.parametrize("candado", [True, False])
def test_rectangulo_respeta_las_medidas(tmp_path, candado):
    info = _rectangulo(tmp_path)
    datos = _trabajo(info, ancho_mm=100, alto_mm=50, ajuste_mm=-1.5, candado=candado)
    stickers = parsear(datos, {info.id: info})[2]
    assert (stickers[0].ancho_mm, stickers[0].alto_mm) == (100, 50)


def test_estirar_con_candado_no_deforma(tmp_path):
    info = _rectangulo(tmp_path)
    cerrado = colocar(info, 60, 60, "rectangulo", "estirar", candado=True)
    abierto = colocar(info, 60, 60, "rectangulo", "estirar", candado=False)
    assert cerrado.ancho / info.ancho_px == pytest.approx(cerrado.alto / info.alto_px)
    assert abierto.ancho / info.ancho_px == pytest.approx(60 / 400)
    assert abierto.alto / info.alto_px == pytest.approx(60 / 200)


def test_padding_solo_aplica_sin_ajuste_negativo(tmp_path):
    info = _rectangulo(tmp_path)
    afuera = colocar(info, 100, 50, "rectangulo", "ajustar", ajuste_mm=1, padding_mm=4)
    assert afuera.dibujo == pytest.approx((80, 40))  # alto: 50 − 2 × (1 + 4)
    adentro = colocar(info, 100, 50, "rectangulo", "ajustar", ajuste_mm=-1, padding_mm=4)
    assert adentro.dibujo == pytest.approx((102, 51))


@pytest.mark.parametrize("a, sale", [(2.0, 1.5), (0.0, 1.5), (-1.0, 1.0)])
@pytest.mark.parametrize("forma", ["rectangulo", "silueta"])
def test_color_de_fondo_sale_del_corte(tmp_path, forma, a, sale):
    info = _rectangulo(tmp_path)
    col = Colocacion(info.id, 10, 10, 80, 40, forma)
    ajuste = Ajuste(ajuste_mm=a, sangrado_mm=1.5, color_fondo="#FF0000")
    assert _tamano(trazo_fondo(col, ajuste, info)) == pytest.approx(
        (80 + 2 * sale, 40 + 2 * sale), abs=0.05
    )


# --- Silueta ----------------------------------------------------------------

@pytest.mark.parametrize("a", AJUSTES)
def test_silueta_rectangular(tmp_path, a):
    info = _rectangulo(tmp_path)
    silueta = calcular_silueta(info, 40, 20, a)
    col = Colocacion(info.id, 0, 0, 40, 20, "silueta")
    assert caja_trazo(obtener_trazo(col, Ajuste(ajuste_mm=a), info)) == pytest.approx(
        (0, 0, 40, 20), abs=1e-6
    )
    assert silueta.dibujo == pytest.approx((40 - 2 * a, 20 - 2 * a), abs=0.2)
    assert silueta.delgadas == ()
    assert silueta.sobresale == pytest.approx(max(0, -a), abs=0.2)
    ubic = colocar(info, 40, 20, "silueta", "cubrir", ajuste_mm=a)
    x0, y0, x1, y1 = _dibujo_en_caja(ubic, info)
    assert (x0, y0, x1, y1) == pytest.approx((a, a, 40 - a, 20 - a), abs=0.2)


@pytest.mark.parametrize("a", AJUSTES)
@pytest.mark.parametrize("ancla, valor", [("ancho", 60.0), ("alto", 45.0)])
def test_candado_conserva_la_proporcion(tmp_path, a, ancla, valor):
    info = _rectangulo(tmp_path)
    # La otra medida enviada (10) se ignora: la calcula la silueta.
    medidas = (valor, 10) if ancla == "ancho" else (10, valor)
    silueta = calcular_silueta(info, *medidas, a, ancla=ancla)
    ancho, alto = silueta.caja
    assert (ancho if ancla == "ancho" else alto) == valor
    assert silueta.dibujo[0] / silueta.dibujo[1] == pytest.approx(2.0, abs=0.01)
    assert silueta.imagen[2] / info.ancho_px == pytest.approx(
        silueta.imagen[3] / info.alto_px, rel=1e-3
    )
    # El corte de un rectángulo queda a "a" del dibujo por los cuatro lados.
    assert ancho - 2 * a == pytest.approx(2 * (alto - 2 * a), abs=0.3)


def test_candado_abierto_deja_las_medidas_libres(tmp_path):
    silueta = calcular_silueta(_rectangulo(tmp_path), 60, 60, 1)
    assert silueta.caja == (60, 60)
    assert silueta.dibujo == pytest.approx((58, 58), abs=0.2)


def test_las_puntas_hacen_crecer_mas_el_dibujo(tmp_path):
    info = _diseno(tmp_path, _estrella, 520, 520)
    silueta = calcular_silueta(info, 50, 48, -1, ancla="ancho")
    assert silueta.delgadas == ()
    col = Colocacion(info.id, 0, 0, *silueta.caja, "silueta")
    ajuste = Ajuste(ajuste_mm=-1, ancla="ancho")
    assert _tamano(obtener_trazo(col, ajuste, info)) == pytest.approx(silueta.caja, abs=1e-6)
    assert silueta.dibujo[0] > 53.5  # más que los 52 de un contorno sin puntas


@pytest.mark.parametrize("dibujar, ancho, alto, ancla", [
    (_baston, 60, 490, "alto"), (_cuernos, 420, 520, "alto"), (_pesa, 640, 240, "ancho"),
], ids=["desaparece", "pierde-cuernos", "se-parte"])
def test_figura_delgada_se_deja_al_ras(tmp_path, dibujar, ancho, alto, ancla):
    info = _diseno(tmp_path, dibujar, ancho, alto)
    x0, y0, x1, y1 = info.contenido_px
    w, h = (x1 - x0) / 10, (y1 - y0) / 10  # 0.1 mm por píxel si el dibujo mide la caja
    silueta = calcular_silueta(info, w, h, -1, ancla=ancla)
    assert silueta.delgadas == (1,)
    assert len(silueta.contornos) == 1  # no se rompe
    assert silueta.dibujo == pytest.approx(silueta.caja, abs=0.25)  # al ras: dibujo = corte
    assert silueta.caja == pytest.approx((w, h), abs=0.25)
    assert calcular_silueta(info, w, h, 0, ancla=ancla).delgadas == ()


def test_con_candado_abierto_puede_ensancharse_y_no_ser_delgada(tmp_path):
    info = _diseno(tmp_path, _baston, 60, 490)
    # Se pide un corte de 1.8 mm de ancho: el dibujo crece a unos 3.8 mm y ya soporta −1 mm.
    silueta = calcular_silueta(info, 1.8, 45, -1)
    assert silueta.delgadas == () and silueta.dibujo[0] > 3.5


def test_figura_que_quedaria_como_tira_se_deja_al_ras(tmp_path):
    info = _diseno(tmp_path, _baston, 60, 490)
    # A 50 mm de alto el bastón mide unos 2.2 mm: contraído 1 mm por lado quedaría de 0.2 mm.
    silueta = calcular_silueta(info, 3, 50, -1, ancla="alto")
    assert silueta.delgadas == (1,)
    assert silueta.caja == pytest.approx((2.0, 50), abs=0.3)
    assert calcular_silueta(info, 8, 200, -1, ancla="alto").delgadas == ()  # más grande, sí


def test_medida_calculada_pequena_no_bloquea_el_trabajo(tmp_path):
    info = _diseno(tmp_path, _baston, 60, 490)
    base = {"forma": "silueta", "ajuste_mm": 0, "candado": True, "ancla": "alto", "alto_mm": 10}
    stickers = parsear(_trabajo(info, ancho_mm=30, **base), {info.id: info})[2]
    assert stickers[0].ancho_mm < 1
    # La interfaz reenvía la medida calculada.
    otra = parsear(_trabajo(info, ancho_mm=stickers[0].ancho_mm, **base), {info.id: info})[2]
    assert otra[0].ancho_mm == stickers[0].ancho_mm


def _tres_con_baston(d):
    d.rectangle((20, 100, 219, 299), fill=NEGRO)
    d.rectangle((300, 40, 314, 389), fill=NEGRO)
    d.rectangle((400, 100, 599, 299), fill=NEGRO)


def test_aviso_numera_la_figura_delgada(tmp_path):
    info = _diseno(tmp_path, _tres_con_baston, 620, 420)
    stickers = [Sticker(info.id, 58, 35, 1, "silueta")]
    ajustes = {info.id: Ajuste(ajuste_mm=-1)}
    datos = info_disenos(stickers, ajustes, {info.id: info})[info.id]
    assert datos["delgadas"] == [2] and datos["figuras"] == 3
    assert datos["avisos"] == [
        "La figura 2 tiene partes muy delgadas para −0.10 cm; se corta al ras."
    ]
    assert any("La figura 2" in a for a in avisos(ajustes, 3.0, {info.id: info}, stickers))


@pytest.mark.parametrize("a, avisa", [(-2.5, False), (-3.0, True), (-5.0, True), (2.0, False)])
def test_aviso_general_de_ajuste_grande(tmp_path, a, avisa):
    discos = [
        _diseno(tmp_path, lambda d: d.ellipse((10, 10, 289, 289), fill=(c, 0, 0, 255)), 300, 300)
        for c in (100, 200)
    ]
    infos = {info.id: info for info in discos}
    stickers = [Sticker(info.id, 40, 40, 1, "silueta") for info in discos]
    ajustes = {info.id: Ajuste(ajuste_mm=a) for info in discos}
    general = (
        "Con ajustes grandes hacia adentro se pueden perder partes delgadas; "
        "revisa la vista previa antes de cortar."
    )
    for datos in info_disenos(stickers, ajustes, infos).values():
        assert (general in datos["avisos"]) is avisa  # en cada tarjeta
    assert avisos(ajustes, 10.0, infos, stickers).count(general) == int(avisa)  # una vez


def test_formas_geometricas_sin_aviso_de_ajuste_grande(tmp_path):
    info = _rectangulo(tmp_path)
    stickers = [Sticker(info.id, 40, 20, 1, "rectangulo")]
    datos = info_disenos(stickers, {info.id: Ajuste(ajuste_mm=-5)}, {info.id: info})
    assert datos[info.id]["avisos"] == []


def test_aviso_de_una_sola_figura(tmp_path):
    info = _diseno(tmp_path, _baston, 60, 490)
    stickers = [Sticker(info.id, 1.8, 45, 1, "silueta")]
    ajustes = {info.id: Ajuste(ajuste_mm=-1, ancla="alto")}
    datos = info_disenos(stickers, ajustes, {info.id: info})[info.id]
    assert datos["avisos"][0].startswith("La figura tiene partes muy delgadas")


@pytest.mark.parametrize("a, tarjetas", [(2.0, 1), (0.0, 3), (-1.0, 3)])
def test_separar_usa_el_ajuste_actual(tmp_path, a, tarjetas):
    def dibujar(d):
        for x in (20, 250, 480):  # huecos de 30 px (3 mm a 0.1 mm por píxel)
            d.rectangle((x, 20, x + 199, 219), fill=NEGRO)

    info = _diseno(tmp_path, dibujar, 700, 240)
    w, h = 66 + 2 * a, 20 + 2 * a
    assert len(calcular_silueta(info, w, h, a).grupos) == tarjetas
    if tarjetas == 1:
        with pytest.raises(ValueError, match="un solo contorno"):
            separar_figuras(info, w, h, a, 20, True)
        return
    for figura in separar_figuras(info, w, h, a, 20, True):
        assert (figura.ancho_mm, figura.alto_mm) == pytest.approx((20 + 2 * a,) * 2, abs=0.2)
        assert figura.dibujo_mm == pytest.approx((20, 20), abs=0.2)


def test_separar_con_candado_y_figura_delgada(tmp_path):
    info = _diseno(tmp_path, _tres_con_baston, 620, 420)
    figuras = separar_figuras(info, 58, 35, -1, 20, True, ancla="ancho")
    assert len(figuras) == 3
    baston = figuras[1]
    assert (baston.ancho_mm, baston.alto_mm) == pytest.approx(baston.dibujo_mm, abs=0.2)
    otra = figuras[0]
    assert otra.ancho_mm == pytest.approx(otra.dibujo_mm[0] - 2, abs=0.2)


# --- Solicitud, avisos y hojas ----------------------------------------------

def _trabajo(info, **diseno):
    return {
        "tipo": "sin_corte",
        "hoja": {"ancho_mm": 215.9, "alto_mm": 279.4},
        "disenos": [{
            "id": info.id, "ancho_mm": 40, "alto_mm": 20, "cantidad": 1,
            "forma": "rectangulo", **diseno,
        }],
    }


@pytest.mark.parametrize("forma, esperado", [
    ("rectangulo", -1.5), ("circulo", -1.5), ("silueta", 2.0),
])
def test_ajuste_inicial_por_forma(tmp_path, forma, esperado):
    info = _rectangulo(tmp_path)
    ajustes = parsear(_trabajo(info, forma=forma), {info.id: info})[3]
    assert ajustes[info.id].ajuste_mm == esperado


@pytest.mark.parametrize("valor", [-5.5, 10.5])
def test_ajuste_fuera_de_rango(tmp_path, valor):
    info = _rectangulo(tmp_path)
    with pytest.raises(ValueError, match=r"ajuste debe estar entre -0\.50 y 1\.00 cm"):
        parsear(_trabajo(info, ajuste_mm=valor), {info.id: info})


def test_silueta_con_candado_calcula_la_otra_medida(tmp_path):
    info = _rectangulo(tmp_path)
    # Sin ancla manda el lado mayor.
    datos = _trabajo(info, forma="silueta", ajuste_mm=2, candado=True, ancho_mm=44, alto_mm=40)
    _, _, stickers, ajustes, *_ = parsear(datos, {info.id: info})
    assert ajustes[info.id].ancla == "ancho"
    assert stickers[0].ancho_mm == 44
    assert stickers[0].alto_mm == pytest.approx(24, abs=0.2)  # dibujo 40 × 20


@pytest.mark.parametrize("a, separacion, avisa", [
    (-1.5, 1.0, True), (-1.5, 1.5, False), (0.0, 0.0, False), (2.0, 0.0, False),
])
def test_aviso_si_sobresale_mas_que_la_separacion(tmp_path, a, separacion, avisa):
    info = _rectangulo(tmp_path)
    stickers = [Sticker(info.id, 40, 20, 2, "rectangulo")]
    resultado = avisos({info.id: Ajuste(ajuste_mm=a)}, separacion, {info.id: info}, stickers)
    assert any("sobresale" in t for t in resultado) is avisa


@pytest.mark.parametrize("forma", ["rectangulo", "circulo", "silueta"])
def test_distinto_ajuste_no_comparte_hoja_de_corte(tmp_path, forma):
    discos = [
        _diseno(tmp_path, lambda d: d.ellipse((10, 10, 289, 289), fill=(c, 0, 0, 255)), 300, 300)
        for c in (100, 200)
    ]
    infos = {info.id: info for info in discos}

    def grupos(segundo):
        datos = _trabajo(discos[0])
        datos["disenos"] = [
            {"id": info.id, "ancho_mm": 90, "alto_mm": 90, "cantidad": 4, "forma": forma,
             "ajuste_mm": a}
            for info, a in zip(discos, (0, segundo))
        ]
        hoja, marcas, stickers, _, separacion, *_ = parsear(datos, infos)
        return agrupar_pliegos_identicos(acomodar(hoja, marcas, stickers, separacion))

    assert grupos(0) == [[1, 2]]
    assert grupos(-1) == [[1], [2]]


@pytest.mark.parametrize("a", AJUSTES)
def test_pdf_de_impresion_con_cada_ajuste(tmp_path, a):
    info = _rectangulo(tmp_path)
    stickers = [Sticker(info.id, 40, 20, 3, "silueta")]
    resultado = acomodar(Hoja.carta(), Marcas(), stickers)
    pdf = generar_pdf_impresion(
        Hoja.carta(), Marcas(), resultado, {info.id: info},
        {info.id: Ajuste(ajuste_mm=a, color_fondo="#00FF00")},
    )
    assert pdf.startswith(b"%PDF-")


# --- API ---------------------------------------------------------------------

def test_api_devuelve_las_medidas_calculadas(cliente):  # noqa: F811
    logo = _subir(cliente).get_json()["agregados"][0]  # dibujo de 580 × 280 px
    diseno = {"forma": "silueta", "ajuste_mm": -1, "candado": True, "ancla": "ancho",
              "ancho_mm": 58, "alto_mm": 58, "cantidad": 1}
    datos = cliente.post(
        "/stickers/api/calcular", json=_solicitud(logo["id"], diseno=diseno)
    ).get_json()
    info = datos["disenos"][logo["id"]]
    assert info["ancho_mm"] == 58 and info["ancla"] == "ancho"
    assert info["alto_mm"] == pytest.approx(26.9, abs=0.3)  # (58 + 2) × 280/580 − 2
    colocacion = datos["pliegos"][0]["colocaciones"][0]
    assert colocacion["alto_mm"] == pytest.approx(info["alto_mm"], abs=0.001)
    # Repetir con las medidas devueltas no las mueve.
    diseno["alto_mm"] = info["alto_mm"]
    otra = cliente.post(
        "/stickers/api/calcular", json=_solicitud(logo["id"], diseno=diseno)
    ).get_json()["disenos"][logo["id"]]
    assert (otra["ancho_mm"], otra["alto_mm"]) == (info["ancho_mm"], info["alto_mm"])


def test_api_dibujo_para_formas_geometricas(cliente):  # noqa: F811
    logo = _subir(cliente).get_json()["agregados"][0]
    solicitud = _solicitud(logo["id"], diseno={"ajuste_mm": 2, "ancla": None})
    info = cliente.post("/stickers/api/calcular", json=solicitud).get_json()["disenos"][logo["id"]]
    assert info["dibujo_mm"] == [46, 21] and info["ancla"] is None
