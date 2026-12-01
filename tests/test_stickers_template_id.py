"""Template ID: su texto no se imprime sobre la franja gris y el número va en el rótulo."""

import io
from datetime import datetime
from pathlib import Path

import fitz
import pytest
from PIL import Image, ImageChops
from reportlab.pdfgen import canvas

from servicios.stickers import plantillas
from servicios.stickers.plantillas import AVISO_TEXTO_ID, PT_MM

from test_stickers_api import app, bitacora, cliente  # noqa: F401
from test_stickers_plantillas import MARCAS_TABLOIDE, MM_PT, _marcas_l, _pdf_plantilla
from test_stickers_temporales import _temporal
from test_stickers_trabajos import _cuerpo, _tarjeta


TABLOIDE = Path(__file__).parent / "fixtures" / "plantilla_tabloide.pdf"
GRIS_CAJA = (21.0, 0.61, 256.0, 400.61)  # rectángulo gris de la plantilla real (mm)
TEXTO_CAJA = (23.14, 2.49, 59.23, 7.19)  # curvas de «(Template ID: 5)»
FIN_FRANJA = 9.19  # donde empieza el área de acomodo
GRIS = (242, 242, 242)
ESCALA = 8  # píxeles por mm al comparar


def _dibujos(datos: bytes) -> list:
    documento = fitz.open(stream=datos, filetype="pdf")
    return [
        (tuple(round(v * PT_MM, 2) for v in d["rect"]), d["fill"], repr(d["items"]))
        for d in documento[0].get_drawings()
    ]


def _instrucciones(datos: bytes) -> bytes:
    documento = fitz.open(stream=datos, filetype="pdf")
    return b"".join(documento.xref_stream(x) for x in documento[0].get_contents())


def _subir(cliente, datos=None, hoja="tabloide", **campos):  # noqa: F811
    return cliente.post(
        "/stickers/api/plantillas", content_type="multipart/form-data",
        data={"archivo": (io.BytesIO(datos or TABLOIDE.read_bytes()), "t.pdf"),
              "nombre": "t", "hoja_fisica": hoja, **campos},
    )


def _pedido(cliente, ancho=200, alto=250):  # noqa: F811
    """Dos stickers; con la medida normal, en tabloide ocupan dos hojas."""
    cuerpo = _cuerpo(_tarjeta(_temporal(cliente), cantidad=2, ancho_mm=ancho, alto_mm=alto,
                              candado=False))["calculo"]
    return {**cuerpo, "tipo": "con_corte", "plantilla": "t", "nombre_trabajo": "Pedido"}


def _imprimir(cliente, cuerpo):  # noqa: F811
    respuesta = cliente.post("/stickers/api/exportar/impresion", json=cuerpo)
    assert respuesta.status_code == 200, respuesta.get_json()
    return fitz.open(stream=respuesta.data, filetype="pdf")


def _imagen(pagina) -> Image.Image:
    pix = pagina.get_pixmap(matrix=fitz.Matrix(ESCALA * PT_MM, ESCALA * PT_MM), alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _avisos(cliente, cuerpo) -> list:  # noqa: F811
    datos = cliente.post("/stickers/api/calcular", json=cuerpo).get_json()
    return [a for a in datos["avisos_detalle"] if a["texto"] == AVISO_TEXTO_ID]


# --- La plantilla real ------------------------------------------------------------

def test_se_quita_solo_el_texto_y_el_resto_queda_identico(tmp_path):
    original = TABLOIDE.read_bytes()
    ruta = tmp_path / "t.pdf"
    ruta.write_bytes(original)

    limpio, no_se_pudo = plantillas.para_imprimir(ruta)

    assert not no_se_pudo and ruta.read_bytes() == original  # el archivo guardado no cambia
    antes, despues = _dibujos(original), _dibujos(limpio)
    (texto,) = [d for d in antes if d not in despues]
    assert len(antes) == 10 and despues == [d for d in antes if d != texto]
    assert texto[0] == pytest.approx(TEXTO_CAJA, abs=0.05) and texto[1] == (0, 0, 0)
    gris = despues[0]
    assert gris == antes[0] and gris[0] == pytest.approx(GRIS_CAJA, abs=0.01)
    assert gris[1] == pytest.approx((0.95,) * 3, abs=0.001)
    # De las instrucciones solo falta un tramo seguido: el que traza y rellena el texto.
    a, b = _instrucciones(original), _instrucciones(limpio)
    corte = next(i for i, (x, y) in enumerate(zip(a, b)) if x != y)
    sobra = len(a) - len(b)
    assert a[corte + sobra:] == b[corte:]
    assert a[corte:corte + sobra].count(b"f*") == 1 and b"rg" not in a[corte:corte + sobra]


def test_la_franja_gris_se_imprime_igual_y_sin_el_texto(cliente, monkeypatch):  # noqa: F811
    plantilla = _subir(cliente).get_json()["plantilla"]
    cuerpo = _pedido(cliente)
    nueva = _imprimir(cliente, cuerpo)[0]
    with monkeypatch.context() as m:  # como se imprimía antes: la plantilla tal cual
        m.setattr(plantillas, "para_imprimir", lambda ruta: (Path(ruta).read_bytes(), False))
        anterior = _imprimir(cliente, cuerpo)[0]
        antes = _imagen(anterior)
    ahora = _imagen(nueva)
    dx, dy = plantilla["dx"], plantilla["dy"]

    def pixeles(x0, y0, x1, y1):
        return tuple(round(v * ESCALA) for v in (x0 + dx, y0 + dy, x1 + dx, y1 + dy))

    # Solo cambia donde estaba el texto.
    distinto = ImageChops.difference(antes, ahora).getbbox()
    permitido = pixeles(*(v + m for v, m in zip(TEXTO_CAJA, (-0.5, -0.5, 0.5, 0.5))))
    assert distinto[0] >= permitido[0] and distinto[1] >= permitido[1]
    assert distinto[2] <= permitido[2] and distinto[3] <= permitido[3]
    # Toda la franja es del mismo gris, sin restos de letras.
    franja = pixeles(GRIS_CAJA[0] + 0.3, GRIS_CAJA[1] + 0.3, GRIS_CAJA[2] - 0.3, FIN_FRANJA - 0.3)
    assert {c for _, c in ahora.crop(franja).getcolors(10 ** 7)} == {GRIS}
    assert (0, 0, 0) in {c for _, c in antes.crop(franja).getcolors(10 ** 7)}
    # En la hoja impresa: el gris en su sitio, las 8 marcas y ningún otro negro.
    dibujos = nueva.get_drawings()
    cajas = [([v * PT_MM for v in d["rect"]], d["fill"]) for d in dibujos if d.get("fill")]
    trasladar = lambda c: (c[0] + dx, c[1] + dy, c[2] + dx, c[3] + dy)  # noqa: E731
    assert any(caja == pytest.approx(trasladar(GRIS_CAJA), abs=0.05)
               and color == pytest.approx((0.95,) * 3, abs=0.001) for caja, color in cajas)
    negros = sorted(tuple(caja) for caja, color in cajas if max(color) <= 0.05)
    assert len(negros) == 8
    for negro, marca in zip(negros, sorted(trasladar(m) for m in MARCAS_TABLOIDE)):
        assert negro == pytest.approx(marca, abs=0.05)


def test_la_plantilla_real_no_avisa(cliente):  # noqa: F811
    _subir(cliente)
    assert _avisos(cliente, _pedido(cliente)) == []


# --- El número en el rótulo y en el engrane ---------------------------------------

def test_el_rotulo_lleva_el_template_id_cuando_esta_capturado(cliente):  # noqa: F811
    assert _subir(cliente, template_id=" 5 ").get_json()["plantilla"]["template_id"] == "5"
    cuerpo = _pedido(cliente)
    base = f"Pedido · {datetime.now():%d/%m/%Y} · hoja 1 de 2"
    assert _imprimir(cliente, cuerpo)[0].get_text().strip() == f"{base} · ID 5"

    for valor, final in (("12", " · ID 12"), ("", "")):
        respuesta = cliente.post("/stickers/api/plantillas/t/template-id", json={"template_id": valor})
        assert respuesta.get_json()["plantilla"]["template_id"] == (valor or None)
        listada = cliente.get("/stickers/api/plantillas").get_json()["plantillas"][0]
        assert listada["template_id"] == (valor or None)
        assert _imprimir(cliente, cuerpo)[0].get_text().strip() == base + final


def test_subir_sin_template_id(cliente):  # noqa: F811
    assert _subir(cliente).get_json()["plantilla"]["template_id"] is None
    assert " · ID " not in _imprimir(cliente, _pedido(cliente))[0].get_text()


@pytest.mark.parametrize("valor", ["5a", "-1", "1.5", "12345678901", "٥", 5])
def test_un_template_id_no_valido_no_cambia_el_guardado(cliente, valor):  # noqa: F811
    _subir(cliente, template_id="5")
    respuesta = cliente.post("/stickers/api/plantillas/t/template-id", json={"template_id": valor})
    assert respuesta.status_code == 400
    assert respuesta.get_json()["error"] == "El Template ID debe ser un número de hasta 10 cifras."
    assert cliente.get("/stickers/api/plantillas").get_json()["plantillas"][0]["template_id"] == "5"


def test_errores_al_cambiar_el_template_id(cliente):  # noqa: F811
    _subir(cliente)
    falta = cliente.post("/stickers/api/plantillas/t/template-id", json={})
    assert (falta.status_code, falta.get_json()["error"]) == (400, "Falta el Template ID.")
    otra = cliente.post("/stickers/api/plantillas/nada/template-id", json={"template_id": "5"})
    assert otra.status_code == 404


def test_subir_con_un_template_id_no_valido_no_guarda_nada(cliente, app):  # noqa: F811
    assert _subir(cliente, template_id="cinco").status_code == 400
    assert not list(Path(app.instance_path).glob("stickers_plantillas/*"))


# --- Otras plantillas -------------------------------------------------------------

def _plantilla_carta(dibujar) -> bytes:
    """Plantilla carta de prueba con un «Template ID» dibujado arriba del área gris."""
    salida = io.BytesIO()
    lienzo = canvas.Canvas(salida, pagesize=(215.9 * MM_PT, 279.4 * MM_PT))
    lienzo.setFillGray(0.85)
    lienzo.rect(20 * MM_PT, 50 * MM_PT, 175.9 * MM_PT, 204.4 * MM_PT, fill=1, stroke=0)
    lienzo.setFillColorRGB(0, 0, 0)
    for x0, y0, x1, y1 in _marcas_l(12, 10, 203.9, 230):
        lienzo.rect(x0 * MM_PT, (279.4 - y1) * MM_PT, (x1 - x0) * MM_PT, (y1 - y0) * MM_PT,
                    fill=1, stroke=0)
    dibujar(lienzo)
    lienzo.save()
    return salida.getvalue()


def _letras(lienzo, escala=MM_PT):
    """Un objeto negro con muchos tramos, como las letras convertidas a curvas."""
    trazo = lienzo.beginPath()
    for i in range(12):
        x = 25 + i * 3
        trazo.moveTo(x * escala, 248 * escala)
        trazo.lineTo((x + 2) * escala, 248 * escala)
        trazo.lineTo((x + 1) * escala, 252 * escala)
        trazo.close()
    return trazo


def _curvas(lienzo):
    lienzo.drawPath(_letras(lienzo), fill=1, stroke=0)


def _curvas_transformadas(lienzo):
    lienzo.saveState()
    lienzo.translate(10, 20)
    lienzo.scale(MM_PT, MM_PT)
    lienzo.translate(-10 / MM_PT, -20 / MM_PT)
    lienzo.drawPath(_letras(lienzo, 1), fill=1, stroke=0)
    lienzo.restoreState()


def _texto_real(lienzo):
    lienzo.drawString(25 * MM_PT, 248 * MM_PT, "(Template ID: 5)")


def _con_recorte(lienzo):
    lienzo.saveState()
    lienzo.clipPath(_letras(lienzo), fill=1, stroke=0)
    lienzo.restoreState()


def _en_un_formulario(lienzo):
    lienzo.beginForm("id")
    lienzo.drawPath(_letras(lienzo), fill=1, stroke=0)
    lienzo.endForm()
    lienzo.doForm("id")


def _negros(pagina) -> int:
    return sum(1 for d in pagina.get_drawings() if d.get("fill") and max(d["fill"]) <= 0.05)


@pytest.mark.parametrize("dibujar", [_curvas, _curvas_transformadas])
def test_otra_plantilla_separable(cliente, dibujar):  # noqa: F811
    datos = _plantilla_carta(dibujar)
    assert _negros(fitz.open(stream=datos, filetype="pdf")[0]) == 9
    _subir(cliente, datos, "carta")
    cuerpo = _pedido(cliente, 60, 60)
    assert _avisos(cliente, cuerpo) == []
    assert _negros(_imprimir(cliente, cuerpo)[0]) == 8


@pytest.mark.parametrize("dibujar", [_texto_real, _con_recorte, _en_un_formulario])
def test_si_no_se_puede_separar_se_imprime_como_esta_y_se_avisa(cliente, tmp_path, dibujar):  # noqa: F811
    datos = _plantilla_carta(dibujar)
    ruta = tmp_path / "otra.pdf"
    ruta.write_bytes(datos)
    assert plantillas.para_imprimir(ruta) == (datos, True)
    _subir(cliente, datos, "carta", template_id="5")
    cuerpo = _pedido(cliente, 60, 60)

    assert _avisos(cliente, cuerpo) == [{"texto": AVISO_TEXTO_ID, "tarjeta": None, "ids": []}]
    pagina = _imprimir(cliente, cuerpo)[0]
    if dibujar is _texto_real:
        assert "(Template ID: 5)" in pagina.get_text()
    else:
        assert _negros(pagina) == 9
    assert pagina.get_text().strip().endswith("· ID 5")


def test_una_plantilla_sin_template_id_no_avisa_ni_cambia(cliente, tmp_path):  # noqa: F811
    datos = _pdf_plantilla()
    ruta = tmp_path / "sin.pdf"
    ruta.write_bytes(datos)
    assert plantillas.para_imprimir(ruta) == (datos, False)
    _subir(cliente, datos, "carta")
    assert _avisos(cliente, _pedido(cliente, 60, 60)) == []


def test_solo_impresion_no_avisa(cliente):  # noqa: F811
    _subir(cliente, _plantilla_carta(_texto_real), "carta")
    cuerpo = {**_pedido(cliente, 60, 60), "tipo": "sin_corte", "plantilla": None,
              "hoja": {"ancho_mm": 215.9, "alto_mm": 279.4, "margen_mm": 5}}
    assert _avisos(cliente, cuerpo) == []
