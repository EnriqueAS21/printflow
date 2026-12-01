"""Hojas largas: plantillas de medida personalizada y "Otra" de hasta 200 cm."""

import io
from datetime import datetime
from math import floor
from pathlib import Path

import fitz
import pytest
from reportlab.pdfgen import canvas

from servicios.stickers import plantillas
from servicios.stickers.plantillas import PT_MM

from test_stickers_api import app, bitacora, cliente  # noqa: F401
from test_stickers_hoja import _subir_plantilla
from test_stickers_plantillas import MM_PT, _marcas_l
from test_stickers_temporales import _temporal
from test_stickers_trabajos import _cuerpo, _tarjeta, usuario  # noqa: F401


ANCHO, ALTO = 300, 1270  # hoja física del rollo (mm)


def _plantilla_rollo(alto_marcas=1220, ancho_marcas=277) -> bytes:
    """Plantilla sintética: gris del área, 8 marcas en L y un «Template ID» en curvas."""
    salida = io.BytesIO()
    lienzo = canvas.Canvas(salida, pagesize=(ancho_marcas * MM_PT, alto_marcas * MM_PT))

    def rectangulo(x0, y0, x1, y1):  # mm con el origen arriba
        lienzo.rect(x0 * MM_PT, (alto_marcas - y1) * MM_PT, (x1 - x0) * MM_PT, (y1 - y0) * MM_PT,
                    fill=1, stroke=0)

    lienzo.setFillGray(0.95)
    rectangulo(21, 0.5, ancho_marcas - 21, alto_marcas - 0.5)
    lienzo.setFillColorRGB(0, 0, 0)
    trazo = lienzo.beginPath()
    for i in range(12):
        x = 24 + i * 3
        trazo.moveTo(x * MM_PT, (alto_marcas - 7) * MM_PT)
        trazo.lineTo((x + 2) * MM_PT, (alto_marcas - 7) * MM_PT)
        trazo.lineTo((x + 1) * MM_PT, (alto_marcas - 3) * MM_PT)
        trazo.close()
    lienzo.drawPath(trazo, fill=1, stroke=0)
    for marca in _marcas_l(0, 0, ancho_marcas, alto_marcas):
        rectangulo(*marca)
    lienzo.save()
    return salida.getvalue()


def _subir(cliente, datos=None, ancho=ANCHO, alto=ALTO, nombre="Rollo", **campos):  # noqa: F811
    medidas = {k: str(v) for k, v in (("hoja_ancho_mm", ancho), ("hoja_alto_mm", alto)) if v is not None}
    return cliente.post(
        "/stickers/api/plantillas", content_type="multipart/form-data",
        data={"archivo": (io.BytesIO(datos or _plantilla_rollo()), "r.pdf"), "nombre": nombre,
              "hoja_fisica": "personalizada", **medidas, **campos},
    )


def _pedido(cliente, cantidad=200, lado=50):  # noqa: F811
    cuerpo = _cuerpo(_tarjeta(_temporal(cliente), cantidad=cantidad, ancho_mm=lado, alto_mm=lado))
    return {**cuerpo["calculo"], "tipo": "con_corte", "plantilla": "rollo", "nombre_trabajo": "Etiquetas"}


def _calcular(cliente, cuerpo):  # noqa: F811
    respuesta = cliente.post("/stickers/api/calcular", json=cuerpo)
    assert respuesta.status_code == 200, respuesta.get_json()
    return respuesta.get_json()


def _exportar(cliente, tipo, cuerpo):  # noqa: F811
    respuesta = cliente.post(f"/stickers/api/exportar/{tipo}", json=cuerpo)
    assert respuesta.status_code == 200, respuesta.get_json()
    return fitz.open(stream=respuesta.data, filetype="pdf")


def _medida(pagina) -> tuple[float, float]:
    return pagina.rect.width * PT_MM, pagina.rect.height * PT_MM


# --- Subida y validación ----------------------------------------------------------

def test_se_sube_y_se_valida_con_su_medida(cliente):  # noqa: F811
    plantilla = _subir(cliente).get_json()["plantilla"]
    assert (plantilla["valida"], plantilla["error"]) == (True, None)
    assert plantilla["hoja_fisica"] == "personalizada"
    assert (plantilla["hoja_ancho_mm"], plantilla["hoja_alto_mm"]) == (ANCHO, ALTO)
    assert (plantilla["dx"], plantilla["dy"], plantilla["libre_abajo"]) == pytest.approx((11.5, 5, 45), abs=0.05)
    (listada,) = cliente.get("/stickers/api/plantillas").get_json()["plantillas"]
    assert listada == plantilla


@pytest.mark.parametrize("marcas, hoja, error", [
    ({"alto_marcas": 1230}, {}, "La plantilla mide 123.0 cm de marca a marca; para dejar 4.00 cm "
     "abajo debe medir máximo 122.5 cm. Reduce el alto de página en el programa del plotter "
     "al menos 0.50 cm."),
    ({}, {"ancho": 280}, "Las marcas exceden el ancho imprimible; faltan 0.35 cm a la izquierda "
     "y 0.35 cm a la derecha."),
])
def test_si_no_cabe_se_explica_como_siempre(cliente, marcas, hoja, error):  # noqa: F811
    plantilla = _subir(cliente, _plantilla_rollo(**marcas), **hoja).get_json()["plantilla"]
    assert (plantilla["valida"], plantilla["error"]) == (False, error)


@pytest.mark.parametrize("ancho, alto, lado", [
    (None, 1270, "ancho"), ("", 1270, "ancho"), (49.9, 1270, "ancho"), ("abc", 1270, "ancho"),
    ("nan", 1270, "ancho"), (300, None, "alto"), (300, 2000.1, "alto"), (300, "inf", "alto"),
])
def test_medidas_no_validas(cliente, app, ancho, alto, lado):  # noqa: F811
    respuesta = _subir(cliente, ancho=ancho, alto=alto)
    assert respuesta.status_code == 400
    assert respuesta.get_json()["error"] == f"El {lado} de la hoja debe estar entre 5.00 y 200.00 cm."
    assert not list(Path(app.instance_path).glob("stickers_plantillas/*"))


def test_las_plantillas_de_tamano_fijo_no_cambian(cliente):  # noqa: F811
    plantilla = _subir_plantilla(cliente)
    assert plantilla["hoja_fisica"] == "tabloide"
    assert not {"hoja_ancho_mm", "hoja_alto_mm"} & set(plantilla)
    assert plantillas.medida_hoja(plantilla) == (304.8, 457.2)


# --- Acomodo, vista previa y PDF --------------------------------------------------

def test_el_acomodo_usa_todo_el_largo(cliente):  # noqa: F811
    plantilla = _subir(cliente).get_json()["plantilla"]
    datos = _calcular(cliente, _pedido(cliente))
    x0, y0, x1, y1 = plantilla["area"]
    por_hoja = floor((x1 - x0 + 4) / 54) * floor((y1 - y0 + 4) / 54)  # sticker de 5 cm y 0.4 de separación
    assert por_hoja >= 80 and datos["caben_por_hoja"] == por_hoja
    assert datos["total"] == 200 and len(datos["pliegos"]) == -(-200 // por_hoja)
    primera = datos["pliegos"][0]["colocaciones"]
    assert max(c["y_mm"] + c["alto_mm"] for c in primera) > y1 - 60
    assert all(y0 <= c["y_mm"] and c["y_mm"] + c["alto_mm"] <= y1 + 0.01 for c in primera)

    svg = datos["vistas"][0]["svg"]
    assert f'viewBox="0 0 {ANCHO} {ALTO}"' in svg and 'translate(11.5 5)' in svg


def test_el_pdf_de_impresion_mide_la_hoja_y_lleva_rotulo(cliente):  # noqa: F811
    plantilla = _subir(cliente, template_id="7").get_json()["plantilla"]
    documento = _exportar(cliente, "impresion", _pedido(cliente))
    dx, dy = plantilla["dx"], plantilla["dy"]
    assert len(documento) >= 2
    for numero, pagina in enumerate(documento, start=1):
        assert _medida(pagina) == pytest.approx((ANCHO, ALTO), abs=0.05)
        texto = f"Etiquetas · {datetime.now():%d/%m/%Y} · hoja {numero} de {len(documento)} · ID 7"
        assert pagina.get_text().strip() == texto
        palabras = pagina.get_text("words")
        assert min(p[1] for p in palabras) * PT_MM > dy + 1220 + 8
        assert max(p[3] for p in palabras) * PT_MM <= ALTO - 5
        negros = sorted(
            tuple(v * PT_MM for v in d["rect"]) for d in pagina.get_drawings()
            if d.get("fill") and max(d["fill"]) <= 0.05
        )
        esperadas = sorted((a + dx, b + dy, c + dx, d + dy) for a, b, c, d in _marcas_l(0, 0, 277, 1220))
        assert len(negros) == 8  # el texto del Template ID tampoco se imprime en el rollo
        for negro, marca in zip(negros, esperadas):
            assert negro == pytest.approx(marca, abs=0.05)
    cajas = [i["bbox"] for i in documento[0].get_image_info()]
    assert max(c[3] for c in cajas) * PT_MM > 1150  # hay stickers hasta el final del rollo


def test_el_pdf_de_corte_mide_el_area_gris(cliente):  # noqa: F811
    _subir(cliente)
    documento = _exportar(cliente, "corte?grupo=0", _pedido(cliente))
    assert _medida(documento[0]) == pytest.approx((277 - 42, 1220 - 1), abs=0.05)


# --- "Otra" en solo impresión -----------------------------------------------------

def _libre(cliente, ancho, alto):  # noqa: F811
    cuerpo = _pedido(cliente, cantidad=30)
    return {**cuerpo, "tipo": "sin_corte", "plantilla": None,
            "hoja": {"ancho_mm": ancho, "alto_mm": alto, "margen_mm": 5}}


@pytest.mark.parametrize("ancho, alto", [(500, 1300), (2000, 2000), (50, 2000)])
def test_otra_admite_hojas_largas(cliente, ancho, alto):  # noqa: F811
    cuerpo = _libre(cliente, ancho, alto)
    if ancho < 60:  # en una tira angosta el sticker tiene que ser chico
        cuerpo["disenos"][0].update(ancho_mm=30, alto_mm=30)
    datos = _calcular(cliente, cuerpo)
    assert datos["total"] == 30 and f'viewBox="0 0 {ancho} {alto}"' in datos["vistas"][0]["svg"]
    pagina = _exportar(cliente, "impresion", cuerpo)[0]
    assert _medida(pagina) == pytest.approx((ancho, alto), abs=0.05)


@pytest.mark.parametrize("ancho, alto, campo", [
    (2000.1, 300, "ancho"), (300, 2001, "alto"), (49, 300, "ancho"),
])
def test_otra_fuera_de_limites(cliente, ancho, alto, campo):  # noqa: F811
    respuesta = cliente.post("/stickers/api/calcular", json=_libre(cliente, ancho, alto))
    assert respuesta.status_code == 400
    assert respuesta.get_json()["error"] == f"hoja.{campo} debe estar entre 5.0 y 200.0 cm."


def test_un_trabajo_con_hoja_larga_se_guarda_con_su_miniatura(cliente, usuario):  # noqa: F811
    cuerpo = _cuerpo(_tarjeta(_temporal(cliente)))
    for parte in (cuerpo["estado"], cuerpo["calculo"]):
        parte["hoja"].update(ancho_mm=300, alto_mm=1900)
    cuerpo["estado"]["hoja"]["preset"] = "personalizada"
    respuesta = cliente.post("/stickers/api/trabajos", json=cuerpo)
    assert respuesta.status_code == 200, respuesta.get_json()
    miniatura = cliente.get(respuesta.get_json()["trabajo"]["url_mini"])
    assert miniatura.status_code == 200 and miniatura.data[:4] == b"\x89PNG"
