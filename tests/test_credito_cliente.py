"""Crédito del cliente: adeudo, límite, permiso y puede_entregar_con_adeudo."""
import unittest

from config import db
from modelos.bitacora import Bitacora
from modelos.pedido import puede_entregar_con_adeudo
from tests import test_clientes_ficha as ficha


class CreditoClienteTestCase(unittest.TestCase):
    setUp = ficha.ClientesFichaTestCase.setUp
    tearDown = ficha.ClientesFichaTestCase.tearDown
    _crear_usuario = ficha.ClientesFichaTestCase._crear_usuario
    _iniciar_sesion = ficha.ClientesFichaTestCase._iniciar_sesion
    _pedido = ficha.ClientesFichaTestCase._pedido

    def _dar_credito(self, limite):
        self.cliente.permite_credito = True
        self.cliente.limite_credito = limite
        db.session.commit()

    def _guardar(self, **datos):
        return self.client.post(f"/clientes/{self.cliente.id_cliente}/credito", data=datos)

    def test_adeudo_solo_suma_saldos_de_entregados(self):
        self._pedido("A-1", "Entregado", 500, pagos=(100, 50))   # debe 350
        self._pedido("A-2", "Entregado", 100, pagos=(150,))      # sobrepagado: no resta
        self._pedido("A-3", "Terminado", 900)
        self._pedido("A-4", "Cancelado", 900)
        self._pedido("A-5", "Entregado", 900, cliente=self.otro)
        self.assertEqual(self.cliente.adeudo_actual(), 350.0)
        self.assertIsNone(self.cliente.credito_disponible())
        self._dar_credito(1000)
        self.assertEqual(self.cliente.credito_disponible(), 650.0)

    def test_cliente_no_registrado(self):
        p = self._pedido("B-1", "Terminado", 100)
        p.id_cliente = None
        db.session.commit()
        self.assertEqual(puede_entregar_con_adeudo(p), (False, "El cliente no está registrado", {}))

    def test_cliente_sin_credito(self):
        p = self._pedido("C-1", "Terminado", 100)
        self.assertEqual(puede_entregar_con_adeudo(p), (False, "El cliente no tiene crédito", {}))

    def test_pasaria_el_limite(self):
        self._dar_credito(500)
        self._pedido("D-1", "Entregado", 300)
        p = self._pedido("D-2", "Terminado", 200.01)
        puede, motivo, datos = puede_entregar_con_adeudo(p)
        self.assertFalse(puede)
        self.assertEqual(motivo, "Pasaría su límite de crédito (disponible $200.00)")
        self.assertEqual(datos["adeudo_actual"], 300.0)

    def test_limite_exacto(self):
        self._dar_credito(500)
        self._pedido("E-1", "Entregado", 300.10)
        p = self._pedido("E-2", "Terminado", 250, pagos=(50.10,))   # saldo 199.90
        puede, motivo, datos = puede_entregar_con_adeudo(p)
        self.assertTrue(puede, motivo)
        self.assertEqual((datos["saldo"], datos["disponible"], datos["disponible_despues"]),
                         (199.9, 199.9, 0.0))

    def test_admin_da_y_quita_credito_con_bitacora(self):
        self._iniciar_sesion(self.admin)
        self._guardar(permite_credito="1", limite_credito="1500")
        db.session.refresh(self.cliente)
        self.assertTrue(self.cliente.permite_credito)
        self.assertEqual(float(self.cliente.limite_credito), 1500.0)
        self._guardar()
        db.session.refresh(self.cliente)
        self.assertFalse(self.cliente.permite_credito)
        self.assertIsNone(self.cliente.limite_credito)
        detalles = [b.detalle for b in Bitacora.query.filter_by(accion="CLIENTE_CREDITO")
                    .order_by(Bitacora.id_bitacora)]
        self.assertEqual(len(detalles), 2)
        self.assertIn("crédito no → sí, límite $1,500.00", detalles[0])
        self.assertIn("crédito sí, límite $1,500.00 → no", detalles[1])

    def test_limite_obligatorio_y_mayor_a_cero(self):
        self._iniciar_sesion(self.admin)
        for valor in ("", "0", "-5", "abc", "nan", "inf", "0.001"):
            self._guardar(permite_credito="1", limite_credito=valor)
            db.session.refresh(self.cliente)
            self.assertFalse(self.cliente.permite_credito, valor)

    def test_recepcion_ve_el_bloque_pero_no_edita(self):
        self._dar_credito(800)
        self._pedido("F-1", "Entregado", 300)
        self._iniciar_sesion(self.recepcion)
        html = self.client.get(f"/clientes/{self.cliente.id_cliente}").get_data(as_text=True)
        for texto in ("Adeudo actual", "$800.00", "$300.00", "$500.00"):
            self.assertIn(texto, html)
        self.assertNotIn("formCredito", html)
        self._guardar(permite_credito="1", limite_credito="99999")
        db.session.refresh(self.cliente)
        self.assertEqual(float(self.cliente.limite_credito), 800.0)


if __name__ == "__main__":
    unittest.main()
