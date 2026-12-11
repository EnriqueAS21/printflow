"""Contraste WCAG de static/css/colores.css: todos los pares cumplen en claro y en oscuro."""
import re

import pytest

from servicios import colores

# (texto, fondo): razón. Vacía desde el paso 1b; una excepción nueva se anota aquí a propósito.
EXCEPCIONES_CLARO = {}

PARES = colores.pares()
IDS = [f'{t[4:]} sobre {f[4:]}' for t, f, _ in PARES]


@pytest.mark.parametrize('texto,fondo,minimo', PARES, ids=IDS)
def test_oscuro_cumple(texto, fondo, minimo):
    razon = colores.contraste(texto, fondo, colores.variables('dark'))
    assert razon >= minimo, f'{texto} sobre {fondo}: {razon:.2f} < {minimo}'


@pytest.mark.parametrize('texto,fondo,minimo', PARES, ids=IDS)
def test_claro_cumple_o_esta_anotado(texto, fondo, minimo):
    razon = colores.contraste(texto, fondo, colores.variables('light'))
    anotada = EXCEPCIONES_CLARO.get((texto, fondo))
    if anotada is None:
        assert razon >= minimo, f'{texto} sobre {fondo}: {razon:.2f} < {minimo}'
    else:
        assert razon < minimo, f'{texto} sobre {fondo} ya cumple: quitar la excepción'
        assert razon == pytest.approx(anotada, abs=0.01), 'el color cambió: actualizar la excepción'


def test_las_excepciones_son_pares_que_se_revisan():
    assert set(EXCEPCIONES_CLARO) <= {(t, f) for t, f, _ in PARES}


@pytest.mark.parametrize('modo', colores.MODOS)
def test_todo_se_resuelve_dentro_de_srgb(modo):
    # Fuera de gama, el navegador pintaría algo distinto de lo que mide esta prueba.
    vars_ = colores.variables(modo)
    for nombre in vars_:
        if nombre.startswith('--c-') and not nombre.endswith('-rgb'):
            assert all(-0.005 <= c <= 1.005 for c in colores.componentes(nombre, vars_)[:3]), nombre


@pytest.mark.parametrize('modo', colores.MODOS)
def test_tripletas_de_bootstrap_coinciden_con_su_token(modo):
    vars_ = colores.variables(modo)
    for nombre in ('texto', 'lienzo', 'primario', 'secundario', 'exito', 'peligro', 'aviso', 'info'):
        assert vars_[f'--c-{nombre}-rgb'] == ', '.join(map(str, colores.rgb8(f'--c-{nombre}', vars_))), nombre
    for nombre in ('primario', 'secundario', 'exito', 'peligro', 'aviso', 'info'):
        como_letra = modo == 'dark' or nombre in ('aviso', 'info')
        origen = f'--c-{nombre}-texto' if como_letra else f'--c-{nombre}'
        assert vars_[f'--pf-text-{nombre}-rgb'] == ', '.join(map(str, colores.rgb8(origen, vars_))), nombre


@pytest.mark.parametrize('modo', colores.MODOS)
def test_un_solo_verde_de_exito(modo):
    vars_ = colores.variables(modo)
    verde = colores.rgb8('--c-exito', vars_)
    for nombre in ('--c-estado-terminado', '--c-pago-pagado', '--c-cobrar-guardar', '--c-efectivo-cambio'):
        assert colores.rgb8(nombre, vars_) == verde, nombre
    assert vars_['--bs-success'] == 'var(--c-exito)'


def test_claro_no_cambia_lo_que_trae_bootstrap():
    vars_ = colores.variables('light')
    de_fabrica = {
        '--c-texto': '#212529', '--c-lienzo': '#ffffff', '--c-primario': '#0d6efd',
        '--c-secundario': '#6c757d', '--c-exito': '#198754', '--c-peligro': '#dc3545',
        '--c-aviso': '#ffc107', '--c-info': '#0dcaf0',
    }
    assert {n: colores.hexadecimal(n, vars_) for n in de_fabrica} == de_fabrica


def test_el_oscuro_solo_aplica_en_pantalla():
    css = re.sub(r'/\*.*?\*/', '', colores.RUTA_CSS.read_text(encoding='utf-8'), flags=re.S)
    fuera = re.sub(r'@media screen \{.*?\n\}', '', css, flags=re.S)
    assert 'data-bs-theme="dark"' not in fuera


def test_sin_color_mix():
    # Safari/iOS anteriores a 16.2 no lo entienden: las transparencias son tokens de colores.css.
    raiz = colores.RUTA_CSS.parents[2]
    archivos = [f for carpeta in ('templates', 'static') for f in (raiz / carpeta).rglob('*')
                if f.suffix in ('.html', '.css', '.js') and 'vendor' not in f.parts]
    assert [f.name for f in archivos if 'color-mix(' in f.read_text(encoding='utf-8')] == []
