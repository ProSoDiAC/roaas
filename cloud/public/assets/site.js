// ROaaS site: fills the static pages with live data from the job API on the same origin (/api/status, /api/offers,
// /api/validate). The HTML already carries the last known values, so the pages read fine without it.
// No innerHTML: every value is written with textContent or CSSOM, so the strict Content-Security-Policy holds.
(() => {
  'use strict';

  const ONE_TOKEN = 1000000n;                       // tUSDC has 6 decimals
  const STATUS_EVERY_MS = 30000;
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const tokens = (base) => {
    const n = BigInt(base);
    if (n % ONE_TOKEN === 0n) return (n / ONE_TOKEN).toLocaleString('en-US');
    return (Number(n) / 1e6).toLocaleString('en-US', { maximumFractionDigits: 2 });
  };

  async function getJSON(url, init) {
    const r = await fetch(url, init);
    let body = {};
    try { body = await r.json(); } catch { /* not JSON */ }
    return { ok: r.ok, status: r.status, body };
  }

  // ------------------------------------------------------------------ robot status
  function describe(s) {
    if (!s || !s.online) return ['offline', 'Offline right now'];
    if (s.busy) return ['busy', 'Running a job'];
    if (s.paused) return ['paused', 'Paused by the operator'];
    if (!s.on_duty) return ['paused', 'Operator off duty'];
    if (!s.ready) return ['paused', 'Not ready'];
    return ['online', 'Online now'];
  }

  function showStatus(s) {
    for (const el of $$('[data-status]')) {
      const robot = el.closest('[data-robot]')?.dataset.robot;
      if (s && s.robot && robot && robot !== s.robot) continue;
      const [state, text] = describe(s);
      el.dataset.state = state;
      const queue = s && s.online && el.hasAttribute('data-queue')
        ? ` · ${s.queue} ${s.queue === 1 ? 'job' : 'jobs'} waiting` : '';
      el.textContent = text + queue;
    }
  }

  async function refreshStatus() {
    try {
      const r = await getJSON('/api/status');
      showStatus(r.ok ? r.body : null);
    } catch {
      showStatus(null);
    }
  }

  // ------------------------------------------------------------------ offers: prices, delivery, limits
  const priceOf = (offer, stops, repeats) => {
    const a = offer.price.amounts_base_units;
    const times = offer.task === 'repeatability' ? BigInt(repeats) : 1n;
    return BigInt(a.base) + BigInt(a.per_waypoint) * BigInt(stops) * times;
  };

  function fillRobotFacts(root, offers) {
    if (!offers.length) return;
    const from = offers.map((o) => priceOf(o, 1, 1)).reduce((a, b) => (b < a ? b : a));
    for (const el of $$('[data-price-from]', root)) el.textContent = tokens(from);
    const secs = Number(offers[0].deliver_within_sec);
    if (secs > 0) for (const el of $$('[data-delivery-hours]', root)) el.textContent = String(Math.round(secs / 3600));
    const fw = offers[0].robot && offers[0].robot.controller_firmware;
    if (fw) for (const el of $$('[data-firmware]', root)) el.textContent = fw;
  }

  function fillEnvelope(root, offers) {
    const env = offers[0] && offers[0].limits && offers[0].limits.allowed_envelope_deg;
    const dl = $('[data-envelope]', root);
    if (!dl || !Array.isArray(env)) return;
    const bars = $$('.bar span', dl);
    const ranges = $$('.range', dl);
    env.forEach(([lo, hi], i) => {
      if (!bars[i]) return;
      bars[i].style.setProperty('--lo', `${((lo + 180) / 360) * 100}%`);
      bars[i].style.setProperty('--hi', `${((hi + 180) / 360) * 100}%`);
      if (ranges[i]) ranges[i].textContent = lo === -hi ? `±${hi}°` : `${lo}° … ${hi}°`;
    });
  }

  // ------------------------------------------------------------------ price calculator
  function setupCalculator(form, offers) {
    const byTask = Object.fromEntries(offers.map((o) => [o.task, o]));
    const limits = (task) => {
      const props = byTask[task] && byTask[task].order && byTask[task].order.params_schema
        ? byTask[task].order.params_schema.properties : {};
      return {
        stops: (props.waypoints && props.waypoints.maxItems) || (task === 'repeatability' ? 5 : 10),
        repeats: (props.repetitions && props.repetitions.maximum) || 10,
      };
    };
    const state = { task: 'joint_waypoints', stops: 3, repeats: 5 };
    const total = $('[data-total]');
    const formula = $('[data-formula]');
    const repeatsBox = $('[data-repeats-counter]', form);

    function render() {
      const max = limits(state.task);
      state.stops = Math.min(Math.max(state.stops, 1), max.stops);
      state.repeats = Math.min(Math.max(state.repeats, 1), max.repeats);
      const repeat = state.task === 'repeatability';
      $('#stops').textContent = String(state.stops);
      $('#repeats').textContent = String(state.repeats);
      for (const el of $$('[data-stops-max]', form)) el.textContent = String(max.stops);
      for (const el of $$('[data-repeats-max]', form)) el.textContent = String(max.repeats);
      if (repeatsBox) repeatsBox.hidden = !repeat;
      for (const b of $$('[data-step]', form)) {
        const key = b.dataset.step;
        const delta = Number(b.dataset.delta);
        b.disabled = delta < 0 ? state[key] <= 1 : state[key] >= max[key];
      }
      const offer = byTask[state.task];
      if (!offer) return;
      const a = offer.price.amounts_base_units;
      if (total) total.textContent = tokens(priceOf(offer, state.stops, state.repeats));
      if (formula) {
        const base = `${tokens(a.base)} + ${tokens(a.per_waypoint)} × ${state.stops} ${state.stops === 1 ? 'stop' : 'stops'}`;
        formula.textContent = repeat ? `${base} × ${state.repeats} ${state.repeats === 1 ? 'repeat' : 'repeats'}` : base;
      }
    }

    form.addEventListener('change', (e) => {
      if (e.target.name === 'task') { state.task = e.target.value; render(); }
    });
    form.addEventListener('click', (e) => {
      const b = e.target.closest('[data-step]');
      if (!b || b.disabled) return;
      state[b.dataset.step] += Number(b.dataset.delta);
      render();
    });
    form.addEventListener('submit', (e) => e.preventDefault());
    const checked = $('input[name="task"]:checked', form);
    if (checked) state.task = checked.value;
    render();
  }

  // ------------------------------------------------------------------ order check
  function randomHex(bytes) {
    const a = new Uint8Array(bytes);
    crypto.getRandomValues(a);
    return Array.from(a, (b) => b.toString(16).padStart(2, '0')).join('');
  }

  function showResult(box, ok, title, items) {
    box.replaceChildren();
    box.dataset.ok = String(ok);
    const strong = document.createElement('strong');
    strong.textContent = title;
    box.append(strong);
    if (items.length) {
      const ul = document.createElement('ul');
      for (const t of items) {
        const li = document.createElement('li');
        li.textContent = t;
        ul.append(li);
      }
      box.append(ul);
    }
  }

  function setupValidate(form, offers) {
    const textarea = $('textarea', form);
    const box = $('[data-validate-result]', form);
    const example = offers.find((o) => o.task === 'joint_waypoints') || offers[0];

    $('[data-example]', form)?.addEventListener('click', () => {
      if (!example || !example.order || !example.order.example) return;
      const order = JSON.parse(JSON.stringify(example.order.example));
      order.nonce = randomHex(16);
      order.issued_at_utc = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
      order.order_id = `example-${order.issued_at_utc.slice(0, 10)}`;
      textarea.value = JSON.stringify(order, null, 2);
      textarea.focus();
    });

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const orderText = textarea.value.trim();
      if (!orderText) { showResult(box, false, 'Paste an order first, or fill in the example.', []); return; }
      const button = $('button[type="submit"]', form);
      button.disabled = true;
      showResult(box, true, 'Checking with the lab…', []);
      try {
        const r = await getJSON('/api/validate', {
          method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ orderText }),
        });
        const v = r.body || {};
        if (r.status === 429) {
          showResult(box, false, 'Too many checks in the last minute. Try again shortly.', []);
        } else if (v.ok) {
          const est = v.estimate || {};
          const lines = [];
          if (est.motion_s != null) lines.push(`Motion about ${Math.round(est.motion_s)} s, at most ${Math.round(est.motion_upper_s)} s.`);
          if (est.recording_upper_s != null) lines.push(`Recording at most ${Math.round(est.recording_upper_s)} s.`);
          for (const w of v.warnings || []) lines.push(`Note: ${w}`);
          showResult(box, true, 'The lab accepts this order.', lines);
        } else {
          const errors = v.errors || [];
          const offline = errors.some((x) => /not connected|did not answer/.test(x));
          showResult(box, false, offline
            ? 'The lab PC is offline right now, so orders cannot be checked. Try again later.'
            : 'The lab refuses this order:', offline ? [] : errors);
        }
      } catch {
        showResult(box, false, 'The check did not reach the lab. Try again later.', []);
      } finally {
        button.disabled = false;
      }
    });
  }

  // ------------------------------------------------------------------ start
  async function start() {
    refreshStatus();
    setInterval(() => { if (document.visibilityState === 'visible') refreshStatus(); }, STATUS_EVERY_MS);
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') refreshStatus(); });

    let all = { offers: [] };
    try {
      const r = await getJSON('/api/offers');
      if (r.ok && Array.isArray(r.body.offers)) all = r.body;
    } catch { /* keep the values written in the page */ }

    for (const root of $$('[data-robot]')) {
      const offers = all.offers.filter((o) => o.robot && o.robot.id === root.dataset.robot);
      fillRobotFacts(root, offers);
      fillEnvelope(root, offers);
      const calc = $('[data-calculator]', root);
      if (calc) setupCalculator(calc, offers);
      const check = $('[data-validate]', root);
      if (check) setupValidate(check, offers);
    }
  }

  start();
})();
