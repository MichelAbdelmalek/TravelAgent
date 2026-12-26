/* Progress page: polls status.json and draws the flight path and route tracker (docs/process/PLAN_AMENDMENT_UI.md A4.3.5, A4.3.5b).
   Nothing is parsed as markup, no inline handlers, same-origin fetch only. All text is set with textContent. */
(function () {
  'use strict';

  var STATUS_TEXT = {
    PENDING: 'Waiting',
    RUNNING: 'Working',
    SUCCEEDED: 'Done',
    FAILED: 'Problem',
    SKIPPED: 'Skipped',
    FALLBACK: 'Links only'
  };
  var TERMINAL = { SUCCEEDED: true, FAILED: true, SKIPPED: true, FALLBACK: true };
  var AI_AGENTS = { ITINERARY: true, DINING: true, SYNTHESIZER: true, HOTELS: true, FLIGHTS: true };
  var LEGS = [
    { key: 1, title: 'Leg 1 · Trip brief' },
    { key: 2, title: 'Leg 2 · Research, running in parallel' },
    { key: 3, title: 'Leg 3 · Budget and final plan' }
  ];
  var AI_NOTE_AFTER_MS = 60 * 1000;
  var SLOW_AFTER_MS = 5 * 60 * 1000;
  var GIVE_UP_AFTER_MS = 20 * 60 * 1000;

  function clampPct(pct) {
    var n = Number(pct);
    if (!isFinite(n)) { n = 0; }
    return Math.max(0, Math.min(100, Math.round(n)));
  }

  function normStatus(s) {
    return Object.prototype.hasOwnProperty.call(STATUS_TEXT, s) ? s : 'PENDING';
  }

  function legOf(name) {
    if (name === 'PLANNER') { return 1; }
    if (name === 'BUDGET' || name === 'SYNTHESIZER') { return 3; }
    return 2;
  }

  /* Pure: groups agents into legs, keeping server order inside a leg. Returns only non-empty legs. */
  function groupLegs(agents) {
    var out = [];
    LEGS.forEach(function (leg) {
      var items = (agents || []).filter(function (a) { return a && legOf(a.name) === leg.key; });
      if (items.length) { out.push({ key: leg.key, title: leg.title, agents: items }); }
    });
    return out;
  }

  /* Pure: the honest "AI is still writing the rest" note. Needs more than 60 s on the page, at least one
     finished agent and at least one AI-heavy agent still running. Returns the labels of those agents, or null. */
  function aiWriting(agents, elapsedMs, done) {
    if (done || !agents || elapsedMs <= AI_NOTE_AFTER_MS) { return null; }
    var anyTerminal = agents.some(function (a) { return TERMINAL[normStatus(a.status)] === true; });
    if (!anyTerminal) { return null; }
    var running = agents.filter(function (a) {
      return AI_AGENTS[a.name] === true && normStatus(a.status) === 'RUNNING';
    }).map(function (a) { return a.label || a.name; });
    return running.length ? running : null;
  }

  if (typeof module === 'object' && module && module.exports) {
    module.exports = { clampPct: clampPct, groupLegs: groupLegs, aiWriting: aiWriting, legOf: legOf };
  }

  var root = typeof document === 'undefined' ? null : document.getElementById('status-root');
  if (!root) { return; }

  var pollUrl = root.getAttribute('data-poll-url');
  var resultUrl = root.getAttribute('data-result-url');

  var list = document.getElementById('agent-list');
  var barWrap = document.getElementById('overall-progress');
  var pctLabel = document.getElementById('overall-pct');
  var failedBox = document.getElementById('status-failed');
  var expiredBox = document.getElementById('status-expired');
  var slowBox = document.getElementById('status-slow');
  var aiBox = document.getElementById('status-ai-writing');
  var aiList = document.getElementById('status-ai-list');
  var questionBox = document.getElementById('status-question');

  var startedAt = Date.now();
  var timer = null;
  var stopped = false;
  var signature = '';
  var stops = {};

  function setText(el, text) {
    if (el.textContent !== text) { el.textContent = text; }
  }

  function setPct(pct) {
    var p = clampPct(pct);
    barWrap.setAttribute('aria-valuenow', String(p));
    barWrap.style.setProperty('--p', String(p));
    setText(pctLabel, p + '%');
  }

  function renderWaiting() {
    signature = '';
    stops = {};
    while (list.firstChild) { list.removeChild(list.firstChild); }
    var li = document.createElement('li');
    li.className = 'ta-waiting';
    li.textContent = 'Waiting for the first update';
    list.appendChild(li);
  }

  function buildStop(a) {
    var li = document.createElement('li');
    var dot = document.createElement('span');
    dot.className = 'ta-stop-dot';
    dot.setAttribute('aria-hidden', 'true');
    var body = document.createElement('div');
    body.className = 'ta-stop-body';
    var label = document.createElement('div');
    label.className = 'ta-stop-label';
    var msg = document.createElement('div');
    msg.className = 'ta-stop-msg';
    body.appendChild(label);
    body.appendChild(msg);
    var state = document.createElement('span');
    state.className = 'ta-stop-state';
    li.appendChild(dot);
    li.appendChild(body);
    li.appendChild(state);
    return { li: li, label: label, msg: msg, state: state };
  }

  function updateStop(stop, a) {
    var st = normStatus(a.status);
    var cls = 'ta-stop ta-stop--' + st.toLowerCase();
    if (stop.li.className !== cls) { stop.li.className = cls; }
    setText(stop.label, a.label || a.name || '');
    setText(stop.msg, a.message || '');
    stop.msg.hidden = !a.message;
    setText(stop.state, STATUS_TEXT[st]);
  }

  function render(agents) {
    if (!agents || !agents.length) { renderWaiting(); return; }
    var legs = groupLegs(agents);
    var sig = legs.map(function (l) {
      return l.key + ':' + l.agents.map(function (a) { return a.name; }).join(',');
    }).join('|');
    if (sig !== signature) {
      while (list.firstChild) { list.removeChild(list.firstChild); }
      stops = {};
      legs.forEach(function (leg) {
        var li = document.createElement('li');
        li.className = 'ta-leg';
        var title = document.createElement('p');
        title.className = 'ta-leg-title';
        title.textContent = leg.title;
        var ul = document.createElement('ul');
        ul.className = 'ta-stops';
        leg.agents.forEach(function (a) {
          var stop = buildStop(a);
          stops[a.name] = stop;
          ul.appendChild(stop.li);
        });
        li.appendChild(title);
        li.appendChild(ul);
        list.appendChild(li);
      });
      signature = sig;
    }
    agents.forEach(function (a) {
      if (stops[a.name]) { updateStop(stops[a.name], a); }
    });
  }

  function renderAiNote(agents, done) {
    var running = aiWriting(agents, Date.now() - startedAt, done);
    if (running) {
      setText(aiList, running.join(', '));
      aiBox.hidden = false;
    } else {
      aiBox.hidden = true;
    }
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
    if (timer) { window.clearTimeout(timer); timer = null; }
  }

  function poll() {
    if (stopped) { return; }
    if (Date.now() - startedAt > GIVE_UP_AFTER_MS) {
      stop();
      slowBox.hidden = false;
      return;
    }
    fetch(pollUrl, { credentials: 'same-origin', headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(function (res) {
        if (res.status === 404 || res.status === 403) {
          stop();
          aiBox.hidden = true;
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
        renderAiNote(data.agents, data.done === true);
        var awaiting = data.status === 'AWAITING_INPUT';
        if (questionBox) { questionBox.hidden = !awaiting; }
        if (awaiting) { slowBox.hidden = true; startedAt = Date.now(); }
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
        if (Date.now() - startedAt > SLOW_AFTER_MS) { slowBox.hidden = false; }
        schedule();
      })
      .catch(function () { schedule(); });
  }

  window.addEventListener('pagehide', stop);
  poll();
})();
