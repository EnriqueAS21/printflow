/* Cobro de adeudos en la ficha del cliente. Aquí solo se avisa antes: el servidor valida todo. */
(() => {
  const form = document.getElementById('formAbono');
  if (!form) return;
  const todos = document.getElementById('abonoTodos');
  const casillas = [...form.querySelectorAll('[name=pedidos]')];
  const campo = document.getElementById('abonoMonto');
  const tarjeta = document.getElementById('abono-Tarjeta');
  const comision = document.getElementById('abonoComision');
  const boton = form.querySelector('[type=submit]');
  const dinero = centavos => '$' + (centavos / 100).toLocaleString('en-US',
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const centavos = valor => Math.round((Number(valor) || 0) * 100);
  const elegidas = () => casillas.filter(c => c.checked);
  const totalElegido = () => elegidas().reduce((suma, c) => suma + centavos(c.dataset.saldo), 0);
  const metodo = () => form.querySelector('[name=metodo]:checked').value;

  function actualizar() {
    const n = elegidas().length;
    todos.checked = n === casillas.length;
    todos.indeterminate = n > 0 && n < casillas.length;
    document.getElementById('abonoElegido').textContent = dinero(totalElegido());
    // Con factura solo efectivo o transferencia.
    const conFactura = elegidas().some(c => 'factura' in c.dataset);
    tarjeta.disabled = conFactura;
    if (conFactura && tarjeta.checked) document.getElementById('abono-Efectivo').checked = true;
    const monto = centavos(campo.value);
    const ver = metodo() === 'Tarjeta' && monto > 0;
    comision.hidden = !ver;
    if (ver) {
      const extra = Math.round(monto * Number(form.dataset.tasaComision) + 1e-7);
      comision.textContent = `Comisión ${dinero(extra)} · Cobrar en terminal: ${dinero(monto + extra)}`;
    }
  }

  function rechazar(elemento, texto) {
    window.Motion?.invalid(elemento);
    mostrarAviso(texto, 'advertencia');
  }

  todos.addEventListener('change', () => {
    casillas.forEach(c => { c.checked = todos.checked; });
    actualizar();
  });
  form.addEventListener('change', actualizar);
  campo.addEventListener('input', actualizar);
  document.getElementById('abonoLiquidar').addEventListener('click', () => {
    if (!elegidas().length) return rechazar(todos.closest('table'), 'Elige al menos un pedido.');
    campo.value = (totalElegido() / 100).toFixed(2);
    actualizar();
    window.Motion?.saved(campo);
  });

  let enCurso = false;
  form.addEventListener('submit', async evento => {
    evento.preventDefault();   // se envía con form.submit() ya confirmado
    if (enCurso) return;
    const monto = centavos(campo.value);
    if (!elegidas().length) return rechazar(todos.closest('table'), 'Elige al menos un pedido.');
    if (monto <= 0) return rechazar(campo, 'El monto a abonar debe ser mayor a 0.');
    if (monto > totalElegido()) {
      return rechazar(campo, `El monto excede el saldo de los pedidos elegidos (${dinero(totalElegido())}).`);
    }
    enCurso = true;
    if (metodo() === 'Efectivo' && !await window.cobrarEfectivo(monto / 100)) {
      enCurso = false;
      return;
    }
    boton.disabled = true;
    form.submit();
  });
  // Al volver con "atrás" el navegador restaura la página tal como quedó.
  window.addEventListener('pageshow', () => { enCurso = false; boton.disabled = false; actualizar(); });
})();
