"""Marcas de las plantillas: las de las esquinas y las intermedias de los rollos largos."""

import io
from datetime import datetime
from pathlib import Path

import fitz
import pytest
from reportlab.pdfgen import canvas

from servicios.stickers import plantillas
from servicios.stickers.plantillas import AVISO_TEXTO_ID, PT_MM

from test_stickers_api import app, bitacora, cliente  # noqa: F401
from test_stickers_plantillas import MM_PT
from test_stickers_rollo import _calcular, _exportar, _medida, _pedido


FIXTURES = Path(__file__).parent / "fixtures"
# Las plantillas de rollo reales: archivo, borde derecho de las marcas, ancho de hoja e ID.
REALES = [
    ("plantilla_vinil_50cm.pdf", 482.0, 500, "8"),
    ("plantilla_vinil_a3.pdf", 282.0, 300, "7"),
]
TEXTO_ID = (33.14, 12.23, 69.23, 16.92)  # curvas de «(Template ID: n)»

# Disposición de las marcas en esas plantillas (mm, origen arriba).
ALTURAS = (312.84, 615.34, 917.84)  # marcas intermedias, cada 30.25 cm
ARRIBA, ABAJO = 9.84, 1220.84


def _esquinas(derecha=482.0) -> list:
    marcas = []
    for x_brazo, x_barra in (((10.5, 30.5), (10.0, 11.0)),
                             ((derecha - 20.5, derecha - 0.5), (derecha - 1, derecha))):
        marcas.append((x_brazo[0], ARRIBA, x_brazo[1], ARRIBA + 1))
        marcas.append((x_barra[0], ARRIBA + 0.5, x_barra[1], ARRIBA + 20.5))
        marcas.append((x_brazo[0], ABAJO - 1, x_brazo[1], ABAJO))
        marcas.append((x_barra[0], ABAJO - 20.5, x_barra[1], ABAJO - 0.5))
    return marcas


def _lado_intermedio(altura, lado, derecha=482.0) -> list:
    """Brazo hacia dentro y dos barras, una arriba y otra abajo."""
    if lado == "izquierda":
        brazo, barra = (10.5, 30.5), (10.0, 11.0)
    else:
        brazo, barra = (derecha - 20.5, derecha - 0.5), (derecha - 1, derecha)
    return [(brazo[0], altura - 0.5, brazo[1], altura + 0.5),
            (barra[0], altura - 20, barra[1], altura),
            (barra[0], altura, barra[1], altura + 20)]


def _intermedias(alturas=ALTURAS, derecha=482.0) -> list:
    return [m for a in alturas for lado in ("izquierda", "derecha")
            for m in _lado_intermedio(a, lado, derecha)]


def _rollo(marcas, derecha=482.0) -> bytes:
    """Plantilla de rollo: gris, «Template ID» en curvas, números junto a las marcas y marcas."""
    alto = ABAJO + 10
    salida = io.BytesIO()
    lienzo = canvas.Canvas(salida, pagesize=((derecha + 10.12) * MM_PT, alto * MM_PT))

    def rectangulo(x0, y0, x1, y1):
        lienzo.rect(x0 * MM_PT, (alto - y1) * MM_PT, (x1 - x0) * MM_PT, (y1 - y0) * MM_PT,
                    fill=1, stroke=0)

    def curvas(x, y, tramos, ancho, alto_trazo):
        trazo = lienzo.beginPath()
        for i in range(tramos):
            x0 = x + i * ancho
            trazo.moveTo(x0 * MM_PT, (alto - y - alto_trazo) * MM_PT)
            trazo.lineTo((x0 + ancho * 0.8) * MM_PT, (alto - y - alto_trazo) * MM_PT)
            trazo.lineTo((x0 + ancho * 0.4) * MM_PT, (alto - y) * MM_PT)
            trazo.close()
        lienzo.drawPath(trazo, fill=1, stroke=0)

    lienzo.setFillGray(0.95)
    rectangulo(31, 10.34, derecha - 21, 1220.34)
    lienzo.setFillColorRGB(0, 0, 0)
    curvas(33.14, 12.23, 12, 3, 4.69)
    for numero, altura in enumerate(ALTURAS, start=1):
        curvas(11.3, altura + 25.5, 4 + numero * 3, 0.1, 1.2)
    for marca in marcas:
        rectangulo(*marca)
    lienzo.save()
    return salida.getvalue()


def _subir(cliente, datos, ancho=500, nombre="Rollo", **campos):  # noqa: F811
    return cliente.post(
        "/stickers/api/plantillas", content_type="multipart/form-data",
        data={"archivo": (io.BytesIO(datos), "r.pdf"), "nombre": nombre,
              "hoja_fisica": "personalizada", "hoja_ancho_mm": str(ancho),
              "hoja_alto_mm": "1270", **campos},
    )


# --- Qué marcas se aceptan --------------------------------------------------------

@pytest.mark.parametrize("alturas", [(), (615.34,), ALTURAS, (250, 450, 650, 850, 1050)])
def test_se_admiten_las_parejas_intermedias_que_haya(tmp_path, alturas):
    marcas = _esquinas() + _intermedias(alturas)
    plantilla = plantillas.guardar_plantilla(
        tmp_path, _rollo(marcas), "r", "personalizada", hoja_ancho_mm=500, hoja_alto_mm=1270)
    assert plantilla["valida"] and len(plantilla["marcas"]) == 8 + 6 * len(alturas)
    # La posición en la hoja la dan las esquinas, haya o no intermedias.
    assert plantilla["marcas_bbox"] == pytest.approx([10, ARRIBA, 482, ABAJO], abs=0.02)


def _extraviadas(cuantas) -> list:
    return [(100, 200 + 60 * i, 120, 201 + 60 * i) for i in range(cuantas)]


UNA_SIN_SITIO = _esquinas()[1:] + _extraviadas(1)


@pytest.mark.parametrize("marcas, mensaje", [
    ([], "Se encontraron 0 marcas; se esperaban 8 en las esquinas."),
    (_esquinas()[:1], "Se encontró 1 marca; se esperaban 8 en las esquinas."),
    (_esquinas()[:6], "Se encontraron 6 marcas; se esperaban 8 en las esquinas."),
    (_esquinas() + _extraviadas(4), "Se encontraron 12 marcas; se esperaban 8 en las esquinas. "
     "Las 4 restantes no forman marcas intermedias completas."),
    (_esquinas() + _extraviadas(1), "Se encontraron 9 marcas; se esperaban 8 en las esquinas. "
     "La restante no forma una marca intermedia completa."),
    # Intermedia en un solo lado, sin una barra o a distinta altura en cada lado.
    (_esquinas() + _lado_intermedio(615, "izquierda"),
     "Se encontraron 11 marcas; se esperaban 8 en las esquinas. "
     "Las 3 restantes no forman marcas intermedias completas."),
    ((_esquinas() + _intermedias())[:-1],
     "Se encontraron 25 marcas; se esperaban 8 en las esquinas. "
     "Las 5 restantes no forman marcas intermedias completas."),
    (_esquinas() + _lado_intermedio(400, "izquierda") + _lado_intermedio(500, "derecha"),
     "Se encontraron 14 marcas; se esperaban 8 en las esquinas. "
     "Las 6 restantes no forman marcas intermedias completas."),
    # Esquinas incompletas.
    (_esquinas()[2:] + _intermedias() + _extraviadas(2),
     "Se encontraron 26 marcas, pero faltan 2 en las esquinas."),
    (UNA_SIN_SITIO, "Se encontraron 8 marcas, pero falta 1 en las esquinas."),
])
def test_el_error_dice_que_se_encontro(cliente, app, marcas, mensaje):  # noqa: F811
    respuesta = _subir(cliente, _rollo(marcas))
    assert respuesta.status_code == 400 and respuesta.get_json()["error"] == mensaje
    assert not list(Path(app.instance_path).glob("stickers_plantillas/*"))


# --- Las plantillas reales --------------------------------------------------------

def _dibujos(datos: bytes) -> list:
    documento = fitz.open(stream=datos, filetype="pdf")
    return [
        (tuple(v * PT_MM for v in d["rect"]), d["fill"], repr(d["items"]))
        for d in documento[0].get_drawings()
    ]


def _instrucciones(datos: bytes) -> bytes:
    documento = fitz.open(stream=datos, filetype="pdf")
    return b"".join(documento.xref_stream(x) for x in documento[0].get_contents())


def _negro(color) -> bool:
    return bool(color) and max(color) <= 0.05


@pytest.mark.parametrize("archivo, derecha, ancho, numero", REALES)
def test_la_plantilla_real_trae_esas_marcas(archivo, derecha, ancho, numero):
    dibujos = _dibujos((FIXTURES / archivo).read_bytes())
    gris, texto = dibujos[0], dibujos[1]
    assert gris[0] == pytest.approx((31, 10.34, derecha - 21, 1220.34), abs=0.02)
    assert gris[1] == pytest.approx((0.95,) * 3, abs=0.001)
    assert texto[0] == pytest.approx(TEXTO_ID, abs=0.05) and _negro(texto[1])
    # Los 26 trazos de marca, y aparte los tres números de las intermedias.
    negros = [caja for caja, color, _ in dibujos[2:] if _negro(color)]
    trazos = sorted(c for c in negros if max(c[2] - c[0], c[3] - c[1]) > 18)
    assert len(negros) == 29 and len(trazos) == 26
    for trazo, marca in zip(trazos, sorted(_esquinas(derecha) + _intermedias(derecha=derecha))):
        assert trazo == pytest.approx(marca, abs=0.02)


@pytest.mark.parametrize("archivo", [real[0] for real in REALES])
def test_al_rollo_real_solo_se_le_quita_el_texto_del_id(tmp_path, archivo):
    original = (FIXTURES / archivo).read_bytes()
    ruta = tmp_path / archivo
    ruta.write_bytes(original)

    limpio, no_se_pudo = plantillas.para_imprimir(ruta)

    assert not no_se_pudo and ruta.read_bytes() == original
    antes, despues = _dibujos(original), _dibujos(limpio)
    assert len(antes) == 31 and despues == [antes[0], *antes[2:]]
    # De las instrucciones solo falta un tramo seguido: el que traza y rellena el texto.
    a, b = _instrucciones(original), _instrucciones(limpio)
    corte = next(i for i, (x, y) in enumerate(zip(a, b)) if x != y)
    sobra = len(a) - len(b)
    assert a[corte + sobra:] == b[corte:]
    assert a[corte:corte + sobra].count(b"f*") == 1 and b"rg" not in a[corte:corte + sobra]


@pytest.mark.parametrize("archivo, derecha, ancho, numero", REALES)
def test_el_rollo_real_de_principio_a_fin(cliente, archivo, derecha, ancho, numero):  # noqa: F811
    datos_pdf = (FIXTURES / archivo).read_bytes()
    plantilla = _subir(cliente, datos_pdf, ancho, template_id=numero).get_json()["plantilla"]
    assert (plantilla["valida"], plantilla["error"], len(plantilla["marcas"])) == (True, None, 26)
    assert plantilla["marcas_bbox"] == pytest.approx([10, ARRIBA, derecha, ABAJO], abs=0.02)
    assert (plantilla["dx"], plantilla["dy"], plantilla["libre_abajo"]) == pytest.approx((4, -4.84, 54), abs=0.02)
    assert plantilla["area"] == pytest.approx([31, 18.92, derecha - 21, 1220.34], abs=0.05)

    cuerpo = _pedido(cliente)
    datos = _calcular(cliente, cuerpo)
    assert [a for a in datos["avisos_detalle"] if a["texto"] == AVISO_TEXTO_ID] == []
    assert datos["vistas"][0]["svg"].count('class="marca"') == 26
    colocadas = [c for pliego in datos["pliegos"] for c in pliego["colocaciones"]]
    # Ningún sticker entra en las franjas laterales donde están las marcas.
    assert min(c["x_mm"] for c in colocadas) >= 31
    assert max(c["x_mm"] + c["ancho_mm"] for c in colocadas) <= derecha - 21 + 0.01

    documento = _exportar(cliente, "impresion", cuerpo)
    dx, dy = plantilla["dx"], plantilla["dy"]

    def trasladada(caja):
        return (caja[0] + dx, caja[1] + dy, caja[2] + dx, caja[3] + dy)

    gris, *resto = _dibujos(datos_pdf)
    esperados = [trasladada(caja) for caja, color, _ in resto[1:] if _negro(color)]  # sin el ID
    for hoja, pagina in enumerate(documento, start=1):
        assert _medida(pagina) == pytest.approx((ancho, 1270), abs=0.05)
        assert pagina.get_text().strip() == (
            f"Etiquetas · {datetime.now():%d/%m/%Y} · hoja {hoja} de {len(documento)} · ID {numero}")
        impresos = [(tuple(v * PT_MM for v in d["rect"]), d.get("fill")) for d in pagina.get_drawings()]
        assert any(c == pytest.approx(trasladada(gris[0]), abs=0.05)
                   and color == pytest.approx(gris[1], abs=0.001) for c, color in impresos if color)
        negros = sorted(c for c, color in impresos if _negro(color))
        # Las marcas y sus números en su sitio; ningún otro negro, tampoco donde iba el ID.
        assert len(negros) == len(esperados) == 29
        for negro, esperado in zip(negros, sorted(esperados)):
            assert negro == pytest.approx(esperado, abs=0.05)

    corte = _exportar(cliente, "corte?grupo=0", cuerpo)
    assert len(corte) == 1
    assert _medida(corte[0]) == pytest.approx((derecha - 52, 1210), abs=0.05)
