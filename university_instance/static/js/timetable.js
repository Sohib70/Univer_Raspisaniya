/* Timetable screen controller.
 *
 * - filters / search / mode / version: one GET form. Every change is fetched as an HTML partial (X-Requested-With) and swapped
 *   into [data-tt-result]; the URL is updated with history.replaceState. Without JS the same form is a plain GET.
 * - searchable entity picker: progressive enhancement of the native <select name="entity">.
 * - print / export buttons always reflect the current query string.
 * - manual editing (only rendered for users with schedule.edit on an editable version): modal form, drag and drop,
 *   add lesson, delete. All of them call the same server endpoints; a refused change shows the validator's messages.
 */
(() => {
  'use strict';
  const U = window.UniSchedule;
  const root = document.querySelector('[data-tt]');
  if (!U || !root) return;
  const { $, $$, esc, toast, confirmBox, busy, csrf } = U;
  const form = $('[data-tt-form]', root);
  const result = $('[data-tt-result]', root);
  const modeInput = $('[data-tt-mode]', root);
  const entitySelect = $('[data-tt-entity]', root);
  const entityField = $('[data-tt-entity-field]', root);
  let timer = null, seq = 0, controller = null;

  /* ------------------------------------------------------------------------------ query + AJAX */
  function params() {
    const p = new URLSearchParams();
    if (!form) return p;
    new FormData(form).forEach((v, k) => { v = String(v).trim(); if (v !== '') p.append(k, v); });
    return p;
  }

  function syncExports(qs, mode) {
    $$('[data-tt-export]', root).forEach((a) => {
      const p = new URLSearchParams(qs || '');
      if (a.dataset.all) { p.delete('entity'); p.set('all', '1'); }
      const s = p.toString();
      a.href = a.dataset.base + (s ? '?' + s : '');
    });
    const all = $('[data-tt-export-all]', root);
    if (all) {
      all.hidden = !mode || mode === 'week';
      // the translated phrases for this view mode come from the server (data attributes of the meta element)
      const m = ($('[data-tt-meta]', result) || { dataset: {} }).dataset;
      $$('[data-tt-all-text]', all).forEach((n) => { if (m.allText) n.textContent = m.allText; });
      $$('[data-tt-one-pdf]', all).forEach((n) => { if (m.onePdf) n.textContent = m.onePdf; });
      $$('[data-tt-one-xlsx]', all).forEach((n) => { if (m.oneXlsx) n.textContent = m.oneXlsx; });
    }
  }

  function afterRender() {
    const meta = $('[data-tt-meta]', result);
    if (!meta) return;
    const mode = meta.dataset.mode || 'week';
    if (modeInput) modeInput.value = mode === 'week' ? '' : mode;
    $$('[data-tt-modes] a', root).forEach((a) => {
      const on = a.dataset.mode === mode;
      a.classList.toggle('active', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
      const p = params(); p.delete('entity'); p.delete('mode'); p.delete('focus');
      if (a.dataset.mode !== 'week') p.set('mode', a.dataset.mode);
      a.href = '?' + p.toString();
    });
    const tpl = $('template[data-tt-options]', result);
    if (entitySelect && tpl) {
      entitySelect.innerHTML = tpl.innerHTML;
      entitySelect.value = meta.dataset.entity || '';
      if (entityField) entityField.hidden = mode === 'week';
      const label = $('[data-tt-entity-label]', root);
      if (label && meta.dataset.label) label.textContent = meta.dataset.label;
      buildCombo();
    }
    syncExports(meta.dataset.qs || '', mode);
    root.dataset.version = meta.dataset.version || '';
    const focus = $('.tl-card.is-focus, .tl-ag-item.is-focus', result);
    if (focus && focus.scrollIntoView) focus.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }

  async function load() {
    const qs = params().toString();
    const mine = ++seq;
    if (controller) controller.abort();
    controller = new AbortController();
    result.classList.add('is-loading');
    result.setAttribute('aria-busy', 'true');
    try {
      const res = await fetch(root.dataset.url + (qs ? '?' + qs : ''), {
        headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin', signal: controller.signal });
      if (res.status === 401) { location.href = '/login/?next=' + encodeURIComponent(location.pathname + location.search); return; }
      if (!res.ok) { toast('error', res.status === 403 ? gettext('You do not have access to this timetable.') : gettext('Could not load the timetable.')); return; }
      const html = await res.text();
      if (mine !== seq) return;
      result.innerHTML = html;
      afterRender();
      history.replaceState(null, '', qs ? '?' + qs : location.pathname);
    } catch (err) {
      if (err.name !== 'AbortError') toast('error', gettext('Could not load the timetable. Check your connection and try again.'));
    } finally {
      if (mine === seq) { result.classList.remove('is-loading'); result.removeAttribute('aria-busy'); }
    }
  }
  const reload = () => load();

  if (form) {
    form.addEventListener('submit', (e) => { e.preventDefault(); load(); });
    form.addEventListener('input', (e) => {
      if (e.target.matches('[data-tt-search]')) { clearTimeout(timer); timer = setTimeout(load, 280); }
    });
    form.addEventListener('change', (e) => {
      if (e.target.matches('[data-tt-semester]')) {      // another semester: its versions are different, so start fresh
        const p = new URLSearchParams({ semester: e.target.value });
        location.href = root.dataset.url + '?' + p.toString();
        return;
      }
      if (e.target.matches('[data-tt-live], [data-tt-entity]')) load();
    });
  }
  root.addEventListener('click', (e) => {
    const modeLink = e.target.closest('[data-tt-modes] a');
    if (modeLink) {
      e.preventDefault();
      if (modeInput) modeInput.value = modeLink.dataset.mode === 'week' ? '' : modeLink.dataset.mode;
      if (entitySelect) entitySelect.value = '';
      if (entityField) entityField.hidden = modeLink.dataset.mode === 'week';
      $$('[data-tt-modes] a', root).forEach((a) => a.classList.toggle('active', a === modeLink));
      load();
      return;
    }
    if (e.target.closest('[data-tt-reset]')) {
      e.preventDefault();
      if (form) { ['q', 'day', 'kind'].forEach((n) => { const f = form.elements[n]; if (f) f.value = ''; }); }
      load();
      return;
    }
    if (e.target.closest('[data-tt-print]')) { window.print(); return; }
    const stack = e.target.closest('[data-stack]');
    if (stack) { openStack(stack); return; }
    const edit = e.target.closest('[data-edit-session]');
    if (edit) { e.preventDefault(); hideModal('ttStackModal'); openEdit(edit.dataset.editSession); return; }
    if (e.target.closest('[data-add-session]')) { openAdd(); return; }
    const card = e.target.closest('.tl-card[draggable="true"]');
    if (card) openEdit(card.dataset.session);
  });
  root.addEventListener('keydown', (e) => {
    const card = e.target.closest && e.target.closest('.tl-card[draggable="true"]');
    if (card && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openEdit(card.dataset.session); }
  });

  /* ------------------------------------------------------------------------------ searchable entity picker */
  let combo = null;
  function closeCombo() {
    if (!combo) return;
    $('.tl-combo-panel', combo).hidden = true;
    $('.tl-combo-btn', combo).setAttribute('aria-expanded', 'false');
  }
  function buildCombo() {
    if (!entitySelect) return;
    if (combo) { combo.remove(); combo = null; }
    const opts = Array.from(entitySelect.options);
    if (opts.length < 2) { entitySelect.classList.remove('tl-native-hidden'); return; }
    entitySelect.classList.add('tl-native-hidden');
    entitySelect.tabIndex = -1;
    combo = document.createElement('div');
    combo.className = 'tl-combo';
    const selected = () => entitySelect.options[entitySelect.selectedIndex];
    combo.innerHTML = `<button type="button" class="form-select tl-combo-btn" id="tt-entity-btn" aria-haspopup="listbox" aria-expanded="false"><span></span></button>` +
      `<div class="tl-combo-panel" hidden><input type="search" class="form-control" placeholder="${esc(gettext('Type to search…'))}" aria-label="${esc(gettext('Search the list'))}" autocomplete="off">` +
      `<ul class="tl-combo-list" role="listbox" tabindex="-1"></ul></div>`;
    entitySelect.after(combo);
    const label = document.querySelector('label[for="tt-entity"]');
    if (label) label.setAttribute('for', 'tt-entity-btn');
    const btn = $('.tl-combo-btn', combo), panel = $('.tl-combo-panel', combo), input = $('input', panel), list = $('ul', panel);
    const paint = () => {
      const s = selected();
      btn.classList.toggle('is-placeholder', !s || s.value === '');
      $('span', btn).textContent = s ? s.textContent : '';
    };
    let active = -1;
    const render = () => {
      const needle = input.value.trim().toLowerCase();
      const items = opts.filter((o) => o.value !== '' && o.textContent.toLowerCase().includes(needle));
      list.innerHTML = items.length ? items.map((o) => `<li role="option" data-value="${esc(o.value)}" aria-selected="${o.selected}">${esc(o.textContent)}</li>`).join('')
        : `<li class="tl-combo-empty">${esc(gettext('No matches'))}</li>`;
      active = -1;
    };
    const setActive = (i) => {
      const lis = $$('li[data-value]', list);
      if (!lis.length) return;
      active = (i + lis.length) % lis.length;
      lis.forEach((li, k) => li.classList.toggle('is-active', k === active));
      lis[active].scrollIntoView({ block: 'nearest' });
    };
    const choose = (value) => {
      entitySelect.value = value;
      paint(); closeCombo(); btn.focus();
      entitySelect.dispatchEvent(new Event('change', { bubbles: true }));
    };
    const open = () => { panel.hidden = false; btn.setAttribute('aria-expanded', 'true'); input.value = ''; render(); input.focus(); };
    btn.addEventListener('click', () => (panel.hidden ? open() : closeCombo()));
    btn.addEventListener('keydown', (e) => { if (e.key === 'ArrowDown' || e.key === 'Enter') { e.preventDefault(); open(); } });
    input.addEventListener('input', render);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); setActive(active + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(active - 1); }
      else if (e.key === 'Enter') { e.preventDefault(); const li = $$('li[data-value]', list)[Math.max(active, 0)]; if (li) choose(li.dataset.value); }
      else if (e.key === 'Escape') { closeCombo(); btn.focus(); }
    });
    list.addEventListener('click', (e) => { const li = e.target.closest('li[data-value]'); if (li) choose(li.dataset.value); });
    paint();
    if (!selected() || selected().value === '') setTimeout(() => { if (document.activeElement === document.body) btn.focus({ preventScroll: true }); }, 0);
  }
  document.addEventListener('click', (e) => { if (combo && !combo.contains(e.target)) closeCombo(); });
  buildCombo();
  { const m = ($('[data-tt-meta]', result) || { dataset: {} }).dataset; syncExports(m.qs || '', m.mode || 'week'); }
  afterRender();

  /* ------------------------------------------------------------------------------ helpers for modals */
  const modals = {};
  function modalOf(id) {
    const el = document.getElementById(id);
    if (!el) return null;
    if (!modals[id]) modals[id] = new bootstrap.Modal(el);
    return modals[id];
  }
  function hideModal(id) { const m = modals[id]; if (m) m.hide(); }
  /* URL templates look like /versions/7/sessions/0/form/ : the 0 is the lesson id placeholder (not the end of the path). */
  const fill = (tpl, id) => (tpl || '').replace(/\/sessions\/0\//, `/sessions/${id}/`);
  const skeleton = '<div class="p-4"><div class="skeleton mb-3" style="height:2.4rem"></div><div class="skeleton mb-3" style="height:2.4rem"></div><div class="skeleton" style="height:2.4rem"></div></div>';

  function openStack(btn) {
    const tpl = $('template.tl-stack-items', btn);
    const m = modalOf('ttStackModal');
    if (!tpl || !m) return;
    $('#ttStackTitle').textContent = tpl.dataset.title || gettext('Lessons');
    $('[data-tt-stack-body]').innerHTML = '';
    $('[data-tt-stack-body]').append(tpl.content.cloneNode(true));
    m.show();
  }

  function messageOf(text) { try { return JSON.parse(text).message || ''; } catch (_) { return ''; } }
  async function getHtml(url) {
    const res = await fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' });
    if (res.status === 401) { location.href = '/login/?next=' + encodeURIComponent(location.pathname + location.search); throw new Error('auth'); }
    return { ok: res.ok, status: res.status, html: await res.text() };
  }
  async function postForm(url, data) {
    const res = await fetch(url, { method: 'POST', body: data, credentials: 'same-origin',
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': csrf() } });
    if (res.status === 401) { location.href = '/login/?next=' + encodeURIComponent(location.pathname + location.search); throw new Error('auth'); }
    let body = {};
    try { body = await res.json(); } catch (_) { body = { ok: false, message: gettext('Unexpected answer from the server.') }; }
    return { ok: res.ok, status: res.status, body };
  }
  function conflictList(errors) {
    return '<ul>' + errors.map((e) => `<li><b>${esc(e.title || gettext('Rule'))}</b>: ${esc(e.message)}</li>`).join('') + '</ul>';
  }
  function showConflicts(box, body) {
    if (!box) return;
    box.innerHTML = `<h4><i class="bi bi-exclamation-octagon-fill"></i> ${esc(gettext('This change breaks the timetable rules, so nothing was saved'))}</h4>${conflictList(body.errors || [{ message: body.message }])}`;
    box.hidden = false;
    box.scrollIntoView({ block: 'nearest' });
  }

  /* ------------------------------------------------------------------------------ edit one lesson (modal) */
  async function openEdit(id) {
    if (!root.dataset.sessionUrl) return;
    const m = modalOf('ttEditModal');
    const frame = $('#ttEditModal [data-tt-modal-frame]');
    frame.innerHTML = skeleton;
    m.show();
    try {
      const r = await getHtml(fill(root.dataset.sessionUrl, id));
      if (!r.ok) { m.hide(); toast('error', r.status === 403 ? gettext('You cannot edit this lesson.') : (r.status === 404 ? gettext('That lesson no longer exists.') : (messageOf(r.html) || gettext('Could not open the lesson.')))); if (r.status === 404) reload(); return; }
      frame.innerHTML = r.html;
      const f = $('select', frame); if (f) setTimeout(() => f.focus(), 250);
    } catch (_) { m.hide(); }
  }

  document.addEventListener('submit', async (e) => {
    const f = e.target.closest('[data-tt-edit-form], [data-tt-add-form]');
    if (!f) return;
    e.preventDefault();
    const btn = $('[type=submit]', f);
    const box = $('[data-tt-conflicts]', f);
    if (box) box.hidden = true;
    busy(btn, true);
    try {
      const r = await postForm(f.getAttribute('action'), new FormData(f));
      if (r.ok && r.body.ok) {
        hideModal('ttEditModal'); hideModal('ttAddModal');
        toast(r.body.status === 'DRAFT' ? 'warning' : 'success', r.body.message || gettext('Saved.'));
        reload();
      } else if (r.status === 409 && r.body.conflict) {
        toast('error', gettext('Change refused: it would break a timetable rule.'));
        showConflicts(box, r.body);
      } else {
        toast('error', r.body.message || gettext('Could not save the change.'));
        if (r.status === 404 || r.status === 409) reload();
      }
    } catch (_) { /* auth redirect */ } finally { busy(btn, false); }
  });

  document.addEventListener('click', async (e) => {
    const del = e.target.closest('[data-tt-delete]');
    if (del) {
      e.preventDefault();
      const ok = await confirmBox({ title: gettext('Delete this lesson?'), text: del.dataset.name || gettext('The lesson is removed from this version. You can place it again with Add lesson.'), confirm: gettext('Delete'), danger: true });
      if (!ok) return;
      busy(del, true);
      try {
        const r = await postForm(del.dataset.ttDelete, new FormData());
        if (r.ok && r.body.ok) { hideModal('ttEditModal'); toast('success', r.body.message || gettext('Lesson deleted.')); reload(); }
        else toast('error', r.body.message || gettext('Could not delete the lesson.'));
      } finally { busy(del, false); }
      return;
    }
    const place = e.target.closest('[data-tt-place]');
    if (place) {
      e.preventDefault();
      const li = place.closest('li');
      const box = $('.tl-unplaced-form', li);
      $$('#ttAddModal .tl-unplaced li.open').forEach((o) => { if (o !== li) o.classList.remove('open'); });
      li.classList.toggle('open');
      if (!li.classList.contains('open') || box.dataset.loaded) return;
      box.innerHTML = '<div class="skeleton" style="height:2.4rem"></div>';
      const r = await getHtml(place.dataset.ttPlace);
      box.innerHTML = r.ok ? r.html : '<p class="text-danger mb-0">' + esc(gettext('Could not load the form.')) + '</p>';
      if (r.ok) box.dataset.loaded = '1';
    }
  });

  /* ------------------------------------------------------------------------------ add a lesson */
  async function openAdd() {
    if (!root.dataset.addUrl) return;
    const m = modalOf('ttAddModal');
    const frame = $('#ttAddModal [data-tt-modal-frame]');
    frame.innerHTML = skeleton;
    m.show();
    try {
      const r = await getHtml(root.dataset.addUrl);
      if (!r.ok) { m.hide(); toast('error', messageOf(r.html) || gettext('Could not load the list of lessons to place.')); return; }
      frame.innerHTML = r.html;
    } catch (_) { m.hide(); }
  }

  /* ------------------------------------------------------------------------------ drag and drop */
  let drag = null, ghost = null;
  const cellHeight = () => { const c = $('.tl-cell', root); return c ? c.getBoundingClientRect().height : 104; };
  const slotCount = () => parseInt(($('[data-board]', root) || { dataset: {} }).dataset.slotCount || '0', 10);
  function clearDrag() {
    if (drag && drag.el) drag.el.classList.remove('is-dragging');
    if (ghost) { ghost.remove(); ghost = null; }
    $$('.tl-day.drop-day', root).forEach((d) => d.classList.remove('drop-day'));
    drag = null;
  }
  const targetOf = (dayEl, clientY) => {
    const rowH = cellHeight();
    const slot = Math.floor((clientY - dayEl.getBoundingClientRect().top) / rowH) + 1;
    return { start: slot - drag.grab, rowH };
  };

  root.addEventListener('dragstart', (e) => {
    const card = e.target.closest && e.target.closest('.tl-card[draggable="true"]');
    if (!card) return;
    const rowH = cellHeight();
    drag = { id: card.dataset.session, el: card, span: parseInt(card.dataset.span, 10) || 1, day: card.dataset.day, start: parseInt(card.dataset.start, 10),
      grab: Math.max(0, Math.min((parseInt(card.dataset.span, 10) || 1) - 1, Math.floor((e.clientY - card.getBoundingClientRect().top) / rowH))) };
    e.dataTransfer.effectAllowed = 'move';
    try { e.dataTransfer.setData('text/plain', String(drag.id)); } catch (_) { /* old browsers */ }
    setTimeout(() => { if (drag) card.classList.add('is-dragging'); }, 0);
  });
  root.addEventListener('dragover', (e) => {
    const dayEl = drag && e.target.closest && e.target.closest('.tl-day');
    if (!dayEl) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    const { start, rowH } = targetOf(dayEl, e.clientY);
    const bad = start < 1 || start + drag.span - 1 > slotCount();
    if (!ghost) { ghost = document.createElement('div'); ghost.className = 'tl-ghost'; }
    if (ghost.parentNode !== dayEl) dayEl.appendChild(ghost);
    ghost.classList.toggle('bad', bad);
    const from = Math.max(1, start), to = Math.min(slotCount(), start + drag.span - 1);
    ghost.style.top = `${(from - 1) * rowH + 3}px`;
    ghost.style.height = `${Math.max(1, to - from + 1) * rowH - 6}px`;
    $$('.tl-day.drop-day', root).forEach((d) => { if (d !== dayEl) d.classList.remove('drop-day'); });
    dayEl.classList.add('drop-day');
  });
  root.addEventListener('drop', async (e) => {
    const dayEl = drag && e.target.closest && e.target.closest('.tl-day');
    if (!dayEl) return;
    e.preventDefault();
    const { start } = targetOf(dayEl, e.clientY);
    const move = { id: drag.id, day: dayEl.dataset.day, start, same: dayEl.dataset.day === drag.day && start === drag.start, span: drag.span };
    clearDrag();
    if (move.same) return;
    if (start < 1 || start + move.span - 1 > slotCount()) { toast('error', gettext('The lesson does not fit there: it would run past the end of the day.')); return; }
    const data = new FormData();
    data.set('weekday', move.day);
    data.set('start_slot', String(move.start));
    result.classList.add('is-loading');
    try {
      const r = await postForm(fill(root.dataset.editUrl, move.id), data);
      if (r.ok && r.body.ok) { toast(r.body.status === 'DRAFT' ? 'warning' : 'success', r.body.message || gettext('Lesson moved.')); }
      else if (r.status === 409 && r.body.conflict) {
        toast('error', gettext('Move refused: it would break a timetable rule.'));
        await Swal.fire({ icon: 'error', title: gettext('This move breaks the rules'), html: `<div class="text-start small">${conflictList(r.body.errors || [{ message: r.body.message }])}</div>`,
          confirmButtonText: gettext('OK, leave it where it was'), confirmButtonColor: '#4f46e5', width: 640 });
      } else toast('error', r.body.message || gettext('Could not move the lesson.'));
    } catch (_) { /* auth redirect */ } finally { result.classList.remove('is-loading'); }
    reload();
  });
  root.addEventListener('dragend', clearDrag);
})();
