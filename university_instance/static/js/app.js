/* UniSchedule front-end layer. No framework: small, explicit controllers bound through data-* attributes.
 *
 * Contracts (see templates/crud/*.html):
 *   [data-crud]                    root of a CRUD screen; data-table-url, data-new-url
 *   [data-crud-search|filter]      inputs that re-query the table through AJAX
 *   [data-crud-new|edit]="url"     opens the modal form
 *   [data-crud-delete]="url"       confirms, then POSTs
 *   [data-post]="url"              generic confirmed POST action (data-confirm, data-reload)
 *   [data-theme-toggle], [data-sidebar-toggle]
 */
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /* ------------------------------------------------------------------------------ theme */
  const THEME_KEY = 'unischedule-theme';
  const applyTheme = (t) => {
    document.documentElement.setAttribute('data-bs-theme', t);
    $$('[data-theme-toggle] i').forEach((i) => { i.className = t === 'dark' ? 'bi bi-sun' : 'bi bi-moon-stars'; });
    document.dispatchEvent(new CustomEvent('themechange', { detail: t }));
  };
  const currentTheme = () => document.documentElement.getAttribute('data-bs-theme') || 'light';
  document.addEventListener('click', (e) => {
    if (e.target.closest('[data-theme-toggle]')) {
      const t = currentTheme() === 'dark' ? 'light' : 'dark';
      try { localStorage.setItem(THEME_KEY, t); } catch (_) { /* private mode */ }
      applyTheme(t);
    }
    if (e.target.closest('[data-sidebar-toggle]')) document.body.classList.toggle('sidebar-open');
    if (e.target.closest('.sidebar-backdrop')) document.body.classList.remove('sidebar-open');
  });
  applyTheme(currentTheme());

  /* ------------------------------------------------------------------------------ http */
  const cookie = (name) => (document.cookie.split('; ').find((r) => r.startsWith(name + '=')) || '').split('=')[1] || '';
  const csrf = () => decodeURIComponent(cookie('csrftoken')) || ($('input[name=csrfmiddlewaretoken]') || {}).value || '';

  async function http(url, { method = 'GET', body = null, json = null } = {}) {
    const headers = { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': csrf() };
    if (json !== null) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(json); }
    let res;
    try {
      res = await fetch(url, { method, body, headers, credentials: 'same-origin' });
    } catch (err) {
      toast('error', gettext('Network error. Check your connection and try again.'));
      throw err;
    }
    if (res.status === 401) { window.location.href = '/login/?next=' + encodeURIComponent(location.pathname + location.search); throw new Error('auth'); }
    const type = res.headers.get('content-type') || '';
    const data = type.includes('json') ? await res.json() : await res.text();
    return { ok: res.ok, status: res.status, data };
  }

  /* ------------------------------------------------------------------------------ feedback */
  const Toast = () => Swal.mixin({ toast: true, position: 'top-end', showConfirmButton: false, timer: 3600, timerProgressBar: true,
    didOpen: (t) => { t.addEventListener('mouseenter', Swal.stopTimer); t.addEventListener('mouseleave', Swal.resumeTimer); } });
  function toast(type, message) { Toast().fire({ icon: type, title: message }); }
  async function confirmBox({ title, text, confirm = gettext('Yes'), danger = false }) {
    const r = await Swal.fire({ title, text, icon: danger ? 'warning' : 'question', showCancelButton: true, confirmButtonText: confirm,
      confirmButtonColor: danger ? '#dc2626' : '#4f46e5', cancelButtonText: gettext('Cancel'), reverseButtons: true, focusCancel: danger });
    return r.isConfirmed;
  }
  const busy = (el, on) => { if (el) el.classList.toggle('is-busy', on); };
  window.UniSchedule = { $, $$, esc, http, toast, confirmBox, busy, csrf };

  /* One-time secrets (generated passwords) are shown once, in a dialog, never stored in the page. */
  function showSecret(secret) {
    return Swal.fire({
      icon: 'success', title: secret.title || gettext('Credentials'), width: 520,
      html: `<p class="text-muted mb-2">${esc(secret.note || gettext('Copy it now. It will not be shown again.'))}</p>` +
        `<div class="text-start small mb-1">${esc(secret.label || gettext('Password'))}</div><div class="secret-box">${esc(secret.value)}</div>`,
      confirmButtonText: gettext('I have copied it'), confirmButtonColor: '#4f46e5', allowOutsideClick: false,
    });
  }

  /* ------------------------------------------------------------------------------ CRUD */
  function initCrud(root) {
    const tableBox = $('[data-crud-table]', root);
    const tableUrl = root.dataset.tableUrl;
    let timer = null, page = 1;

    const params = () => {
      const p = new URLSearchParams();
      const q = $('[data-crud-search]', root);
      if (q && q.value.trim()) p.set('q', q.value.trim());
      $$('[data-crud-filter]', root).forEach((s) => { if (s.value !== '') p.set(s.name, s.value); });
      if (page > 1) p.set('page', page);
      return p;
    };
    async function reload(resetPage) {
      if (resetPage) page = 1;
      tableBox.classList.add('is-loading');
      try {
        const r = await http(`${tableUrl}?${params()}`);
        if (r.ok) { tableBox.innerHTML = r.data; } else { toast('error', gettext('Could not load the data.')); }
      } finally { tableBox.classList.remove('is-loading'); }
    }
    root._reload = reload;

    root.addEventListener('input', (e) => {
      if (e.target.matches('[data-crud-search]')) { clearTimeout(timer); timer = setTimeout(() => reload(true), 280); }
    });
    root.addEventListener('change', (e) => { if (e.target.matches('[data-crud-filter]')) reload(true); });
    root.addEventListener('click', (e) => {
      const pg = e.target.closest('[data-page]');
      if (pg) { e.preventDefault(); page = parseInt(pg.dataset.page, 10) || 1; reload(false); return; }
      const reset = e.target.closest('[data-crud-reset]');
      if (reset) { $$('[data-crud-search],[data-crud-filter]', root).forEach((i) => { i.value = ''; }); reload(true); }
    });
  }

  /* ---- modal form (create / edit) ---- */
  let modal = null;
  const modalEl = () => document.getElementById('crudModal');
  function getModal() { if (!modal) modal = new bootstrap.Modal(modalEl()); return modal; }

  async function openForm(url, owner) {
    const el = modalEl();
    el.dataset.url = url;
    el._owner = owner || null;
    $('.modal-frame', el).innerHTML = '<div class="skeleton mb-3" style="height:2.4rem"></div><div class="skeleton mb-3" style="height:2.4rem"></div><div class="skeleton" style="height:2.4rem"></div>';
    getModal().show();
    const r = await http(url);
    if (!r.ok) { getModal().hide(); toast('error', typeof r.data === 'string' && r.data.length < 200 ? r.data : gettext('You cannot open this form.')); return; }
    $('.modal-frame', el).innerHTML = r.data;
    const f = $('.modal-frame form', el);
    if (f) { const first = $('input:not([type=hidden]):not([type=checkbox]),select,textarea', f); if (first) setTimeout(() => first.focus(), 250); }
  }

  document.addEventListener('submit', async (e) => {
    const form = e.target.closest('#crudModal form');
    if (!form) return;
    e.preventDefault();
    const el = modalEl();
    const btn = $('[type=submit]', form);
    busy(btn, true);
    try {
      const r = await http(form.getAttribute('action') || el.dataset.url, { method: 'POST', body: new FormData(form) });
      if (r.ok && r.data && r.data.ok) {
        getModal().hide();
        toast('success', r.data.message || gettext('Saved.'));
        if (r.data.secret) await showSecret(r.data.secret);
        const owner = el._owner || $('[data-crud]');
        if (owner && owner._reload) owner._reload(false); else if (r.data.reload !== false) location.reload();
      } else if (r.status === 422 && r.data && r.data.html) {
        $('.modal-frame', el).innerHTML = r.data.html;
        const bad = $('.is-invalid', el); if (bad) bad.focus();
      } else {
        toast('error', (r.data && r.data.message) || gettext('Could not save.'));
      }
    } finally { busy(btn, false); }
  });

  document.addEventListener('click', async (e) => {
    const nw = e.target.closest('[data-crud-new],[data-crud-edit]');
    if (nw) { e.preventDefault(); openForm(nw.dataset.crudNew || nw.dataset.crudEdit, nw.closest('[data-crud]')); return; }

    const del = e.target.closest('[data-crud-delete]');
    if (del) {
      e.preventDefault();
      const ok = await confirmBox({ title: gettext('Delete this record?'), text: del.dataset.name || '', confirm: gettext('Delete'), danger: true });
      if (!ok) return;
      const owner = del.closest('[data-crud]');
      const r = await http(del.dataset.crudDelete, { method: 'POST' });
      if (r.ok && r.data.ok) { toast('success', r.data.message); if (owner && owner._reload) owner._reload(false); else location.reload(); }
      else toast('error', (r.data && r.data.message) || gettext('Could not delete.'));
      return;
    }

    const post = e.target.closest('[data-post]');
    if (post) {
      e.preventDefault();
      if (post.dataset.confirm) {
        const ok = await confirmBox({ title: post.dataset.confirm, text: post.dataset.confirmText || '', confirm: post.dataset.confirmButton || gettext('Yes'), danger: post.dataset.danger === '1' });
        if (!ok) return;
      }
      busy(post, true);
      try {
        const r = await http(post.dataset.post, { method: 'POST', json: post.dataset.json ? JSON.parse(post.dataset.json) : null });
        if (r.ok && r.data && r.data.ok !== false) {
          toast('success', (r.data && r.data.message) || gettext('Done.'));
          if (r.data && r.data.secret) await showSecret(r.data.secret);
          if (r.data && r.data.redirect) { location.href = r.data.redirect; return; }
          if (post.dataset.reload !== 'no') {
            const owner = post.closest('[data-crud]');
            if (owner && owner._reload) owner._reload(false); else location.reload();
          }
        } else toast('error', (r.data && r.data.message) || gettext('The action failed.'));
      } finally { busy(post, false); }
    }
  });

  /* Plain forms that should show a spinner while the browser navigates. */
  document.addEventListener('submit', (e) => {
    const f = e.target;
    if (f.closest('#crudModal') || f.dataset.noBusy !== undefined) return;
    const b = f.querySelector('[type=submit]');
    if (b) setTimeout(() => busy(b, true), 0);
  });

  document.addEventListener('DOMContentLoaded', () => {
    $$('[data-crud]').forEach(initCrud);
    $$('.alert[data-autohide]').forEach((a) => setTimeout(() => a.remove(), 6000));
  });
})();
