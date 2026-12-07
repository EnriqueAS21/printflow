/* =====================================================================
   motion.js — motor de animaciones. Requiere motion.css. Sin dependencias.

   Uso rápido:
     Motion.animate(el, keyframes, { dur: 'med', ease: 'out', delay: 0 })
     Motion.play(el, 'rise', 'enter')
     Motion.openModal(modalEl, { trigger: boton, backdrop: fondoEl, display: 'flex' })
     Motion.closeModal(modalEl, { backdrop: fondoEl })
     Motion.enter(el, 'm-menu-enter')
     await Motion.leave(fila, 'm-row-remove', { remove: true })
     Motion.saved(celdaEl)    Motion.invalid(inputEl)    Motion.rowAdded(filaEl)
     Motion.swap(contenedor, nuevoHTML, 'forward' | 'back' | 'view')
     Motion.toggle(colapsableEl)    Motion.tabs(barra)    Motion.pageTabs({...})
     Motion.height(el, desdePx, hastaPx)    Motion.contar(el, desde, hasta)
     Motion.bootstrap()       // modales con data-motion (data-motion="centro": sin hoja ni origen)
   Ajustes: Motion.timeScale = 5 (más lento), Motion.off(), Motion.on().
   ===================================================================== */
(function (global) {
  'use strict';

  const media = (q) => (global.matchMedia ? global.matchMedia(q) : { matches: false });
  const mqReduced = media('(prefers-reduced-motion: reduce)');
  const mqPhone = media('(max-width: 767px)');
  const reduced = () => mqReduced.matches;   // .matches sigue los cambios de la preferencia
  const isPhone = () => mqPhone.matches;

  let enabled = true;
  const instant = () => !enabled || document.hidden;
  const scale = () => (global.Motion && global.Motion.timeScale) || 1;

  /* ---------- Tokens (CSS es la única fuente) ---------- */
  let cache = null;
  const toMs = (v) => {
    const t = String(v).trim();
    return (t.endsWith('ms') ? parseFloat(t) : parseFloat(t) * 1000) || 0;
  };
  function tokens() {
    if (cache) return cache;
    const cs = getComputedStyle(document.documentElement);
    const get = (n) => cs.getPropertyValue(n).trim();
    const group = (prefix, names, parse = (v) => v) =>
      Object.fromEntries(names.map((n) => [n, parse(get(`--${prefix}-${n}`))]));
    const read = {
      dur: group('dur', ['instant', 'fast', 'med', 'slow', 'exit-fast', 'exit', 'shake', 'flash', 'highlight', 'shimmer'], toMs),
      ease: group('ease', ['out', 'in', 'in-out', 'spring']),
      move: group('move', ['sm', 'md', 'lg']),
      flash: group('flash', ['success', 'error', 'new']),
      scaleFrom: get('--scale-from'),
    };
    if (read.dur.med) cache = read;   // sin motion.css todavía: se vuelve a leer después
    return read;
  }

  /* ---------- Núcleo: Web Animations API ---------- */
  const registry = new WeakMap();   // elemento -> Set de animaciones vivas
  const META = new Set(['offset', 'easing', 'composite']);
  const cssName = (p) => p.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
  const records = (el) => {
    let set = registry.get(el);
    if (!set) registry.set(el, (set = new Set()));
    return set;
  };
  const restore = (el, prop, value) => {
    if (value) el.style.setProperty(cssName(prop), value);
    else el.style.removeProperty(cssName(prop));
  };

  function willChange(el) {
    const props = new Set();
    records(el).forEach((r) => {
      if (!r.finished) r.props.forEach((p) => { if (p === 'transform' || p === 'opacity') props.add(p); });
    });
    if (props.size) {
      if (el._motionWillChange === undefined) el._motionWillChange = el.style.willChange;
      el.style.willChange = [...props].join(', ');
    } else if (el._motionWillChange !== undefined) {
      el.style.willChange = el._motionWillChange;
      delete el._motionWillChange;
    }
  }

  const isAnimating = (el, props) =>
    [...records(el)].some((r) => r.props.some((p) => props.includes(p)));

  /* Detiene un registro. Con `keepProps`, congela el valor actual en esas propiedades
     para que la animación siguiente salga de ahí. */
  function stop(el, record, keepProps, before) {
    records(el).delete(record);
    clearTimeout(record.timer);
    const keeps = record.props.some((p) => keepProps.includes(p));
    if (keeps) {
      try { record.anim.commitStyles(); } catch (e) { /* no se está mostrando */ }
    }
    record.anim.cancel();
    record.props.forEach((p) => {
      if (keepProps.includes(p)) before[p] = record.before[p];
      else if (keeps || record.committed) restore(el, p, record.before[p]);
    });
    record.resolve('interrupted');
  }

  /* Quita animaciones vivas (también las retenidas con hold) y deja el elemento como estaba. */
  function release(el) {
    if (!el) return;
    [...records(el)].forEach((r) => stop(el, r, [], {}));
    willChange(el);
  }

  /* Una animación solo interrumpe a otra que toque la misma propiedad. La promesa
     siempre resuelve con 'done' o 'interrupted'. Con hold: true el estado final se
     conserva hasta release() o hasta otra animación de esa propiedad. */
  function animate(el, keyframes, { dur = 'med', ease = 'out', delay = 0, hold = false } = {}) {
    if (!el || !el.animate) return Promise.resolve('done');
    const frames = [].concat(keyframes).map((f) => ({ ...f }));
    const props = [...new Set(frames.flatMap(Object.keys))].filter((k) => !META.has(k));
    const set = records(el);
    const before = {};
    [...set].forEach((r) => { if (r.props.some((p) => props.includes(p))) stop(el, r, props, before); });
    const committed = Object.keys(before).length > 0;
    props.forEach((p) => { if (!(p in before)) before[p] = el.style.getPropertyValue(cssName(p)); });

    const t = tokens();
    const skip = instant();
    const duration = skip ? 0 : (typeof dur === 'number' ? dur : t.dur[dur] || 0) * scale();
    const wait = skip ? 0 : delay * scale();

    return new Promise((resolve) => {
      const anim = el.animate(frames, {
        duration, delay: wait, easing: t.ease[ease] || ease || 'linear', fill: 'both',
      });
      const record = { anim, props, before, committed, resolve, finished: false, timer: 0 };
      const finish = () => {
        if (record.finished || !set.has(record)) return;
        record.finished = true;
        clearTimeout(record.timer);
        if (!hold) {
          set.delete(record);
          anim.cancel();
          if (record.committed) props.forEach((p) => restore(el, p, before[p]));
        }
        willChange(el);
        resolve('done');
      };
      set.add(record);
      willChange(el);
      anim.finished.then(finish, () => {   // cancelada desde fuera
        if (!set.has(record) || record.finished) return;
        set.delete(record);
        willChange(el);
        resolve('interrupted');
      });
      record.timer = setTimeout(finish, duration + wait + 80);   // respaldo: nunca queda colgada
    });
  }

  /* ---------- Presets (datos) ---------- */
  let presetCache = null;
  function presets() {
    if (presetCache) return presetCache;
    const t = tokens();
    const pair = (from, to, dur = 'med', ease = 'out') => ({
      enter: { from, to, dur, ease },
      leave: { to: from, dur: 'exit', ease: 'in' },
    });
    const shake = {
      keyframes: ['none', 'translateX(-4px)', 'translateX(4px)', 'translateX(-3px)', 'translateX(2px)', 'none']
        .map((transform) => ({ transform })),
      dur: 'shake', ease: 'in-out',
    };
    const flash = { dur: 'flash', ease: 'out' };
    const built = {
      fade: pair({ opacity: 0 }, { opacity: 1 }),
      scale: pair({ opacity: 0, transform: `scale(${t.scaleFrom})` }, { opacity: 1, transform: 'none' }),
      rise: pair({ opacity: 0, transform: `translateY(${t.move.sm})` }, { opacity: 1, transform: 'none' }),
      up: pair({ opacity: 0, transform: `translateY(${t.move.md})` }, { opacity: 1, transform: 'none' }),
      drop: pair({ opacity: 0, transform: `translateY(-${t.move.sm})` }, { opacity: 1, transform: 'none' }),
      sheet: pair({ transform: 'translateY(100%)' }, { transform: 'none' }),
      panelRight: pair({ transform: 'translateX(100%)' }, { transform: 'none' }),
      panelLeft: pair({ transform: 'translateX(-100%)' }, { transform: 'none' }),
      pop: {
        enter: { from: { opacity: 0, transform: 'scale(0.6)' }, to: { opacity: 1, transform: 'none' }, dur: 'med', ease: 'spring' },
        leave: { to: { opacity: 0 }, dur: 'exit-fast', ease: 'in' },
      },
      shake: { enter: shake, leave: shake },
      flash: { enter: flash, leave: flash },
    };
    if (t.dur.med) presetCache = built;
    return built;
  }

  /* play(el, preset, 'enter' | 'leave', { dur, ease, delay, hold, color }) */
  function play(el, name, phase = 'enter', { color = 'new', ...options } = {}) {
    if (!el) return Promise.resolve('done');
    if (reduced() && name !== 'flash') {
      if (name === 'shake') return Promise.resolve('done');
      name = 'fade';
      options.dur = 'fast';
    }
    const spec = presets()[name][phase];
    let frames = spec.keyframes;
    if (name === 'flash') {
      frames = [{ offset: 0, backgroundColor: tokens().flash[color] }];   // termina en el color propio
    } else if (!frames) {
      // Si ya se estaba moviendo, sale del punto actual en vez de reiniciar.
      const fromCurrent = phase === 'leave' || isAnimating(el, Object.keys(spec.to));
      frames = fromCurrent ? [spec.to] : [spec.from, spec.to];
    }
    return animate(el, frames, { dur: spec.dur, ease: spec.ease, ...options });
  }

  /* ---------- Visibilidad ---------- */
  function show(el, display) {
    if (!el) return;
    el.hidden = false;
    if (display !== undefined) el.style.display = display;
    else if (el.style.display === 'none') el.style.display = el._motionDisplay || '';
  }
  function hide(el) {
    if (!el) return;
    if (el.style.display && el.style.display !== 'none') el._motionDisplay = el.style.display;
    el.hidden = true;
    el.style.display = 'none';
  }

  /* Cada enter/leave sube un contador por elemento: un cierre viejo ve que cambió
     y ya no oculta lo que se volvió a abrir. */
  const nextToken = (el) => (el._motionToken = (el._motionToken || 0) + 1);
  const states = new WeakMap();   // 'hidden' | 'entering' | 'visible' | 'leaving'

  /* ---------- Clases CSS (para lo que no tiene preset) ---------- */
  const ANIM_CLASSES = new Set();

  function animationMs(el) {
    const cs = getComputedStyle(el);
    const durs = cs.animationDuration.split(',').map(toMs);
    const delays = cs.animationDelay.split(',').map(toMs);
    return Math.max(0, ...durs.map((d, i) => d + (delays[i] || 0)));
  }

  /* Corre una clase de animación y la limpia al terminar la MÁS LARGA. */
  function run(el, cls, { keep = false } = {}) {
    return new Promise((resolve) => {
      if (!el || instant()) return resolve();
      ANIM_CLASSES.add(cls);
      el.classList.remove(cls);
      void el.offsetWidth;   // reinicia la animación si ya estaba
      el.classList.add(cls);

      const slowed = scale() !== 1;
      if (slowed) {
        el.style.animationDuration = getComputedStyle(el).animationDuration
          .split(',').map((d) => `${toMs(d) * scale()}ms`).join(', ');
      }
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        el.removeEventListener('animationend', onEnd);
        if (slowed) el.style.animationDuration = '';
        if (!keep) el.classList.remove(cls);
        resolve();
      };
      const onEnd = (e) => {
        if (e.target === el && e.elapsedTime * 1000 >= animationMs(el) - 20) finish();
      };
      el.addEventListener('animationend', onEnd);
      setTimeout(finish, animationMs(el) + 50);
    });
  }

  function clearAnim(el) {
    ANIM_CLASSES.forEach((c) => el.classList.remove(c));
  }

  /* Clases de la API que se resuelven con presets (interrumpibles). */
  const CLASS_PRESETS = {
    'm-backdrop-enter': ['fade', 'enter'], 'm-backdrop-leave': ['fade', 'leave'],
    'm-modal-enter': ['scale', 'enter'], 'm-modal-leave': ['scale', 'leave'],
    'm-menu-enter': ['scale', 'enter', { dur: 'fast' }], 'm-menu-leave': ['fade', 'leave', { dur: 'exit-fast' }],
    'm-panel-right-enter': ['panelRight', 'enter'], 'm-panel-right-leave': ['panelRight', 'leave'],
    'm-panel-left-enter': ['panelLeft', 'enter'], 'm-panel-left-leave': ['panelLeft', 'leave'],
    'm-toast-enter': ['up', 'enter'], 'm-toast-leave': ['up', 'leave'],
    'm-sheet-enter': ['sheet', 'enter'], 'm-sheet-leave': ['sheet', 'leave'],
    'm-row-remove': ['fade', 'leave'],
  };
  function presetFor(el, cls) {
    const found = CLASS_PRESETS[cls];
    if (!found) return null;
    const [name, phase, options] = found;
    const asSheet = name === 'scale' && cls.startsWith('m-modal') && el.classList.contains('is-sheet') && isPhone();
    return [asSheet ? 'sheet' : name, phase, options || {}];
  }

  function enter(el, cls, { display } = {}) {
    if (!el) return Promise.resolve();
    const token = nextToken(el);
    clearAnim(el);
    show(el, display);
    states.set(el, 'entering');
    if (cls === 'm-menu-enter') {
      el.style.transformOrigin = getComputedStyle(el).getPropertyValue('--menu-origin').trim() || 'top right';
    }
    const preset = presetFor(el, cls);
    const done = preset ? play(el, preset[0], preset[1], { ...preset[2] }) : run(el, cls);
    return done.then(() => { if (el._motionToken === token) states.set(el, 'visible'); });
  }

  /* Devuelve true si terminó de salir; false si otra animación la interrumpió. */
  async function leave(el, cls, { remove = false, hide: doHide = true } = {}) {
    if (!el) return false;
    const token = nextToken(el);
    clearAnim(el);
    states.set(el, 'leaving');
    const preset = presetFor(el, cls);
    if (preset) await play(el, preset[0], preset[1], { ...preset[2], hold: true });
    else await run(el, cls, { keep: true });
    if (el._motionToken !== token) return false;   // se reabrió a la mitad
    if (remove) el.remove();
    else if (doHide) hide(el);
    el.classList.remove(cls);
    release(el);
    states.set(el, doHide || remove ? 'hidden' : 'visible');
    return true;
  }

  /* ---------- Modales propios ---------- */

  /* Si el disparador es una opción de un menú que se cierra, el origen es el botón del menú. */
  function resolveTrigger(t) {
    if (!t || !t.closest) return t;
    const details = t.closest('details');
    if (details && !t.matches('summary')) {
      const summary = details.querySelector(':scope > summary');
      if (summary) return summary;
    }
    const menu = t.closest('.dropdown-menu');
    const toggle = menu && menu.parentElement.querySelector('[data-bs-toggle="dropdown"]');
    return toggle || t;
  }

  function setOriginFrom(modal, trigger) {
    modal.style.transformOrigin = '';
    if (!trigger || isPhone() || !trigger.getBoundingClientRect) return;
    const t = trigger.getBoundingClientRect();
    const m = modal.getBoundingClientRect();
    if (!t.width && !t.height) return;   // disparador oculto: crece desde el centro
    modal.style.transformOrigin = `${t.left + t.width / 2 - m.left}px ${t.top + t.height / 2 - m.top}px`;
  }

  function openModal(modal, { trigger, backdrop, display, backdropDisplay } = {}) {
    if (!modal) return Promise.resolve();
    const realTrigger = resolveTrigger(trigger || document.activeElement);
    if (backdrop && backdrop !== modal) enter(backdrop, 'm-backdrop-enter', { display: backdropDisplay ?? display });
    const reopening = states.get(modal) === 'leaving';
    show(modal, backdrop && modal !== backdrop ? undefined : display);
    modal.classList.toggle('is-sheet', isPhone());
    if (!reopening) setOriginFrom(modal, realTrigger);
    modal._motionTrigger = realTrigger;
    return enter(modal, 'm-modal-enter');
  }

  async function closeModal(modal, { backdrop } = {}) {
    if (!modal) return;
    modal.classList.toggle('is-sheet', isPhone());
    const [closed] = await Promise.all([
      leave(modal, 'm-modal-leave'),
      backdrop && backdrop !== modal ? leave(backdrop, 'm-backdrop-leave') : null,
    ]);
    if (!closed) return;
    const t = modal._motionTrigger;
    if (t && typeof t.focus === 'function' && document.contains(t)) t.focus({ preventScroll: true });
  }

  /* ---------- Retroalimentación ---------- */
  function saved(el) {
    if (!el) return;
    play(el, 'flash', 'enter', { color: 'success' });
    const check = el.querySelector('.save-check, [data-save-check]');
    if (check) { show(check); play(check, 'pop'); }
  }
  function invalid(el) {   // sacudida (transform) y rojo (background-color) a la vez
    if (!el) return Promise.resolve();
    return Promise.all([play(el, 'shake'), play(el, 'flash', 'enter', { color: 'error' })]);
  }
  function rowAdded(el) {
    if (!el) return Promise.resolve();
    return Promise.all([play(el, 'rise'), play(el, 'flash', 'enter', { color: 'new', dur: 'highlight' })]);
  }

  /* ---------- Cambio de contenido sin recargar ---------- */
  function swap(container, html, direction = 'view') {
    if (!container) return Promise.resolve();
    if (html !== undefined) container.innerHTML = html;
    const cls = direction === 'forward' ? 'm-nav-forward'
              : direction === 'back'    ? 'm-nav-back'
              : 'm-view-enter';
    return run(container, cls);
  }

  /* ---------- Alto ----------
     Única excepción a transform/opacity: para contenido que cambia de golpe dentro de un
     diálogo. No usar en el tablero. Al terminar el elemento vuelve a su alto automático. */
  function height(el, from, to) {
    if (!el || instant() || reduced() || Math.abs(to - from) < 1) return Promise.resolve('done');
    if (el._motionOverflow === undefined) el._motionOverflow = el.style.overflow;
    el.style.overflow = 'hidden';
    return animate(el, [{ height: `${from}px` }, { height: `${to}px` }], { dur: 'med', ease: 'in-out' })
      .then((result) => {
        if (result === 'done') {
          el.style.overflow = el._motionOverflow;
          delete el._motionOverflow;
        }
        return result;
      });
  }

  /* ---------- Contadores ----------
     Cuenta de `desde` a `hasta` en --dur-med. Si llega otro valor a la mitad, quien llama pasa
     como `desde` el número que se está viendo. */
  const counting = new WeakMap();   // elemento -> { hasta, sufijo, raf, timer }

  // Cambia el texto sin reemplazar el nodo: los MutationObserver de hijos no se disparan.
  function write(el, text) {
    if (el.childNodes.length === 1 && el.firstChild.nodeType === 3) {
      if (el.firstChild.data !== text) el.firstChild.data = text;
    } else el.textContent = text;
  }

  function contar(el, desde, hasta, { sufijo = '' } = {}) {
    if (!el) return;
    const running = counting.get(el);
    if (running && running.hasta === hasta && running.sufijo === sufijo) return;   // ya va hacia ahí
    const stopCounting = (state) => {
      cancelAnimationFrame(state.raf);
      clearTimeout(state.timer);
      counting.delete(el);
    };
    if (running) stopCounting(running);
    const final = `${hasta}${sufijo}`;
    const duration = tokens().dur.med * scale();
    if (instant() || reduced() || !duration || !Number.isFinite(desde) || desde === hasta) {
      write(el, final);
      return;
    }
    const state = { hasta, sufijo };
    const finish = () => { stopCounting(state); write(el, final); };
    const start = performance.now();
    const step = (now) => {
      const p = Math.max(0, Math.min(1, (now - start) / duration));
      if (p === 1) { finish(); return; }
      write(el, `${Math.round(desde + (hasta - desde) * (1 - (1 - p) ** 3))}${sufijo}`);
      state.raf = requestAnimationFrame(step);
    };
    counting.set(el, state);
    write(el, `${desde}${sufijo}`);
    state.raf = requestAnimationFrame(step);
    state.timer = setTimeout(finish, duration + 80);   // respaldo si no llegan cuadros
  }

  /* ---------- Acordeones ---------- */
  function toggle(collapsible, force) {
    if (!collapsible) return;
    const open = force !== undefined ? force : !collapsible.classList.contains('is-open');
    collapsible.classList.toggle('is-open', open);
    const btn = collapsible.id && document.querySelector(`[aria-controls="${collapsible.id}"]`);
    if (btn) btn.setAttribute('aria-expanded', String(open));
  }

  /* ---------- Indicador de pestañas (solo transform) ---------- */
  const tabBars = new WeakMap();   // contenedor -> función que recoloca el indicador

  function tabs(container, activeSelector = '.active, [aria-selected="true"]') {
    if (!container) return;
    const known = tabBars.get(container);
    if (known) { known(); return known; }
    let ind = container.querySelector('.tab-indicator');
    if (!ind) {
      ind = document.createElement('span');
      ind.className = 'tab-indicator';
      if (getComputedStyle(container).position === 'static') container.style.position = 'relative';
      container.appendChild(ind);
    }
    const place = () => {
      const active = container.querySelector(activeSelector);
      if (!active) return;
      const c = container.getBoundingClientRect();
      const a = active.getBoundingClientRect();
      ind.style.setProperty('--tab-x', `${a.left - c.left + container.scrollLeft}px`);
      ind.style.setProperty('--tab-w', String(a.width));   // el indicador mide 1px y se escala
    };
    tabBars.set(container, place);
    place();
    container.addEventListener('click', () => requestAnimationFrame(place));
    if (global.ResizeObserver) new ResizeObserver(place).observe(container);
    else global.addEventListener('resize', place);
    return place;
  }

  /* ---------- Pestañas que recargan la página ---------- */
  const pageBars = new WeakSet();

  function pageTabs({ tabs: bar, content, key = 'tabs', linkSelector = 'a', activeSelector = '.active, [aria-selected="true"]' } = {}) {
    if (!bar || pageBars.has(bar)) return;
    pageBars.add(bar);
    const links = () => Array.from(bar.querySelectorAll(linkSelector));
    const activeIdx = () => links().findIndex((l) => l.matches(activeSelector));
    const store = global.sessionStorage;
    const sk = 'motion-tab-' + key;

    let prev = null;
    try { prev = JSON.parse(store.getItem(sk) || 'null'); store.removeItem(sk); } catch (e) { /* sin storage */ }

    const place = tabs(bar, activeSelector);
    const ind = bar.querySelector('.tab-indicator');
    const cur = activeIdx();

    if (prev && prev.idx !== cur && cur >= 0 && Date.now() - prev.t < 15000) {
      if (ind) {   // la línea arranca donde estaba y se desliza a la nueva pestaña
        ind.classList.add('no-transition');
        ind.style.setProperty('--tab-x', prev.x + 'px');
        ind.style.setProperty('--tab-w', String(prev.w));
        void ind.offsetWidth;
        ind.classList.remove('no-transition');
        requestAnimationFrame(place);
      }
      if (content) run(content, cur > prev.idx ? 'm-tab-in-right' : 'm-tab-in-left');
    }

    bar.addEventListener('click', (e) => {
      const link = e.target.closest(linkSelector);
      if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
      const idx = links().indexOf(link);
      if (idx < 0 || idx === cur) return;
      const c = bar.getBoundingClientRect();
      const line = bar.querySelector('.tab-indicator');
      const x = line ? parseFloat(line.style.getPropertyValue('--tab-x')) || 0 : 0;
      const w = line ? parseFloat(line.style.getPropertyValue('--tab-w')) || 0 : 0;
      try { store.setItem(sk, JSON.stringify({ idx: cur, x, w, t: Date.now() })); } catch (err) { /* sin storage */ }
      if (line) {
        const r = link.getBoundingClientRect();
        line.style.setProperty('--tab-x', `${r.left - c.left + bar.scrollLeft}px`);
        line.style.setProperty('--tab-w', String(r.width));
      }
      if (content) run(content, idx > cur ? 'm-tab-out-left' : 'm-tab-out-right', { keep: true });
    });
    global.addEventListener('pageshow', (e) => {   // botón Atrás (bfcache): limpiar la salida
      if (e.persisted && content) content.classList.remove('m-tab-out-left', 'm-tab-out-right');
      if (e.persisted && place) place();
    });
  }

  /* ---------- Barras ---------- */
  function bars(root = document) {
    root.querySelectorAll('.m-bar-fill[data-value]').forEach((bar) => {
      const v = Math.max(0, Math.min(100, parseFloat(bar.dataset.value) || 0)) / 100;
      requestAnimationFrame(() => bar.style.setProperty('--value', v));
    });
  }

  /* ---------- Adaptador de Bootstrap 5.3 (modales con data-motion) ---------- */
  const MODAL = '.modal[data-motion]';
  const dialogOf = (modal) => modal.querySelector(':scope > .modal-dialog');
  const shapeOf = (modal) => (modal.classList.contains('m-sheet') ? 'sheet' : 'scale');
  let patched = false;

  function closeBootstrapModal(modal) {
    const token = nextToken(modal);
    modal._motionClosing = true;
    Promise.all([
      play(dialogOf(modal), shapeOf(modal), 'leave', { hold: true }),
      play(modal._motionBackdrop, 'fade', 'leave', { hold: true }),
    ]).then(() => {
      if (modal._motionToken !== token || !modal._motionClosing) return;   // se reabrió
      modal._motionClosing = false;
      modal._motionLetClose = true;
      global.bootstrap.Modal.getInstance(modal)?.hide();
      modal._motionLetClose = false;
    });
  }

  function reopenBootstrapModal(modal) {
    nextToken(modal);
    modal._motionClosing = false;
    play(dialogOf(modal), shapeOf(modal), 'enter');
    play(modal._motionBackdrop, 'fade', 'enter');
    modal.focus({ preventScroll: true });
  }

  function cleanBootstrapModal(modal) {
    modal._motionClosing = false;
    modal._motionObserver?.disconnect();
    const dialog = dialogOf(modal);
    release(dialog);
    if (dialog) dialog.style.transformOrigin = '';
    release(modal._motionBackdrop);
    modal.classList.remove('m-sheet');
  }

  /* Con modales apilados (ticket + cobro, nota + vista previa) solo desenfoca el de arriba:
     el de mayor z-index y, a igualdad, el que va después en el documento. */
  function blurOnlyTop() {
    const z = (m) => Number(getComputedStyle(m).zIndex) || 0;
    const open = [...document.querySelectorAll('.modal.show')];
    const top = open.reduce((best, m) => (!best || z(m) >= z(best) ? m : best), null);
    document.querySelectorAll('.modal').forEach((m) => {
      m.classList.toggle('m-sin-desenfoque', m !== top && m.classList.contains('show'));
    });
  }

  function bootstrap() {
    const Modal = global.bootstrap && global.bootstrap.Modal;
    if (!Modal || patched) return;
    patched = true;

    const originalShow = Modal.prototype.show;
    Modal.prototype.show = function (relatedTarget) {
      const modal = this._element;
      // Con el cierre a la mitad Bootstrap aún lo cree abierto y su show() no hace nada.
      if (modal._motionClosing) { reopenBootstrapModal(modal); return; }
      const wasShown = this._isShown;
      // El fondo se marca ANTES de insertarse: Bootstrap mide su transición al mostrarlo y,
      // si aún la tuviera, el diálogo aparecería después del fondo. (_backdrop es de 5.3.)
      const backdrop = modal.matches(MODAL) ? this._backdrop?._getElement?.() : null;
      backdrop?.classList.add('m-backdrop');
      originalShow.call(this, relatedTarget);
      if (wasShown || !this._isShown || !backdrop?.isConnected) return;
      modal._motionBackdrop = backdrop;
      release(backdrop);
      play(backdrop, 'fade', 'enter');
    };

    // Todos los modales, lleven o no data-motion.
    document.addEventListener('shown.bs.modal', blurOnlyTop);
    document.addEventListener('hidden.bs.modal', blurOnlyTop);

    document.addEventListener('show.bs.modal', (e) => {
      const modal = e.target;
      if (!modal.matches(MODAL) || e.defaultPrevented) return;
      // data-motion="centro": crece desde el centro, también en el teléfono.
      const centered = modal.dataset.motion === 'centro';
      modal.classList.toggle('m-sheet', !centered && isPhone());
      const trigger = centered ? null : resolveTrigger(e.relatedTarget);
      modal._motionObserver?.disconnect();
      // Se anima en cuanto Bootstrap pone .show: antes del primer pintado.
      modal._motionObserver = new MutationObserver(() => {
        if (!modal.classList.contains('show')) return;
        modal._motionObserver.disconnect();
        const dialog = dialogOf(modal);
        if (!dialog) return;
        release(dialog);
        setOriginFrom(dialog, trigger);
        play(dialog, shapeOf(modal), 'enter');
      });
      modal._motionObserver.observe(modal, { attributes: true, attributeFilter: ['class'] });
    });

    document.addEventListener('hide.bs.modal', (e) => {
      const modal = e.target;
      if (!modal.matches(MODAL) || modal._motionLetClose) return;
      if (modal._motionClosing) { e.preventDefault(); return; }
      if (e.defaultPrevented || instant()) return;
      e.preventDefault();
      closeBootstrapModal(modal);
    });

    // Fondo estático: Bootstrap avisa que no cierra con un rebote, que aquí se conserva.
    document.addEventListener('hidePrevented.bs.modal', (e) => {
      if (!e.target.matches(MODAL) || reduced()) return;
      animate(dialogOf(e.target), [{ transform: 'none' }, { transform: 'scale(1.02)' }, { transform: 'none' }],
        { dur: 'med', ease: 'in-out' });
    });

    document.addEventListener('hidden.bs.modal', (e) => {
      if (e.target.matches(MODAL)) cleanBootstrapModal(e.target);
    });
  }

  /* ---------- Tablero de pedidos ----------
     Las tarjetas se reemplazan por nodos nuevos: todo se empareja por data-id-pedido.
     Aquí no se escribe nada en la tarjeta (ni estilos ni clases): el tablero la copia
     justo después de cambiarla y la copia arrastraría una animación a medias. */
  const TARJETAS = '.card-pedido[data-id-pedido]';
  const DESPLAZAMIENTO_MINIMO = 5;   // px; menos que esto no se nota y evita temblores
  const moving = new WeakMap();      // tarjeta -> animación de desplazamiento
  const flying = new Map();          // id -> copia que está cruzando de columna

  /* Animación sin rastro en el DOM. Devuelve null si no se debe animar. */
  function light(el, frames, { dur = 'med', ease = 'out', delay = 0, fill = 'backwards' } = {}) {
    if (!el || !el.animate || instant()) return null;
    const t = tokens();
    return el.animate(frames, {
      duration: (t.dur[dur] || 0) * scale(), delay: delay * scale(), easing: t.ease[ease] || ease, fill,
    });
  }

  function inView(rect, card) {
    if (!rect.width || !rect.height) return false;
    let top = 0, bottom = global.innerHeight, left = 0, right = global.innerWidth;
    const box = card.closest('.contenedor-tarjetas');
    if (box && getComputedStyle(box).overflowY !== 'visible') {
      const c = box.getBoundingClientRect();
      top = Math.max(top, c.top); bottom = Math.min(bottom, c.bottom);
      left = Math.max(left, c.left); right = Math.min(right, c.right);
    }
    return rect.bottom > top && rect.top < bottom && rect.right > left && rect.left < right;
  }

  const columnOf = (card) => card.closest('.columna-kanban')?.dataset.col;
  const columnWidths = (root) => root.style.getPropertyValue('--cols');

  /* Foto del tablero antes de un cambio: id -> { el, col, rect, visible }. */
  function medir(root) {
    const map = new Map();
    if (!root) return map;
    root.querySelectorAll(TARJETAS).forEach((el) => {
      const id = el.dataset.idPedido;
      const flight = flying.get(id);
      const rect = (flight ? flight.copy : el).getBoundingClientRect();
      flight?.end();
      map.set(id, {
        el, col: columnOf(el), rect: rect.width ? rect : null,
        visible: flight ? true : inView(rect, el),
      });
    });
    map.columnWidths = columnWidths(root);
    return map;
  }

  function copyOf(node, rect, width) {
    const copy = node.cloneNode(true);
    [copy, ...copy.querySelectorAll('[id]')].forEach((n) => n.removeAttribute('id'));
    copy.classList.remove('card-pedido');   // que el tablero no la cuente como tarjeta
    copy.classList.add('m-copia');
    copy.removeAttribute('data-id-pedido');
    copy.setAttribute('aria-hidden', 'true');
    copy.setAttribute('inert', '');
    Object.assign(copy.style, {
      position: 'fixed', left: `${rect.left}px`, top: `${rect.top}px`, width: `${width || rect.width}px`,
      margin: '0', zIndex: '1019', pointerEvents: 'none', transition: 'none', display: '', visibility: '',
    });
    document.body.appendChild(copy);
    return copy;
  }

  /* Quita `copy` cuando termine su animación (o si esta nunca avisa). */
  function whenDone(animation, done) {
    animation.finished.then(done, done);
    setTimeout(done, animation.effect.getComputedTiming().endTime + 80);
  }

  function enterCard(el, delay = 0) {
    // Sin estado final: termina en la opacidad propia (las entregadas van atenuadas).
    const animation = reduced()
      ? light(el, [{ offset: 0, opacity: 0 }], { dur: 'fast', delay })
      : light(el, [{ offset: 0, opacity: 0, transform: `translateY(${tokens().move.sm})` }], { delay });
    if (animation) moving.set(el, animation);
    return animation;
  }

  function slide(el, dx, dy) {
    const move = light(el, [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'none' }], { ease: 'in-out' });
    if (move) moving.set(el, move);
  }

  /* Cruzar de columna: la columna recorta, así que viaja una copia fija. */
  function fly(card, id, from, to) {
    const copy = copyOf(card, from, to.width);
    const move = light(copy, [
      { transform: 'none' },
      { transform: `translate(${to.left - from.left}px, ${to.top - from.top}px)` },
    ], { ease: 'in-out', fill: 'forwards' });
    if (!move) { copy.remove(); return; }
    const hidden = light(card, [{ visibility: 'hidden' }, { visibility: 'hidden' }], { fill: 'forwards' });
    let ended = false;
    const end = () => {
      if (ended) return;
      ended = true;
      copy.remove();
      hidden?.cancel();
      if (flying.get(id)?.copy === copy) flying.delete(id);
    };
    flying.set(id, { copy, end });
    whenDone(move, end);
  }

  /* Desvanece una copia donde estaba una tarjeta que ya se quitó. */
  function ghostOut(rect, source, { zIndex } = {}) {
    if (!rect || !source || instant()) return;
    let node = source;
    if (typeof source === 'string') {
      const template = document.createElement('template');
      template.innerHTML = source.trim();
      node = template.content.firstElementChild;
    }
    const copy = copyOf(node, rect);
    if (zIndex) copy.style.zIndex = zIndex;
    const out = light(copy, [{ opacity: 0 }], { dur: 'exit', ease: 'in', fill: 'forwards' });
    if (out) whenDone(out, () => copy.remove());
    else copy.remove();
  }

  /* Anima el tablero desde la foto `antes` hasta como está ahora. */
  function flip(antes, root) {
    if (!antes || !root || instant()) return;
    // Si las columnas cambian de ancho (con su propia transición) las posiciones aún no son finales.
    const resizing = antes.columnWidths !== columnWidths(root);
    const cards = [...root.querySelectorAll(TARJETAS)];
    cards.forEach((el) => moving.get(el)?.cancel());
    cards.forEach((el) => {
      const id = el.dataset.idPedido;
      const prev = antes.get(id);
      const rect = el.getBoundingClientRect();
      const visible = inView(rect, el);
      if (!prev) {
        if (visible) enterCard(el);
        return;
      }
      if (!prev.visible && !visible) return;

      if (prev.col !== columnOf(el)) {
        if (!visible) ghostOut(prev.rect, prev.el);   // destino oculto (teléfono) o fuera de la vista
        else if (!prev.visible) enterCard(el);
        else if (reduced() || resizing) { ghostOut(prev.rect, prev.el); enterCard(el); }
        else fly(el, id, prev.rect, rect);
        return;
      }
      if (resizing || reduced() || !prev.rect || !rect.width) return;
      const dx = prev.rect.left - rect.left;
      const dy = prev.rect.top - rect.top;
      if (Math.abs(dx) < DESPLAZAMIENTO_MINIMO && Math.abs(dy) < DESPLAZAMIENTO_MINIMO) return;
      slide(el, dx, dy);
    });
  }

  /* Filtrar u ordenar: aplica `cambio` al momento y anima después. Las tarjetas ocultas siguen
     en el DOM (display: none). Con soloEntradas (buscador) solo se funden las que aparecen. */
  const MAX_REORDENADAS = 30;      // por columna: con más cambios juntos, esa columna no se anima
  const Z_BAJO_MENUS = '999';      // la copia que sale no debe tapar el menú de filtros (1000)

  function reordenar(root, cambio, { soloEntradas = false } = {}) {
    if (!root || instant()) { cambio(); return; }
    const antes = medir(root);
    cambio();
    const cards = [...root.querySelectorAll(TARJETAS)];
    cards.forEach((el) => moving.get(el)?.cancel());
    const columnas = new Map();   // columna -> { cambian, entran, salen, mueven }
    cards.forEach((el) => {
      const col = columnOf(el);
      if (!columnas.has(col)) columnas.set(col, { cambian: 0, entran: [], salen: [], mueven: [] });
      const grupo = columnas.get(col);
      const prev = antes.get(el.dataset.idPedido);
      const rect = el.getBoundingClientRect();
      const estaba = !!prev?.rect;
      const esta = rect.width > 0;
      if (!estaba && !esta) return;
      const dx = estaba && esta ? prev.rect.left - rect.left : 0;
      const dy = estaba && esta ? prev.rect.top - rect.top : 0;
      const movida = Math.abs(dx) >= DESPLAZAMIENTO_MINIMO || Math.abs(dy) >= DESPLAZAMIENTO_MINIMO;
      if (estaba && esta && (soloEntradas || !movida)) return;
      grupo.cambian += 1;
      const visible = esta && inView(rect, el);
      if (visible && estaba && prev.visible) grupo.mueven.push([el, dx, dy]);
      else if (visible) grupo.entran.push(el);
      else if (estaba && prev.visible) grupo.salen.push(prev);
    });
    const animables = [...columnas.values()].filter((g) => g.cambian <= MAX_REORDENADAS);
    const entran = animables.flatMap((g) => g.entran);
    if (soloEntradas) {
      entran.forEach((el) => {
        const fade = light(el, [{ offset: 0, opacity: 0 }], { dur: 'fast' });
        if (fade) moving.set(el, fade);
      });
      return;
    }
    animables.forEach((g) => stagger(g.entran));   // cada columna con su propia cascada
    // Si las columnas cambian de ancho, las posiciones aún no son finales: solo las entradas.
    if (antes.columnWidths !== columnWidths(root)) return;
    animables.forEach(({ salen, mueven }) => {
      salen.forEach((prev) => ghostOut(prev.rect, prev.el, { zIndex: Z_BAJO_MENUS }));
      if (!reduced()) mueven.forEach(([el, dx, dy]) => slide(el, dx, dy));
    });
  }

  /* Destello solo para lo que cambió otra persona. */
  function attention(el, origen) {
    if (origen !== 'remoto') return;
    light(el, [{ offset: 0, backgroundColor: tokens().flash.new }], { dur: 'highlight' });
  }

  /* Las primeras `max` entran una tras otra; el resto, sin retraso. En las tarjetas del
     tablero no escribe nada (ver arriba) y siempre usan su propia entrada. */
  function stagger(elements, preset = 'rise', { paso = 40, max = 6 } = {}) {
    return Promise.all([...elements].map((el, i) => {
      const delay = i < max ? i * paso : 0;
      if (!el.matches(TARJETAS)) return play(el, preset, 'enter', { delay });
      return enterCard(el, delay)?.finished.catch(() => {});
    }));
  }

  global.Motion = {
    timeScale: 1,
    on() { enabled = true; },
    off() { enabled = false; },
    get tokens() { return tokens(); },
    get presets() { return presets(); },
    animate, play, release,
    run, enter, leave, show, hide, openModal, closeModal,
    saved, invalid, rowAdded, swap, toggle, height, contar, tabs, pageTabs, bars,
    reduced, isPhone, bootstrap,
    medir, flip, ghostOut, reordenar, attention, stagger,
  };
})(window);
