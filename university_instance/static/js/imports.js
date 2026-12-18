/* Import screens: drag-and-drop upload (checked in the browser first, then by the server) and the AJAX validation preview. */
(() => {
  'use strict';
  const U = window.UniSchedule;
  if (!U) return;
  const { $, $$, http, toast, confirmBox, busy } = U;

  /* ------------------------------------------------------------------------------ upload */
  function initUpload(form) {
    const drop = $('[data-imp-drop]', form), input = $('[data-imp-file]', form), name = $('[data-imp-name]', form), go = $('[data-imp-go]', form);
    const hint = $('[data-imp-hint]', form);
    const maxBytes = +form.dataset.maxBytes, maxMb = form.dataset.maxMb;
    const original = name.textContent, originalHint = hint.textContent;
    let file = null;

    const problem = (f) => {
      if (!f) return gettext('Choose an Excel (.xlsx) file to upload.');
      if (!/\.xlsx$/i.test(f.name)) return gettext('Upload an Excel .xlsx file. Save older .xls files as .xlsx first.');
      if (f.size === 0) return gettext('This file is empty.');
      if (f.size > maxBytes) return interpolate(gettext('The file is larger than %(mb)s MB.'), { mb: maxMb }, true);
      return '';
    };
    const pick = (f) => {
      const msg = f ? problem(f) : '';
      if (msg) { toast('error', msg); f = null; input.value = ''; }
      file = f;
      drop.classList.toggle('has-file', !!f);
      name.textContent = f ? f.name : original;
      hint.textContent = f ? interpolate(gettext('%(size)s KB — ready to check.'), { size: (f.size / 1024).toFixed(f.size > 102400 ? 0 : 1) }, true) : originalHint;
      go.disabled = !f;
    };

    input.addEventListener('change', () => pick(input.files[0] || null));
    ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('is-over'); }));
    ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('is-over'); }));
    drop.addEventListener('drop', (e) => {
      const f = e.dataTransfer && e.dataTransfer.files[0];
      if (!f) return;
      try { const dt = new DataTransfer(); dt.items.add(f); input.files = dt.files; } catch (_) { /* older browsers: use the file object directly */ }
      pick(f);
    });

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = file || input.files[0];
      const msg = problem(f);
      if (msg) { toast('error', msg); return; }
      const body = new FormData();
      body.append('file', f, f.name);
      busy(go, true); go.disabled = true;
      try {
        const r = await http(form.dataset.uploadUrl, { method: 'POST', body });
        if (r.ok && r.data && r.data.ok) { toast('success', r.data.message); location.href = r.data.redirect; return; }
        toast('error', (r.data && r.data.message) || gettext('The file could not be checked.'));
      } finally { busy(go, false); go.disabled = !(file || input.files[0]); }
    });
  }

  /* ------------------------------------------------------------------------------ job preview */
  function initJob(root) {
    const box = $('[data-imp-rows]', root);
    const url = root.dataset.rowsUrl;
    let show = ($('.imp-tab.is-on', box) || {}).dataset ? $('.imp-tab.is-on', box).dataset.impShow : '';

    async function load(page) {
      box.classList.add('is-loading');
      try {
        const q = new URLSearchParams();
        if (show) q.set('show', show);
        if (page > 1) q.set('page', page);
        const r = await http(`${url}?${q}`);
        if (r.ok && typeof r.data === 'string') box.innerHTML = r.data;
        else toast('error', gettext('Could not load the rows.'));
      } finally { box.classList.remove('is-loading'); }
    }
    box.addEventListener('click', (e) => {
      const tab = e.target.closest('[data-imp-show]');
      if (tab && !tab.disabled) { show = tab.dataset.impShow; load(1); return; }
      const pg = e.target.closest('[data-imp-page]');
      if (pg) { e.preventDefault(); if (!pg.closest('.disabled')) load(+pg.dataset.impPage); }
    });

    const commit = $('[data-imp-commit]', root);
    if (commit) commit.addEventListener('click', async () => {
      const errors = +commit.dataset.errors, valid = +commit.dataset.valid;
      const ok = await confirmBox({
        title: errors ? interpolate(ngettext('Import %(valid)s valid row and skip %(errors)s?', 'Import %(valid)s valid rows and skip %(errors)s?', valid), { valid: valid, errors: errors }, true)
          : interpolate(ngettext('Import %(valid)s row?', 'Import %(valid)s rows?', valid), { valid: valid }, true),
        text: errors ? gettext('Rows with errors are not imported. Existing records with the same code are updated.')
          : gettext('New records are created and existing ones with the same code are updated. The whole import is undone if anything fails.'),
        confirm: gettext('Import') });
      if (!ok) return;
      const body = new FormData();
      if (errors) body.append('valid_only', '1');
      busy(commit, true);
      try {
        const r = await http(commit.dataset.url, { method: 'POST', body });
        if (r.ok && r.data && r.data.ok) { toast('success', r.data.message); location.href = r.data.redirect; return; }
        toast('error', (r.data && r.data.message) || gettext('The import failed.'));
        if (r.status === 422 || r.status === 409) setTimeout(() => location.reload(), 1800);
      } finally { busy(commit, false); }
    });
  }

  const boot = () => { $$('[data-imp-upload]').forEach(initUpload); $$('[data-imp-job]').forEach(initJob); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
