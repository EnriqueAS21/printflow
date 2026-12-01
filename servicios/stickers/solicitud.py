from __future__ import annotations

import math
import re

from . import biblioteca, migracion
from .disenos import InfoDiseno
from .contorno import ANCLAS, Silueta
from .exportar import Ajuste, ubicar
from .geometria import Hoja, Marcas, Sticker
from .trazos import firma_corte, silueta_de
from .unidades import LADO_HOJA_MM, cm


FORMAS = ("rectangulo", "circulo", "silueta")
MODOS = ("cubrir", "ajustar", "estirar")
TIPOS_MARCA = ("L", "cuadro")
TIPOS_TRABAJO = ("con_corte", "sin_corte")
AJUSTE_RECTANGULO_MM = -1.5  # ajuste de corte inicial: sin borde blanco
AJUSTE_SILUETA_MM = 2.0  # ajuste de corte inicial: borde blanco
AJUSTE_GRANDE_MM = -3.0  # en silueta, desde aquí hacia adentro se advierte
AVISO_AJUSTE_GRANDE = (
    "Con ajustes grandes hacia adentro se pueden perder partes delgadas; "
    "revisa la vista previa antes de cortar."
)
HOLGURA_AVISO_MM = 0.05
MINIMO_MM = 5
MINIMO_SILUETA_MM = 1  # una figura separada de una hoja puede ser diminuta
MAX_IDS = 5000
MAX_TARJETAS_EN_AVISO = 5
SIN_NOMBRE = "Trabajo sin guardar"

_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")


def _objeto(valor, campo: str) -> dict:
    if not isinstance(valor, dict):
        raise ValueError(f"{campo} debe ser un objeto.")
    return valor


def _numero(datos: dict, clave: str, campo: str, minimo: float, maximo: float,
            defecto: float | None = None) -> float:
    """Valida una medida en mm; los mensajes se muestran en cm."""
    campo = campo.replace("_mm", "")
    valor = datos.get(clave, defecto)
    if valor is None:
        raise ValueError(f"Falta {campo}.")
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ValueError(f"{campo} debe ser un número.")
    if not minimo <= valor <= maximo:
        decimales = 1 if clave in ("ancho_mm", "alto_mm") else 2
        raise ValueError(
            f"{campo} debe estar entre {cm(minimo, decimales)} y {cm(maximo, decimales)} cm."
        )
    return float(valor)


def _entero(datos: dict, clave: str, campo: str, minimo: int, maximo: int,
            defecto: int | None = None) -> int:
    valor = datos.get(clave, defecto)
    if valor is None:
        raise ValueError(f"Falta {campo}.")
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError(f"{campo} debe ser un número entero.")
    if not minimo <= valor <= maximo:
        raise ValueError(f"{campo} debe estar entre {minimo} y {maximo}.")
    return valor


def _booleano(datos: dict, clave: str, campo: str, defecto: bool) -> bool:
    valor = datos.get(clave, defecto)
    if not isinstance(valor, bool):
        raise ValueError(f"{campo} debe ser verdadero o falso.")
    return valor


def _opcion(datos: dict, clave: str, campo: str, opciones: tuple[str, ...], defecto: str) -> str:
    valor = datos.get(clave, defecto)
    if valor not in opciones:
        raise ValueError(f"{campo} debe ser uno de: {', '.join(opciones)}.")
    return valor


def _color(datos: dict, campo: str) -> str | None:
    valor = datos.get("color_fondo")
    if valor is None:
        return None
    if not isinstance(valor, str) or not _COLOR.fullmatch(valor):
        raise ValueError(f'{campo} debe tener el formato "#RRGGBB" o ser null.')
    return valor.upper()


def _hoja(datos) -> Hoja:
    datos = _objeto(datos, "hoja")
    return Hoja(
        _numero(datos, "ancho_mm", "hoja.ancho_mm", *LADO_HOJA_MM),
        _numero(datos, "alto_mm", "hoja.alto_mm", *LADO_HOJA_MM),
        _numero(datos, "margen_mm", "hoja.margen_mm", 0, 50, defecto=5.0),
    )


def _marcas(datos) -> Marcas:
    if datos is None:
        return Marcas()
    datos = _objeto(datos, "marcas")
    defecto = Marcas()
    return Marcas(
        activas=_booleano(datos, "activas", "marcas.activas", defecto.activas),
        tipo=_opcion(datos, "tipo", "marcas.tipo", TIPOS_MARCA, defecto.tipo),
        largo_mm=_numero(datos, "largo_mm", "marcas.largo_mm", 3, 50, defecto.largo_mm),
        grosor_mm=_numero(datos, "grosor_mm", "marcas.grosor_mm", 0.1, 5, defecto.grosor_mm),
        distancia_borde_mm=_numero(
            datos, "distancia_borde_mm", "marcas.distancia_borde_mm", 0, 100,
            defecto.distancia_borde_mm,
        ),
        holgura_mm=_numero(datos, "holgura_mm", "marcas.holgura_mm", 0, 50, defecto.holgura_mm),
        distancia_inferior_mm=_numero(
            datos, "distancia_inferior_mm", "marcas.distancia_inferior (distancia inferior)",
            40, 150, defecto.distancia_inferior_mm,
        ),
    )


def _ancla(datos: dict, campo: str) -> str | None:
    valor = datos.get("ancla")
    if valor is not None and valor not in ANCLAS:
        raise ValueError(f"{campo} debe ser uno de: {', '.join(ANCLAS)}, o null.")
    return valor


def _ancla_efectiva(ancla: str | None, ancho_mm: float, alto_mm: float) -> str:
    """Medida que manda con el candado cerrado: la última escrita o el lado mayor."""
    return ancla or ("alto" if alto_mm > ancho_mm else "ancho")


def _ajuste_de_corte(datos: dict, campo: str, forma) -> float:
    defecto = AJUSTE_SILUETA_MM if forma == "silueta" else AJUSTE_RECTANGULO_MM
    return _numero(datos, "ajuste_mm", campo, -5, 10, defecto)


def _minimos(datos: dict, forma, ancla: str | None) -> tuple[float, float]:
    """Mínimos de ancho y alto. En silueta con candado, la medida calculada no se limita."""
    minimo = MINIMO_SILUETA_MM if forma == "silueta" else MINIMO_MM
    if forma == "silueta" and datos.get("candado") is True and ancla:
        return (minimo, 0) if ancla == "ancho" else (0, minimo)
    return minimo, minimo


def _proporcionar(sticker: Sticker, ajuste: Ajuste, info: InfoDiseno, ancla: str | None) -> None:
    """Silueta con candado: una medida manda y la otra conserva la proporción del dibujo."""
    ajuste.ancla = _ancla_efectiva(ancla, sticker.ancho_mm, sticker.alto_mm)
    sticker.ancho_mm, sticker.alto_mm = silueta_de(sticker, ajuste, info).caja
    if max(sticker.ancho_mm, sticker.alto_mm) > 1000:
        raise ValueError(f"Con el candado cerrado la otra medida supera {cm(1000, 1)} cm.")


def parsear(
    datos: dict,
    disenos_disponibles: dict[str, InfoDiseno],
    plantilla: dict | None = None,
    permitir_sin_disenos: bool = False,
) -> tuple[Hoja, Marcas, list[Sticker], dict[str, Ajuste], float, bool, tuple[float, float, float, float] | None, bool]:
    """Valida la solicitud; cualquier error lanza ValueError indicando el campo."""
    datos = _objeto(datos, "La solicitud")
    tipo = tipo_trabajo(datos)
    slug_plantilla = plantilla_solicitada(datos)
    ocultar_gris = True  # el gris del área de acomodo nunca se imprime
    if tipo == "sin_corte":
        hoja = _hoja(datos.get("hoja"))
        marcas = Marcas(activas=False)
        area = None
    elif slug_plantilla is not None:
        if plantilla is None or plantilla.get("slug") != slug_plantilla:
            raise ValueError("No se encontró la plantilla seleccionada.")
        hoja = Hoja(plantilla["ancho_mm"], plantilla["alto_mm"], 0)
        marcas = Marcas(activas=False)
        area = tuple(float(v) for v in plantilla["area"])
    else:
        hoja = _hoja(datos.get("hoja"))
        marcas = _marcas(datos.get("marcas"))
        area = None
    separacion = _numero(datos, "separacion_mm", "separacion_mm", 0, 50, defecto=3.0)
    rellenar = _booleano(datos, "rellenar", "rellenar", False)
    incluir_marcas_corte(datos)

    lista = datos.get("disenos")
    if not isinstance(lista, list) or not (lista or permitir_sin_disenos):
        raise ValueError("disenos debe ser una lista con al menos un diseño.")

    stickers: list[Sticker] = []
    ajustes: dict[str, Ajuste] = {}
    defecto = Ajuste()
    # Una pantalla abierta antes de actualizar sigue enviando los campos anteriores.
    antigua = migracion.es_antigua(datos)
    for indice, item in enumerate(lista):
        campo = f"disenos[{indice}]"
        item = _objeto(item, campo)
        if antigua:
            item = migracion.migrar_diseno(item)
        id_diseno = item.get("id")
        if not isinstance(id_diseno, str) or id_diseno not in disenos_disponibles:
            raise ValueError(f"{campo}.id no corresponde a un diseño cargado.")
        if id_diseno in ajustes:
            raise ValueError(f"{campo}.id está repetido.")
        ancla = _ancla(item, f"{campo}.ancla")
        minimo_ancho, minimo_alto = _minimos(item, item.get("forma"), ancla)
        stickers.append(
            Sticker(
                id_diseno,
                _numero(item, "ancho_mm", f"{campo}.ancho_mm", minimo_ancho, 1000),
                _numero(item, "alto_mm", f"{campo}.alto_mm", minimo_alto, 1000),
                _entero(item, "cantidad", f"{campo}.cantidad", 1, 5000),
                _opcion(item, "forma", f"{campo}.forma", FORMAS, "rectangulo"),
            )
        )
        ajustes[id_diseno] = Ajuste(
            modo=_opcion(item, "modo", f"{campo}.modo", MODOS, defecto.modo),
            sangrado_mm=_numero(item, "sangrado_mm", f"{campo}.sangrado_mm", 0, 5,
                                defecto.sangrado_mm),
            padding_mm=_numero(item, "padding_mm", f"{campo}.padding_mm", 0, 20,
                               defecto.padding_mm),
            radio_esquina_mm=_numero(item, "radio_esquina_mm", f"{campo}.radio_esquina_mm",
                                     0, 500, defecto.radio_esquina_mm),
            color_fondo=_color(item, f"{campo}.color_fondo"),
            ajuste_mm=_ajuste_de_corte(item, f"{campo}.ajuste_mm", stickers[-1].forma),
            candado=_booleano(item, "candado", f"{campo}.candado", defecto.candado),
            umbral_alfa=_entero(item, "umbral_alfa", f"{campo}.umbral_alfa", 1, 254,
                                defecto.umbral_alfa),
            rellenar_huecos=_booleano(item, "rellenar_huecos", f"{campo}.rellenar_huecos",
                                      defecto.rellenar_huecos),
        )
        info = disenos_disponibles[id_diseno]
        silueta = stickers[-1].forma == "silueta"
        if silueta and not info.tiene_alfa:
            raise ValueError(f"{campo}.forma: La silueta requiere un PNG con transparencia.")
        try:
            if silueta and ajustes[id_diseno].candado:
                _proporcionar(stickers[-1], ajustes[id_diseno], info, ancla)
            stickers[-1].firma_corte = firma_corte(stickers[-1], ajustes[id_diseno], info)
        except ValueError as exc:
            raise ValueError(f"{info.nombre}: {exc}") from None

    return hoja, marcas, stickers, ajustes, separacion, rellenar, area, ocultar_gris


def parsear_ajustes(datos) -> dict:
    """Todos los ajustes de una tarjeta que puede guardar un preset."""
    datos = _objeto(datos, "ajustes")
    return {
        "forma": _opcion(datos, "forma", "forma", FORMAS, "rectangulo"),
        "modo": _opcion(datos, "modo", "modo", MODOS, "cubrir"),
        "ajuste_mm": _numero(datos, "ajuste_mm", "ajuste de corte", -5, 10),
        "sangrado_mm": _numero(datos, "sangrado_mm", "sangrado", 0, 5),
        "padding_mm": _numero(datos, "padding_mm", "espacio interior", 0, 20),
        "radio_esquina_mm": _numero(datos, "radio_esquina_mm", "radio de esquina", 0, 500),
        "color_fondo": _color(datos, "color de fondo"),
        "umbral_alfa": _entero(datos, "umbral_alfa", "umbral de silueta", 1, 254),
        "rellenar_huecos": _booleano(datos, "rellenar_huecos", "rellenar huecos", True),
    }


def parsear_separacion(datos) -> dict:
    """Medidas y ajustes de silueta con los que se separa un diseño."""
    datos = _objeto(datos, "La solicitud")
    defecto = Ajuste()
    candado = _booleano(datos, "candado", "candado", defecto.candado)
    ancla = _ancla(datos, "ancla")
    minimo_ancho, minimo_alto = _minimos(datos, "silueta", ancla)
    ancho = _numero(datos, "ancho_mm", "ancho_mm", minimo_ancho, 1000)
    alto = _numero(datos, "alto_mm", "alto_mm", minimo_alto, 1000)
    return {
        "ancho_mm": ancho,
        "alto_mm": alto,
        "ajuste_mm": _ajuste_de_corte(datos, "ajuste_mm", "silueta"),
        "umbral_alfa": _entero(datos, "umbral_alfa", "umbral_alfa", 1, 254, defecto.umbral_alfa),
        "rellenar_huecos": _booleano(
            datos, "rellenar_huecos", "rellenar_huecos", defecto.rellenar_huecos
        ),
        "ancla": _ancla_efectiva(ancla, ancho, alto) if candado else None,
    }


def parsear_ids(datos) -> list[str]:
    ids = _objeto(datos, "La solicitud").get("ids")
    if not isinstance(ids, list) or len(ids) > MAX_IDS or not all(isinstance(i, str) for i in ids):
        raise ValueError("ids debe ser una lista de identificadores.")
    return ids


def separar_faltantes(datos: dict, disponibles) -> tuple[dict, list[dict]]:
    """Quita de la solicitud las imágenes que ya no existen (temporales o de la biblioteca).

    Devuelve la solicitud sin ellas y, de cada una, su tarjeta (desde 1) y su nombre.
    """
    lista = datos.get("disenos")
    if not isinstance(lista, list):
        return datos, []
    presentes, faltantes = [], []
    for tarjeta, item in enumerate(lista, start=1):
        if (
            isinstance(item, dict) and biblioteca.es_id(item.get("id"))
            and item["id"] not in disponibles
        ):
            nombre = str(item.get("nombre") or "sin nombre")[:biblioteca.MAX_NOMBRE]
            faltantes.append({"id": item["id"], "tarjeta": tarjeta, "nombre": nombre})
        else:
            presentes.append(item)
    if not faltantes:
        return datos, []
    return {**datos, "disenos": presentes}, faltantes


def mensaje_bloqueo(faltantes: list[dict]) -> str | None:
    """Por qué no se puede imprimir ni exportar, diciendo qué tarjetas faltan."""
    if not faltantes:
        return None
    if len(faltantes) == 1:
        falta = faltantes[0]
        return (
            "No se puede imprimir ni exportar: falta la imagen de la tarjeta "
            f"{falta['tarjeta']}, «{falta['nombre']}». Reemplázala o quítala."
        )
    tarjetas = [f"{f['tarjeta']} «{f['nombre']}»" for f in faltantes]
    if len(tarjetas) > MAX_TARJETAS_EN_AVISO:
        resto = len(tarjetas) - MAX_TARJETAS_EN_AVISO
        lista = f"{', '.join(tarjetas[:MAX_TARJETAS_EN_AVISO])} y {resto} más"
    else:
        lista = f"{', '.join(tarjetas[:-1])} y {tarjetas[-1]}"
    return (
        "No se puede imprimir ni exportar: faltan las imágenes de las tarjetas "
        f"{lista}. Reemplázalas o quítalas."
    )


def nombre_trabajo(datos: dict) -> str:
    """Nombre que se imprime al pie de las hojas con plantilla."""
    nombre = datos.get("nombre_trabajo")
    if not isinstance(nombre, str):
        return SIN_NOMBRE
    limpio = "".join(c for c in " ".join(nombre.split()) if c.isprintable())
    return limpio[:biblioteca.MAX_NOMBRE] or SIN_NOMBRE


def tipo_trabajo(datos: dict) -> str:
    """"con_corte" (marcas o plantilla) o "sin_corte" (solo impresión)."""
    return _opcion(datos, "tipo", "tipo", TIPOS_TRABAJO, "con_corte")


def plantilla_solicitada(datos: dict) -> str | None:
    """Slug de plantilla, o None si no hay o el trabajo es sin corte."""
    if tipo_trabajo(datos) == "sin_corte":
        return None
    slug = datos.get("plantilla")
    if slug is not None and not isinstance(slug, str):
        raise ValueError("plantilla debe ser un identificador o null.")
    return slug


def resolver_disenos(datos: dict, *raices) -> dict[str, InfoDiseno]:
    """Busca cada diseño de la solicitud en las carpetas dadas (biblioteca, temporales)."""
    lista = _objeto(datos, "La solicitud").get("disenos")
    if not isinstance(lista, list):
        return {}
    disenos: dict[str, InfoDiseno] = {}
    for item in lista:
        id_diseno = item.get("id") if isinstance(item, dict) else None
        if isinstance(id_diseno, str) and id_diseno not in disenos:
            for raiz in raices:
                try:
                    disenos[id_diseno] = biblioteca.obtener(raiz, id_diseno)
                    break
                except LookupError:
                    continue  # si no está en ninguna, parsear informa el id
    return disenos


def incluir_marcas_corte(datos: dict) -> bool:
    return _booleano(datos, "incluir_marcas_corte", "incluir_marcas_corte", True)


def _aviso_figuras_unidas(silueta: Silueta) -> str | None:
    if not silueta.figuras_unidas:
        return None
    plural = "contorno" if silueta.contornos_unidos == 1 else "contornos"
    return (
        f"{silueta.figuras_unidas} figuras se unieron en {silueta.contornos_unidos} "
        f"{plural}. Reduce el ajuste de corte o aumenta el tamaño para separarlas."
    )


def _aviso_delgadas(silueta: Silueta, ajuste_mm: float) -> str | None:
    numeros = silueta.delgadas
    if not numeros:
        return None
    valor = f"−{cm(-ajuste_mm)} cm"
    if len(numeros) == 1:
        quien = "La figura" if silueta.figuras == 1 else f"La figura {numeros[0]}"
        return f"{quien} tiene partes muy delgadas para {valor}; se corta al ras."
    if len(numeros) > 10:
        lista = f"{', '.join(map(str, numeros[:10]))} y {len(numeros) - 10} más"
    else:
        lista = f"{', '.join(map(str, numeros[:-1]))} y {numeros[-1]}"
    return f"Las figuras {lista} tienen partes muy delgadas para {valor}; se cortan al ras."


def info_disenos(
    stickers: list[Sticker],
    ajustes: dict[str, Ajuste],
    disenos_disponibles: dict[str, InfoDiseno],
) -> dict[str, dict]:
    """Datos de cada diseño para su tarjeta: medidas finales, tamaño del dibujo y avisos."""
    resultado: dict[str, dict] = {}
    for sticker in stickers:
        id_diseno = str(sticker.id_diseno)
        ajuste = ajustes[id_diseno]
        info = disenos_disponibles[id_diseno]
        datos = {
            "ancho_mm": round(sticker.ancho_mm, 2),
            "alto_mm": round(sticker.alto_mm, 2),
            "ancla": ajuste.ancla,  # solo si la otra medida se calculó
            "avisos": [],
        }
        if sticker.forma == "silueta":
            silueta = silueta_de(sticker, ajuste, info)
            dibujo = silueta.dibujo
            avisos_diseno = (
                _aviso_figuras_unidas(silueta),
                _aviso_delgadas(silueta, ajuste.ajuste_mm),
                AVISO_AJUSTE_GRANDE if ajuste.ajuste_mm <= AJUSTE_GRANDE_MM else None,
            )
            datos.update(
                figuras=silueta.figuras,
                contornos=len(silueta.contornos),
                tarjetas=len(silueta.grupos),  # cuántas saldrían al separar
                figuras_unidas=silueta.figuras_unidas,
                grupos_unidos=silueta.contornos_unidos,
                delgadas=list(silueta.delgadas),
                avisos=[a for a in avisos_diseno if a],
            )
        else:
            dibujo = ubicar(info, sticker.ancho_mm, sticker.alto_mm, sticker.forma, ajuste).dibujo
        datos["dibujo_mm"] = [round(v, 2) for v in dibujo]
        resultado[id_diseno] = datos
    return resultado


def avisos(
    ajustes: dict[str, Ajuste],
    separacion_mm: float,
    disenos_disponibles: dict[str, InfoDiseno],
    stickers: list[Sticker] | None = None,
) -> list[str]:
    """Textos de avisos_detallados(), para la lista general."""
    detallados = avisos_detallados(ajustes, separacion_mm, disenos_disponibles, stickers)
    return [aviso["texto"] for aviso in detallados]


def avisos_detallados(
    ajustes: dict[str, Ajuste],
    separacion_mm: float,
    disenos_disponibles: dict[str, InfoDiseno],
    stickers: list[Sticker] | None = None,
) -> list[dict]:
    """Avisos que no impiden el acomodo, como sangrados que se enciman.

    Cada uno trae "texto" (lista general), "tarjeta" (lo que se dice en cada
    tarjeta) e "ids" (los diseños que lo causan).
    """
    stickers = stickers or []
    resultado: list[dict] = []
    por_diseno = info_disenos(stickers, ajustes, disenos_disponibles)
    for id_diseno, datos in por_diseno.items():
        nombre = disenos_disponibles[id_diseno].nombre
        resultado.extend(
            {"texto": f"{nombre}: {aviso}", "tarjeta": aviso, "ids": [id_diseno]}
            for aviso in datos["avisos"] if aviso != AVISO_AJUSTE_GRANDE
        )
    # En la lista general se dice una sola vez, aunque haya muchas figuras.
    grandes = [i for i, datos in por_diseno.items() if AVISO_AJUSTE_GRANDE in datos["avisos"]]
    if grandes:
        resultado.append(
            {"texto": AVISO_AJUSTE_GRANDE, "tarjeta": AVISO_AJUSTE_GRANDE, "ids": grandes}
        )
    for sticker in stickers:
        id_diseno = str(sticker.id_diseno)
        ajuste = ajustes[id_diseno]
        info = disenos_disponibles[id_diseno]
        if ajuste.ajuste_mm < 0:
            sale = (
                silueta_de(sticker, ajuste, info).sobresale
                if sticker.forma == "silueta" else -ajuste.ajuste_mm
            )
            que = f"lo que sobresale {info.nombre!r} como sangrado"
        elif ajuste.color_fondo:
            sale = ajuste.sangrado_mm
            que = f"el sangrado de {info.nombre!r}"
        else:
            continue
        if separacion_mm + HOLGURA_AVISO_MM < sale:
            texto = (
                f"La separación ({cm(separacion_mm)} cm) es menor que {que} "
                f"({cm(sale)} cm); se encimará con los stickers vecinos."
            )
            resultado.append({"texto": texto, "tarjeta": texto, "ids": [id_diseno]})
    return resultado
