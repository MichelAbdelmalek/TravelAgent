/* Progress page: polls status.json. No inline handlers; all text is set with textContent. */
(function () {
  'use strict';

  var root = document.getElementById('status-root');
  if (!root) { return; }

  var pollUrl = root.getAttribute('data-poll-url');
  var resultUrl = root.getAttribute('data-result-url');

  var list = document.getElementById('agent-list');
  var bar = document.getElementById('overall-bar');
  var barWrap = document.getElementById('overall-progress');
  var pctLabel = document.getElementById('overall-pct');
  var failedBox = document.getElementById('status-failed');
  var expiredBox = document.getElementById('status-expired');
  var slowBox = document.getElementById('status-slow');

  var startedAt = Date.now();
  var timer = null;
  var stopped = false;

  var STATUS_BADGE = {
    PENDING: ['text-bg-secondary', 'Waiting'],
    RUNNING: ['text-bg-primary', 'Working'],
    SUCCEEDED: ['text-bg-success', 'Done'],
    FAILED: ['text-bg-danger', 'Problem'],
    SKIPPED: ['text-bg-light border', 'Skipped'],
    FALLBACK: ['text-bg-warning', 'Links only']
  };
  var STATUS_ICON = {
    PENDING: 'bi-hourglass',
    RUNNING: 'bi-arrow-repeat',
    SUCCEEDED: 'bi-check-circle-fill',
    FAILED: 'bi-exclamation-triangle-fill',
    SKIPPED: 'bi-dash-circle',
    FALLBACK: 'bi-link-45deg'
  };

  function setPct(pct) {
    var p = Math.max(0, Math.min(100, Number(pct) || 0));
    bar.style.width = p + '%';
    barWrap.setAttribute('aria-valuenow', String(p));
    pctLabel.textContent = p + '%';
  }

  function render(agents) {
    while (list.firstChild) { list.removeChild(list.firstChild); }
    if (!agents || !agents.length) {
      var empty = document.createElement('li');
      empty.className = 'list-group-item text-body-secondary';
      empty.textContent = 'Waiting for the first update';
      list.appendChild(empty);
      return;
    }
    agents.forEach(function (a) {
      var li = document.createElement('li');
      li.className = 'list-group-item d-flex align-items-start gap-3';

      var icon = document.createElement('i');
      icon.className = 'bi ' + (STATUS_ICON[a.status] || 'bi-circle') + (a.status === 'RUNNING' ? ' spin' : '');
      icon.setAttribute('aria-hidden', 'true');
      li.appendChild(icon);

      var body = document.createElement('div');
      body.className = 'flex-grow-1';
      var name = document.createElement('div');
      name.className = 'fw-semibold';
      name.textContent = a.label || a.name;
      body.appendChild(name);
      var msg = document.createElement('div');
      msg.className = 'small text-body-secondary';
      msg.textContent = a.message || '';
      body.appendChild(msg);
      li.appendChild(body);

      var info = STATUS_BADGE[a.status] || STATUS_BADGE.PENDING;
      var badge = document.createElement('span');
      badge.className = 'badge ' + info[0];
      badge.textContent = info[1];
      li.appendChild(badge);

      list.appendChild(li);
    });
  }

  function nextDelay() {
    // 2 s at first, backing off to 5 s after a minute.
    return Date.now() - startedAt > 60000 ? 5000 : 2000;
  }

  function schedule() {
    if (stopped) { return; }
    timer = window.setTimeout(poll, nextDelay());
  }

  function stop() {
    stopped = true;
    if (timer) { window.clearTimeout(timer); }
    bar.classList.remove('progress-bar-animated');
  }

  function poll() {
    if (Date.now() - startedAt > 20 * 60 * 1000) {
      stop();
      slowBox.hidden = false;
      return;
    }
    fetch(pollUrl, { credentials: 'same-origin', headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(function (res) {
        if (res.status === 404 || res.status === 403) {
          stop();
          expiredBox.hidden = false;
          return null;
        }
        if (!res.ok) { return { transient: true }; }
        return res.json();
      })
      .then(function (data) {
        if (!data) { return; }
        if (data.transient || data.error) { schedule(); return; }
        setPct(data.progress_pct);
        render(data.agents);
        if (data.done) {
          stop();
          if (data.failed) {
            failedBox.hidden = false;
            failedBox.focus();
          } else {
            setPct(100);
            window.location.assign(resultUrl);
          }
          return;
        }
        if (Date.now() - startedAt > 5 * 60 * 1000) { slowBox.hidden = false; }
        schedule();
      })
      .catch(function () { schedule(); });
  }

  poll();
})();
