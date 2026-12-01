"""Quita de una copia de la plantilla el dibujo del texto «Template ID».

El texto viene convertido a curvas: un objeto negro, aparte del gris y de las marcas.
Se borran solo las instrucciones que trazan y rellenan ese objeto; todo lo demás queda
byte por byte. Si no se puede aislar así, la plantilla se imprime como está.
"""

from __future__ import annotations

import re

import fitz


_ESPACIOS = b"\x00\t\n\x0c\r "
_DELIMITADORES = b"()<>[]{}/%"
_NUMERO = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)")
_TRAZADO = {b"m", b"l", b"c", b"v", b"y", b"h", b"re"}
_RELLENO = {b"f", b"F", b"f*"}
_PINTADO = _RELLENO | {b"S", b"s", b"B", b"B*", b"b", b"b*", b"n"}
HOLGURA_PT = 0.2  # diferencia admitida al comparar cajas
SOBRANTE_PT = 9.0  # los puntos de control de una curva pueden salir un poco de la letra


class _NoSeparable(Exception):
    pass


def _fin_de_cadena(datos: bytes, i: int) -> int:
    nivel = 0
    while i < len(datos):
        c = datos[i:i + 1]
        if c == b"\\":
            i += 2
            continue
        if c == b"(":
            nivel += 1
        elif c == b")":
            nivel -= 1
            if nivel == 0:
                return i + 1
        i += 1
    raise _NoSeparable


def _elementos(datos: bytes):
    """(inicio, fin, texto, es_operador) de cada elemento del contenido de la página."""
    i = 0
    while i < len(datos):
        c = datos[i:i + 1]
        if c in _ESPACIOS:
            i += 1
            continue
        if c == b"%":
            while i < len(datos) and datos[i:i + 1] not in (b"\r", b"\n"):
                i += 1
            continue
        if c == b"(":
            fin = _fin_de_cadena(datos, i)
        elif datos[i:i + 2] in (b"<<", b">>"):
            fin = i + 2
        elif c == b"<":
            fin = datos.find(b">", i) + 1
            if not fin:
                raise _NoSeparable
        elif c in b"[]{}>)":
            fin = i + 1
        else:
            fin = i + 1
            while fin < len(datos) and datos[fin] not in _ESPACIOS + _DELIMITADORES:
                fin += 1
        texto = datos[i:fin]
        operador = (
            c not in _DELIMITADORES and not _NUMERO.fullmatch(texto)
            and texto not in (b"true", b"false", b"null")
        )
        if texto == b"BI":  # una imagen en línea trae bytes que no se pueden recorrer así
            raise _NoSeparable
        yield i, fin, texto, operador
        i = fin


def _rellenos(datos: bytes):
    """(inicio, fin, puntos) de cada figura rellena, con los puntos en coordenadas de página."""
    matriz, pila = fitz.Matrix(1, 1), []
    operandos: list[tuple[int, bytes]] = []
    inicio, puntos, recorta = None, [], False
    for desde, hasta, texto, operador in _elementos(datos):
        if not operador:
            operandos.append((desde, texto))
            continue
        try:
            valores = [float(v) for _, v in operandos] if texto in _TRAZADO | {b"cm"} else []
        except ValueError as exc:
            raise _NoSeparable from exc
        if texto in _TRAZADO:
            if inicio is None:
                inicio = operandos[0][0] if operandos else desde
            if texto == b"re" and len(valores) == 4:
                x, y, ancho, alto = valores
                valores = [x, y, x + ancho, y, x + ancho, y + alto, x, y + alto]
            puntos += [fitz.Point(*valores[j:j + 2]) * matriz for j in range(0, len(valores) - 1, 2)]
        elif texto in (b"W", b"W*"):
            recorta = True
        elif texto in _PINTADO:
            if inicio is not None and texto in _RELLENO and not recorta:
                yield inicio, hasta, puntos
            inicio, puntos, recorta = None, [], False
        elif inicio is not None:
            raise _NoSeparable  # dentro de un trazado no debe haber otras instrucciones
        elif texto == b"q":
            pila.append(fitz.Matrix(matriz))
        elif texto == b"Q":
            if pila:
                matriz = pila.pop()
        elif texto == b"cm" and len(valores) == 6:
            matriz = fitz.Matrix(*valores) * matriz
        operandos = []


def _huella(dibujo) -> tuple:
    caja = tuple(round(v, 3) for v in dibujo["rect"])
    return (caja, *(repr(dibujo.get(clave)) for clave in (
        "type", "fill", "color", "width", "items", "even_odd", "fill_opacity", "stroke_opacity",
    )))


def _contenido(pagina) -> tuple[list[int], bytes]:
    referencias = pagina.get_contents()
    documento = pagina.parent
    return referencias, b"\n".join(documento.xref_stream(x) for x in referencias)


def quitar(datos: bytes, caja: fitz.Rect) -> bytes | None:
    """El PDF sin la figura que ocupa «caja», o None si no se puede quitar solo esa."""
    documento = fitz.open(stream=datos, filetype="pdf")
    try:
        pagina = documento[0]
        antes = pagina.get_drawings()
        buscadas = [
            i for i, d in enumerate(antes)
            if all(abs(a - b) <= HOLGURA_PT for a, b in zip(d["rect"], caja))
        ]
        if len(buscadas) != 1:
            return None
        esperado = [_huella(d) for i, d in enumerate(antes) if i != buscadas[0]]
        texto = pagina.get_text()
        a_pagina = pagina.transformation_matrix
        referencias, contenido = _contenido(pagina)
        amplia = caja + (-SOBRANTE_PT, -SOBRANTE_PT, SOBRANTE_PT, SOBRANTE_PT)
        for inicio, fin, puntos in list(_rellenos(contenido)):
            if not puntos:
                continue
            vistos = [p * a_pagina for p in puntos]
            ocupa = (min(p.x for p in vistos), min(p.y for p in vistos),
                     max(p.x for p in vistos), max(p.y for p in vistos))
            cubre = (ocupa[0] <= caja.x0 + HOLGURA_PT and ocupa[1] <= caja.y0 + HOLGURA_PT
                     and ocupa[2] >= caja.x1 - HOLGURA_PT and ocupa[3] >= caja.y1 - HOLGURA_PT)
            if not cubre or not amplia.contains(fitz.Rect(ocupa)):
                continue
            documento.update_stream(referencias[0], contenido[:inicio] + contenido[fin:])
            for sobrante in referencias[1:]:
                documento.update_stream(sobrante, b" ")
            pagina = documento.reload_page(pagina)
            # Solo vale si desaparece esa figura y nada más cambia.
            if [_huella(d) for d in pagina.get_drawings()] == esperado and pagina.get_text() == texto:
                return documento.tobytes(deflate=True)
            return None
        return None
    except _NoSeparable:
        return None
    finally:
        documento.close()
