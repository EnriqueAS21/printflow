"""Separa un diseño en silueta en una imagen por cada contorno de corte (medidas en mm)."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, sqrt

import cv2
import numpy as np
from PIL import Image

from . import imagenes
from .biblioteca import MAX_NOMBRE
from .contorno import calcular_silueta, detectar_componentes, orden_de_lectura
from .disenos import UMBRAL_ALFA as UMBRAL_CONTENIDO, InfoDiseno


MARGEN_MM = 1.0  # alrededor de cada figura recortada
MINIMO_CORTE_MM = 1.0  # medida mínima que admite una silueta
PIXELES_MASCARA_RECORTE = 16_000_000  # las máscaras de recorte no necesitan más detalle

Caja = tuple[int, int, int, int]  # x0, y0, x1, y1 en píxeles


@dataclass
class Figura:
    png: bytes
    dibujo_mm: tuple[float, float]  # lo que mide el dibujo en el diseño original
    ancho_mm: float  # tamaño final del corte, igual que en el diseño original
    alto_mm: float
    derivado: imagenes.Derivado  # vista y máscara, formadas al recortar


def nombre_figura(base: str, numero: int) -> str:
    sufijo = f" · figura {numero}"
    return base[: MAX_NOMBRE - len(sufijo)].rstrip() + sufijo


def _caja(stats: np.ndarray, etiquetas: tuple[int, ...]) -> Caja:
    filas = stats[list(etiquetas)]
    x = filas[:, cv2.CC_STAT_LEFT]
    y = filas[:, cv2.CC_STAT_TOP]
    return (
        int(x.min()),
        int(y.min()),
        int((x + filas[:, cv2.CC_STAT_WIDTH]).max()),
        int((y + filas[:, cv2.CC_STAT_HEIGHT]).max()),
    )


def _pertenece(etiquetas: np.ndarray, buscadas, total: int) -> np.ndarray:
    """Píxeles cuya etiqueta está en `buscadas`, por bloques para gastar poca memoria."""
    tabla = np.zeros(total, bool)
    tabla[list(buscadas)] = True
    salida = np.empty(etiquetas.shape, bool)
    for y in range(0, len(etiquetas), imagenes.ALTO_FRANJA):
        salida[y:y + imagenes.ALTO_FRANJA] = tabla[etiquetas[y:y + imagenes.ALTO_FRANJA]]
    return salida


def _que_conservar(
    etiquetas: np.ndarray,
    total: int,
    figuras: np.ndarray,
    grupo: tuple[int, ...],
    caja: Caja,
    margen: int,
) -> np.ndarray:
    """Máscara de un grupo y su margen, sin nada de las figuras vecinas (píxeles de trabajo)."""
    x0, y0, x1, y1 = caja
    alto_img, ancho_img = etiquetas.shape
    izquierda, arriba = x0 - margen, y0 - margen
    forma = (y1 - y0 + 2 * margen, x1 - x0 + 2 * margen)
    ix0, iy0 = max(0, izquierda), max(0, arriba)
    ix1, iy1 = min(ancho_img, x1 + margen), min(alto_img, y1 + margen)
    origen = (slice(iy0, iy1), slice(ix0, ix1))
    destino = (slice(iy0 - arriba, iy1 - arriba), slice(ix0 - izquierda, ix1 - izquierda))

    propia = np.zeros(forma, bool)
    propia[destino] = _pertenece(etiquetas[origen], grupo, total)
    ajena = np.zeros(forma, bool)
    ajena[destino] = figuras[origen]
    ajena[propia] = False

    conservar = cv2.distanceTransform((~propia).view(np.uint8), cv2.DIST_L2, 3) <= margen
    # El borde suavizado de una vecina (2 px) tampoco pasa; el de esta figura sí.
    nucleo = np.ones((5, 5), np.uint8)
    excluir = cv2.dilate(ajena.view(np.uint8), nucleo).view(bool)
    excluir[cv2.dilate(propia.view(np.uint8), nucleo).view(bool)] = False
    excluir |= ajena
    conservar[excluir] = False
    return conservar


class _Recorte:
    """Una figura que se escribe a resolución completa mientras pasan las franjas."""

    def __init__(
        self,
        conservar: np.ndarray,
        caja: Caja,
        margen: int,
        factor: tuple[float, float],
        tamano: tuple[int, int],
        icc: bytes | None,
    ):
        izquierda, arriba = caja[0] - margen, caja[1] - margen
        fx, fy = factor  # píxeles de trabajo por píxel del original
        self.x0 = round(izquierda / fx)
        self.y0 = round(arriba / fy)
        self.x1 = round((caja[2] + margen) / fx)
        self.y1 = round((caja[3] + margen) / fy)
        self.ancho_imagen, self.alto_imagen = tamano
        self.conservar = conservar

        def indices(desde, hasta, escala, origen, cuantos):
            centros = (np.arange(desde, hasta) + 0.5) * escala
            return np.clip(np.floor(centros).astype(np.int64) - origen, 0, cuantos - 1)

        self.columnas = indices(self.x0, self.x1, fx, izquierda, conservar.shape[1])
        self.filas = indices(self.y0, self.y1, fy, arriba, conservar.shape[0])
        tamano = (self.x1 - self.x0, self.y1 - self.y0)
        self.escritor = imagenes.EscritorPNG(*tamano, icc)
        self.derivados = imagenes.Derivados(tamano, mascara=True, umbral=UMBRAL_CONTENIDO)
        self.png: bytes | None = None
        self.derivado: imagenes.Derivado | None = None
        self._rellenar(max(0, -self.y0))  # lo que queda arriba de la imagen

    def _escribir(self, filas: np.ndarray) -> None:
        if len(filas):
            self.escritor.escribir(filas)
            self.derivados.agregar(filas)

    def _rellenar(self, cuantas: int) -> None:
        """Filas transparentes: el margen que cae fuera de la imagen."""
        while cuantas > 0:
            bloque = min(cuantas, imagenes.ALTO_FRANJA)
            self._escribir(np.zeros((bloque, self.escritor.ancho, 4), np.uint8))
            cuantas -= bloque

    def agregar(self, y: int, franja: np.ndarray) -> None:
        if self.png is not None:
            return
        desde = max(self.y0, y)
        hasta = min(self.y1, y + len(franja))
        if desde >= hasta:
            return
        salida = np.zeros((hasta - desde, self.x1 - self.x0, 4), np.uint8)
        ix0, ix1 = max(0, self.x0), min(self.ancho_imagen, self.x1)
        salida[:, ix0 - self.x0:ix1 - self.x0] = franja[desde - y:hasta - y, ix0:ix1]
        filas = self.filas[desde - self.y0:hasta - self.y0]
        salida[~self.conservar[filas][:, self.columnas]] = 0
        self._escribir(salida)
        if hasta >= min(self.y1, self.alto_imagen):
            self.cerrar()  # ya está completa: libera su memoria cuanto antes

    def cerrar(self) -> None:
        if self.png is None:
            self._rellenar(self.escritor.alto - self.escritor.escritas)  # abajo
            self.png = self.escritor.cerrar()
            self.derivado = self.derivados.terminar()
            self.escritor = self.derivados = self.conservar = None


def _perfil_de_color(ruta: str) -> bytes | None:
    with Image.open(ruta) as imagen:
        # Solo sirve un perfil RGB: los recortes se guardan en RGBA.
        if imagen.mode in ("RGB", "RGBA", "P"):
            return imagen.info.get("icc_profile")
    return None


def separar_figuras(
    info: InfoDiseno,
    ancho_mm: float,
    alto_mm: float,
    ajuste_mm: float,
    umbral_alfa: int,
    rellenar_huecos: bool,
    ancla: str | None = None,
) -> list[Figura]:
    """Una imagen por contorno de corte, con la misma resolución y escala del diseño."""
    with imagenes.exclusiva(info.ancho_px * info.alto_px):
        silueta = calcular_silueta(
            info, ancho_mm, alto_mm, ajuste_mm, umbral_alfa, rellenar_huecos, ancla
        )
        if len(silueta.grupos) < 2:
            raise ValueError("El diseño tiene un solo contorno: no hay figuras que separar.")

        etiquetas, stats = detectar_componentes(
            info.ruta, int(umbral_alfa), bool(rellenar_huecos), silueta.trabajo
        )
        ancho_t, alto_t = silueta.trabajo
        sx = silueta.imagen[2] / ancho_t  # mm por píxel de trabajo
        sy = silueta.imagen[3] / alto_t
        margen = max(2, ceil(MARGEN_MM / min(sx, sy)))
        total = len(stats)
        cajas = [_caja(stats, grupo) for grupo in silueta.grupos]
        orden = orden_de_lectura(cajas)

        # En imágenes grandes las máscaras se calculan tomando uno de cada k píxeles.
        k = max(1, ceil(sqrt(ancho_t * alto_t / PIXELES_MASCARA_RECORTE)))
        etiquetas = etiquetas[::k, ::k].copy()
        figuras = _pertenece(etiquetas, [e for grupo in silueta.grupos for e in grupo], total)
        margen_k = ceil(margen / k)

        icc = _perfil_de_color(info.ruta)
        factor = (ancho_t / info.ancho_px / k, alto_t / info.alto_px / k)
        recortes = []
        for n in orden:
            x0, y0, x1, y1 = cajas[n]
            caja = (x0 // k, y0 // k, ceil(x1 / k), ceil(y1 / k))
            conservar = _que_conservar(
                etiquetas, total, figuras, silueta.grupos[n], caja, margen_k
            )
            recortes.append(_Recorte(
                conservar, caja, margen_k, factor, (info.ancho_px, info.alto_px), icc
            ))
        del etiquetas, figuras
        # Una sola pasada por la imagen original para todas las figuras.
        for y, franja in imagenes.franjas(info.ruta):
            for recorte in recortes:
                recorte.agregar(y, franja)

        resultado = []
        for n, recorte in zip(orden, recortes):
            x0, y0, x1, y1 = cajas[n]
            ancho, alto = (max(MINIMO_CORTE_MM, v) for v in silueta.medidas_grupos[n])
            recorte.cerrar()
            resultado.append(Figura(
                recorte.png, ((x1 - x0) * sx, (y1 - y0) * sy), ancho, alto, recorte.derivado
            ))
        return resultado
