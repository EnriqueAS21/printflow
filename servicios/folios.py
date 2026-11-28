from sqlalchemy import text

from config import db

PREFIJO = 'AC'      # prefijo de los folios (AC0001)
DIGITOS = 4       # dígitos, con ceros a la izquierda


def _formatear(numero):
    return f'{PREFIJO}{numero:0{DIGITOS}d}'


def generar_siguiente_folio():
    """Consume el siguiente número. Usar SOLO al crear el pedido."""
    numero = db.session.execute(text("SELECT nextval('folio_pedido_seq')")).scalar()
    return _formatear(numero)


def previsualizar_siguiente_folio():
    """Muestra el próximo folio sin consumirlo."""
    ultimo, usado = db.session.execute(
        text("SELECT last_value, is_called FROM folio_pedido_seq")
    ).one()
    return _formatear(ultimo + 1 if usado else ultimo)