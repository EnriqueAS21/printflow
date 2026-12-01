"""Hojas idénticas: solo se comparte archivo de corte si el corte es el mismo."""

import io

import pytest
from PIL import Image, ImageDraw

from servicios.stickers.corte import archivos_corte
from servicios.stickers.disenos import cargar_diseno
from servicios.stickers.geometria import Sticker, acomodar, agrupar_pliegos_identicos
from servicios.stickers.solicitud import parsear


def _diseno(tmp_path, figura, color=(0, 0, 0, 255)):
    imagen = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    lienzo = ImageDraw.Draw(imagen)
    if figura == "circulo":
        lienzo.ellipse((10, 10, 289, 289), fill=color)
    else:
        lienzo.polygon([(150, 10), (289, 289), (10, 289)], fill=color)
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    return cargar_diseno(salida.getvalue(), f"{figura}.png", tmp_path)


def _acomodar(disenos, forma="silueta", cambios=({}, {})):
    """Dos diseños del mismo tamaño, cada uno llenando su propia hoja carta (4 por hoja)."""
    datos = {
        "version": 2,
        "tipo": "sin_corte",
        "hoja": {"ancho_mm": 215.9, "alto_mm": 279.4},
        "disenos": [
            {"id": info.id, "ancho_mm": 90, "alto_mm": 120, "cantidad": 4, "forma": forma,
             "ajuste_mm": 2, **cambio}
            for info, cambio in zip(disenos, cambios)
        ],
    }
    hoja, marcas, stickers, ajustes, separacion, rellenar, area, _ = parsear(
        datos, {info.id: info for info in disenos}
    )
    resultado = acomodar(hoja, marcas, stickers, separacion, rellenar, area=area)
    assert len(resultado.pliegos) == 2
    return hoja, marcas, resultado, ajustes


def test_siluetas_distintas_no_se_agrupan(tmp_path):
    disenos = [_diseno(tmp_path, "circulo"), _diseno(tmp_path, "triangulo")]
    hoja, marcas, resultado, ajustes = _acomodar(disenos)
    assert agrupar_pliegos_identicos(resultado) == [[1], [2]]
    archivos = archivos_corte(hoja, marcas, resultado, ajustes,
                              disenos={info.id: info for info in disenos})
    assert [n for n, _ in archivos if n.endswith(".pdf")] == ["corte_hoja_1.pdf", "corte_hoja_2.pdf"]


def test_mismo_contorno_si_se_agrupa(tmp_path):
    disenos = [
        _diseno(tmp_path, "circulo", (255, 0, 0, 255)),
        _diseno(tmp_path, "circulo", (0, 0, 255, 255)),
    ]
    assert agrupar_pliegos_identicos(_acomodar(disenos)[2]) == [[1, 2]]


@pytest.mark.parametrize("forma, cambio", [
    ("silueta", {"ajuste_mm": 5}),
    ("rectangulo", {"radio_esquina_mm": 8}),
])
def test_mismos_disenos_con_distinto_ajuste_de_corte(tmp_path, forma, cambio):
    disenos = [
        _diseno(tmp_path, "circulo", (255, 0, 0, 255)),
        _diseno(tmp_path, "circulo", (0, 0, 255, 255)),
    ]
    resultado = _acomodar(disenos, forma, ({}, cambio))[2]
    assert agrupar_pliegos_identicos(resultado) == [[1], [2]]


def test_rectangulos_de_igual_medida_se_agrupan(tmp_path):
    disenos = [_diseno(tmp_path, "circulo"), _diseno(tmp_path, "triangulo")]
    assert agrupar_pliegos_identicos(_acomodar(disenos, "rectangulo")[2]) == [[1, 2]]


def test_silueta_sin_huella_se_distingue_por_diseno():
    from servicios.stickers.geometria import Hoja, Marcas

    stickers = [Sticker("a", 90, 120, 4, "silueta"), Sticker("b", 90, 120, 4, "silueta")]
    resultado = acomodar(Hoja.carta(), Marcas(activas=False), stickers)
    assert agrupar_pliegos_identicos(resultado) == [[1], [2]]


@pytest.mark.parametrize("cambios, texto", [
    ({"ancho_mm": 0.5}, "disenos[0].ancho debe estar entre 0.1 y 100.0 cm."),
    ({"sangrado_mm": 6}, "disenos[0].sangrado debe estar entre 0.00 y 0.50 cm."),
])
def test_errores_en_cm(tmp_path, cambios, texto):
    disenos = [_diseno(tmp_path, "circulo"), _diseno(tmp_path, "triangulo")]
    with pytest.raises(ValueError) as error:
        _acomodar(disenos, cambios=(cambios, {}))
    assert str(error.value) == texto
