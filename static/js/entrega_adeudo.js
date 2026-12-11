/* "Entregar" un pedido con saldo (formularios con data-adeudo-url): pide las cifras, confirma en un
   modal y reenvía el mismo formulario con con_adeudo=1. El servidor vuelve a validar todo. */
(() => {
  const modal = document.getElementById('modalAdeudo');
  if (!modal) return;
  const motivo = modal.querySelector('[data-adeudo-motivo]');
  const cifras = modal.querySelector('[data-adeudo-cifras]');
  const btnEntregar = modal.querySelector('[data-adeudo-entregar]');
  const btnCobrar = modal.querySelector('[data-adeudo-cobrar]');
  const ERROR = 'No se pudo consultar el crédito. Intenta de nuevo.';
  let accion = null;       // action del formulario que abrió el modal
  let consultando = false;
  let alCerrar = null;

  const dinero = valor => (valor < 0 ? '−$' : '$')
    + Math.abs(valor).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  // La sincronización del tablero puede reemplazar la tarjeta con el modal abierto: se busca de nuevo.
  const formulario = () => document.querySelector(`form[data-adeudo-url][action="${accion}"]`);
  const botonCobrar = () => formulario()?.closest('.card-pedido')?.querySelector('[data-pago-abrir]');

  function enviar() {
    const form = formulario();
    if (!form) {
      mostrarAviso('El pedido cambió. Revísalo antes de entregarlo.', 'advertencia');
      return;
    }
    const marca = Object.assign(document.createElement('input'), { type: 'hidden', name: 'con_adeudo', value: '1' });
    form.append(marca);
    form.requestSubmit();   // los datos se leen durante la llamada
    marca.remove();
  }

  function pintar(respuesta) {
    const { datos } = respuesta;
    const filas = [['Cliente', datos.cliente || respuesta.cliente],
                   ['Saldo de este pedido', dinero(respuesta.saldo)]];
    if ('limite' in datos) {
      filas.push(['Adeudo actual', dinero(datos.adeudo_actual)], ['Límite de crédito', dinero(datos.limite)]);
      if (respuesta.puede) filas.push(['Disponible después', dinero(datos.disponible_despues)]);
    }
    cifras.replaceChildren(...filas.flatMap(([nombre, valor]) => [
      Object.assign(document.createElement('dt'), { textContent: nombre }),
      Object.assign(document.createElement('dd'), { textContent: valor }),
    ]));
    motivo.textContent = respuesta.motivo;
    motivo.hidden = respuesta.puede;
    btnEntregar.hidden = !respuesta.puede;
    btnCobrar.hidden = respuesta.puede || !botonCobrar();
  }

  // En window y en captura: va antes que el envío por AJAX del tablero y el guardián de base.html.
  window.addEventListener('submit', async evento => {
    const form = evento.target;
    if (!form.dataset?.adeudoUrl || form.querySelector('[name=con_adeudo]')) return;
    evento.preventDefault();
    evento.stopPropagation();
    if (consultando) return;
    consultando = true;
    accion = form.getAttribute('action');
    try {
      const r = await fetch(form.dataset.adeudoUrl, { headers: { 'X-Requested-With': 'XMLHttpRequest' } });
      const respuesta = await r.json();
      if (!respuesta.success) mostrarAviso(respuesta.error || ERROR, 'error');
      else if (respuesta.saldo <= 0) enviar();   // se liquidó mientras tanto
      else {
        pintar(respuesta);
        bootstrap.Modal.getOrCreateInstance(modal).show();
      }
    } catch (error) {
      mostrarAviso(ERROR, 'error');
    }
    consultando = false;
  }, true);

  function cerrarY(tarea) {
    alCerrar = tarea;
    bootstrap.Modal.getInstance(modal).hide();
  }
  // Se actúa ya cerrado: el foco quedó libre y el ticket no se imprime con el modal encima.
  modal.addEventListener('hidden.bs.modal', () => {
    const tarea = alCerrar;
    alCerrar = null;
    tarea?.();
  });
  btnEntregar.addEventListener('click', () => cerrarY(enviar));
  btnCobrar.addEventListener('click', () => cerrarY(() => botonCobrar()?.click()));
})();
