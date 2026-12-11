"""Entregar con adeudo: validación en el servidor, bitácora, ticket, tarjeta y WhatsApp."""
import unittest
from unittest.mock import patch

from config import db
from modelos.bitacora import Bitacora
from modelos.envios import nuevo_token
from modelos.pedido import Pedido, TASA_COMISION_TARJETA, TASA_IVA
from tests import test_clientes_ficha as ficha

AJAX = ficha.AJAX


class EntregaAdeudoTestCase(unittest.TestCase):
    setUp_base = ficha.ClientesFichaTestCase.setUp
    tearDown = ficha.ClientesFichaTestCase.tearDown
    _crear_usuario = ficha.ClientesFichaTestCase._crear_usuario
    _iniciar_sesion = ficha.ClientesFichaTestCase._iniciar_sesion
    _pedido = ficha.ClientesFichaTestCase._pedido

    def setUp(self):
        self.setUp_base()
        self.app.jinja_env.globals.update(TASA_IVA=TASA_IVA, TASA_COMISION_TARJETA=TASA_COMISION_TARJETA)
        self.cliente.permite_credito = True
        self.cliente.limite_credito = 500
        db.session.commit()
        self.pedido = self._pedido("AD-1", "Terminado", 300, productos=((1, "Lona"),), pagos=(100,))
        self._iniciar_sesion(self.recepcion)

    def _entregar(self, pedido=None, con_adeudo="1"):
        datos = {"nuevo_estado": "Entregado"}
        if con_adeudo:
            datos["con_adeudo"] = con_adeudo
        pedido = pedido or self.pedido
        return self.client.post(f"/dashboard/pedidos/{pedido.id_pedido}/cambiar-estado",
                                data=datos, headers=AJAX)

    def _estatus(self):
        return db.session.get(Pedido, self.pedido.id_pedido, populate_existing=True).estatus

    def _rechazado(self, respuesta, texto):
        self.assertFalse(respuesta.get_json()["success"])
        self.assertIn(texto, respuesta.get_json()["error"])
        self.assertEqual(self._estatus(), "Terminado")
        self.assertEqual(Bitacora.query.filter_by(accion="PEDIDO_ENTREGA_ADEUDO").count(), 0)

    def test_con_credito_entrega_y_deja_las_dos_bitacoras(self):
        self._pedido("AD-0", "Entregado", 50)
        respuesta = self._entregar().get_json()
        self.assertTrue(respuesta["success"], respuesta)
        self.assertIn("Debe $200.00", respuesta["tarjeta"]["html"])
        self.assertIn("url_ticket_entrega", respuesta)
        self.assertEqual(self._estatus(), "Entregado")
        self.assertEqual(Bitacora.query.filter_by(accion="PEDIDO_ESTADO").one().detalle,
                         "AD-1: Entregado")
        self.assertEqual(Bitacora.query.filter_by(accion="PEDIDO_ENTREGA_ADEUDO").one().detalle,
                         "AD-1: saldo $200.00, adeudo total del cliente $250.00")

    def test_sin_credito(self):
        self.cliente.permite_credito = False
        db.session.commit()
        self._rechazado(self._entregar(), "El cliente no tiene crédito")

    def test_limite_excedido(self):
        self._pedido("AD-0", "Entregado", 400)
        self._rechazado(self._entregar(), "disponible $100.00")

    def test_sin_con_adeudo(self):
        self._rechazado(self._entregar(con_adeudo=None), "Confirma la entrega con adeudo")

    def test_produccion_no_entrega_ni_consulta(self):
        self._iniciar_sesion(self._crear_usuario("Prod", "prod@example.test", "Produccion"))
        self.assertEqual(self._entregar().status_code, 403)
        self.assertEqual(self._estatus(), "Terminado")
        r = self.client.get(f"/dashboard/pedidos/{self.pedido.id_pedido}/adeudo", headers=AJAX)
        self.assertEqual(r.status_code, 403)

    def test_bloquea_la_fila_del_cliente_antes_de_sumar_el_adeudo(self):
        original = db.session.get
        bloqueos = []

        def espia(modelo, ident, **kw):
            if kw.get("with_for_update"):
                bloqueos.append(modelo.__name__)
            return original(modelo, ident, **kw)

        with patch.object(db.session, "get", side_effect=espia):
            self.assertTrue(self._entregar().get_json()["success"])
        self.assertEqual(bloqueos, ["Pedido", "Cliente"])

    def test_consulta_para_el_modal(self):
        datos = self.client.get(f"/dashboard/pedidos/{self.pedido.id_pedido}/adeudo",
                                headers=AJAX).get_json()
        self.assertTrue(datos["puede"])
        self.assertEqual(datos["datos"]["disponible_despues"], 300.0)

    def test_tablero_y_ficha_del_pedido_usan_el_mismo_flujo(self):
        url = f'data-adeudo-url="/dashboard/pedidos/{self.pedido.id_pedido}/adeudo"'
        for ruta in ("/dashboard/", "/pedidos/ficha/AD-1"):
            html = self.client.get(ruta).get_data(as_text=True)
            self.assertIn(url, html, ruta)
            self.assertIn('id="modalAdeudo"', html, ruta)
            self.assertIn("entrega_adeudo.js", html, ruta)

    def test_ticket_muestra_saldo_y_reconocimiento(self):
        self._iniciar_sesion(self.admin)
        self._entregar()
        html = self.client.get(f"/pedidos/{self.pedido.id_pedido}/ticket-entrega").get_data(as_text=True)
        self.assertIn("SALDO PENDIENTE $200.00", html)
        self.assertIn("Reconozco que debo $200.00 de este pedido.", html)
        self.assertNotIn("** PAGADO **", html)
        self.assertLess(html.index("Reconozco que debo"), html.index("Nombre y Firma"))

    def test_pagado_sigue_igual(self):
        p = self._pedido("AD-2", "Terminado", 80, pagos=(80,))
        self.assertTrue(self._entregar(p, con_adeudo=None).get_json()["success"])
        self.assertEqual(Bitacora.query.filter_by(accion="PEDIDO_ENTREGA_ADEUDO").count(), 0)
        html = self.client.get(f"/pedidos/{p.id_pedido}/ticket-entrega").get_data(as_text=True)
        self.assertIn("** PAGADO **", html)
        self.assertNotIn("Reconozco", html)

    def test_whatsapp_de_entregado_avisa_el_saldo(self):
        self._entregar()
        mensaje = db.session.get(Pedido, self.pedido.id_pedido).mensaje_whatsapp
        self.assertIn("*Saldo pendiente:* $200.00", mensaje)

    def test_cobro_desde_la_tarjeta_llega_a_los_otros_tableros(self):
        self._entregar()
        version = max(b.id_bitacora for b in Bitacora.query.all())
        r = self.client.post(f"/pedidos/{self.pedido.id_pedido}/pago", headers=AJAX,
                             data={"metodo": "Transferencia", "monto": "50", "token_envio": nuevo_token()})
        self.assertTrue(r.get_json()["ok"], r.get_json())
        # El repaso de segundos recientes también trae la entrega: lo que prueba el cobro es la versión.
        cambios = self.client.get(f"/dashboard/cambios?desde={version}", headers=AJAX).get_json()
        self.assertGreater(cambios["version"], version)
        self.assertIn("Debe $150.00", cambios["tarjetas"][0]["html"])


if __name__ == "__main__":
    unittest.main()
