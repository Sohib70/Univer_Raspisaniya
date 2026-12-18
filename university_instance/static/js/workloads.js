/* Lesson requirements screen: generate from the curriculum, lock / unlock the current selection, semester switch.
 * Row actions (choose teacher, remove, edit, delete) reuse the generic modal / data-post handlers of app.js.
 */
(() => {
  'use strict';
  const { $, $$, http, toast, confirmBox, busy } = window.UniSchedule;

  // A <select data-autosubmit> sends its form as soon as the value changes (the semester switch).
  document.addEventListener('change', (e) => {
    const select = e.target.closest('select[data-autosubmit]');
    if (select && select.form) select.form.submit();
  });

  // The toolbar selection (kind / faculty / group) limits what generate and lock/unlock touch.
  function selection(root) {
    const data = new FormData();
    let narrowed = false;
    $$('[data-crud-filter]', root).forEach((s) => {
      if (['f_kind', 'f_faculty', 'f_group'].includes(s.name) && s.value !== '') { data.set(s.name, s.value); narrowed = true; }
    });
    return { data, narrowed };
  }

  async function run(button, url, data, confirmation) {
    const root = button.closest('[data-wl-root]');
    if (!(await confirmBox(confirmation))) return;
    busy(button, true);
    try {
      const r = await http(url, { method: 'POST', body: data });
      if (r.ok && r.data && r.data.ok) {
        toast('success', r.data.message);
        if (r.data.failed && r.data.failed.length) {
          const lines = r.data.failed.slice(0, 5).map((f) => `<li><b>${UniSchedule.esc(f.requirement)}</b>: ${UniSchedule.esc(f.reason)}</li>`).join('');
          await Swal.fire({ icon: 'warning', title: gettext('Some teachers were not locked'), html: `<ul class="text-start small mb-0">${lines}</ul>`, confirmButtonColor: '#4f46e5' });
        }
        if (root && root._reload) root._reload(false);
      } else {
        toast('error', (r.data && r.data.message) || gettext('The action failed.'));
      }
    } finally { busy(button, false); }
  }

  document.addEventListener('click', (e) => {
    const root = e.target.closest('[data-wl-root]');
    if (!root) return;
    const gen = e.target.closest('[data-wl-generate]');
    if (gen) {
      e.preventDefault();
      const { data, narrowed } = selection(root);
      run(gen, root.dataset.generateUrl, data, {
        title: gettext('Generate the requirements from the curriculum?'),
        text: narrowed ? gettext('Only the groups of the current selection are processed. Manual requirements and locked teachers are kept.')
                       : gettext('Every group is processed. Manual requirements and locked teachers are kept.'),
        confirm: gettext('Generate'),
      });
      return;
    }
    const bulk = e.target.closest('[data-wl-bulk]');
    if (bulk) {
      e.preventDefault();
      const { data, narrowed } = selection(root);
      const action = bulk.dataset.wlBulk;
      data.set('action', action);
      run(bulk, root.dataset.bulkUrl, data, {
        title: action === 'lock' ? gettext('Lock every proposed teacher?') : gettext('Unlock every locked teacher?'),
        text: narrowed ? gettext('This applies to the requirements of the current selection (kind, faculty, group).') : gettext('This applies to every requirement you can see in this semester.'),
        confirm: action === 'lock' ? gettext('Lock') : gettext('Unlock'),
      });
    }
  });
})();
