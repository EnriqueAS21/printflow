"""Silueta de corte de un PNG transparente, calculada figura por figura (medidas en mm).

La caja del sticker (ancho × alto) es el tamaño final del corte. El ajuste de corte
separa la línea de corte del dibujo (positivo hacia afuera, negativo hacia adentro) y
el dibujo se escala para que los contornos resultantes llenen exactamente esa caja.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import ceil, cos, radians, sqrt
from typing import TYPE_CHECKING

import cv2
import numpy as np
import shapely
from PIL import Image
from shapely import affinity
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from . import imagenes

if TYPE_CHECKING:
    from .disenos import InfoDiseno


UMBRAL_ALFA = 20  # un píxel es parte del dibujo si su alfa (0-255) es mayor
AREA_MINIMA_MM2 = 2.0  # figuras y huecos más chicos se consideran ruido
RESOLUCION_MM = 0.05  # tamaño de píxel con el que se traza
TOLERANCIA_MM = 0.1  # simplificación del contorno
SUAVIZADO_MM = 0.1  # suavizado mínimo para que el plotter no corte escalonado
SUAVIZADO_PX_ORIGEN = 0.6  # en baja resolución se suaviza según el píxel original
MAX_PIXELES_TRAZO = 40_000_000  # tope de memoria por figura; afecta figuras de más de ~30 cm
ANGULO_ESQUINA = radians(35)  # quiebres mayores se conservan como esquina
# Al contraer, una figura es muy delgada si pierde un saliente más largo que 5 veces el ajuste.
ALCANCE_DELGADO = 5.0
ANCHO_MINIMO_MM = 1.0  # lo que debe conservar de ancho tras contraer para poder cortarse
PRECISION_MM = 0.05  # error admitido al buscar la escala del dibujo
ITERACIONES = 8
HOLGURA_RESOLUCION = 1.25  # la escala de la máscara se estima antes de quitar el ruido
ANCLAS = ("ancho", "alto")

Punto = tuple[float, float]
Anillo = tuple[Punto, ...]


@dataclass(frozen=True)
class Contorno:
    exterior: Anillo
    huecos: tuple[Anillo, ...] = ()


@dataclass(frozen=True)
class Silueta:
    """Contornos y medidas relativos a la esquina superior izquierda de la caja de corte."""

    contornos: tuple[Contorno, ...]
    caja: tuple[float, float]  # ancho y alto finales del corte
    figuras: int
    figuras_unidas: int  # figuras que comparten contorno con otra
    contornos_unidos: int  # contornos que reúnen más de una figura
    # Etiquetas de las figuras que van juntas al separar: una tupla por contorno de corte.
    grupos: tuple[tuple[int, ...], ...]
    medidas_grupos: tuple[tuple[float, float], ...]  # ancho y alto del corte de cada grupo
    delgadas: tuple[int, ...]  # figuras (en orden de lectura, desde 1) que se cortan al ras
    imagen: tuple[float, float, float, float]  # imagen completa: x, y, ancho, alto
    dibujo: tuple[float, float]  # ancho y alto del dibujo visible
    sobresale: float  # cuánto sale el dibujo de la caja de corte
    trabajo: tuple[int, int]  # tamaño en píxeles de la máscara con la que se calculó


def _leer_alfa(ruta: str, tamano: tuple[int, int]) -> np.ndarray:
    """Transparencia reducida al tamaño de trabajo; nunca se abre la imagen completa."""
    with Image.open(imagenes.asegurar_mascara(ruta)) as mascara:
        alfa = np.array(mascara)
    if (alfa.shape[1], alfa.shape[0]) != tamano:
        alfa = cv2.resize(alfa, tamano, interpolation=cv2.INTER_AREA)
    return alfa


def _mascara_limpia(alfa: np.ndarray, umbral: int, rellenar_huecos: bool) -> np.ndarray:
    mascara = (alfa > umbral).astype(np.uint8)
    nucleo = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    mascara = cv2.morphologyEx(mascara, cv2.MORPH_OPEN, nucleo)
    if rellenar_huecos:
        # Hueco es todo el fondo que no se alcanza desde fuera de la imagen.
        con_marco = np.pad(mascara, 1)
        fondo = con_marco.copy()
        cv2.floodFill(fondo, None, (0, 0), 1)
        mascara = np.ascontiguousarray((con_marco | (fondo == 0))[1:-1, 1:-1])
    return mascara


def _caja(stats: np.ndarray, indices: np.ndarray) -> tuple[int, int, int, int]:
    x = stats[indices, cv2.CC_STAT_LEFT]
    y = stats[indices, cv2.CC_STAT_TOP]
    return (
        int(x.min()),
        int(y.min()),
        int((x + stats[indices, cv2.CC_STAT_WIDTH]).max()),
        int((y + stats[indices, cv2.CC_STAT_HEIGHT]).max()),
    )


def _sin_ruido(stats: np.ndarray, escalas) -> np.ndarray:
    """Índices de las figuras que miden al menos AREA_MINIMA_MM2.

    escalas(caja) devuelve los mm por píxel que resultan si el dibujo ocupa esa caja.
    """
    todas = np.arange(1, len(stats))
    validas = todas
    # La escala depende de las figuras que quedan, así que se recalcula una vez.
    for _ in range(2):
        if not validas.size:
            break
        sx, sy = escalas(_caja(stats, validas))
        validas = todas[stats[todas, cv2.CC_STAT_AREA] * sx * sy >= AREA_MINIMA_MM2]
    if not validas.size:
        raise ValueError("El diseño no tiene contenido visible.")
    return validas


def orden_de_lectura(cajas: list[tuple[int, int, int, int]]) -> list[int]:
    """Índices de cajas (x0, y0, x1, y1) por filas, de arriba abajo e izquierda a derecha.

    Una caja entra en la fila si se traslapa en altura con la primera de esa fila
    en más de la mitad de la más baja de las dos.
    """
    filas: list[list[int]] = []
    for n in sorted(range(len(cajas)), key=lambda i: cajas[i][1] + cajas[i][3]):
        _, y0, _, y1 = cajas[n]
        if filas:
            _, f0, _, f1 = cajas[filas[-1][0]]
            if min(y1, f1) - max(y0, f0) > min(y1 - y0, f1 - f0) / 2:
                filas[-1].append(n)
                continue
        filas.append([n])
    return [n for fila in filas for n in sorted(fila, key=lambda i: cajas[i][0])]


def tamano_de_trabajo(
    imagen: tuple[int, int],
    contenido: tuple[int, int, int, int],
    ancho_mm: float,
    alto_mm: float,
    ajuste_mm: float,
    ancla: str | None,
) -> tuple[int, int]:
    """Resolución con la que se detectan las figuras para un tamaño de impresión.

    Basta un píxel de RESOLUCION_MM; nunca se supera la resolución del original ni la
    de la máscara guardada (que limita la memoria).
    """
    x0, y0, x1, y1 = contenido
    escalas = []  # mm que ocupará cada píxel del original
    if ancla != "alto":
        escalas.append((ancho_mm - 2 * ajuste_mm) / (x1 - x0))
    if ancla != "ancho":
        escalas.append((alto_mm - 2 * ajuste_mm) / (y1 - y0))
    factor = min(1.0, max(escalas) * HOLGURA_RESOLUCION / RESOLUCION_MM)
    maximo = imagenes.ajustado(imagen, imagenes.lado_de_trabajo())
    return tuple(
        min(limite, max(1, round(lado * factor))) for lado, limite in zip(imagen, maximo)
    )


def detectar_componentes(
    ruta: str, umbral: int, rellenar_huecos: bool, tamano: tuple[int, int]
) -> tuple[np.ndarray, np.ndarray]:
    """Mapa de etiquetas y estadísticas de cada figura (la etiqueta 0 es el fondo)."""
    mascara = _mascara_limpia(_leer_alfa(ruta, tamano), umbral, rellenar_huecos)
    _, etiquetas, stats, _ = cv2.connectedComponentsWithStats(mascara, connectivity=8)
    return etiquetas, stats


def _partes(geometria) -> list[Polygon]:
    if isinstance(geometria, Polygon):
        return [] if geometria.is_empty else [geometria]
    return [p for g in getattr(geometria, "geoms", ()) for p in _partes(g)]


def _suavizar_anillo(puntos: np.ndarray, pasadas: int = 2) -> np.ndarray:
    """Redondea los quiebres suaves (corte de esquinas de Chaikin) de un anillo abierto."""
    for _ in range(pasadas):
        previo = np.roll(puntos, 1, axis=0) - puntos
        siguiente = np.roll(puntos, -1, axis=0) - puntos
        largo_previo = np.maximum(np.hypot(*previo.T), 1e-12)
        largo_siguiente = np.maximum(np.hypot(*siguiente.T), 1e-12)
        coseno = -(previo * siguiente).sum(axis=1) / (largo_previo * largo_siguiente)
        corte = np.minimum(largo_previo, largo_siguiente) / 4.0
        antes = puntos + previo * (corte / largo_previo)[:, None]
        despues = puntos + siguiente * (corte / largo_siguiente)[:, None]
        nuevos = []
        for n, suave in enumerate(coseno > cos(ANGULO_ESQUINA)):
            nuevos.extend((antes[n], despues[n]) if suave else (puntos[n],))
        puntos = np.array(nuevos)
    return puntos


def _suavizar(poligono: Polygon) -> Polygon:
    exterior, *huecos = (
        _suavizar_anillo(np.array(anillo.coords)[:-1])
        for anillo in (poligono.exterior, *poligono.interiors)
    )
    suave = Polygon(exterior, huecos)
    return suave if suave.is_valid else poligono


def _trazar_figura(
    etiquetas: np.ndarray,
    stats: np.ndarray,
    indice: int,
    sx: float,
    sy: float,
    rellenar_huecos: bool,
) -> tuple[list[Polygon], float]:
    """Polígonos de una figura, en mm desde la esquina de la imagen, y el paso usado."""
    x, y, ancho, alto = (int(v) for v in stats[indice, :4])
    sigma_mm = max(SUAVIZADO_MM, SUAVIZADO_PX_ORIGEN * max(sx, sy))
    margen = ceil(3 * sigma_mm / min(sx, sy)) + 2
    figura = (etiquetas[y:y + alto, x:x + ancho] == indice).astype(np.uint8) * 255
    recorte = np.pad(figura, margen)
    alto_r, ancho_r = recorte.shape

    # Se escala solo la máscara; la imagen que se imprime no se toca.
    pixeles = (ancho_r * sx / RESOLUCION_MM) * (alto_r * sy / RESOLUCION_MM)
    paso = RESOLUCION_MM * max(1.0, sqrt(pixeles / MAX_PIXELES_TRAZO))
    nuevo_ancho = max(1, round(ancho_r * sx / paso))
    nuevo_alto = max(1, round(alto_r * sy / paso))
    interpolacion = cv2.INTER_LINEAR if nuevo_ancho > ancho_r else cv2.INTER_AREA
    grande = cv2.resize(recorte, (nuevo_ancho, nuevo_alto), interpolation=interpolacion)
    suave = cv2.GaussianBlur(grande, (0, 0), sigma_mm / paso)

    modo = cv2.RETR_EXTERNAL if rellenar_huecos else cv2.RETR_CCOMP
    # Un trazo muy delgado puede borrarse al suavizar; entonces se usa sin suavizar.
    for campo in (suave, grande):
        contornos, jerarquia = cv2.findContours(
            (campo > 127).astype(np.uint8), modo, cv2.CHAIN_APPROX_NONE
        )
        if contornos:
            break

    ex = ancho_r / nuevo_ancho
    ey = alto_r / nuevo_alto

    def a_mm(contorno: np.ndarray) -> np.ndarray:
        puntos = contorno[:, 0, :].astype(np.float64)
        puntos[:, 0] = (x - margen + (puntos[:, 0] + 0.5) * ex) * sx
        puntos[:, 1] = (y - margen + (puntos[:, 1] + 0.5) * ey) * sy
        return puntos

    mm2_por_px = ex * sx * ey * sy
    huecos: dict[int, list[np.ndarray]] = {}
    for n, contorno in enumerate(contornos):
        padre = int(jerarquia[0][n][3])
        if padre >= 0 and len(contorno) >= 3:
            if cv2.contourArea(contorno) * mm2_por_px >= AREA_MINIMA_MM2:
                huecos.setdefault(padre, []).append(a_mm(contorno))
    poligonos = [
        Polygon(a_mm(contorno), huecos.get(n, []))
        for n, contorno in enumerate(contornos)
        if jerarquia[0][n][3] < 0 and len(contorno) >= 3
    ]
    return poligonos, paso


def _contraer(figura, ajuste: float) -> list[Polygon]:
    """Partes de una figura contraída (ajuste negativo), sin migajas."""
    contraida = figura.buffer(ajuste, join_style="round", quad_segs=16)
    return [p for p in _partes(contraida) if p.area >= AREA_MINIMA_MM2]


def _es_delgada(figura, ajuste: float) -> bool:
    """Si al contraer la figura desaparece, se parte o pierde un saliente largo."""
    trozos = _contraer(figura, ajuste)
    if not trozos or len(trozos) > len(_partes(figura)):
        return True
    nucleo = unary_union(trozos)
    perdido = figura.difference(nucleo.buffer(-ajuste + TOLERANCIA_MM, quad_segs=16))
    puntos = shapely.get_coordinates(perdido)
    if not len(puntos):
        return False
    alcance = shapely.distance(shapely.points(puntos), nucleo).max()
    return bool(alcance > ALCANCE_DELGADO * -ajuste)


def _contorno(poligono: Polygon, x0=0.0, y0=0.0, fx=1.0, fy=1.0) -> Contorno:
    def anillo(linea) -> Anillo:
        return tuple(
            (float((x - x0) * fx), float((y - y0) * fy)) for x, y in linea.coords[:-1]
        )

    poligono = orient(poligono, 1.0)  # exterior horario en pantalla, huecos al revés
    return Contorno(
        anillo(poligono.exterior), tuple(anillo(i) for i in poligono.interiors)
    )


def expandir(contornos: tuple[Contorno, ...], distancia_mm: float) -> list[Contorno]:
    """Contornos desplazados hacia afuera, para el sangrado del color de fondo."""
    forma = unary_union([
        Polygon(c.exterior, c.huecos).buffer(distancia_mm, join_style="round", quad_segs=16)
        for c in contornos
    ])
    return [_contorno(p) for p in _partes(forma)]


def _agrupar(figuras_por_contorno: list[set[int]]) -> tuple[tuple[int, ...], ...]:
    """Une los contornos que comparten figura (una figura delgada puede partirse en dos)."""
    grupos: list[set[int]] = []
    for figuras in figuras_por_contorno:
        nuevo = set(figuras)
        for grupo in [g for g in grupos if g & nuevo]:
            nuevo |= grupo
            grupos.remove(grupo)
        grupos.append(nuevo)
    return tuple(tuple(sorted(g)) for g in grupos)


# Una hoja separada deja decenas de siluetas en un mismo trabajo.
@lru_cache(maxsize=512)
def _silueta_cache(
    id_diseno: str,
    ruta: str,
    w: float,
    h: float,
    ajuste: float,
    umbral: int,
    rellenar_huecos: bool,
    ancla: str | None,
    trabajo: tuple[int, int],
) -> Silueta:
    etiquetas, stats = detectar_componentes(ruta, umbral, rellenar_huecos, trabajo)
    alto_img, ancho_img = etiquetas.shape

    def escalas(caja) -> tuple[float, float]:
        """Escala nominal: el dibujo mide la caja menos el ajuste por cada lado."""
        x0, y0, x1, y1 = caja
        sx = (w - 2 * ajuste) / (x1 - x0)
        sy = (h - 2 * ajuste) / (y1 - y0)
        if ancla == "ancho":
            return sx, sx
        if ancla == "alto":
            return sy, sy
        return sx, sy

    validas = _sin_ruido(stats, escalas)
    rx0, ry0, rx1, ry1 = _caja(stats, validas)
    sx0, sy0 = escalas((rx0, ry0, rx1, ry1))

    bases = []  # contorno de cada figura sin ajuste, a la escala nominal
    indices = []
    for indice in validas:
        poligonos, paso = _trazar_figura(
            etiquetas, stats, int(indice), sx0, sy0, rellenar_huecos
        )
        base = unary_union([shapely.make_valid(p) for p in poligonos])
        # El trazo pasa por el centro de los píxeles del borde: se compensa medio píxel.
        base = base.buffer(paso / 2.0, join_style="round", quad_segs=16)
        base = base.simplify(PRECISION_MM / 2.0, preserve_topology=True)
        if not base.is_empty:
            bases.append(base)
            indices.append(int(indice))
    # Se decide una sola vez, a la escala nominal, para que la búsqueda de escala converja.
    # La segunda prueba descarta figuras que sobrevivirían como una tira imposible de cortar.
    delgadas = [
        ajuste < 0 and (
            _es_delgada(base, ajuste) or _es_delgada(base, ajuste - ANCHO_MINIMO_MM / 2)
        )
        for base in bases
    ]

    def contornear(sx: float, sy: float):
        figuras = []
        for base, delgada in zip(bases, delgadas):
            figura = affinity.scale(base, sx / sx0, sy / sy0, origin=(0, 0))
            if ajuste > 0:
                figura = figura.buffer(ajuste, join_style="round", quad_segs=16)
            elif ajuste < 0 and not delgada:
                trozos = _contraer(figura, ajuste)
                figura = unary_union(trozos) if trozos else figura
            figuras.append(figura)
        union = unary_union(figuras)
        if rellenar_huecos:
            # También se rellenan los espacios que quedan encerrados entre figuras unidas.
            union = unary_union([Polygon(p.exterior) for p in _partes(union)])
        return figuras, union

    # Se corrige la escala hasta que el corte mida la caja; hacia adentro las puntas
    # retroceden más que el ajuste, así que la escala nominal no basta.
    sx, sy = sx0, sy0
    for intento in range(ITERACIONES):
        figuras, union = contornear(sx, sy)
        x0, y0, x1, y1 = union.bounds
        falta_x = w - (x1 - x0) if ancla != "alto" else 0.0
        falta_y = h - (y1 - y0) if ancla != "ancho" else 0.0
        if max(abs(falta_x), abs(falta_y)) <= PRECISION_MM or intento == ITERACIONES - 1:
            break
        dx, dy = falta_x / (rx1 - rx0), falta_y / (ry1 - ry0)
        if ancla:
            dx = dy = dx + dy
        if sx + dx <= 0 or sy + dy <= 0:
            break
        sx, sy = sx + dx, sy + dy

    union = union.simplify(TOLERANCIA_MM, preserve_topology=True)
    partes = _partes(union)
    if not partes:
        raise ValueError("El diseño no tiene contenido visible.")

    # Qué figuras quedaron dentro de cada contorno.
    trozos = [(i, t) for i, figura in zip(indices, figuras) for t in _partes(figura)]
    cercanas = shapely.STRtree(partes).nearest([t.representative_point() for _, t in trozos])
    miembros: list[set[int]] = [set() for _ in partes]
    for (indice, _), n in zip(trozos, cercanas):
        miembros[n].add(indice)
    unidos = [m for m in miembros if len(m) > 1]
    partes = [_suavizar(parte) for parte in partes]

    # Ajuste final (décimas de mm) para que los contornos midan exactamente la caja.
    # Se aplica igual a la imagen para que sigan alineados.
    x0, y0, x1, y1 = shapely.total_bounds(partes)
    if ancla == "ancho":
        h = round((y1 - y0) * w / (x1 - x0), 2)
    elif ancla == "alto":
        w = round((x1 - x0) * h / (y1 - y0), 2)
    fx = w / (x1 - x0)
    fy = h / (y1 - y0)

    grupos = _agrupar([m for m in miembros if m])
    medidas = []
    for grupo in grupos:
        bx0, by0, bx1, by1 = shapely.total_bounds(
            [p for p, m in zip(partes, miembros) if m & set(grupo)]
        )
        medidas.append((float((bx1 - bx0) * fx), float((by1 - by0) * fy)))

    orden = orden_de_lectura([_caja(stats, np.array([i])) for i in indices])
    numeros = sorted(n for n, i in enumerate(orden, start=1) if delgadas[i])

    contornos = tuple(
        _contorno(parte, x0, y0, fx, fy)
        for parte in sorted(partes, key=lambda p: (p.bounds[1], p.bounds[0]))
    )
    izquierda, arriba = (rx0 * sx - x0) * fx, (ry0 * sy - y0) * fy
    derecha, abajo = (rx1 * sx - x0) * fx, (ry1 * sy - y0) * fy

    return Silueta(
        contornos=contornos,
        caja=(w, h),
        figuras=len(figuras),
        figuras_unidas=len(set().union(*unidos)),
        contornos_unidos=len(unidos),
        grupos=grupos,
        medidas_grupos=tuple(medidas),
        delgadas=tuple(numeros),
        imagen=(
            float(-x0 * fx),
            float(-y0 * fy),
            float(ancho_img * sx * fx),
            float(alto_img * sy * fy),
        ),
        dibujo=(float(derecha - izquierda), float(abajo - arriba)),
        sobresale=float(max(0.0, -izquierda, -arriba, derecha - w, abajo - h)),
        trabajo=trabajo,
    )


def calcular_silueta(
    info: InfoDiseno,
    ancho_mm: float,
    alto_mm: float,
    ajuste_mm: float,
    umbral_alfa: int = UMBRAL_ALFA,
    rellenar_huecos: bool = True,
    ancla: str | None = None,
) -> Silueta:
    """Silueta de un diseño para una caja de corte; el resultado queda en caché.

    Sin ancla, el dibujo se escala en cada eje hasta llenar ancho × alto. Con ancla
    ("ancho" o "alto") solo manda esa medida: el dibujo conserva su proporción y la
    otra medida se calcula (ver Silueta.caja).
    """
    if not info.tiene_alfa:
        raise ValueError("La silueta requiere un PNG con transparencia.")
    if ancla is not None and ancla not in ANCLAS:
        raise ValueError('ancla debe ser "ancho" o "alto".')
    w = 0.0 if ancla == "alto" else round(float(ancho_mm), 2)
    h = 0.0 if ancla == "ancho" else round(float(alto_mm), 2)
    a = round(float(ajuste_mm), 2)
    if (ancla != "alto" and w - 2 * a <= 0) or (ancla != "ancho" and h - 2 * a <= 0):
        raise ValueError("El ajuste de corte no deja espacio para el diseño.")
    trabajo = tamano_de_trabajo(
        (info.ancho_px, info.alto_px), info.contenido_px, w, h, a, ancla
    )
    with imagenes.exclusiva(trabajo[0] * trabajo[1]):
        return _silueta_cache(
            info.id, info.ruta, w, h, a, int(umbral_alfa), bool(rellenar_huecos), ancla, trabajo
        )
