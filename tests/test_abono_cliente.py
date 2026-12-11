"""Cobro de adeudos desde la ficha del cliente, recibo, nota y cartera."""
import unittest
from datetime import datetime, timedelta

from config import db
from modelos.bitacora import Bitacora
from modelos.envios import nuevo_token
from modelos.pedido import Pago, Pedido
from rutas.caja import _resumen_periodo
from servicios.generador_reportes import reporte_cartera
from tests import test_clientes_ficha as ficha


class AbonoClienteTestCase(unittest.TestCase):
    setUp_base = ficha.ClientesFichaTestCase.setUp
    tearDown = ficha.ClientesFichaTestCase.tearDown
    _crear_usuario = ficha.ClientesFichaTestCase._crear_usuario
    _iniciar_sesion = ficha.ClientesFichaTestCase._iniciar_sesion
    _pedido = ficha.ClientesFichaTestCase._pedido

    def setUp(self):
        self.setUp_base()
        # El más antiguo se crea al final para que el orden no salga del id.
        self.nuevo = self._entregado("N-2", 200, dias=2)
        self.viejo = self._entregado("V-1", 100, dias=10, pagos=(40,))   # debe 60
        self._iniciar_sesion(self.recepcion)

    def _entregado(self, folio, total, dias, pagos=(), cliente=None):
        p = self._pedido(folio, "Entregado", total, pagos=pagos, cliente=cliente)
        p.fecha_entregado = datetime.now() - timedelta(days=dias)
        db.session.commit()
        return p

    def _abonar(self, monto, metodo="Transferencia", pedidos=None, token=None):
        pedidos = pedidos or (self.nuevo, self.viejo)
        return self.client.post(f"/clientes/{self.cliente.id_cliente}/abono", data={
            "monto": str(monto), "metodo": metodo, "token_envio": token or nuevo_token(),
            "pedidos": [p.id_pedido for p in pedidos],
        })

    def _saldo(self, pedido):
        return db.session.get(Pedido, pedido.id_pedido, populate_existing=True).saldo_restante

    def _pagos_nuevos(self):
        return Pago.query.filter(Pago.fecha_pago > datetime(2026, 11, 1)).order_by(Pago.id_pago).all()

    def test_reparte_del_mas_antiguo_al_mas_nuevo(self):
        self._abonar(100)
        self.assertEqual((self._saldo(self.viejo), self._saldo(self.nuevo)), (0.0, 160.0))
        self.assertIn("$100.00 (Transferencia): V-1 $60.00, N-2 $40.00",
                      Bitacora.query.filter_by(accion="CLIENTE_ABONO").one().detalle)
        # Una entrada por pedido para que el tablero actualice las tarjetas.
        self.assertEqual(Bitacora.query.filter_by(accion="PEDIDO_ABONO", entidad="pedido").count(), 2)

    def test_abono_parcial_solo_toca_el_elegido(self):
        self._abonar(50, pedidos=(self.nuevo,))
        self.assertEqual((self._saldo(self.viejo), self._saldo(self.nuevo)), (60.0, 150.0))
        self.assertEqual(self.cliente.adeudo_actual(), 210.0)

    def test_monto_mayor_al_de_los_elegidos(self):
        self._abonar(60.01, pedidos=(self.viejo,))
        self.assertEqual(self._saldo(self.viejo), 60.0)
        self.assertEqual(Bitacora.query.filter_by(accion="CLIENTE_ABONO").count(), 0)

    def test_pedido_de_otro_cliente(self):
        ajeno = self._entregado("X-1", 500, dias=1, cliente=self.otro)
        self._abonar(100, pedidos=(self.viejo, ajeno))
        self.assertEqual((self._saldo(self.viejo), self._saldo(ajeno)), (60.0, 500.0))

    def test_doble_envio(self):
        token = nuevo_token()
        self._abonar(30, token=token)
        self._abonar(30, token=token)
        self.assertEqual(self._saldo(self.viejo), 30.0)
        self.assertEqual(Bitacora.query.filter_by(accion="CLIENTE_ABONO").count(), 1)

    def test_el_pago_aparece_en_el_periodo_de_caja(self):
        inicio = datetime.now() - timedelta(seconds=1)
        self._abonar(100, metodo="Efectivo")
        resumen = _resumen_periodo(inicio)
        self.assertEqual(sorted((f["folio"], f["subtotal"]) for f in resumen["historial"]),
                         [("N-2", 40.0), ("V-1", 60.0)])

    def test_tarjeta_cobra_la_comision_del_total(self):
        self._abonar(100.10, metodo="Tarjeta")
        self.assertEqual(round(sum(float(p.comision) for p in self._pagos_nuevos()), 2), 4.0)

    def test_con_factura_no_acepta_tarjeta_y_no_abona_nada(self):
        self.nuevo.requiere_factura = True
        db.session.commit()
        self._abonar(100, metodo="Tarjeta")
        self.assertEqual((self._saldo(self.viejo), self._saldo(self.nuevo)), (60.0, 200.0))

    def _url_recibo(self):
        abono = Bitacora.query.filter_by(accion="CLIENTE_ABONO").order_by(Bitacora.id_bitacora).first()
        return f"/clientes/{self.cliente.id_cliente}/recibo-abono/{abono.id_bitacora}"

    def test_recibo_con_lo_aplicado_y_adeudo_restante(self):
        self._abonar(100)
        url = self._url_recibo()
        html = self.client.get(f"/clientes/{self.cliente.id_cliente}?pestana=adeudos").get_data(as_text=True)
        self.assertIn(f'imprimirTicket("{url}")', html)   # se imprime solo al volver
        recibo = self.client.get(url).get_data(as_text=True)
        for texto in ("RECIBO DE ABONO", "Folio V-1", "$60.00", "Folio N-2", "$40.00", "$100.00",
                      "Transferencia", "$160.00"):
            self.assertIn(texto, recibo)
        ajeno = url.replace(f"/clientes/{self.cliente.id_cliente}/", f"/clientes/{self.otro.id_cliente}/")
        self.assertEqual(self.client.get(ajeno).status_code, 404)

    def test_reimprimir_sale_igual_aunque_despues_se_abone_mas(self):
        self._abonar(100)
        url = self._url_recibo()
        original = self.client.get(url).get_data(as_text=True)
        self._abonar(160, pedidos=(self.nuevo,))   # ya no debe nada
        ficha_html = self.client.get(f"/clientes/{self.cliente.id_cliente}").get_data(as_text=True)
        self.assertIn(f'data-url="{url}"', ficha_html)
        self.assertEqual(ficha_html.count('title="Reimprimir recibo"'), 2)
        self.assertEqual(self.client.get(url).get_data(as_text=True), original)

    def test_pestana_lista_los_adeudos_y_exige_permiso_de_cobro(self):
        html = self.client.get(f"/clientes/{self.cliente.id_cliente}").get_data(as_text=True)
        panel = html[html.index('id="panel-adeudos"'):]
        self.assertLess(panel.index("V-1"), panel.index("N-2"))
        self.assertIn("$260.00", panel)
        self._iniciar_sesion(self._crear_usuario("Prod", "prod@example.test", "Produccion"))
        self._abonar(10)
        self.assertEqual(self._saldo(self.viejo), 60.0)

    def test_nota_de_activos_incluye_los_adeudos(self):
        html = self.client.get(f"/clientes/{self.cliente.id_cliente}/nota-activos").get_data(as_text=True)
        self.assertIn("Adeudos de pedidos entregados", html)
        self.assertIn("$260.00", html)

    def test_cartera_incluye_entregados_con_adeudo(self):
        self._entregado("P-1", 80, dias=3, pagos=(80,))
        filas = {f["folio"]: f for f in reporte_cartera()["filas"]}
        self.assertNotIn("P-1", filas)
        self.assertEqual(filas["V-1"]["estatus"], "Entregado con adeudo")
        self.assertFalse(filas["V-1"]["vencido"])
        self.assertEqual(reporte_cartera()["resumen"]["saldo"], 260.0)


if __name__ == "__main__":
    unittest.main()
