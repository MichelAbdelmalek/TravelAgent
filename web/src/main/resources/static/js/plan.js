/* Result page: tab persistence via URL hash, progress-bar widths, restaurant filter, print button. */
(function () {
  'use strict';

  // Progress bars carry their width in data-pct (inline styles are blocked by the CSP).
  [].slice.call(document.querySelectorAll('.progress-bar[data-pct]')).forEach(function (el) {
    var p = Math.max(0, Math.min(100, Number(el.getAttribute('data-pct')) || 0));
    el.style.width = p + '%';
  });

  // Tabs: restore from hash, update hash on change.
  var tabButtons = [].slice.call(document.querySelectorAll('#plan-tabs [data-bs-toggle="tab"]'));
  if (tabButtons.length && window.bootstrap) {
    var hash = window.location.hash;
    if (hash && /^#tab-[a-z]+$/.test(hash)) {
      var btn = document.querySelector('#plan-tabs [data-bs-target="' + hash + '"]');
      if (btn) { window.bootstrap.Tab.getOrCreateInstance(btn).show(); }
    }
    tabButtons.forEach(function (b) {
      b.addEventListener('shown.bs.tab', function () {
        var target = b.getAttribute('data-bs-target');
        if (target && window.history && window.history.replaceState) {
          window.history.replaceState(null, '', target);
        }
      });
    });
  }

  // Restaurant filter by city.
  var filter = document.getElementById('city-filter');
  var table = document.getElementById('restaurant-table');
  if (filter && table) {
    filter.addEventListener('change', function () {
      var city = filter.value;
      [].slice.call(table.querySelectorAll('tbody tr')).forEach(function (tr) {
        tr.hidden = !!city && tr.getAttribute('data-city') !== city;
      });
    });
  }

  // Visa checklist ticks: saved in this browser only (localStorage), never sent anywhere. The key is built by the
  // server from the job id, the traveler ref and the document id (no personal data). Every storage access is
  // wrapped in try/catch, so the page works the same when storage is blocked or full. No network request is made.
  var TICK_PREFIX = 'ta.visa.';
  var TICK_MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000;
  var TICK_KEY = /^[A-Za-z0-9_.:-]{1,160}$/;

  function tickStore() {
    try { return window.localStorage || null; } catch (e) { return null; }
  }

  function tickRead(key) {
    try {
      var st = tickStore();
      return st ? st.getItem(TICK_PREFIX + key) : null;
    } catch (e) { return null; }
  }

  function tickWrite(key, on) {
    try {
      var st = tickStore();
      if (!st) { return; }
      if (on) { st.setItem(TICK_PREFIX + key, '1:' + Date.now()); } else { st.removeItem(TICK_PREFIX + key); }
    } catch (e) { /* storage unavailable or full: the tick simply is not remembered */ }
  }

  function tickPurgeOld() {
    try {
      var st = tickStore();
      if (!st) { return; }
      var now = Date.now();
      var stale = [];
      for (var i = 0; i < st.length; i++) {
        var k = st.key(i);
        if (k && k.indexOf(TICK_PREFIX) === 0) {
          var parts = String(st.getItem(k) || '').split(':');
          var t = Number(parts[1]);
          if (!(t > 0) || now - t > TICK_MAX_AGE_MS) { stale.push(k); }
        }
      }
      stale.forEach(function (k) { try { st.removeItem(k); } catch (e) { /* ignore */ } });
    } catch (e) { /* ignore */ }
  }

  var ticks = [].slice.call(document.querySelectorAll('input.visa-doc[data-doc-key]'));
  if (ticks.length) {
    tickPurgeOld();
    ticks.forEach(function (box) {
      var key = box.getAttribute('data-doc-key');
      if (!key || !TICK_KEY.test(key)) { return; }
      if (tickRead(key) !== null) { box.checked = true; }
      box.addEventListener('change', function () { tickWrite(key, box.checked); });
    });
    [].slice.call(document.querySelectorAll('[data-clear-ticks]')).forEach(function (b) {
      b.addEventListener('click', function () {
        ticks.forEach(function (box) {
          var key = box.getAttribute('data-doc-key');
          box.checked = false;
          if (key && TICK_KEY.test(key)) { tickWrite(key, false); }
        });
      });
    });
  }

  // Print button (print view page).
  [].slice.call(document.querySelectorAll('[data-print]')).forEach(function (b) {
    b.addEventListener('click', function () { window.print(); });
  });
})();
