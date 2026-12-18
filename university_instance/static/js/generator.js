/* Generator screens: start card (group picker, pre-check, start) and the live run page (polling, stop). */
(() => {
  'use strict';
  const U = window.UniSchedule;
  if (!U) return;
  const { $, $$, esc, http, toast, confirmBox, busy } = U;

  /* ------------------------------------------------------------------------------ start card */
  function initForm(form) {
    const picker = $('[data-gen-picker]', form);
    const radios = $$('input[name=scope]', form);
    const count = $('[data-gen-count]', form);
    const boxes = () => $$('.gen-group input[type=checkbox]', form);
    const labels = () => $$('.gen-group', form);
    const box = $('[data-gen-preflight]', form);
    const time = $('[data-gen-time]', form);
    const variants = $('[data-gen-variants]', form);
    const hint = $('[data-gen-variant-hint]', form);
    let checked = null;                                   // last pre-check result: {errors, warnings}

    const scope = () => (radios.find((r) => r.checked) || {}).value || 'all';
    const stale = () => { checked = null; box.innerHTML = ''; };
    const refreshScope = () => { picker.hidden = scope() !== 'selected'; };
    const refreshCount = () => { count.textContent = boxes().filter((b) => b.checked).length; };

    const HINTS = {
      1: gettext('One timetable, balanced between students and teachers.'),
      2: gettext('Two timetables: balanced, and one that keeps lessons compact for students.'),
      3: gettext('Three timetables: balanced, compact for students, compact for teachers. The best valid one is recommended.'),
    };
    const refreshVariants = () => {
      const n = +variants.value, sec = +time.value;
      let t = HINTS[n] || interpolate(gettext('%(n)s timetables with different emphases. The best valid one is recommended.'), { n: n }, true);
      if (n > 1 && sec >= 5) t += ' ' + interpolate(gettext('About %(sec)s seconds for each.'), { sec: Math.max(3, Math.floor(sec / n)) }, true);
      hint.textContent = t;
    };
    const refreshPresets = () => $$('[data-gen-preset]', form).forEach((b) => b.classList.toggle('is-on', b.dataset.genPreset === String(time.value)));

    const filterGroups = () => {
      const q = ($('[data-gen-search]', form).value || '').trim().toLowerCase();
      const fac = $('[data-gen-faculty]', form).value;
      let shown = 0;
      labels().forEach((l) => {
        const ok = (!q || l.dataset.name.includes(q)) && (!fac || l.dataset.faculty === fac);
        l.hidden = !ok;
        if (ok) shown += 1;
      });
      $('[data-gen-nomatch]', form).hidden = shown !== 0;
    };

    radios.forEach((r) => r.addEventListener('change', () => { refreshScope(); stale(); }));
    form.addEventListener('input', (e) => {
      if (e.target.matches('[data-gen-search], [data-gen-faculty]')) { filterGroups(); return; }
      if (e.target.matches('.gen-group input')) refreshCount();
      if (e.target === time || e.target === variants) { refreshVariants(); refreshPresets(); }
      stale();
    });
    form.addEventListener('change', (e) => { if (e.target.matches('[data-gen-faculty]')) filterGroups(); });
    form.addEventListener('click', (e) => {
      const preset = e.target.closest('[data-gen-preset]');
      if (preset) { time.value = preset.dataset.genPreset; refreshVariants(); refreshPresets(); stale(); return; }
      if (e.target.closest('[data-gen-all]')) { labels().filter((l) => !l.hidden).forEach((l) => { $('input', l).checked = true; }); refreshCount(); stale(); }
      if (e.target.closest('[data-gen-none]')) { boxes().forEach((b) => { b.checked = false; }); refreshCount(); stale(); }
    });

    const problem = () => {
      if (scope() === 'selected' && !boxes().some((b) => b.checked)) return gettext('Select at least one group, or schedule all groups.');
      const sec = +time.value;
      if (!Number.isInteger(sec) || sec < 5) return gettext('The calculation time must be at least 5 seconds.');
      if (sec > +time.max) return interpolate(gettext('The calculation time cannot exceed %(max)s seconds.'), { max: time.max }, true);
      return '';
    };

    async function check(button) {
      const msg = problem();
      if (msg) { toast('error', msg); return null; }
      busy(button, true);
      box.innerHTML = '<div class="tl-meta"><i class="bi bi-arrow-repeat gen-spin"></i> ' + esc(gettext('Checking the data…')) + '</div>';
      try {
        const r = await http(form.dataset.preflightUrl, { method: 'POST', body: new FormData(form) });
        if (r.ok && r.data && r.data.ok) {
          box.innerHTML = r.data.html;
          checked = { errors: r.data.errors, warnings: r.data.warnings };
          box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
          return checked;
        }
        box.innerHTML = '';
        toast('error', (r.data && r.data.message) || gettext('The pre-check failed.'));
      } finally { busy(button, false); }
      return null;
    }

    $('[data-gen-check]', form).addEventListener('click', (e) => check(e.currentTarget));

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const go = $('[data-gen-go]', form);
      if (go.disabled) return;
      const msg = problem();
      if (msg) { toast('error', msg); return; }
      if (checked && checked.errors) {
        const ok = await confirmBox({ title: gettext('Generate anyway?'), confirm: gettext('Generate anyway'),
          text: interpolate(ngettext('The pre-check found %(n)s problem that will leave some lessons unplaced. You will get a report of exactly which ones.', 'The pre-check found %(n)s problems that will leave some lessons unplaced. You will get a report of exactly which ones.', checked.errors), { n: checked.errors }, true) });
        if (!ok) return;
      }
      busy(go, true);
      try {
        const r = await http(form.dataset.startUrl, { method: 'POST', body: new FormData(form) });
        if (r.ok && r.data && r.data.ok) { location.href = r.data.redirect; return; }
        toast('error', (r.data && r.data.message) || gettext('The generator could not be started.'));
      } finally { busy(go, false); }
    });

    refreshScope(); refreshCount(); refreshVariants(); refreshPresets();
  }

  /* ------------------------------------------------------------------------------ live run page */
  function initRun(root) {
    const live = $('[data-gen-live]', root);
    const bar = $('[data-gen-bar]', root), pct = $('[data-gen-pct]', root), stage = $('[data-gen-stage]', root);
    const elapsed = $('[data-gen-elapsed]', root), sol = $('[data-gen-solutions]', root), conn = $('[data-gen-conn]', root);
    const log = $('[data-gen-log]', root), logLines = $('[data-gen-loglines]', root), stopping = $('[data-gen-stopping]', root);
    const url = root.dataset.statusUrl;
    let fails = 0, timer = null, lastLines = -1;

    if (root.dataset.state !== 'queued' && root.dataset.state !== 'running') return;      // finished: static page, nothing to poll
    live.hidden = false;
    const tick = (ms) => { timer = setTimeout(poll, document.hidden ? Math.max(ms, 4000) : ms); };

    async function poll() {
      let r;
      try {
        r = await fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin', cache: 'no-store' });
      } catch (_) { r = null; }
      if (r && r.status === 401) { location.href = '/login/?next=' + encodeURIComponent(location.pathname); return; }
      if (!r || !r.ok) {
        fails += 1; conn.hidden = fails < 2;
        tick(Math.min(10000, 1500 * (fails + 1)));
        return;
      }
      fails = 0; conn.hidden = true;
      const d = await r.json();
      bar.style.width = d.progress + '%';
      bar.parentElement.setAttribute('aria-valuenow', d.progress);
      pct.textContent = d.progress;
      stage.textContent = d.stage || gettext('Waiting for a worker');
      elapsed.textContent = d.elapsed;
      sol.textContent = d.solutions ? ' · ' + interpolate(ngettext('%(n)s solution found so far', '%(n)s solutions found so far', d.solutions), { n: d.solutions }, true) : '';
      stopping.hidden = !(d.cancel_requested && !d.finished);
      if (d.log_lines !== lastLines) {
        const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
        log.textContent = d.log.join('\n') + '\n';
        logLines.textContent = interpolate(ngettext('%(n)s line', '%(n)s lines', d.log_lines), { n: d.log_lines }, true);
        if (atBottom) log.scrollTop = log.scrollHeight;
        lastLines = d.log_lines;
      }
      if (d.finished) { location.reload(); return; }       // the full result (variants, unplaced lessons...) is rendered by the server
      tick(1500);
    }
    poll();
    document.addEventListener('visibilitychange', () => { if (!document.hidden && timer) { clearTimeout(timer); poll(); } });
  }

  let booted = false;
  const boot = () => {
    if (booted) return;
    booted = true;
    $$('[data-gen-form]').forEach(initForm);
    $$('[data-gen-run]').forEach(initRun);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
