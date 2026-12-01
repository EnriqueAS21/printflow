import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import fitz

from . import texto_id
from .unidades import LADO_HOJA_MM, cm

PT_MM = 25.4 / 72
HOJAS_FISICAS = {"carta": (215.9, 279.4), "tabloide": (304.8, 457.2)}
PERSONALIZADA = "personalizada"  # su medida va en la ficha de la plantilla
MARGEN_IMPRESORA_MM = 5.0
ROTULO_PT = 7
ROTULO_GRIS = 0.45
SEPARACION_ROTULO_MM = 10.0  # lejos de las marcas que lee el sensor del plotter
SEPARACION_MINIMA_ROTULO_MM = 3.0
LATERALES_ROTULO_MM = 60.0  # ancho que el texto deja libre a los lados
HOLGURA_MARCA_MM = 2.0  # diferencia admitida al comprobar dónde está cada trazo
AVISO_TEXTO_ID = "No se pudo quitar el texto del Template ID de esta plantilla."


def _slug(nombre):
    return re.sub(r"[^a-z0-9]+", "-", nombre.lower()).strip("-")[:40] or "plantilla"


def _detectar_area(page):
    mejor = None
    total = page.rect.width * page.rect.height
    for d in page.get_drawings():
        f = d.get("fill")
        if not f or len(f) != 3 or not all(0.70 <= c <= 0.98 for c in f):
            continue
        r = d["rect"]
        a = r.width * r.height
        if a > 0.2 * total and (mejor is None or a > mejor[0]):
            mejor = (a, r)
    if mejor is None:
        raise ValueError("No se encontró el área gris de la plantilla; captúrala manualmente.")
    r = mejor[1]
    return [round(v * PT_MM, 2) for v in (r.x0, r.y0, r.x1, r.y1)]


def _es_negro(dibujo):
    relleno = dibujo.get("fill")
    return bool(relleno) and len(relleno) == 3 and all(c <= 0.05 for c in relleno)


def _marcas_en_l(page) -> list:
    """Los rectángulos negros que forman las marcas en L."""
    marcas = []
    for dibujo in page.get_drawings():
        if not _es_negro(dibujo):
            continue
        rectangulo = dibujo["rect"]
        ancho = rectangulo.width * PT_MM
        alto = rectangulo.height * PT_MM
        lados = (ancho, alto)
        if any(18 <= lado_largo <= 22 and 0.5 <= lado_corto <= 1.5
               for lado_largo, lado_corto in (lados, lados[::-1])):
            marcas.append(rectangulo)
    return marcas


def _en_mm(rectangulos) -> list:
    return [[round(v * PT_MM, 2) for v in (r.x0, r.y0, r.x1, r.y1)] for r in rectangulos]


def _revisar_marcas(cajas: list) -> tuple[int, int]:
    """(esquinas sin su trazo, trazos que no son de esquina ni de una intermedia completa).

    Cada esquina lleva un trazo acostado y uno de pie. Las plantillas largas llevan además
    marcas intermedias: un brazo acostado y dos barras de pie, una arriba y otra abajo de
    él, repetidas a la misma altura en los dos lados.
    """
    # Las coordenadas de cada caja son (x0, y0, x1, y1); los índices 0 y 2 son los lados.
    bordes = (min(c[0] for c in cajas), min(c[1] for c in cajas),
              max(c[2] for c in cajas), max(c[3] for c in cajas))
    libres = set(range(len(cajas)))

    def cerca(a, b):
        return abs(a - b) <= HOLGURA_MARCA_MM

    def en_el_lado(lado, acostado):
        return [
            i for i in sorted(libres)
            if (cajas[i][2] - cajas[i][0] > cajas[i][3] - cajas[i][1]) == acostado
            and cerca(cajas[i][lado], bordes[lado])
        ]

    faltan = 0
    for lado in (0, 2):
        for canto in (1, 3):
            for acostado in (True, False):
                trazo = next((i for i in en_el_lado(lado, acostado)
                              if cerca(cajas[i][canto], bordes[canto])), None)
                if trazo is None:
                    faltan += 1
                else:
                    libres.remove(trazo)

    intermedias = {0: [], 2: []}  # por lado: (altura, trazos)
    usados = set()
    for lado in (0, 2):
        for brazo in en_el_lado(lado, True):
            altura = (cajas[brazo][1] + cajas[brazo][3]) / 2
            barras = [
                next((i for i in en_el_lado(lado, False)
                      if i not in usados and cerca(cajas[i][extremo], altura)), None)
                for extremo in (3, 1)  # la de arriba termina en el brazo; la otra empieza
            ]
            if None not in barras:
                usados.update(barras)
                intermedias[lado].append((altura, [brazo, *barras]))
    for altura, trazos in intermedias[0]:
        pareja = next((m for m in intermedias[2] if cerca(m[0], altura)), None)
        if pareja is not None:
            intermedias[2].remove(pareja)
            libres.difference_update(trazos, pareja[1])
    return faltan, len(libres)


def _error_de_marcas(cajas: list) -> str | None:
    """Qué se encontró cuando las marcas no sirven, o None."""
    total = len(cajas)
    halladas = "Se encontró 1 marca" if total == 1 else f"Se encontraron {total} marcas"
    if total < 8:
        return f"{halladas}; se esperaban 8 en las esquinas."
    faltan, sobran = _revisar_marcas(cajas)
    if faltan:
        verbo = "falta" if faltan == 1 else "faltan"
        return f"{halladas}, pero {verbo} {faltan} en las esquinas."
    if sobran:
        resto = ("La restante no forma una marca intermedia completa." if sobran == 1
                 else f"Las {sobran} restantes no forman marcas intermedias completas.")
        return f"{halladas}; se esperaban 8 en las esquinas. {resto}"
    return None


def _detectar_marcas(page):
    """La caja que forman las marcas de las esquinas, que es la de todas."""
    marcas = _marcas_en_l(page)
    error = _error_de_marcas(_en_mm(marcas))
    if error:
        raise ValueError(error)
    x0 = min(rect.x0 for rect in marcas)
    y0 = min(rect.y0 for rect in marcas)
    x1 = max(rect.x1 for rect in marcas)
    y1 = max(rect.y1 for rect in marcas)
    return [round(v * PT_MM, 2) for v in (x0, y0, x1, y1)]


def _detectar_id_rect(page, area):
    area_rect = fitz.Rect(*(v / PT_MM for v in area))
    for dibujo in page.get_drawings():
        if not _es_negro(dibujo) or len(dibujo.get("items", ())) <= 20:
            continue
        rectangulo = dibujo["rect"]
        if area_rect.contains(rectangulo):
            return rectangulo
    return None


def _tiene_otro_contenido(page) -> bool:
    """Algo además del gris y las marcas: texto, imágenes o dibujos negros."""
    negros = sum(1 for dibujo in page.get_drawings() if _es_negro(dibujo))
    return bool(page.get_text().strip() or page.get_images()) or negros > len(_marcas_en_l(page))


@lru_cache(maxsize=16)
def _preparar_para_imprimir(ruta: str, version: tuple) -> tuple[bytes, bool]:
    datos = Path(ruta).read_bytes()
    documento = fitz.open(stream=datos, filetype="pdf")
    try:
        pagina = documento[0]
        # Un texto real no es el objeto de curvas que se sabe quitar.
        if pagina.get_text().strip():
            return datos, True
        try:
            caja = _detectar_id_rect(pagina, _detectar_area(pagina))
        except ValueError:
            caja = None
        if caja is None:
            return datos, _tiene_otro_contenido(pagina)
    finally:
        documento.close()
    limpio = texto_id.quitar(datos, caja)
    return (datos, True) if limpio is None else (limpio, False)


def para_imprimir(ruta_plantilla) -> tuple[bytes, bool]:
    """(PDF de la plantilla sin el texto del Template ID, si no se pudo quitar).

    El archivo guardado no se modifica. Cuando no se puede quitar, va tal como está.
    """
    ruta = Path(ruta_plantilla)
    estado = ruta.stat()
    return _preparar_para_imprimir(str(ruta), (estado.st_mtime_ns, estado.st_size))


def medida_hoja(meta: dict) -> tuple[float, float]:
    """Ancho y alto en mm de la hoja física donde se imprime la plantilla."""
    if meta["hoja_fisica"] == PERSONALIZADA:
        return float(meta["hoja_ancho_mm"]), float(meta["hoja_alto_mm"])
    return HOJAS_FISICAS[meta["hoja_fisica"]]


def _lado_personalizado(valor, nombre: str) -> float:
    try:
        lado = float(valor)
    except (TypeError, ValueError):
        lado = None
    if isinstance(valor, bool) or lado is None or not LADO_HOJA_MM[0] <= lado <= LADO_HOJA_MM[1]:
        raise ValueError(
            f"El {nombre} de la hoja debe estar entre {cm(LADO_HOJA_MM[0])} "
            f"y {cm(LADO_HOJA_MM[1])} cm."
        )
    return round(lado, 2)


def posicion_en_hoja(meta, margen_impresora=MARGEN_IMPRESORA_MM, libre_inferior=40.0):
    try:
        ancho_fisico, alto_fisico = medida_hoja(meta)
        mx0, my0, mx1, my1 = meta["marcas_bbox"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Los datos de posicionamiento de la plantilla no son válidos.") from exc

    dx = (ancho_fisico - (mx0 + mx1)) / 2
    dy = margen_impresora - my0
    faltante_izquierdo = max(0.0, margen_impresora - (dx + mx0))
    faltante_derecho = max(0.0, margen_impresora - (ancho_fisico - (dx + mx1)))
    if faltante_izquierdo > 0 or faltante_derecho > 0:
        raise ValueError(
            "Las marcas exceden el ancho imprimible; faltan "
            f"{cm(faltante_izquierdo)} cm a la izquierda y "
            f"{cm(faltante_derecho)} cm a la derecha."
        )

    libre_abajo = alto_fisico - (dy + my1)
    if libre_abajo < libre_inferior:
        maximo = alto_fisico - margen_impresora - libre_inferior
        exceso = (my1 - my0) - maximo
        raise ValueError(
            f"La plantilla mide {cm(my1 - my0, 1)} cm de marca a marca; para dejar "
            f"{cm(libre_inferior)} cm abajo debe medir máximo {cm(maximo, 1)} cm. "
            f"Reduce el alto de página en el programa del plotter al menos {cm(exceso)} cm."
        )
    return round(dx, 2), round(dy, 2), []


def _calcular_posicion(plantilla):
    """Actualiza dx, dy, libre_abajo, valida y error según las reglas vigentes."""
    marcas_bbox = plantilla["marcas_bbox"]
    ancho_fisico, alto_fisico = medida_hoja(plantilla)
    dx = (ancho_fisico - (marcas_bbox[0] + marcas_bbox[2])) / 2
    dy = 5.0 - marcas_bbox[1]
    try:
        posicion_en_hoja(plantilla)
        valida, error = True, None
    except ValueError as exc:
        valida, error = False, str(exc)
    plantilla.update({
        "dx": round(dx, 2),
        "dy": round(dy, 2),
        "libre_abajo": round(alto_fisico - (dy + marcas_bbox[3]), 2),
        "valida": valida,
        "error": error,
    })
    return plantilla


def _validar_slug(slug):
    if not isinstance(slug, str) or re.fullmatch(r"[a-z0-9-]+", slug) is None:
        raise ValueError("El identificador de plantilla no es válido.")


def _ruta_json(carpeta, slug):
    _validar_slug(slug)
    return Path(carpeta) / f"{slug}.json"


def validar_template_id(valor) -> str | None:
    """El número del Template ID que se escribe en el rótulo, o None si se deja vacío."""
    if valor is None:
        return None
    limpio = valor.strip() if isinstance(valor, str) else None
    if limpio == "":
        return None
    if limpio is None or not re.fullmatch(r"[0-9]{1,10}", limpio):
        raise ValueError("El Template ID debe ser un número de hasta 10 cifras.")
    return limpio


def guardar_plantilla(
    carpeta: Path, datos: bytes, nombre: str, hoja_fisica="carta", template_id=None,
    hoja_ancho_mm=None, hoja_alto_mm=None,
) -> dict:
    """Valida un PDF de una página, detecta el área y guarda plantilla y metadatos."""
    template_id = validar_template_id(template_id)
    medidas = {}
    if hoja_fisica == PERSONALIZADA:
        medidas = {
            "hoja_ancho_mm": _lado_personalizado(hoja_ancho_mm, "ancho"),
            "hoja_alto_mm": _lado_personalizado(hoja_alto_mm, "alto"),
        }
    if not isinstance(datos, bytes) or datos[:4] != b"%PDF":
        raise ValueError("El archivo proporcionado no es un PDF válido.")
    if len(datos) > 5 * 1024 * 1024:
        raise ValueError("El PDF no puede superar 5 MB.")

    try:
        documento = fitz.open(stream=datos, filetype="pdf")
    except Exception as exc:
        raise ValueError("No se pudo abrir el archivo PDF.") from exc
    try:
        if len(documento) != 1:
            raise ValueError("La plantilla PDF debe contener exactamente una página.")
        pagina = documento[0]
        ancho_mm = round(pagina.rect.width * PT_MM, 2)
        alto_mm = round(pagina.rect.height * PT_MM, 2)
        area = _detectar_area(pagina)
        gris = list(area)
        marcas_bbox = _detectar_marcas(pagina)
        marcas = _en_mm(_marcas_en_l(pagina))
        id_rect = _detectar_id_rect(pagina, area)
        if id_rect is not None:
            area[1] = round(id_rect.y1 * PT_MM + 2, 2)
    finally:
        documento.close()

    if hoja_fisica not in (*HOJAS_FISICAS, PERSONALIZADA):
        raise ValueError('hoja_fisica debe ser "carta", "tabloide" o "personalizada".')
    slug = _slug(nombre)
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / f"{slug}.pdf").write_bytes(datos)
    plantilla = {
        "nombre": nombre,
        "ancho_mm": ancho_mm,
        "alto_mm": alto_mm,
        "area": area,
        "gris": gris,
        "marcas_bbox": marcas_bbox,
        "marcas": marcas,
        "id_rect": [round(v * PT_MM, 2) for v in (id_rect.x0, id_rect.y0, id_rect.x1, id_rect.y1)]
        if id_rect is not None else None,
        "hoja_fisica": hoja_fisica,
        **medidas,
        "template_id": template_id,
        "fecha": datetime.now().isoformat(),
    }
    _calcular_posicion(plantilla)
    (_ruta_json(carpeta, slug)).write_text(
        json.dumps(plantilla, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"slug": slug, **plantilla}


def _completar_gris(carpeta, slug, datos):
    """Completa el área gris y las marcas (si faltan) y la posición en hoja; guarda si cambió."""
    original = dict(datos)
    if not datos.get("gris") or not datos.get("marcas"):
        try:
            documento = fitz.open(Path(carpeta) / f"{slug}.pdf")
        except Exception:
            documento = None
        if documento is not None:
            try:
                if not datos.get("gris"):
                    datos["gris"] = _detectar_area(documento[0])
            except ValueError:
                pass
            try:
                if not datos.get("marcas"):
                    marcas = _en_mm(_marcas_en_l(documento[0]))
                    if marcas:
                        datos["marcas"] = marcas
            finally:
                documento.close()
    try:
        _calcular_posicion(datos)
    except (KeyError, TypeError, ValueError, IndexError):
        pass
    if datos != original:
        _ruta_json(carpeta, slug).write_text(
            json.dumps({k: v for k, v in datos.items() if k != "slug"}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return datos


def listar_plantillas(carpeta) -> list[dict]:
    carpeta = Path(carpeta)
    if not carpeta.exists():
        return []
    plantillas = []
    for ruta in sorted(carpeta.glob("*.json")):
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(datos, dict):
            plantillas.append({"slug": ruta.stem, **_completar_gris(carpeta, ruta.stem, datos)})
    return plantillas


def obtener_plantilla(carpeta, slug) -> dict:
    """Busca una plantilla por slug; lanza LookupError si no existe."""
    ruta = _ruta_json(carpeta, slug)
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LookupError(f"No existe la plantilla {slug!r}.") from exc
    if not isinstance(datos, dict):
        raise LookupError(f"No existe la plantilla {slug!r}.")
    return {"slug": slug, **_completar_gris(carpeta, slug, datos)}


def actualizar_area(carpeta, slug, area) -> dict:
    plantilla = obtener_plantilla(carpeta, slug)
    if not isinstance(area, (list, tuple)) or len(area) != 4:
        raise ValueError("El área debe tener cuatro coordenadas: x0, y0, x1, y1.")
    try:
        x0, y0, x1, y1 = (float(valor) for valor in area)
    except (TypeError, ValueError) as exc:
        raise ValueError("Las coordenadas del área deben ser numéricas.") from exc
    if not (x0 < x1 and y0 < y1):
        raise ValueError("El área debe tener ancho y alto mayores que cero.")
    if x0 < 0 or y0 < 0 or x1 > plantilla["ancho_mm"] or y1 > plantilla["alto_mm"]:
        raise ValueError("El área debe estar dentro de los límites de la hoja.")

    plantilla["area"] = [round(valor, 2) for valor in (x0, y0, x1, y1)]
    _ruta_json(carpeta, slug).write_text(
        json.dumps({k: v for k, v in plantilla.items() if k != "slug"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return plantilla


def actualizar_template_id(carpeta, slug, valor) -> dict:
    plantilla = obtener_plantilla(carpeta, slug)
    plantilla["template_id"] = validar_template_id(valor)
    _ruta_json(carpeta, slug).write_text(
        json.dumps({k: v for k, v in plantilla.items() if k != "slug"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return plantilla


def borrar_plantilla(carpeta, slug) -> None:
    ruta_json = _ruta_json(carpeta, slug)
    plantilla = obtener_plantilla(carpeta, slug)
    ruta_json.unlink(missing_ok=True)
    (Path(carpeta) / f"{plantilla['slug']}.pdf").unlink(missing_ok=True)


def posicion_rotulo(meta: dict) -> float | None:
    """Línea base del rótulo (mm desde arriba de la hoja), o None si no cabe.

    Va debajo de las marcas, del área de acomodo y del área gris, sin salir de lo
    que puede imprimir la impresora.
    """
    alto_hoja = medida_hoja(meta)[1]
    ocupado = meta["dy"] + max(
        meta["marcas_bbox"][3], meta["area"][3], (meta.get("gris") or meta["area"])[3]
    )
    alto_texto = ROTULO_PT * PT_MM
    libre = alto_hoja - MARGEN_IMPRESORA_MM - ocupado - alto_texto
    if libre < SEPARACION_MINIMA_ROTULO_MM:
        return None
    return ocupado + min(SEPARACION_ROTULO_MM, libre) + 0.8 * alto_texto


def _rotular(paginas, meta: dict, nombre: str, fecha: str) -> None:
    """Nombre del trabajo, fecha, número de hoja y Template ID, en gris pequeño y centrados."""
    base = posicion_rotulo(meta)
    if base is None:
        return
    fuente = fitz.Font("helv")
    for numero, pagina in enumerate(paginas, start=1):
        resto = f" · {fecha} · hoja {numero} de {len(paginas)}"
        if meta.get("template_id"):
            resto += f" · ID {meta['template_id']}"
        maximo = pagina.rect.width - LATERALES_ROTULO_MM / PT_MM
        visible, texto = nombre, nombre + resto
        while len(visible) > 1 and fuente.text_length(texto, ROTULO_PT) > maximo:
            visible = visible[:-1]
            texto = f"{visible.rstrip()}…{resto}"
        x = (pagina.rect.width - fuente.text_length(texto, ROTULO_PT)) / 2
        escritor = fitz.TextWriter(pagina.rect, color=(ROTULO_GRIS,) * 3)
        escritor.append((x, base / PT_MM), texto, font=fuente, fontsize=ROTULO_PT)
        escritor.write_text(pagina)


def combinar_con_plantilla(
    pdf_bytes: bytes, ruta_plantilla, area_mm, ocultar_gris=True, meta=None, rotulo=None,
) -> bytes:
    """Pone el acomodo sobre la plantilla y la plantilla sobre la hoja física.

    La plantilla va sin el texto del Template ID. rotulo es (nombre del trabajo, fecha)
    y se escribe en el margen libre de abajo.
    """
    tpl = fitz.open(stream=para_imprimir(ruta_plantilla)[0], filetype="pdf")
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    combinado = fitz.open()
    out = fitz.open()
    try:
        for i in range(len(src)):
            combinado.insert_pdf(tpl, from_page=0, to_page=0)
            pag = combinado[-1]
            if ocultar_gris:
                pag.draw_rect(fitz.Rect(*[v / PT_MM for v in area_mm]), color=None, fill=(1, 1, 1), overlay=True)
            pag.show_pdf_page(pag.rect, src, i)
        plantilla_rect = tpl[0].rect
        if meta is None:
            dx = dy = 0.0
            ancho_fisico, alto_fisico = plantilla_rect.width * PT_MM, plantilla_rect.height * PT_MM
        else:
            dx, dy = meta["dx"], meta["dy"]
            ancho_fisico, alto_fisico = medida_hoja(meta)
        for i in range(len(combinado)):
            pagina_salida = out.new_page(width=ancho_fisico / PT_MM, height=alto_fisico / PT_MM)
            destino = fitz.Rect(
                dx / PT_MM,
                dy / PT_MM,
                dx / PT_MM + plantilla_rect.width,
                dy / PT_MM + plantilla_rect.height,
            )
            pagina_salida.show_pdf_page(destino, combinado, i)
        if rotulo is not None and meta is not None:
            _rotular(list(out), meta, *rotulo)
        return out.tobytes(deflate=True)
    finally:
        out.close()
        combinado.close()
        src.close()
        tpl.close()
