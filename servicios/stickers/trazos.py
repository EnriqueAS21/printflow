"""Trazos de corte de los stickers, en milímetros con origen arriba-izquierda."""

from __future__ import annotations

import hashlib
from math import pi

from .contorno import Silueta, calcular_silueta, expandir
from .geometria import Colocacion


K_BEZIER = 0.5522847498

Comando = tuple


def trazo_forma(
    col: Colocacion, expansion_mm: float = 0.0, radio_esquina_mm: float = 0.0
) -> list[Comando]:
    """Devuelve el trazo de la forma, en sentido horario desde arriba-izquierda."""
    e = float(expansion_mm)
    x0 = float(col.x_mm) - e
    y0 = float(col.y_mm) - e
    x1 = float(col.x_mm) + float(col.ancho_mm) + e
    y1 = float(col.y_mm) + float(col.alto_mm) + e
    ancho = x1 - x0
    alto = y1 - y0

    if col.forma == "circulo":
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        rx = ancho / 2.0
        ry = alto / 2.0
        kx = rx * K_BEZIER
        ky = ry * K_BEZIER
        return [
            ("M", cx, y0),
            ("C", cx + kx, y0, x1, cy - ky, x1, cy),
            ("C", x1, cy + ky, cx + kx, y1, cx, y1),
            ("C", cx - kx, y1, x0, cy + ky, x0, cy),
            ("C", x0, cy - ky, cx - kx, y0, cx, y0),
            ("Z",),
        ]

    # Solo el rectángulo usa el radio; con radio 0 sus esquinas son rectas, también al expandir.
    if col.forma == "rectangulo" and radio_esquina_mm > 0:
        r = max(0.0, min(float(radio_esquina_mm) + e, min(ancho, alto) / 2.0))
        k = r * K_BEZIER
        return [
            ("M", x0 + r, y0),
            ("L", x1 - r, y0),
            ("C", x1 - r + k, y0, x1, y0 + r - k, x1, y0 + r),
            ("L", x1, y1 - r),
            ("C", x1, y1 - r + k, x1 - r + k, y1, x1 - r, y1),
            ("L", x0 + r, y1),
            ("C", x0 + r - k, y1, x0, y1 - r + k, x0, y1 - r),
            ("L", x0, y0 + r),
            ("C", x0, y0 + r - k, x0 + r - k, y0, x0 + r, y0),
            ("Z",),
        ]

    return [
        ("M", x0, y0),
        ("L", x1, y0),
        ("L", x1, y1),
        ("L", x0, y1),
        ("L", x0, y0),
        ("Z",),
    ]


def silueta_de(col, ajuste, info) -> Silueta:
    """Silueta de una colocación (o de un sticker) en forma de silueta."""
    if info is None:
        raise ValueError(f"Falta el diseño {col.id_diseno!r}.")
    return calcular_silueta(
        info, col.ancho_mm, col.alto_mm, ajuste.ajuste_mm,
        ajuste.umbral_alfa, ajuste.rellenar_huecos, ajuste.ancla,
    )


def obtener_trazo(col: Colocacion, ajuste, info, expansion_mm: float = 0.0) -> list[Comando]:
    """Trazo de corte de la colocación, desplazado expansion_mm (negativo: hacia adentro).

    La silueta puede tener varios contornos (y huecos): cada uno es un subtrazo M…Z.
    Solo admite expansion_mm hacia afuera.
    """
    if col.forma == "silueta":
        contornos = silueta_de(col, ajuste, info).contornos
        if expansion_mm > 0:
            contornos = expandir(contornos, expansion_mm)
        x = float(col.x_mm)
        y = float(col.y_mm)
        trazo: list[Comando] = []
        for contorno in contornos:
            for anillo in (contorno.exterior, *contorno.huecos):
                trazo.append(("M", x + anillo[0][0], y + anillo[0][1]))
                trazo += [("L", x + px, y + py) for px, py in anillo[1:]]
                trazo.append(("Z",))
        return trazo
    return trazo_forma(col, expansion_mm, ajuste.radio_esquina_mm)


def usa_sangrado(ajuste) -> bool:
    """Si el campo Sangrado tiene efecto: necesita color de fondo y ajuste no negativo."""
    return bool(ajuste.color_fondo) and ajuste.sangrado_mm > 0 and ajuste.ajuste_mm >= 0


def area_de_corte(col: Colocacion, ajuste, info) -> float:
    """Superficie en mm² encerrada por la línea de corte (los huecos cuentan)."""
    if col.forma == "silueta":
        total = 0.0
        for contorno in silueta_de(col, ajuste, info).contornos:
            anillo = contorno.exterior
            total += abs(sum(
                x0 * y1 - x1 * y0
                for (x0, y0), (x1, y1) in zip(anillo, (*anillo[1:], anillo[0]))
            )) / 2.0
        return total
    ancho, alto = float(col.ancho_mm), float(col.alto_mm)
    if col.forma == "circulo":
        return pi / 4.0 * ancho * alto
    radio = max(0.0, min(float(ajuste.radio_esquina_mm), ancho / 2.0, alto / 2.0))
    return ancho * alto - (4.0 - pi) * radio * radio


def trazo_fondo(col: Colocacion, ajuste, info) -> list[Comando]:
    """Área del color de fondo: sale del corte como sangrado."""
    ajuste_corte = ajuste.ajuste_mm
    sale = -ajuste_corte if ajuste_corte < 0 else ajuste.sangrado_mm
    return obtener_trazo(col, ajuste, info, sale)


def trazo_recorte(col: Colocacion, ajuste, info) -> list[Comando]:
    """Límite de la imagen impresa."""
    if col.forma == "silueta":
        # El dibujo se imprime completo; solo se descarta el ruido que quede fuera de él.
        return trazo_forma(col, silueta_de(col, ajuste, info).sobresale)
    # Con ajuste negativo la imagen sale del corte; con positivo queda dentro.
    return trazo_forma(col, -ajuste.ajuste_mm, ajuste.radio_esquina_mm)


def firma_corte(col, ajuste, info) -> str:
    """Huella del corte de un sticker (a 0.01 mm), sin importar dónde quede en la hoja.

    Distintos ajustes de corte dan huellas distintas aunque la línea coincida.
    """
    en_origen = Colocacion(col.id_diseno, 0.0, 0.0, col.ancho_mm, col.alto_mm, col.forma)
    comandos = [
        (comando[0], *(round(v, 2) + 0.0 for v in comando[1:]))
        for comando in obtener_trazo(en_origen, ajuste, info)
    ]
    datos = (round(ajuste.ajuste_mm, 2) + 0.0, comandos)
    return hashlib.sha1(repr(datos).encode()).hexdigest()


def caja_trazo(trazo: list[Comando]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for comando in trazo:
        if comando[0] == "Z":
            continue
        xs.append(comando[-2])
        ys.append(comando[-1])
    return (min(xs), min(ys), max(xs), max(ys))
