/* Version detail: Chart.js load charts (follow the light / dark theme) + AJAX comparison. */
(() => {
  'use strict';
  const U = window.UniSchedule;
  const root = document.querySelector('[data-version-detail]');
  if (!U || !root) return;
  const { $, toast } = U;
  const dataEl = document.getElementById('tt-stats');
  const stats = dataEl ? JSON.parse(dataEl.textContent) : null;
  const charts = [];
  const css = (name, fallback) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;

  function draw() {
    charts.splice(0).forEach((c) => c.destroy());
    if (!stats || typeof Chart === 'undefined') return;
    const text = css('--us-muted', '#64748b'), grid = css('--us-border', '#e5e9f2'), primary = css('--us-primary', '#4f46e5'), accent = css('--us-accent', '#06b6d4');
    const base = (color, labels, data, label) => ({
      type: 'bar',
      data: { labels, datasets: [{ label, data, backgroundColor: color, borderRadius: 6, maxBarThickness: 38 }] },
      options: { responsive: true, maintainAspectRatio: false, animation: { duration: 350 },
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ' ' + interpolate(ngettext('%(n)s lesson', '%(n)s lessons', c.parsed.y), { n: c.parsed.y }, true) } } },
        scales: { x: { grid: { display: false }, ticks: { color: text } }, y: { beginAtZero: true, ticks: { color: text, precision: 0 }, grid: { color: grid } } } },
    });
    const days = $('#chartDays'), slots = $('#chartSlots');
    if (days) charts.push(new Chart(days, base(primary, stats.days, stats.per_day, gettext('Lessons'))));
    if (slots) charts.push(new Chart(slots, base(accent, stats.slots, stats.per_slot, gettext('Lessons'))));
  }
  draw();
  document.addEventListener('themechange', draw);

  const form = $('[data-compare-form]', root), box = $('[data-compare-result]', root);
  if (form && box) {
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const other = form.elements.compare.value;
      box.classList.add('is-loading');
      try {
        const res = await fetch(`${root.dataset.compareUrl}?with=${encodeURIComponent(other)}`, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' });
        if (!res.ok) { toast('error', gettext('Could not compare these versions.')); return; }
        box.innerHTML = await res.text();
        history.replaceState(null, '', `?compare=${encodeURIComponent(other)}#compare`);
      } catch (_) { toast('error', gettext('Network error. Try again.')); } finally { box.classList.remove('is-loading'); }
    });
  }
})();
