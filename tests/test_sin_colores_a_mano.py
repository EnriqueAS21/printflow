"""Candado del motor de color: los colores solo se escriben en static/css/colores.css.

Si esta prueba falla, usa un token (var(--c-…)); si falta uno, créalo en colores.css.
"""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
MOTOR = 'static/css/colores.css'

# Librerías de terceros y archivos subidos por los usuarios.
CARPETAS_AJENAS = ('static/vendor/', 'static/uploads/')

# Plantillas que se imprimen o representan papel: siempre en claro, con sus propios colores.
PAPEL = (
    'templates/pedidos/ticket.html',           # orden de trabajo
    'templates/pedidos/ticket_entrega.html',   # comprobante de entrega
    'templates/caja_ticket.html',              # ticket de mostrador
    'templates/caja_reporte.html',             # reporte de caja en hoja carta
    'templates/_nota_base.html',               # base de las notas
    'templates/pedidos/nota_pedido.html',      # nota de pedido
    'templates/clientes/nota_activos.html',    # nota de pedidos activos
    'templates/clientes/recibo_abono.html',    # recibo de abono (58 mm)
)

# Colores a mano permitidos fuera del papel: (archivo, texto exacto que debe tener la línea).
EXCEPCIONES = (
    # Valor inicial del <meta>; el script de _tema.html lo reemplaza con --c-barra-navegador.
    ('templates/base.html', '<meta name="theme-color" content="#1d63ed">'),
    # No es estilo: valor por defecto de un dato del usuario (color de fondo de su sticker).
    ('static/stickers/stickers.js', "d.color_fondo || '#FFFFFF'"),
)

# Clases de Bootstrap que fijan un color y no responden al tema.
CLASE_FIJA = re.compile(
    r'(?<![\w-])(bg-(white|light|dark|black)|text-(white|dark|black|light)|text-bg-(light|dark)'
    r'|table-(light|dark)|table-(primary|secondary|success|danger|warning|info)|btn-(light|dark|white)'
    r'|btn-outline-(light|dark)|btn-close-white|border-(white|light|dark|black)'
    r'|navbar-(light|dark)|link-(light|dark)|dropdown-menu-dark)(?![\w-])'
)
# Permitidas: letra o contorno blanco sobre una barra o botón de color sólido (igual en los dos modos).
SOBRE_COLOR = {
    'templates/dashboard.html': {'text-white'},
    'templates/pedidos/_formulario_pedido.html': {'text-white', 'btn-outline-light'},
    'templates/configuracion/nota.html': {'text-white'},
    'templates/usuarios/perfil.html': {'text-white'},
}

HEX = re.compile(r'(?<![&\w])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])')
FUNCION = re.compile(r'(?<![\w-])(rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(\s*[\d.]', re.I)
NOMBRE = re.compile(
    r'(?<![\w-])(color|background|border|outline|fill|stroke|shadow)[\w-]*\s*[:=]\s*[^;{}\n]*?'
    r'(?<![\w.#-])(white|black|red|green|blue|gray|grey|orange|yellow|silver|gold|purple|pink)(?![\w(-])', re.I)


def _archivos():
    for carpeta in ('templates', 'static'):
        for ruta in sorted((RAIZ / carpeta).rglob('*')):
            nombre = ruta.relative_to(RAIZ).as_posix()
            if (ruta.suffix in ('.html', '.css', '.js', '.svg') and nombre != MOTOR
                    and nombre not in PAPEL and not nombre.startswith(CARPETAS_AJENAS)):
                yield nombre, ruta.read_text(encoding='utf-8').split('\n')


def colores_en(linea):
    return [m.group(0) for patron in (HEX, FUNCION, NOMBRE) for m in patron.finditer(linea)]


def test_sin_colores_a_mano():
    hallados = [
        f'{nombre}:{n}: {linea.strip()[:120]}'
        for nombre, lineas in _archivos()
        for n, linea in enumerate(lineas, 1)
        if colores_en(linea) and not any(nombre == a and texto in linea for a, texto in EXCEPCIONES)
    ]
    assert not hallados, 'Colores fuera de colores.css:\n' + '\n'.join(hallados)


def test_sin_clases_de_color_fijo():
    hallados = [
        f'{nombre}:{n}: {m.group(0)}'
        for nombre, lineas in _archivos()
        for n, linea in enumerate(lineas, 1)
        for m in CLASE_FIJA.finditer(linea)
        if m.group(0) not in SOBRE_COLOR.get(nombre, set())
    ]
    assert not hallados, 'Clases de Bootstrap que no responden al tema:\n' + '\n'.join(hallados)


def test_la_lista_blanca_sigue_vigente():
    for nombre in PAPEL:
        html = (RAIZ / nombre).read_text(encoding='utf-8')
        # Las notas heredan el <html> de _nota_base.html.
        assert 'data-bs-theme="light"' in html or "extends '_nota_base.html'" in html, nombre
    for nombre, texto in EXCEPCIONES:
        assert texto in (RAIZ / nombre).read_text(encoding='utf-8'), f'excepción sin uso: {nombre}: {texto}'
    for nombre, clases in SOBRE_COLOR.items():
        usadas = set(m.group(0) for m in CLASE_FIJA.finditer((RAIZ / nombre).read_text(encoding='utf-8')))
        assert clases <= usadas, f'permiso sin uso: {nombre}: {clases - usadas}'


@pytest.mark.parametrize('linea', [
    'color: #fff;', 'style="background:#1769AA"', 'box-shadow: 0 0 2px rgba(0, 0, 0, .1);',
    'fill: hsl(10 20% 30%);', 'border: 1px solid white;', "el.style.color = 'red';",
])
def test_el_candado_detecta(linea):
    assert colores_en(linea)


@pytest.mark.parametrize('linea', [
    'color: var(--c-marca-sobre);', 'white-space: nowrap;', '<a href="#panel-pago">&#9993;</a>',
    'background: var(--c-peligro-suave);', "document.querySelector('#agregarPresentacion')",
])
def test_el_candado_no_confunde(linea):
    assert not colores_en(linea)
