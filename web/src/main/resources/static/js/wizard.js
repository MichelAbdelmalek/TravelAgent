/*
 * Trip wizard: step navigation with per-step validation, dynamic travelers and prior visas,
 * date-mode toggle and a review summary. Vanilla JS, no inline handlers.
 * All dynamic text is written with textContent (never innerHTML); the only innerHTML use is cloning the
 * server-rendered <template> blocks after replacing numeric index placeholders.
 */
(function () {
  'use strict';

  var form = document.getElementById('trip-form');
  if (!form) { return; }

  var MAX_TRAVELERS = 9;
  var MAX_VISAS = 5;
  var MAX_SKIP_DATES = 10;

  var steps = [].slice.call(form.querySelectorAll('.wizard-step'));
  var total = steps.length;
  var current = 1;

  var travelersBox = document.getElementById('travelers');
  var btnPrev = document.getElementById('btn-prev');
  var btnNext = document.getElementById('btn-next');
  var btnSubmit = document.getElementById('btn-submit');
  var stepperBtns = [].slice.call(form.querySelectorAll('.stepper-btn'));
  var progressWrap = document.getElementById('wizard-progress');
  var progressBar = document.getElementById('wizard-progress-bar');

  // ---------------------------------------------------------------- steps

  function stepEl(n) { return steps[n - 1]; }

  function show(n, moveFocus) {
    current = Math.max(1, Math.min(total, n));
    steps.forEach(function (s, idx) {
      s.classList.toggle('is-active', idx === current - 1);
    });
    stepperBtns.forEach(function (b, idx) {
      b.classList.toggle('is-active', idx === current - 1);
      b.classList.toggle('is-done', idx < current - 1);
      if (idx === current - 1) { b.setAttribute('aria-current', 'step'); } else { b.removeAttribute('aria-current'); }
    });
    var pct = total > 1 ? Math.round(((current - 1) / (total - 1)) * 100) : 100;
    if (progressBar) { progressBar.style.width = pct + '%'; }
    if (progressWrap) { progressWrap.setAttribute('aria-valuenow', String(pct)); }
    btnPrev.hidden = current === 1;
    btnNext.hidden = current === total;
    btnSubmit.hidden = current !== total;
    if (current === total) { buildReview(); }
    if (moveFocus) {
      var h = stepEl(current).querySelector('h2');
      if (h) { h.setAttribute('tabindex', '-1'); h.focus(); }
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }
  }

  function controlsIn(container) {
    return [].slice.call(container.querySelectorAll('input, select, textarea'))
      .filter(function (c) { return !c.disabled && c.type !== 'hidden'; });
  }

  function validateStep(n) {
    var container = stepEl(n);
    applyDynamicRules();
    var rowsOk = checkTravelerAges();
    var controls = controlsIn(container);
    for (var i = 0; i < controls.length; i++) {
      if (!controls[i].checkValidity()) {
        show(n, false);
        controls[i].reportValidity();
        return false;
      }
    }
    if (!rowsOk && n === 1) { return false; }
    if (n === 4) {
      var anyCovered = form.querySelectorAll('input[name="budget.covers"]:checked').length > 0;
      var first = form.querySelector('input[name="budget.covers"]');
      if (first) {
        first.setCustomValidity(anyCovered ? '' : 'Select at least one thing the budget covers');
        if (!anyCovered) { show(n, false); first.reportValidity(); return false; }
      }
    }
    return true;
  }

  function goTo(target) {
    if (target <= current) { show(target, true); return; }
    for (var n = current; n < target; n++) {
      if (!validateStep(n)) { return; }
    }
    show(target, true);
  }

  // Traveler: either a date of birth or an age group is required.
  function checkTravelerAges() {
    var ok = true;
    [].slice.call(travelersBox.querySelectorAll('[data-traveler-row]')).forEach(function (row) {
      var dob = row.querySelector('input[type="date"][name$=".dateOfBirth"]');
      var grp = row.querySelector('select[name$=".ageGroup"]');
      if (!dob || !grp) { return; }
      var missing = !dob.value && !grp.value;
      grp.setCustomValidity(missing ? 'Enter a date of birth or choose an age group' : '');
      if (missing) { ok = false; }
    });
    return ok;
  }

  // ---------------------------------------------------------------- dates mode

  function currentMode() {
    var checked = form.querySelector('input[name="dates.mode"]:checked');
    return checked ? checked.value : 'EXACT';
  }

  function applyDynamicRules() {
    var mode = currentMode();
    [].slice.call(form.querySelectorAll('[data-mode-panel]')).forEach(function (panel) {
      var active = panel.getAttribute('data-mode-panel') === mode;
      panel.hidden = !active;
      [].slice.call(panel.querySelectorAll('input')).forEach(function (inp) {
        inp.disabled = !active;
        inp.required = active && inp.type !== 'checkbox' && inp.id !== 'flexDays' && !inp.hasAttribute('data-optional');
      });
    });
    var ai = document.getElementById('consent-ai');
    var ack = document.getElementById('ack-disclaimer');
    if (ai) { ai.required = true; }
    if (ack) { ack.required = true; }
  }

  // ---------------------------------------------------------------- dynamic rows

  function travelerRows() {
    return [].slice.call(travelersBox.querySelectorAll(':scope > [data-traveler-row]'));
  }

  function cloneTemplate(id, replacements) {
    var tpl = document.getElementById(id);
    if (!tpl) { return null; }
    var html = tpl.innerHTML;
    Object.keys(replacements).forEach(function (token) {
      html = html.split(token).join(String(replacements[token]));
    });
    var wrap = document.createElement('div');
    wrap.innerHTML = html;
    return wrap.firstElementChild;
  }

  function renameAttr(el, attr, fn) {
    if (el.hasAttribute(attr)) { el.setAttribute(attr, fn(el.getAttribute(attr))); }
  }

  function reindex() {
    travelerRows().forEach(function (row, k) {
      var all = [].slice.call(row.querySelectorAll('[name],[id],[for],[value],[data-action]'));
      all.push(row);
      all.forEach(function (el) {
        renameAttr(el, 'name', function (v) { return v.replace(/^travelers\[\d+\]/, 'travelers[' + k + ']'); });
        renameAttr(el, 'id', function (v) { return v.replace(/^t\d+-/, 't' + k + '-'); });
        renameAttr(el, 'for', function (v) { return v.replace(/^t\d+-/, 't' + k + '-'); });
      });
      var num = row.querySelector('.traveler-number');
      if (num) { num.textContent = String(k + 1); }
      var rm = row.querySelector('[data-action="remove-traveler"]');
      if (rm) { rm.value = String(k); }
      var addVisa = row.querySelector('[data-action="add-visa"]');
      if (addVisa) { addVisa.value = String(k); }

      [].slice.call(row.querySelectorAll('[data-visa-row]')).forEach(function (vrow, m) {
        [].slice.call(vrow.querySelectorAll('[name],[id],[for]')).forEach(function (el) {
          renameAttr(el, 'name', function (v) { return v.replace(/\.priorVisas\[\d+\]/, '.priorVisas[' + m + ']'); });
          renameAttr(el, 'id', function (v) { return v.replace(/-pv\d+-/, '-pv' + m + '-'); });
          renameAttr(el, 'for', function (v) { return v.replace(/-pv\d+-/, '-pv' + m + '-'); });
        });
        var rv = vrow.querySelector('[data-action="remove-visa"]');
        if (rv) { rv.value = k + ':' + m; }
      });
    });
    updateRowControls();
  }

  function updateRowControls() {
    var rows = travelerRows();
    rows.forEach(function (row) {
      var rm = row.querySelector('[data-action="remove-traveler"]');
      if (rm) { rm.hidden = rows.length <= 1; }
      var visas = row.querySelectorAll('[data-visa-row]').length;
      var add = row.querySelector('[data-action="add-visa"]');
      if (add) { add.hidden = visas >= MAX_VISAS; }
    });
    var addT = document.getElementById('add-traveler');
    if (addT) { addT.hidden = rows.length >= MAX_TRAVELERS; }
  }

  function addTraveler() {
    var count = travelerRows().length;
    if (count >= MAX_TRAVELERS) { return; }
    var row = cloneTemplate('traveler-template', { '__i__': count });
    if (!row) { return; }
    travelersBox.appendChild(row);
    reindex();
    var first = row.querySelector('input[type="text"]');
    if (first) { first.focus(); }
  }

  function removeTraveler(row) {
    if (travelerRows().length <= 1) { return; }
    row.parentNode.removeChild(row);
    reindex();
  }

  function addVisa(row) {
    var box = row.querySelector('[data-visas]');
    var count = box.querySelectorAll('[data-visa-row]').length;
    if (count >= MAX_VISAS) { return; }
    var k = travelerRows().indexOf(row);
    var vrow = cloneTemplate('prior-visa-template', { '__i__': k, '__j__': count });
    if (!vrow) { return; }
    box.appendChild(vrow);
    reindex();
    var sel = vrow.querySelector('select');
    if (sel) { sel.focus(); }
  }

  // Days the traveller already planned (contract 1.9): optional date inputs, at most 10.
  function skipInputs() {
    var box = document.getElementById('skip-dates');
    return box ? [].slice.call(box.querySelectorAll('input[type="date"]')) : [];
  }

  function addSkipDate() {
    var box = document.getElementById('skip-dates');
    var count = skipInputs().length;
    if (!box || count >= MAX_SKIP_DATES) { return; }
    var inp = document.createElement('input');
    inp.type = 'date';
    inp.className = 'form-control w-auto';
    inp.name = 'dates.skipDates[' + count + ']';
    inp.id = 'skip-date-' + count;
    inp.setAttribute('data-optional', 'true');
    inp.setAttribute('aria-label', 'Planned day ' + (count + 1));
    box.appendChild(inp);
    var add = document.getElementById('add-skip-date');
    if (add) { add.hidden = count + 1 >= MAX_SKIP_DATES; }
    inp.focus();
  }

  function removeVisa(vrow) {
    vrow.parentNode.removeChild(vrow);
    reindex();
  }

  // ---------------------------------------------------------------- review summary

  function labelFor(el) {
    if (el.id) {
      var sel;
      try { sel = 'label[for="' + (window.CSS && CSS.escape ? CSS.escape(el.id) : el.id) + '"]'; } catch (e) { sel = null; }
      var lab = sel ? form.querySelector(sel) : null;
      if (lab) { return cleanLabel(lab.textContent); }
    }
    return el.name || '';
  }

  function cleanLabel(text) {
    return (text || '').replace(/\*/g, '').replace(/\s+/g, ' ').trim();
  }

  function groupLabel(el) {
    var fs = el.closest('fieldset');
    var legend = fs ? fs.querySelector('legend') : null;
    return legend ? cleanLabel(legend.firstChild ? legend.firstChild.textContent : legend.textContent) : null;
  }

  function buildReview() {
    var box = document.getElementById('review-summary');
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }

    steps.slice(0, total - 1).forEach(function (step) {
      var title = step.querySelector('h2');
      var card = document.createElement('div');
      card.className = 'card mb-3';
      var body = document.createElement('div');
      body.className = 'card-body';
      var h = document.createElement('h3');
      h.className = 'h6';
      h.textContent = title ? title.textContent : '';
      body.appendChild(h);

      var dl = document.createElement('dl');
      dl.className = 'row mb-0 small';
      var seenGroups = {};
      var lastRow = null;
      var entries = 0;

      controlsIn(step).forEach(function (el) {
        var row = el.closest('[data-traveler-row]');
        if (row && row !== lastRow) {
          lastRow = row;
          var nameInput = row.querySelector('input[name$=".fullName"]');
          var sub = document.createElement('dt');
          sub.className = 'col-12 mt-2';
          sub.textContent = 'Traveler ' + (travelerRows().indexOf(row) + 1) + (nameInput && nameInput.value ? ': ' + nameInput.value.trim() : '');
          dl.appendChild(sub);
        }
        var label = null;
        var value = null;
        if (el.type === 'checkbox' || el.type === 'radio') {
          var gl = groupLabel(el);
          var key = el.name + '|' + (gl || '');
          var siblings = [].slice.call(step.querySelectorAll('input[name="' + el.name + '"]'));
          if (siblings.length > 1) {
            if (seenGroups[key]) { return; }
            seenGroups[key] = true;
            var chosen = siblings.filter(function (s) { return s.checked; }).map(function (s) { return labelFor(s); });
            if (!chosen.length) { return; }
            label = gl || el.name;
            value = chosen.join(', ');
          } else {
            if (!el.checked) { return; }
            label = labelFor(el);
            value = 'Yes';
          }
        } else if (el.tagName === 'SELECT') {
          if (!el.value) { return; }
          label = labelFor(el);
          value = el.options[el.selectedIndex].text;
        } else {
          if (!el.value || !el.value.trim()) { return; }
          label = labelFor(el);
          value = el.value.trim();
        }
        var dt = document.createElement('dt');
        dt.className = 'col-sm-4';
        dt.textContent = label;
        var dd = document.createElement('dd');
        dd.className = 'col-sm-8';
        dd.textContent = value;
        dl.appendChild(dt);
        dl.appendChild(dd);
        entries++;
      });

      if (entries) {
        body.appendChild(dl);
        card.appendChild(body);
        box.appendChild(card);
      }
    });
  }

  // ---------------------------------------------------------------- events

  form.addEventListener('click', function (ev) {
    var target = ev.target;
    if (!(target instanceof Element)) { return; }
    var btn = target.closest('[data-action]');
    if (!btn || !form.contains(btn)) { return; }
    var action = btn.getAttribute('data-action');
    if (action === 'add-traveler') { ev.preventDefault(); addTraveler(); }
    else if (action === 'remove-traveler') { ev.preventDefault(); removeTraveler(btn.closest('[data-traveler-row]')); }
    else if (action === 'add-skip-date') { ev.preventDefault(); addSkipDate(); }
    else if (action === 'add-visa') { ev.preventDefault(); addVisa(btn.closest('[data-traveler-row]')); }
    else if (action === 'remove-visa') { ev.preventDefault(); removeVisa(btn.closest('[data-visa-row]')); }
    else if (action === 'next') { ev.preventDefault(); goTo(current + 1); }
    else if (action === 'prev') { ev.preventDefault(); goTo(current - 1); }
  });

  stepperBtns.forEach(function (b) {
    b.addEventListener('click', function () {
      goTo(Number(b.getAttribute('data-step-target')));
    });
  });

  [].slice.call(form.querySelectorAll('input[name="dates.mode"]')).forEach(function (r) {
    r.addEventListener('change', applyDynamicRules);
  });

  [].slice.call(form.querySelectorAll('input[name="budget.covers"]')).forEach(function (c) {
    c.addEventListener('change', function () {
      var first = form.querySelector('input[name="budget.covers"]');
      if (first) { first.setCustomValidity(''); }
    });
  });

  travelersBox.addEventListener('input', function (ev) {
    var t = ev.target;
    if (t instanceof Element && (t.matches('select[name$=".ageGroup"]') || t.matches('input[name$=".dateOfBirth"]'))) {
      checkTravelerAges();
    }
  });

  // Enter inside a text field should move forward, not submit early.
  form.addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter' && ev.target instanceof HTMLInputElement && ev.target.type !== 'submit' &&
        ev.target.type !== 'checkbox' && ev.target.type !== 'radio' && current < total) {
      ev.preventDefault();
      goTo(current + 1);
    }
  });

  form.addEventListener('submit', function (ev) {
    applyDynamicRules();
    for (var n = 1; n <= total; n++) {
      if (!validateStep(n)) { ev.preventDefault(); return; }
    }
    btnSubmit.disabled = true;
    btnSubmit.setAttribute('aria-busy', 'true');
  });

  // ---------------------------------------------------------------- init

  applyDynamicRules();
  reindex();
  (function () { var add = document.getElementById('add-skip-date'); if (add) { add.hidden = skipInputs().length >= MAX_SKIP_DATES; } })();
  var start = parseInt(form.getAttribute('data-first-error-step') || '1', 10);
  if (isNaN(start) || start < 1) { start = 1; }
  show(start, false);
  var firstInvalid = form.querySelector('.is-invalid');
  if (firstInvalid && stepEl(current).contains(firstInvalid)) { firstInvalid.focus(); }
})();
