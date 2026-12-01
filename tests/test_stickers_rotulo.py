"""PDF de impresión con plantilla: sin gris en el área de acomodo y con rótulo abajo."""

import re
from datetime import datetime

import fitz
import pytest
from PIL import Image, ImageChops

from servicios.stickers import plantillas, solicitud
from servicios.stickers.plantillas import HOJAS_FISICAS, PT_MM

from test_stickers_api import app, bitacora, cliente  # noqa: F401
from test_stickers_hoja import _subir_plantilla
from test_stickers_temporales import _temporal
from test_stickers_trabajos import _cuerpo, _tarjeta


ESCALA = 4  # píxeles por mm al comparar
GRIS = (242, 242, 242)


@pytest.fixture
def plantilla(cliente):  # noqa: F811
    return _subir_plantilla(cliente)


@pytest.fixture
def pedido(cliente, plantilla):  # noqa: F811
    """Solicitud con plantilla que llena dos hojas."""
    cuerpo = _cuerpo(_tarjeta(_temporal(cliente), cantidad=2, ancho_mm=200, alto_mm=250,
                              candado=False))["calculo"]
    return {**cuerpo, "tipo": "con_corte", "plantilla": plantilla["slug"]}


def _imprimir(cliente, cuerpo, **cambios):  # noqa: F811
    respuesta = cliente.post("/stickers/api/exportar/impresion", json={**cuerpo, **cambios})
    assert respuesta.status_code == 200, respuesta.get_json()
    return fitz.open(stream=respuesta.data, filetype="pdf")


def _imagen(pagina) -> Image.Image:
    pix = pagina.get_pixmap(matrix=fitz.Matrix(ESCALA * PT_MM, ESCALA * PT_MM), alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _hoy():
    return datetime.now().strftime("%d/%m/%Y")


def test_cada_hoja_lleva_nombre_fecha_y_numero(cliente, pedido):  # noqa: F811
    documento = _imprimir(cliente, pedido, nombre_trabajo="  Posadas «Doña Mónica» ")
    assert len(documento) == 2
    for numero, pagina in enumerate(documento, start=1):
        assert pagina.get_text().strip() == (
            f"Posadas «Doña Mónica» · {_hoy()} · hoja {numero} de 2")


@pytest.mark.parametrize("nombre", [None, "", "   ", 7])
def test_sin_nombre(cliente, pedido, nombre):  # noqa: F811
    documento = _imprimir(cliente, pedido, nombre_trabajo=nombre)
    assert documento[0].get_text().startswith(f"Trabajo sin guardar · {_hoy()} · hoja 1 de 2")


def test_un_nombre_muy_ancho_se_recorta():
    documento = fitz.open()
    pagina = documento.new_page(width=215.9 / PT_MM, height=279.4 / PT_MM)
    meta = {"hoja_fisica": "carta", "dy": 0.0, "area": [30, 10, 180, 220],
            "marcas_bbox": [10, 0, 200, 230]}
    plantillas._rotular([pagina], meta, "W" * 80, "30/11/2026")
    texto = pagina.get_text().strip()
    assert re.fullmatch(r"W{20,79}… · 30/11/2026 · hoja 1 de 1", texto), texto
    palabras = pagina.get_text("words")
    assert min(p[0] for p in palabras) * PT_MM >= 29.5
    assert max(p[2] for p in palabras) * PT_MM <= 215.9 - 29.5


def test_el_rotulo_va_abajo_sin_invadir_marcas_ni_area(cliente, plantilla, pedido):  # noqa: F811
    pagina = _imprimir(cliente, pedido, nombre_trabajo="Pedido")[0]
    cajas = [palabra[:4] for palabra in pagina.get_text("words")]
    arriba = min(c[1] for c in cajas) * PT_MM
    abajo = max(c[3] for c in cajas) * PT_MM
    ocupado = plantilla["dy"] + max(plantilla["marcas_bbox"][3], plantilla["area"][3],
                                    plantilla["gris"][3])
    alto_hoja = HOJAS_FISICAS["tabloide"][1]
    assert ocupado + 8 < arriba and abajo <= alto_hoja - 5
    centro = (min(c[0] for c in cajas) + max(c[2] for c in cajas)) / 2
    assert centro == pytest.approx(pagina.rect.width / 2, abs=1)
    colores = {span["color"] for bloque in pagina.get_text("dict")["blocks"]
               for linea in bloque.get("lines", []) for span in linea["spans"]}
    assert colores == {0x737373}  # gris, nunca negro como las marcas


@pytest.mark.parametrize("opcion", [True, False])
def test_igual_que_con_la_casilla_marcada_salvo_el_rotulo(
        cliente, app, plantilla, pedido, opcion):  # noqa: F811
    nuevo = _imprimir(cliente, pedido, ocultar_gris=opcion)  # la opción ya no tiene efecto
    carpeta = app.instance_path + "/stickers_plantillas"
    vacio = fitz.open()
    for _ in range(2):
        vacio.new_page(width=plantilla["ancho_mm"] / PT_MM, height=plantilla["alto_mm"] / PT_MM)
    marcada = fitz.open(stream=plantillas.combinar_con_plantilla(
        vacio.tobytes(), f"{carpeta}/{plantilla['slug']}.pdf", plantilla["area"], True,
        meta=plantilla), filetype="pdf")
    dx, dy = plantilla["dx"], plantilla["dy"]
    x0, y0, x1, y1 = plantilla["area"]
    area = tuple(round(v * ESCALA) for v in (x0 + dx, y0 + dy, x1 + dx, y1 + dy))
    antes, ahora = _imagen(marcada[0]), _imagen(nuevo[0])
    # Fuera del área (donde van los stickers) solo se añade el rótulo.
    for imagen in (antes, ahora):
        imagen.paste((255, 255, 255), area)
    # Un margen de 8 sobre 255 descarta el suavizado de bordes de las marcas.
    distinto = ImageChops.difference(antes, ahora).convert("L").point(
        lambda v: 255 if v > 8 else 0).getbbox()
    ocupado = dy + max(plantilla["marcas_bbox"][3], y1, plantilla["gris"][3])
    assert distinto is not None and distinto[1] / ESCALA > ocupado + 8
    # Donde iba el texto del Template ID queda el gris de la franja.
    ix0, iy0, ix1, iy1 = (v + d for v, d in zip(plantilla["id_rect"], (dx, dy, dx, dy)))
    caja = _imagen(nuevo[0]).crop(tuple(round(v * ESCALA) for v in (ix0, iy0, ix1, iy1)))
    assert {color for _, color in caja.getcolors(10 ** 6)} == {GRIS}


def test_el_gris_del_area_no_se_imprime(cliente, plantilla, pedido):  # noqa: F811
    pagina = _imprimir(cliente, pedido, ocultar_gris=False, cantidad=1)[0]
    dx, dy = plantilla["dx"], plantilla["dy"]
    x0, y0, x1, y1 = plantilla["area"]
    imagen = _imagen(pagina).crop(tuple(
        round(v * ESCALA) for v in (x0 + dx + 1, y0 + dy + 1, x1 + dx - 1, y1 + dy - 1)))
    assert GRIS not in {color for _, color in imagen.getcolors(10 ** 7)}


def test_solo_impresion_no_lleva_rotulo(cliente, pedido):  # noqa: F811
    documento = _imprimir(cliente, pedido, tipo="sin_corte", plantilla=None,
                          hoja={"ancho_mm": 304.8, "alto_mm": 457.2, "margen_mm": 5},
                          nombre_trabajo="Pedido")
    assert all(pagina.get_text() == "" for pagina in documento)


def test_el_pdf_de_corte_no_cambia(cliente, pedido):  # noqa: F811
    respuesta = cliente.post("/stickers/api/exportar/corte?grupo=0",
                             json={**pedido, "nombre_trabajo": "Pedido"})
    assert fitz.open(stream=respuesta.data, filetype="pdf")[0].get_text() == ""


@pytest.mark.parametrize("abajo, cabe", [(400.0, True), (440.0, True), (445.0, False)])
def test_si_no_hay_sitio_no_se_rotula(abajo, cabe):
    meta = {"hoja_fisica": "tabloide", "dy": 5.0, "area": [30, 10, 240, 390],
            "marcas_bbox": [10, 0, 260, abajo]}
    base = plantillas.posicion_rotulo(meta)
    assert (base is not None) is cabe
    if cabe:
        assert abajo + 5 < base <= HOJAS_FISICAS["tabloide"][1] - 5


def test_el_nombre_se_limpia():
    assert solicitud.nombre_trabajo({"nombre_trabajo": "a\n\tb\x00" + "c" * 100}) == (
        "a b" + "c" * 77)
