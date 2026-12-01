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

  // Print button (print view page).
  [].slice.call(document.querySelectorAll('[data-print]')).forEach(function (b) {
    b.addEventListener('click', function () { window.print(); });
  });
})();
