"""Miniatura de una hoja de un trabajo guardado, con la misma geometría que el PDF."""

from __future__ import annotations

import io
import math

from PIL import Image, ImageChops, ImageDraw

from . import imagenes
from .corte import COLOR_CORTE_SVG, _ajuste
from .disenos import InfoDiseno
from .exportar import Ajuste, ubicar
from .geometria import Colocacion, Hoja, Pliego
from .trazos import obtener_trazo, trazo_fondo, trazo_recorte


LADO = 240  # píxeles del lado mayor
SUAVIZADO = 2  # se dibuja al doble y se reduce
PASOS_CURVA = 8
COLOR_BORDE = "#9E9E9E"

Anillo = list[tuple[float, float]]


def _anillos(trazo: list[tuple]) -> list[Anillo]:
    """Cada subtrazo M…Z como lista de puntos; las curvas se aproximan con rectas."""
    anillos: list[Anillo] = []
    for comando in trazo:
        if comando[0] == "M":
            anillos.append([(comando[1], comando[2])])
        elif comando[0] == "L":
            anillos[-1].append((comando[1], comando[2]))
        elif comando[0] == "C":
            x0, y0 = anillos[-1][-1]
            x1, y1, x2, y2, x3, y3 = comando[1:]
            for paso in range(1, PASOS_CURVA + 1):
                t = paso / PASOS_CURVA
                a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t ** 2, t ** 3
                anillos[-1].append((a * x0 + b * x1 + c * x2 + d * x3,
                                    a * y0 + b * y1 + c * y2 + d * y3))
        else:
            anillos[-1].append(anillos[-1][0])
    return anillos


def _mascara(tamano, anillos: list[Anillo], a_px) -> Image.Image:
    """Área rellena; un anillo dentro de otro es un hueco."""
    mascara = Image.new("L", tamano, 0)
    for anillo in anillos:
        capa = Image.new("L", tamano, 0)
        ImageDraw.Draw(capa).polygon([a_px(p) for p in anillo], fill=255)
        mascara = ImageChops.difference(mascara, capa)
    return mascara


def _pegatina(col: Colocacion, info: InfoDiseno, ajuste: Ajuste, fuente: Image.Image,
              factor: float) -> tuple[Image.Image, tuple[int, int]]:
    """Imagen impresa de un sticker y su desplazamiento respecto a la caja de corte."""
    recorte = _anillos(trazo_recorte(col, ajuste, info))
    fondo = _anillos(trazo_fondo(col, ajuste, info)) if ajuste.color_fondo else []
    xs, ys = zip(*(p for anillo in (*recorte, *fondo) for p in anillo))
    x0, y0 = math.floor(min(xs) * factor), math.floor(min(ys) * factor)
    tamano = (max(1, math.ceil(max(xs) * factor) - x0), max(1, math.ceil(max(ys) * factor) - y0))

    def a_px(punto):
        return punto[0] * factor - x0, punto[1] * factor - y0

    capa = Image.new("RGBA", tamano, (0, 0, 0, 0))
    if fondo:
        capa.paste(ajuste.color_fondo, mask=_mascara(tamano, fondo, a_px))

    ubic = ubicar(info, col.ancho_mm, col.alto_mm, col.forma, ajuste)
    izquierda, arriba = a_px((ubic.x, ubic.y))
    ancho, alto = ubic.ancho * factor, ubic.alto * factor
    # Solo se escala la parte visible: con "Cubrir" la imagen puede ser mucho mayor.
    vx0, vy0 = max(0, math.floor(izquierda)), max(0, math.floor(arriba))
    vx1 = min(tamano[0], math.ceil(izquierda + ancho))
    vy1 = min(tamano[1], math.ceil(arriba + alto))
    if vx1 > vx0 and vy1 > vy0 and ancho > 0 and alto > 0:
        def en_fuente(valor, origen, medida, pixeles):
            return min(pixeles, max(0.0, (valor - origen) / medida * pixeles))

        caja = (
            en_fuente(vx0, izquierda, ancho, fuente.width),
            en_fuente(vy0, arriba, alto, fuente.height),
            en_fuente(vx1, izquierda, ancho, fuente.width),
            en_fuente(vy1, arriba, alto, fuente.height),
        )
        dibujo = Image.new("RGBA", tamano, (0, 0, 0, 0))
        dibujo.paste(fuente.resize((vx1 - vx0, vy1 - vy0), Image.LANCZOS, box=caja), (vx0, vy0))
        dibujo.putalpha(ImageChops.multiply(
            dibujo.getchannel("A"), _mascara(tamano, recorte, a_px)))
        capa = Image.alpha_composite(capa, dibujo)
    return capa, (x0, y0)


def miniatura_hoja(
    hoja: Hoja, pliego: Pliego, disenos: dict[str, InfoDiseno], ajustes: dict[str, Ajuste],
) -> bytes:
    """PNG pequeño de un pliego: imágenes y líneas de corte."""
    factor = LADO * SUAVIZADO / max(hoja.ancho_mm, hoja.alto_mm)
    tamano = (max(1, round(hoja.ancho_mm * factor)), max(1, round(hoja.alto_mm * factor)))
    lienzo = Image.new("RGB", tamano, "white")
    fuentes: dict[str, Image.Image] = {}
    hechas: dict[tuple, tuple] = {}
    cortes: list[Anillo] = []
    for col in pliego.colocaciones:
        id_diseno = str(col.id_diseno)
        clave = (id_diseno, col.ancho_mm, col.alto_mm, col.forma)
        if clave not in hechas:
            info = disenos[id_diseno]
            ajuste = _ajuste(ajustes, id_diseno)
            if id_diseno not in fuentes:
                with Image.open(imagenes.asegurar_vista(info.ruta)) as vista:
                    fuentes[id_diseno] = vista.convert("RGBA")
            en_origen = Colocacion(col.id_diseno, 0.0, 0.0, col.ancho_mm, col.alto_mm, col.forma)
            hechas[clave] = (
                *_pegatina(en_origen, info, ajuste, fuentes[id_diseno], factor),
                _anillos(obtener_trazo(en_origen, ajuste, info)),
            )
        capa, (dx, dy), anillos = hechas[clave]
        x, y = col.x_mm * factor, col.y_mm * factor
        lienzo.paste(capa, (round(x) + dx, round(y) + dy), capa)
        cortes += [[(x + px * factor, y + py * factor) for px, py in a] for a in anillos]

    dibujo = ImageDraw.Draw(lienzo)
    for anillo in cortes:
        dibujo.line(anillo, fill=COLOR_CORTE_SVG, width=SUAVIZADO)
    lienzo = lienzo.resize(
        (max(1, tamano[0] // SUAVIZADO), max(1, tamano[1] // SUAVIZADO)), Image.LANCZOS)
    ImageDraw.Draw(lienzo).rectangle(
        (0, 0, lienzo.width - 1, lienzo.height - 1), outline=COLOR_BORDE)
    salida = io.BytesIO()
    lienzo.save(salida, "PNG", optimize=True)
    return salida.getvalue()
