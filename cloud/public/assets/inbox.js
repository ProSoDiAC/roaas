// The operator's inbox (/inbox, D48): buyers' requests and sealed messages, read from /api/inbox on this origin.
// Everything shown here was written by other people: it is only ever set as text (no innerHTML), and links in it are
// not made clickable.
(() => {
  'use strict';

  const KEY = 'roaas-inbox';                         // the credential, in this tab only (sessionStorage)
  const EVERY_MS = 30_000;
  const NAMES = { dobot_cr3a: 'DOBOT CR3A', modalai_starling_2: 'ModalAI Starling 2' };
  const $ = (sel, root = document) => root.querySelector(sel);
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };

  // ------------------------------------------------------------------ words
  const date = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  const when = (iso) => { const t = Date.parse(iso); return Number.isNaN(t) ? 'unknown time' : date.format(t); };
  const short = (address) => `${String(address).slice(0, 8)}…${String(address).slice(-6)}`;

  function left(iso) {
    const min = Math.round((Date.parse(iso) - Date.now()) / 60_000);
    if (!(min > 0)) return 'now';
    const [n, unit] = min < 60 ? [min, 'minute'] : min < 48 * 60 ? [Math.round(min / 60), 'hour'] : [Math.round(min / 1440), 'day'];
    return `in ${n} ${unit}${n === 1 ? '' : 's'}`;
  }
  const soon = (iso, hours) => Date.parse(iso) - Date.now() < hours * 3_600_000;

  /** Base units (6 decimals) to tUSDC and back, on strings: prices are never rounded. */
  function fromBase(units) {
    const s = String(units ?? '').padStart(7, '0');
    if (!/^\d+$/.test(s)) return '?';
    const cents = s.slice(-6).replace(/0+$/, '');
    return s.slice(0, -6) + (cents ? `.${cents}` : '');
  }
  function toBase(text) {
    const m = /^(\d{1,12})(?:[.,](\d{1,6}))?$/.exec(text.trim());
    const units = m ? (m[1] + (m[2] ?? '').padEnd(6, '0')).replace(/^0+/, '') : '';
    return units || null;
  }

  /** The little Markdown people write in a message: paragraphs, lists, headings, code, bold. */
  function letter(text, into) {
    const inline = (s, parent) => {
      let at = 0;
      for (const m of s.matchAll(/\*\*(.+?)\*\*|`([^`]+)`/g)) {
        parent.append(s.slice(at, m.index));
        if (m[2] !== undefined) parent.append(el('code', m[2]));
        else { const b = el('strong'); inline(m[1], b); parent.append(b); }
        at = m.index + m[0].length;
      }
      parent.append(s.slice(at));
      return parent;
    };
    let block = null;                                // the open paragraph, list or code block
    let kind = '';
    const open = (k, tag) => { if (kind !== k) { block = el(tag); into.append(block); kind = k; } return block; };
    let para = [];
    const close = () => { if (para.length) { inline(para.join('\n'), open('p', 'p')); para = []; } kind = ''; block = null; };
    let code = null;
    let blank = false;
    for (const line of String(text).split('\n')) {
      if (/^\s*```/.test(line)) { if (code) code = null; else { close(); code = el('pre', ''); into.append(code); } continue; }
      if (code) { code.textContent += (code.textContent ? '\n' : '') + line; continue; }
      if (!line.trim()) { if (kind !== 'ul' && kind !== 'ol') close(); blank = true; continue; }
      const heading = /^#{1,6}\s+(.*)/.exec(line);
      const item = /^\s*(?:[-*•]|(\d{1,3})[.)])\s+(.*)/.exec(line);
      if (heading) { close(); into.append(inline(heading[1], el('h3'))); }
      else if (item) {
        const k = item[1] === undefined ? 'ul' : 'ol';
        if (kind !== k) { close(); if (k === 'ol') open(k, k).start = Number(item[1]); else open(k, k); }
        block.append(inline(item[2], el('li')));
      } else if ((kind === 'ul' || kind === 'ol') && !blank) inline(` ${line.trim()}`, block.lastElementChild);
      else { if (kind) close(); para.push(line); }
      blank = false;
    }
    close();
  }

  // ------------------------------------------------------------------ the job API
  const credential = () => sessionStorage.getItem(KEY) ?? '';
  async function api(method, path = '', body) {
    let r;
    try {
      r = await fetch(`/api/inbox${path}`, { method, headers: { authorization: `Bearer ${credential()}`, 'content-type': 'application/json' },
                                             body: body && JSON.stringify(body), cache: 'no-store' });
    } catch { throw new Error('No answer: check the network and try again.'); }
    const out = await r.json().catch(() => ({}));
    if (r.ok) return out;
    throw Object.assign(new Error(out.error ?? `The server answered ${r.status}.`), { status: r.status });
  }

  const say = (text) => { $('#said').textContent = text; };
  /** One action of a form: its buttons wait, and a problem is written in the card. */
  async function act(card, work) {
    const buttons = [...card.querySelectorAll('button')].filter((b) => !b.disabled);
    const error = $('[data-error]', card);
    error.textContent = '';
    for (const b of buttons) b.disabled = true;
    try { await work(); } catch (e) {
      if (e.status === 401) signedOut('That credential is no longer accepted.');
      else error.textContent = e.message;
    } finally { for (const b of buttons) b.disabled = false; }
  }

  // ------------------------------------------------------------------ requests
  function requestCard(r) {
    const card = $('#request-template').content.cloneNode(true).firstElementChild;
    const price = $('[data-price]', card);
    const approve = $('[data-approve-label]', card);
    $('[data-summary]', card).textContent = r.summary || r.scope?.task || 'An order';
    $('[data-buyer]', card).textContent = short(r.buyer);
    $('[data-buyer]', card).title = r.buyer;
    $('[data-proposed]', card).textContent = `${fromBase(r.proposed?.amount)} tUSDC`;
    $('[data-catalogue]', card).textContent = r.catalogue ? `${fromBase(r.catalogue.amount)} tUSDC` : 'not known';
    let order = r.scope?.orderText ?? '';
    try { order = JSON.stringify(JSON.parse(order), null, 2); } catch { /* shown as it came */ }
    $('[data-order]', card).textContent = order;
    price.value = fromBase(r.proposed?.amount);
    const label = () => {
      const units = toBase(price.value);
      approve.textContent = units ? `Approve at ${fromBase(units)} tUSDC` : 'Approve';
      price.setAttribute('aria-invalid', String(!units));
    };
    price.addEventListener('input', label);
    label();
    $('[data-approve]', card).addEventListener('submit', (e) => {
      e.preventDefault();
      act(card, async () => {
        const units = toBase(price.value);
        if (!units) throw new Error('Write the price as a number above 0, for example 199 or 199.5.');
        const same = units === String(r.proposed?.amount);
        await api('POST', `/requests/${r.requestId}/approve`, same ? {} : { price: units });
        say('Approved: the offer went to the buyer.');
        await load();
      });
    });
    $('[data-decline]', card).addEventListener('submit', (e) => {
      e.preventDefault();
      act(card, async () => {
        const reason = $('[data-reason]', card).value.trim();
        await api('POST', `/requests/${r.requestId}/decline`, reason ? { reason } : {});
        say('Declined.');
        await load();
      });
    });
    return card;
  }

  // ------------------------------------------------------------------ messages
  const draftKey = (id) => `roaas-draft:${id}`;
  function messageCard(n) {
    const card = $('#message-template').content.cloneNode(true).firstElementChild;
    const box = $('[data-reply-text]', card);
    box.id = `reply-${n.noteId}`;
    $('[data-reply-label]', card).htmlFor = box.id;
    $('[data-from]', card).textContent = short(n.from);
    $('[data-from]', card).title = n.from;
    $('[data-received]', card).textContent = `Received ${when(n.receivedAt)}`;
    $('[data-received]', card).dateTime = n.receivedAt;
    letter(n.text, $('[data-text]', card));
    box.value = localStorage.getItem(draftKey(n.noteId)) ?? '';           // an unsent reply survives a reload
    box.addEventListener('input', () => localStorage.setItem(draftKey(n.noteId), box.value));
    $('[data-reply]', card).addEventListener('submit', (e) => {
      e.preventDefault();
      act(card, async () => {
        const text = box.value.trim();
        if (!text) throw new Error('Write a reply first.');
        await api('POST', `/notes/${n.noteId}/reply`, { text });
        localStorage.removeItem(draftKey(n.noteId));
        box.value = '';
        say('Reply sent.');
        await load();
      });
    });
    $('[data-remove]', card).addEventListener('click', () => {
      const dialog = $('#confirm-remove');
      dialog.returnValue = '';
      dialog.onclose = () => {
        if (dialog.returnValue !== 'remove') return;
        act(card, async () => {
          await api('POST', `/notes/${n.noteId}/dismiss`);
          localStorage.removeItem(draftKey(n.noteId));
          say('Message removed.');
          await load();
        });
      };
      dialog.showModal();
    });
    return card;
  }
  function showReplies(card, replies) {
    const box = $('[data-replies]', card);
    if (box.childElementCount === replies.length) return;
    $('[data-reply-label]', card).textContent = 'Write again';
    box.replaceChildren(...replies.map((r) => {
      const sent = el('div', undefined, 'sent');
      const text = el('div', undefined, 'letter');
      letter(r.text, text);
      sent.append(el('p', `You replied, ${when(r.at)}`), text);
      return sent;
    }));
  }

  // ------------------------------------------------------------------ the page
  /** Cards by id: a card already on the page stays as it is, so a refresh never touches what the operator is typing. */
  const cards = { requests: new Map(), messages: new Map() };
  function show(name, items, idOf, make, update) {
    const known = cards[name];
    const ids = new Set(items.map(idOf));
    for (const [id, card] of known) if (!ids.has(id)) { card.remove(); known.delete(id); }
    items.forEach((item, i) => {
      const id = idOf(item);
      if (!known.has(id)) {
        known.set(id, make(item));
        $(`#${name}`).insertBefore(known.get(id), $(`#${name}`).children[i] ?? null);
      }
      update(known.get(id), item);
    });
    $(`#${name}-empty`).hidden = items.length > 0;
    $(`#${name}-count`).hidden = items.length === 0;
    $(`#${name}-count`).textContent = String(items.length);
  }
  const deadline = (card, text, urgent) => {
    const d = $('[data-deadline]', card);
    d.textContent = text;
    d.toggleAttribute('data-soon', urgent);
  };

  const ENDED = { offered: 'approved', declined: 'declined', expired: 'expired without an answer' };
  async function load() {
    const d = await api('GET');
    const waiting = d.requests.filter((r) => r.status === 'pending');
    const earlier = d.requests.filter((r) => r.status !== 'pending');
    $('#robot-name').textContent = NAMES[d.robot] ?? d.robot;
    show('requests', waiting, (r) => r.requestId, requestCard,
         (card, r) => deadline(card, `Answer before ${when(r.expiresAt)}`, soon(r.expiresAt, 2)));
    show('messages', d.notes, (n) => n.noteId, messageCard, (card, n) => {
      deadline(card, `deleted ${left(n.expiresAt)}`, soon(n.expiresAt, 24));
      showReplies(card, n.replies);
    });
    $('#earlier').hidden = earlier.length === 0;
    $('#earlier-list').replaceChildren(...earlier.map((r) => el('li',
      `${r.summary}: ${ENDED[r.status] ?? r.status}${r.price ? ` at ${fromBase(r.price.amount)} tUSDC` : ''} (buyer ${short(r.buyer)})`)));
    $('#problem').textContent = '';
    $('#updated').textContent = `Updated ${new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' }).format(new Date())}.`;
    const n = waiting.length + d.notes.length;
    document.title = `${n ? `(${n}) ` : ''}Inbox · ROaaS`;
    $('#sign-in').hidden = true;
    $('#content').hidden = false;
    $('#sign-out').hidden = false;
  }

  function signedOut(why = '') {
    sessionStorage.removeItem(KEY);
    for (const name of ['requests', 'messages']) { cards[name].clear(); $(`#${name}`).replaceChildren(); }
    $('#content').hidden = true;
    $('#sign-out').hidden = true;
    $('#sign-in').hidden = false;
    $('#sign-in-error').textContent = why;
    document.title = 'Inbox · ROaaS';
    $('#credential').focus();
  }

  async function refresh() {
    try { await load(); } catch (e) {
      if (e.status === 401) signedOut('That credential is not accepted. Copy it again and retry.');
      else if ($('#content').hidden) { $('#sign-in').hidden = false; $('#sign-in-error').textContent = e.message; }
      else $('#problem').textContent = `Not updated: ${e.message}`;
    }
  }

  $('#sign-in-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const button = $('button[type="submit"]', e.target);
    button.disabled = true;
    $('#sign-in-error').textContent = '';
    sessionStorage.setItem(KEY, $('#credential').value.trim());
    await refresh();
    if (credential() && !$('#content').hidden) $('#credential').value = '';
    button.disabled = false;
  });
  $('#reveal').addEventListener('click', (e) => {
    const shown = $('#credential').type === 'text';
    $('#credential').type = shown ? 'password' : 'text';
    e.target.textContent = shown ? 'Show' : 'Hide';
    e.target.setAttribute('aria-pressed', String(!shown));
  });
  $('#sign-out').addEventListener('click', () => signedOut());
  $('#refresh').addEventListener('click', refresh);
  setInterval(() => { if (credential() && !document.hidden) refresh(); }, EVERY_MS);
  document.addEventListener('visibilitychange', () => { if (credential() && !document.hidden) refresh(); });

  if (credential()) refresh();
  else signedOut();
})();
