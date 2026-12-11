"""Lee static/css/colores.css y calcula contrastes WCAG.

Lo usan tests/test_contraste.py y la página /dev/colores, para que ambos hagan la misma cuenta.
Solo entiende lo que ese archivo usa: oklch(), #rrggbb, var() y calc(var(--h) + n) en el matiz.
"""
import math
import re
from pathlib import Path

RUTA_CSS = Path(__file__).resolve().parent.parent / 'static' / 'css' / 'colores.css'
MODOS = ('light', 'dark')

TEXTO_NORMAL = 4.5
NO_TEXTO = 3.0

# Colores de identidad: cada uno tiene sólido, -texto, -suave, -borde y -sobre.
IDENTIDAD = ('marca', 'accion', 'primario', 'secundario', 'exito', 'peligro', 'aviso', 'info')

# Colores cuyo -borde se exige a 3:1. No se exigen los suaves: --c-borde (tarjetas), marca
# (notificación sin leer) y accion (chip "por recoger") ya se distinguen por su fondo o sombra;
# primario, secundario e info solo adornan los .alert de Bootstrap. Campos: --c-borde-fuerte.
BORDES_DE_CONTROL = ('exito', 'peligro', 'aviso')

# Sólidos que llevan texto encima y no son de identidad: (fondo, texto).
SOLIDOS_DOMINIO = (
    ('--c-exito-hover', '--c-exito-sobre'),
    ('--c-estado-proceso', '--c-estado-proceso-sobre'),
    ('--c-estado-terminado', '--c-estado-terminado-sobre'),
    ('--c-estado-entregado', '--c-estado-entregado-sobre'),
    ('--c-estado-cancelado', '--c-estado-cancelado-sobre'),
    ('--c-estado-proximos', '--c-estado-proximos-sobre'),
    ('--c-entregar', '--c-entregar-sobre'),
    ('--c-cobrar-guardar', '--c-cobrar-guardar-sobre'),
    ('--c-responsable', '--c-responsable-sobre'),
    ('--c-responsable-vacio', '--c-responsable-vacio-sobre'),
    ('--c-whatsapp', '--c-whatsapp-sobre'),
    ('--c-whatsapp-hover', '--c-whatsapp-sobre'),
    ('--c-filtrar', '--c-filtrar-sobre'),
    ('--c-efectivo-moneda', '--c-efectivo-moneda-sobre'),
    ('--c-efectivo-exacto', '--c-efectivo-exacto-sobre'),
    ('--c-efectivo-recibido', '--c-efectivo-recibido-sobre'),
    ('--c-efectivo-cambio', '--c-efectivo-cambio-sobre'),
    ('--c-efectivo-falta', '--c-efectivo-falta-sobre'),
    ('--c-login', '--c-login-sobre'),
    ('--c-marca-hover', '--c-marca-sobre'),
    ('--c-accion-hover', '--c-accion-sobre'),
    ('--c-efectivo-moneda-hover', '--c-efectivo-moneda-sobre'),
    ('--c-efectivo-exacto-hover', '--c-efectivo-exacto-sobre'),
    ('--c-efectivo-falta-hover', '--c-efectivo-falta-sobre'),
)

# Texto sobre fondo claro/oscuro propio de la app: (texto, fondo).
TEXTOS_DOMINIO = (
    ('--c-marca-fuerte', '--c-superficie'),
    ('--c-texto-medio', '--c-superficie'),
    ('--c-texto-2', '--c-superficie'),
    ('--c-texto', '--c-pagina'),
    ('--c-texto-suave', '--c-pagina'),
    ('--c-boton-neutro-texto', '--c-boton-neutro'),
    ('--c-boton-neutro-texto', '--c-boton-neutro-hover'),
    ('--c-titulo', '--c-superficie'),
    ('--c-realce-texto', '--c-superficie'),
    ('--c-realce-sobre', '--c-realce'),
    ('--c-marca-texto-fuerte', '--c-superficie'),
    ('--c-marca-texto-fuerte', '--c-marca-suave'),
    ('--c-peligro-texto-fuerte', '--c-peligro-suave'),
    ('--c-aviso-texto', '--c-aviso-suave-fuerte'),
    ('--c-boton-neutro-texto', '--c-aviso-suave-fuerte'),
    ('--c-marca-fuerte', '--c-marca-suave'),
    ('--c-pago-pagado-texto', '--c-superficie'),
    ('--c-pago-pagado-texto', '--c-pago-pagado-suave'),
    ('--c-pago-anticipo-texto', '--c-pago-anticipo-suave'),
    ('--c-pago-sin-texto', '--c-superficie'),
    ('--c-pago-sin-texto', '--c-pago-sin-suave'),
    ('--c-pago-sin-texto', '--c-pago-sin-suave-tarjeta'),
    ('--c-entrega-vencido', '--c-superficie'),
    ('--c-entrega-hoy', '--c-superficie'),
    ('--c-producto-ligado-texto', '--c-producto-ligado-suave'),
    ('--c-efectivo-billete-texto', '--c-efectivo-billete-suave'),
)


def pares():
    """Todos los pares a revisar: lista de (texto, fondo, mínimo)."""
    lista = []
    for fondo in ('--c-superficie', '--c-superficie-2', '--c-fondo'):
        lista.append(('--c-texto', fondo, TEXTO_NORMAL))
        lista.append(('--c-texto-suave', fondo, TEXTO_NORMAL))
    lista.append(('--c-texto-tenue', '--c-superficie', NO_TEXTO))
    lista.append(('--c-borde-fuerte', '--c-superficie', NO_TEXTO))
    for x in IDENTIDAD:
        lista.append((f'--c-{x}-texto', '--c-superficie', TEXTO_NORMAL))
        lista.append((f'--c-{x}-texto', f'--c-{x}-suave', TEXTO_NORMAL))
        lista.append((f'--c-{x}-sobre', f'--c-{x}', TEXTO_NORMAL))
        if x in BORDES_DE_CONTROL:
            lista.append((f'--c-{x}-borde', '--c-superficie', NO_TEXTO))
    lista += [(texto, fondo, TEXTO_NORMAL) for fondo, texto in SOLIDOS_DOMINIO]
    lista += [(texto, fondo, TEXTO_NORMAL) for texto, fondo in TEXTOS_DOMINIO]
    return lista


def _bloques(css):
    """(selectores, declaraciones) en orden. Los @media se aplanan."""
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    for selector, cuerpo in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
        selectores = {s.strip() for s in selector.split(',')}
        declaraciones = dict(re.findall(r'(--[\w-]+)\s*:\s*([^;]+?)\s*(?:;|$)', cuerpo))
        yield selectores, declaraciones


def variables(modo, css=None):
    """Variables que ve <html data-bs-theme="modo">, respetando el orden de la cascada."""
    css = css if css is not None else RUTA_CSS.read_text(encoding='utf-8')
    aplican = {':root', '[data-bs-theme]', f'[data-bs-theme="{modo}"]'}
    resultado = {}
    for selectores, declaraciones in _bloques(css):
        # El bloque ":root, [data-bs-theme="light"]" aplica también a un <html> oscuro (por :root).
        if selectores & aplican:
            resultado.update(declaraciones)
    return resultado


def resolver(valor, vars_):
    """Sustituye var(--x) hasta que no quede ninguno."""
    for _ in range(20):
        if 'var(' not in valor:
            return valor
        valor = re.sub(r'var\((--[\w-]+)\)', lambda m: vars_[m.group(1)], valor)
    raise ValueError(f'referencia circular: {valor}')


def _gamma(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def oklch_a_srgb(l, c, h):
    """sRGB sin recortar (componentes fuera de 0..1 = fuera de gama)."""
    a, b = c * math.cos(math.radians(h)), c * math.sin(math.radians(h))
    l_ = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (l - 0.0894841775 * a - 1.2914855480 * b) ** 3
    lineal = (
        4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
        -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
        -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076272010 * s_,
    )
    return tuple(_gamma(x) if x > 0 else 12.92 * x for x in lineal)


def _matiz(expresion):
    m = re.fullmatch(r'calc\(\s*([\d.]+)\s*([+-])\s*([\d.]+)\s*\)', expresion)
    if m:
        return float(m[1]) + (float(m[3]) if m[2] == '+' else -float(m[3]))
    return float(expresion)


def componentes(nombre, vars_):
    """(r, g, b, alfa) de un token, en 0..1 y sin recortar."""
    valor = resolver(vars_[nombre], vars_).strip()
    if re.fullmatch(r'#[0-9a-fA-F]{6}', valor):
        return tuple(int(valor[i:i + 2], 16) / 255 for i in (1, 3, 5)) + (1.0,)
    m = re.fullmatch(r'oklch\(\s*([\d.]+)\s+([\d.]+)\s+(calc\([^)]*\)|[\d.]+)\s*(?:/\s*([\d.]+)\s*)?\)', valor)
    if not m:
        raise ValueError(f'{nombre}: no entiendo "{valor}"')
    return oklch_a_srgb(float(m[1]), float(m[2]), _matiz(m[3])) + (float(m[4] or 1),)


def rgb8(nombre, vars_):
    """(r, g, b) en 0..255, como lo pinta el navegador."""
    return tuple(round(min(1.0, max(0.0, c)) * 255) for c in componentes(nombre, vars_)[:3])


def hexadecimal(nombre, vars_):
    return '#%02x%02x%02x' % rgb8(nombre, vars_)


def _luminancia(rgb):
    lineal = [x / 255 / 12.92 if x / 255 <= 0.04045 else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in rgb]
    return 0.2126 * lineal[0] + 0.7152 * lineal[1] + 0.0722 * lineal[2]


def contraste(texto, fondo, vars_):
    claro, oscuro = sorted((_luminancia(rgb8(texto, vars_)), _luminancia(rgb8(fondo, vars_))), reverse=True)
    return (claro + 0.05) / (oscuro + 0.05)


def muestrario():
    """Datos de /dev/colores: cada token y cada par, en los dos modos."""
    modos = []
    for modo in MODOS:
        vars_ = variables(modo)
        tokens = [(n, hexadecimal(n, vars_)) for n in vars_
                  if n.startswith('--c-') and not n.endswith('-rgb') and n != '--c-barra-navegador']
        revisados = [{'texto': t, 'fondo': f, 'minimo': m, 'razon': contraste(t, f, vars_)}
                     for t, f, m in pares()]
        modos.append({'modo': modo, 'tokens': tokens, 'pares': revisados})
    return {'modos': modos, 'identidad': IDENTIDAD}
