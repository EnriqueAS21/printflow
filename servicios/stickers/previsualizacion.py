"""Vista previa en SVG de un pliego, con la misma geometría que el PDF de impresión."""

from __future__ import annotations

from collections.abc import Callable
from html import escape

from .corte import COLOR_CORTE_SVG, _ajuste, _datos_path, _num, _trazo_corte
from .disenos import InfoDiseno
from .exportar import Ajuste, ubicar
from .geometria import Hoja, Marcas, Pliego, area_util, posiciones_marcas
from .plantillas import medida_hoja
from .trazos import trazo_fondo, trazo_recorte, usa_sangrado
from .unidades import cm


# Grosores en píxeles de pantalla: no cambian con el tamaño de la vista.
GROSOR_CORTE_PX = 1.5
COLOR_BORDE_HOJA = "#9E9E9E"
COLOR_AREA = "#9E9E9E"
COLOR_MARCA_PLANTILLA = "#B8B8B8"
SOMBRA_SANGRADO = (
    '<pattern id="sombra-sangrado" patternUnits="userSpaceOnUse" width="1.6" height="1.6" '
    'patternTransform="rotate(45)">'
    # Un tono de base para que se note aunque el sangrado mida pocos píxeles.
    '<rect width="1.6" height="1.6" fill="#000000" fill-opacity="0.16"/>'
    '<rect width="0.7" height="1.6" fill="#000000" fill-opacity="0.35"/></pattern>'
)


def svg_previsualizacion(
    hoja: Hoja,
    marcas: Marcas,
    pliego: Pliego,
    disenos: dict[str, InfoDiseno],
    ajustes: dict[str, Ajuste],
    url_miniatura: Callable[[str], str],
    plantilla: dict | None = None,
) -> str:
    """Con plantilla se dibuja la hoja física, con el acomodo donde saldrá impreso.

    El área para acomodar y las marcas de la plantilla son solo una guía en pantalla.
    Cada sticker lleva encima un trazo "pegatina" con su diseño, nombre y medida.
    """
    if plantilla is None:
        ancho_hoja, alto_hoja = hoja.ancho_mm, hoja.alto_mm
        area = area_util(hoja, marcas)
        rects_marcas = posiciones_marcas(hoja, marcas)
        color_marca = "#000000"
    else:
        ancho_hoja, alto_hoja = medida_hoja(plantilla)
        area = plantilla["area"]
        rects_marcas = [
            (x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in plantilla.get("marcas") or []
        ]
        color_marca = COLOR_MARCA_PLANTILLA

    defs: list[str] = []
    cuerpo: list[str] = []
    for indice, col in enumerate(pliego.colocaciones):
        id_diseno = str(col.id_diseno)
        info = disenos.get(id_diseno)
        if info is None:
            raise ValueError(f"Falta el diseño {id_diseno!r}.")
        ajuste = _ajuste(ajustes, id_diseno)
        ubic = ubicar(info, col.ancho_mm, col.alto_mm, col.forma, ajuste)
        if ajuste.color_fondo:
            fondo = _datos_path(trazo_fondo(col, ajuste, info))
            cuerpo.append(f'<path d="{fondo}" fill="{ajuste.color_fondo}" stroke="none"/>')
        id_clip = f"recorte-{indice}"
        recorte = _datos_path(trazo_recorte(col, ajuste, info))
        defs.append(f'<clipPath id="{id_clip}"><path d="{recorte}"/></clipPath>')
        cuerpo.append(f'<g clip-path="url(#{id_clip})">')
        cuerpo.append(
            f'<image href="{escape(url_miniatura(id_diseno), quote=True)}" '
            f'x="{_num(col.x_mm + ubic.x)}" y="{_num(col.y_mm + ubic.y)}" '
            f'width="{_num(ubic.ancho)}" height="{_num(ubic.alto)}" '
            'preserveAspectRatio="none"/>'
        )
        cuerpo.append("</g>")

    cortes = [_datos_path(_trazo_corte(col, ajustes, disenos)) for col in pliego.colocaciones]
    for col, corte in zip(pliego.colocaciones, cortes):
        ajuste = _ajuste(ajustes, str(col.id_diseno))
        if usa_sangrado(ajuste):
            fondo = _datos_path(trazo_fondo(col, ajuste, disenos[str(col.id_diseno)]))
            # Entre el borde del color y la línea de corte.
            cuerpo.append(
                f'<path class="sangrado" d="{fondo} {corte}" fill="url(#sombra-sangrado)" '
                'fill-rule="evenodd" stroke="none"/>'
            )
    if any(usa_sangrado(_ajuste(ajustes, str(col.id_diseno))) for col in pliego.colocaciones):
        defs.append(SOMBRA_SANGRADO)

    for corte in cortes:
        cuerpo.append(
            f'<path class="corte" d="{corte}" stroke="{COLOR_CORTE_SVG}" '
            f'stroke-width="{_num(GROSOR_CORTE_PX)}" vector-effect="non-scaling-stroke" '
            'fill="none"/>'
        )

    for x, y, ancho_marca, alto_marca in rects_marcas:
        cuerpo.append(
            f'<rect class="marca" x="{_num(x)}" y="{_num(y)}" width="{_num(ancho_marca)}" '
            f'height="{_num(alto_marca)}" fill="{color_marca}" stroke="none"/>'
        )

    for col, corte in zip(pliego.colocaciones, cortes):
        id_diseno = str(col.id_diseno)
        medida = f"{cm(col.ancho_mm, 1)} × {cm(col.alto_mm, 1)} cm"
        cuerpo.append(
            f'<path class="pegatina" data-id="{escape(id_diseno, quote=True)}" '
            f'data-nombre="{escape(disenos[id_diseno].nombre, quote=True)}" '
            f'data-medida="{medida}" d="{corte}" fill="transparent" stroke="none"/>'
        )

    if plantilla is not None:
        cuerpo_y_area = (
            f'<g transform="translate({_num(plantilla["dx"])} {_num(plantilla["dy"])})">'
        )
    else:
        cuerpo_y_area = "<g>"
    x0, y0, x1, y1 = area
    lineas = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" '
        f'viewBox="0 0 {_num(ancho_hoja)} {_num(alto_hoja)}">',
        f'<defs>{"".join(defs)}</defs>',
        f'<rect x="0" y="0" width="{_num(ancho_hoja)}" height="{_num(alto_hoja)}" fill="#FFFFFF" '
        f'stroke="{COLOR_BORDE_HOJA}" stroke-width="1" vector-effect="non-scaling-stroke"/>',
        cuerpo_y_area,
        f'<rect class="area" x="{_num(x0)}" y="{_num(y0)}" width="{_num(x1 - x0)}" '
        f'height="{_num(y1 - y0)}" fill="none" stroke="{COLOR_AREA}" stroke-width="1" '
        'stroke-dasharray="6 4" vector-effect="non-scaling-stroke"/>',
        *cuerpo,
        "</g>",
        "</svg>",
    ]
    return "\n".join(lineas)
