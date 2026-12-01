"""Vista previa, avisos por tarjeta y resumen del acomodo."""

import json
import re
from math import pi
from pathlib import Path

import pytest

from servicios.stickers import plantillas, solicitud

from test_stickers_api import app, bitacora, cliente  # noqa: F401
from test_stickers_hoja import _subir_plantilla
from test_stickers_temporales import _temporal
from test_stickers_trabajos import _cuerpo, _tarjeta


HOJA = {"ancho_mm": 215.9, "alto_mm": 279.4, "margen_mm": 5}  # útil: 205.9 × 269.4
HORIZONTAL = {"ancho_mm": 279.4, "alto_mm": 215.9, "margen_mm": 5}
AREA = 205.9 * 269.4


def _pedido(*tarjetas, **cambios):
    return {**_cuerpo(*tarjetas)["calculo"], "separacion_mm": 3, **cambios}


def _sticker(cliente, ancho=90, alto=60, cantidad=1, **cambios):  # noqa: F811
    return _tarjeta(_temporal(cliente), ancho_mm=ancho, alto_mm=alto, cantidad=cantidad,
                    candado=False, **{"ajuste_mm": 0, **cambios})


def _calcular(cliente, *tarjetas, **cambios):  # noqa: F811
    respuesta = cliente.post("/stickers/api/calcular", json=_pedido(*tarjetas, **cambios))
    assert respuesta.status_code == 200, respuesta.get_json()
    return respuesta.get_json()


def _etiquetas(svg, clase):
    return re.findall(rf'<(?:path|rect) class="{clase}"[^>]*/>', svg)


def _atributo(etiqueta, nombre):
    return re.search(rf' {nombre}="([^"]*)"', etiqueta).group(1)


# --- Vista previa ---------------------------------------------------------------

def test_linea_de_corte_area_y_pegatinas(cliente):  # noqa: F811
    tarjeta = _sticker(cliente, cantidad=2)
    datos = _calcular(cliente, tarjeta)
    svg = datos["vistas"][0]["svg"]
    cortes = _etiquetas(svg, "corte")
    assert len(cortes) == 2
    for corte in cortes:
        assert _atributo(corte, "stroke") == "#FF00FF"
        assert _atributo(corte, "stroke-width") == "1.5"
        assert _atributo(corte, "vector-effect") == "non-scaling-stroke"
    (area,) = _etiquetas(svg, "area")
    assert [_atributo(area, a) for a in ("x", "y", "width", "height")] == ["5", "5", "205.9", "269.4"]
    assert _atributo(area, "stroke-dasharray")
    pegatinas = _etiquetas(svg, "pegatina")
    assert [_atributo(p, "data-id") for p in pegatinas] == [tarjeta["id"]] * 2
    assert _atributo(pegatinas[0], "data-nombre") == "foto.png"
    assert _atributo(pegatinas[0], "data-medida") == "9.0 × 6.0 cm"
    assert _atributo(pegatinas[0], "d") == _atributo(cortes[0], "d")
    assert not _etiquetas(svg, "marca")  # solo impresión


def test_con_plantilla_se_ve_la_hoja_fisica_con_marcas_tenues(cliente):  # noqa: F811
    plantilla = _subir_plantilla(cliente)
    datos = _calcular(cliente, _sticker(cliente), tipo="con_corte", plantilla=plantilla["slug"])
    svg = datos["vistas"][0]["svg"]
    assert 'viewBox="0 0 304.8 457.2"' in svg
    assert f'translate({plantilla["dx"]:g} {plantilla["dy"]:g})' in svg
    (area,) = _etiquetas(svg, "area")
    x0, y0, x1, y1 = plantilla["area"]
    assert float(_atributo(area, "x")) == x0 and float(_atributo(area, "y")) == y0
    assert float(_atributo(area, "width")) == pytest.approx(x1 - x0)
    marcas = _etiquetas(svg, "marca")
    assert len(marcas) == 8 and {_atributo(m, "fill") for m in marcas} == {"#B8B8B8"}
    izquierdas = sorted(float(_atributo(m, "x")) for m in marcas)
    assert (izquierdas[0], izquierdas[-1]) == pytest.approx((0.0, 276.0), abs=0.1)


def test_una_plantilla_guardada_antes_recupera_sus_marcas(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "plantilla_tabloide.pdf"
    guardada = plantillas.guardar_plantilla(tmp_path, fixture.read_bytes(), "t", "tabloide")
    ficha = tmp_path / "t.json"
    datos = json.loads(ficha.read_text())
    del datos["marcas"]
    ficha.write_text(json.dumps(datos))
    assert plantillas.obtener_plantilla(tmp_path, "t")["marcas"] == guardada["marcas"]
    assert len(json.loads(ficha.read_text())["marcas"]) == 8


@pytest.mark.parametrize("cambios, sombra", [
    ({"color_fondo": "#00FF00", "sangrado_mm": 2, "ajuste_mm": 1}, True),
    ({"color_fondo": "#00FF00", "sangrado_mm": 2, "ajuste_mm": 0, "forma": "silueta"}, True),
    ({"color_fondo": "#00FF00", "sangrado_mm": 0, "ajuste_mm": 1}, False),
    ({"color_fondo": None, "sangrado_mm": 2, "ajuste_mm": 1}, False),
    # Lo que sobresale por ajuste negativo no se sombrea.
    ({"color_fondo": "#00FF00", "sangrado_mm": 2, "ajuste_mm": -1.5}, False),
])
def test_el_sombreado_es_solo_del_campo_sangrado(cliente, cambios, sombra):  # noqa: F811
    datos = _calcular(cliente, _sticker(cliente, **cambios))
    svg = datos["vistas"][0]["svg"]
    assert datos["usa_sangrado"] is sombra
    assert bool(_etiquetas(svg, "sangrado")) is sombra
    assert ('id="sombra-sangrado"' in svg) is sombra


def test_hojas_con_el_mismo_corte_y_distinto_diseno_se_ven_por_separado(cliente):  # noqa: F811
    liso = _sticker(cliente, 200, 250)
    con_fondo = _sticker(cliente, 200, 250, color_fondo="#00FF00", sangrado_mm=1)
    datos = _calcular(cliente, liso, con_fondo)
    # Un solo archivo de corte, pero dos hojas que ver.
    assert [g["hojas"] for g in datos["grupos"]] == [[1, 2]]
    assert [v["hojas"] for v in datos["vistas"]] == [[1], [2]]
    # La leyenda del sangrado cuenta aunque esté en otra hoja.
    assert datos["usa_sangrado"] and not _etiquetas(datos["vistas"][0]["svg"], "sangrado")


# --- Avisos ------------------------------------------------------------------------

def test_cada_aviso_dice_de_que_tarjeta_es(cliente):  # noqa: F811
    enorme = _sticker(cliente, 500, 500, nombre="enorme.png")
    borroso = _sticker(cliente, 200, 100)
    encimado = _sticker(cliente, 40, 20, ajuste_mm=-5)
    faltante = _tarjeta({**_temporal(cliente), "id": "0" * 32}, nombre="copo.png")
    datos = _calcular(cliente, enorme, borroso, encimado, faltante)
    avisos = datos["avisos_detalle"]
    assert datos["avisos"] == [a["texto"] for a in avisos]

    def de(tarjeta):
        return [a for a in avisos if tarjeta["id"] in a["ids"]]

    (falta,) = de(faltante)
    assert falta["texto"] == "Tarjeta 4 «copo.png»: falta su imagen." and falta["tarjeta"] is None
    no_cabe = de(enorme)[0]
    assert no_cabe["texto"].startswith("foto.png: no cabe en el área para acomodar (50.0 × 50.0 cm")
    assert no_cabe["tarjeta"].startswith("No cabe en el área para acomodar")
    assert enorme["id"] not in " ".join(datos["avisos"])  # nada de identificadores
    assert any(a["tarjeta"].startswith("Se imprimirá a ") for a in de(borroso))
    assert any("La separación" in a["tarjeta"] for a in de(encimado))
    assert "área útil" not in " ".join(datos["avisos"]).lower()


def test_el_aviso_de_ajuste_grande_es_uno_y_nombra_sus_tarjetas(cliente):  # noqa: F811
    tarjetas = [_sticker(cliente, 80, 60, forma="silueta", ajuste_mm=-4) for _ in range(2)]
    datos = _calcular(cliente, *tarjetas)
    generales = [a for a in datos["avisos_detalle"] if a["texto"] == solicitud.AVISO_AJUSTE_GRANDE]
    assert len(generales) == 1
    assert generales[0]["ids"] == [t["id"] for t in tarjetas]
    assert generales[0]["tarjeta"] == solicitud.AVISO_AJUSTE_GRANDE


# --- Resumen -------------------------------------------------------------------------

def test_caben_por_hoja_con_un_diseno_es_la_capacidad(cliente):  # noqa: F811
    datos = _calcular(cliente, _sticker(cliente, 90, 60, cantidad=3))
    assert (datos["total"], datos["caben_por_hoja"], datos["caben_detalle"]) == (3, 8, "")


def test_con_varios_disenos_es_la_hoja_mas_llena(cliente):  # noqa: F811
    datos = _calcular(cliente, _sticker(cliente, 90, 60, 2), _sticker(cliente, 90, 60, 1))
    assert (datos["caben_por_hoja"], datos["caben_detalle"]) == (3, "en la hoja más llena")


@pytest.mark.parametrize("cambios, ancho, superficie", [
    ({}, 90, 90 * 60),
    ({"radio_esquina_mm": 10}, 90, 90 * 60 - (4 - pi) * 100),
    ({"forma": "circulo"}, 60, pi / 4 * 60 * 60),
])
def test_aprovechamiento_usa_la_forma_real(cliente, cambios, ancho, superficie):  # noqa: F811
    datos = _calcular(cliente, _sticker(cliente, ancho, 60, 8, **cambios))
    assert datos["aprovechamiento"] == round(100 * 8 * superficie / AREA)


def test_el_aprovechamiento_es_el_de_la_hoja_mas_llena(cliente):  # noqa: F811
    una_llena = _calcular(cliente, _sticker(cliente, 90, 60, 8))["aprovechamiento"]
    con_resto = _calcular(cliente, _sticker(cliente, 90, 60, 9))
    assert len(con_resto["pliegos"]) == 2 and con_resto["aprovechamiento"] == una_llena


def test_aprovechamiento_de_silueta_es_menor_que_su_caja(cliente):  # noqa: F811
    caja = _calcular(cliente, _sticker(cliente, 90, 60, 8))["aprovechamiento"]
    tarjeta = _sticker(cliente, 90, 60, 8, forma="silueta")
    tarjeta.update(candado=False)
    silueta = _calcular(cliente, tarjeta)["aprovechamiento"]
    assert 0 < silueta <= caja


def test_sin_hojas_no_hay_aprovechamiento(cliente):  # noqa: F811
    assert _calcular(cliente, _sticker(cliente, 500, 500))["aprovechamiento"] is None


def test_sugiere_girar_si_caben_mas(cliente):  # noqa: F811
    tarjeta = _sticker(cliente, 90, 60)
    assert _calcular(cliente, tarjeta)["sugerencia"] is None  # vertical ya es la mejor
    datos = _calcular(cliente, tarjeta, hoja=HORIZONTAL)
    assert datos["sugerencia"] == {
        "orientacion": "vertical", "texto": "En vertical caben 8 por hoja en vez de 6"}


def test_con_varios_disenos_sugiere_si_salen_menos_hojas(cliente):  # noqa: F811
    tarjetas = [_sticker(cliente, 130, 60, 3), _sticker(cliente, 130, 60, 3)]
    assert _calcular(cliente, *tarjetas)["sugerencia"]["texto"] == (
        "En horizontal sale 1 hoja en vez de 2")


def test_sugiere_si_al_girar_caben_disenos_que_no_cabian(cliente):  # noqa: F811
    tarjetas = [_sticker(cliente, 250, 50, 2), _sticker(cliente, 50, 50, 1)]
    assert _calcular(cliente, *tarjetas)["sugerencia"]["texto"] == (
        "En horizontal caben 3 stickers en vez de 1")


def test_no_sugiere_si_girar_deja_fuera_stickers(cliente):  # noqa: F811
    # En horizontal habría menos hojas solo porque el alto ya no cabe.
    tarjetas = [_sticker(cliente, 50, 250, 1), _sticker(cliente, 50, 50, 1)]
    assert _calcular(cliente, *tarjetas)["sugerencia"] is None


def test_con_plantilla_no_se_sugiere_orientacion(cliente):  # noqa: F811
    plantilla = _subir_plantilla(cliente)
    datos = _calcular(cliente, _sticker(cliente), tipo="con_corte", plantilla=plantilla["slug"])
    assert datos["sugerencia"] is None and datos["orientacion_sugerida"] is None


def test_grupos_de_hojas(cliente):  # noqa: F811
    datos = _calcular(cliente, _sticker(cliente, 200, 250, 2), _sticker(cliente, 150, 250, 1))
    assert [g["etiqueta"] for g in datos["grupos"]] == ["hojas 1–2", "hoja 3"]
    assert [v["hojas"] for v in datos["vistas"]] == [[1, 2], [3]]


def test_textos_de_vista_resumen_y_botones():
    raiz = Path(__file__).resolve().parents[1]
    pagina = (raiz / "templates" / "stickers" / "index.html").read_text(encoding="utf-8")
    guion = (raiz / "static" / "stickers" / "stickers.js").read_text(encoding="utf-8")
    for texto in ("Stickers totales", "Caben por hoja", "Hojas a imprimir", "Aprovechamiento",
                  "Área para acomodar", "Margen inferior", "Descargar PDF de impresión"):
        assert texto in pagina, texto
    for texto in ("Agrega diseños para ver el acomodo", "Aún no hay diseños", "se repite ×", "Grupo ${i + 1}",
                  'Imprime con escala "Tamaño real" (100 %).',
                  "Coloca la hoja impresa en el plotter.",
                  "verifica que lea las marcas antes de cortar."):
        assert texto in guion, texto
    for quitado in ("Área útil", "Libre abajo", "Orientación sugerida", "Sin hojas",
                    "Agregar diseños", "o arrastra imágenes aquí", "btn-vacio-agregar"):
        assert quitado not in pagina and quitado not in guion, quitado


def test_botones_de_la_pantalla_compacta():
    raiz = Path(__file__).resolve().parents[1]
    pagina = (raiz / "templates" / "stickers" / "index.html").read_text(encoding="utf-8")
    # Un solo lugar para agregar diseños y una sola capa para soltar archivos.
    assert pagina.count('id="btn-abrir-biblioteca"') == pagina.count('id="btn-subir-archivo"') == 1
    assert pagina.count("Suelta para agregar al trabajo (no se guarda en la biblioteca)") == 1
    assert "Subir archivo — o arrastra archivos a la pantalla" in pagina
    barra = pagina[pagina.index('class="pie"'):pagina.index('class="capa-soltar"')]
    orden = ['class="resumen"', 'id="btn-guardar-trabajo"', "data-imprimir", "pie-corte", "data-ayuda"]
    posiciones = [barra.index(marca) for marca in orden]
    assert posiciones == sorted(posiciones)
    menu = ["btn-nuevo-trabajo", "btn-abrir-trabajo", "btn-guardar-como", "btn-renombrar"]
    posiciones = [pagina.index(f'id="{marca}"') for marca in menu]
    assert posiciones == sorted(posiciones)


def test_tamano_rapido_y_medidas_libres_en_la_pantalla():
    raiz = Path(__file__).resolve().parents[1]
    pagina = (raiz / "templates" / "stickers" / "index.html").read_text(encoding="utf-8")
    guion = (raiz / "static" / "stickers" / "stickers.js").read_text(encoding="utf-8")
    assert ("Ajusta el lado más largo a esta medida; el otro se calcula solo "
            "(con el candado abierto no cambia)") in guion
    assert ">Tamaño rápido${ayudaI(AYUDA_TAMANO)}<" in guion
    for texto in ('<option value="personalizada">Personalizada</option>', "Tabloide 12×18",
                  'id="pl-ancho" min="5" max="200"', 'id="pl-alto" min="5" max="200"',
                  'id="hoja-ancho" min="5" max="200"', 'id="hoja-alto" min="5" max="200"',
                  'id="btn-ajuste-vista"'):
        assert texto in pagina, texto
    assert "Ajustar al ancho" in guion and "container-xxl" not in pagina
