// Approval by email (decision D35). The operator approves each job from a one-time link in an email, instead of the
// seller Worker's /inbox page and the ENABLE at the lab PC:
//   - a proposal in Crow's request inbox: the job API reads the seller Worker's /requests (D33), emails the operator,
//     and on Approve asks the seller Worker to offer (POST /requests/<id>/approve). The offer's commitment is
//     remembered, so the funded job arrives already approved;
//   - a funded job not approved that way (a direct quote, or a proposal approved elsewhere): its "funded" email
//     carries its own link.
// The lab PC, in `--approval email` mode, runs a job only when the cloud marks it approved, after a warning, and only
// while the operator is on duty and has not paused the lab. These are the texts and pages; the logic is in lab.ts.
import * as P from './proposals';

type Json = Record<string, any>;
const iso = (ms: unknown) => new Date(Number(ms)).toISOString();
const esc = (s: unknown) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** What happens after an approval, as the lab PC's mode says (the agent's last status). */
export function afterApproval(mode: string | null): string {
  if (mode === 'email') {
    return 'Once the buyer pays, the lab PC runs the job by itself after a 10 s warning, unless the lab is paused or off ' +
      'duty. Pause (`roaas ops pause`, or the button on the job\'s page) before anyone enters the cell.';
  }
  if (mode === 'auto') return 'Once the buyer pays, the lab PC runs the job only if the robot\'s signed policy allows it.';
  return `Once the buyer pays, the run still waits for ENABLE at the robot (the lab PC is in ${mode ?? 'an unknown'} mode).`;
}

export function requestEmail(r: Json, mode: string | null, link: string): string {
  const scope = JSON.parse(r.scope);
  return [
    'A buyer sent a proposal through Crow\'s request inbox. Nothing is offered, paid or run unless you approve it.',
    '',
    `Order:          ${P.orderSummary(scope, undefined)}`,
    `Order SHA-256:  ${scope.orderSha256}`,
    `Buyer:          ${r.buyer}`,
    `Proposed price: ${P.tokens(r.proposed)}`,
    `Our price:      ${P.tokens(r.catalogue)}`,
    `Request:        ${r.id}`,
    '',
    `Approve or decline (one use, until ${iso(r.expires_ms)}):`,
    link,
    '',
    'If you approve, the buyer gets an offer at the proposed price.',
    afterApproval(mode),
    'Or on the lab PC: roaas ops approve <request> (or decline <request>).',
  ].join('\n');
}

export function requestPage(r: Json, mode: string | null): Response {
  const scope = JSON.parse(r.scope);
  return P.page('Proposal from Crow\'s inbox', `<dl>
<dt>Order</dt><dd>${esc(P.orderSummary(scope, undefined))}</dd>
<dt>Order SHA-256</dt><dd>${esc(scope.orderSha256)}</dd>
<dt>Buyer</dt><dd>${esc(r.buyer)}</dd>
<dt>Proposed price</dt><dd><strong>${esc(P.tokens(r.proposed))}</strong></dd>
<dt>Our price</dt><dd>${esc(P.tokens(r.catalogue))}</dd>
<dt>Decide before</dt><dd>${esc(iso(r.expires_ms))}</dd></dl>
<form method="post"><button class="ok" name="decision" value="approve">Approve</button>
<button class="no" name="decision" value="decline">Decline</button></form>
<p class="note">Approve sends the buyer an offer at the proposed price. ${esc(afterApproval(mode))}</p>`);
}

/** The outcome of a request, for its link after the decision (a second click, a reload, another device). */
export function requestDecided(r: Json, mode: string | null): Response {
  const how = `${r.via ? ` ${esc(r.via)}` : ''}${r.decided_ms ? `, ${esc(iso(r.decided_ms))}` : ''}`;
  if (r.state === 'approved') {
    return P.page('Approved', `<p>Approved${how}. The offer went to the buyer at ${esc(P.tokens(r.price ?? r.proposed))}
(commitment <code>${esc(r.commitment_id)}</code>).</p><p>${esc(afterApproval(mode))}</p>`);
  }
  if (r.state === 'declined') return P.page('Declined', `<p>Declined${how}. No offer is sent. Nothing was paid.</p>`);
  if (r.state === 'failed') return P.page('Not offered', `<p>Crow's seller Worker refused the answer: ${esc(r.detail)}</p>`, 409);
  return P.page('Expired', '<p>The request expired before an answer. Nothing was offered or paid.</p>', 410);
}

/** The "funded" email's text. `link`: the job's own approval link, when it waits for one. */
export function fundedEmail(j: Json, priceLine: string, mode: string | null, approvedVia: string | null, link: string | null): string {
  const head = [
    `Job ${j.id}`, `Commitment ${j.commitment_id}`, `Buyer ${j.buyer || 'unknown'}`, priceLine,
    `Deliver before ${iso(j.deliver_by_ms)}`, '',
  ];
  if (approvedVia) {
    return ['A Crow deal is funded. You approved its proposal (' + approvedVia + ').', '', ...head, afterApproval(mode),
      ...(link ? ['', 'The job\'s page (state, and a button to pause the lab):', link] : [])].join('\n');
  }
  if (link) {
    return ['A Crow deal is funded and waits for your approval.', '', ...head,
      `Approve or decline the run (until ${iso(j.deliver_by_ms)}):`, link, '',
      'Approve: the lab PC runs it by itself after a 10 s warning, unless the lab is paused or off duty.',
      `Or on the lab PC: roaas ops approve ${j.id} (or decline ${j.id}).`].join('\n');
  }
  return ['A Crow deal is funded and waits for the operator.', '', ...head].join('\n');
}

export function jobPage(j: Json, paused: boolean): Response {
  const scope = JSON.parse(j.scope);
  const waiting = !j.approved_by && ['started', 'claimed', 'awaiting_approval'].includes(j.state);
  const buttons = [
    ...(waiting ? ['<button class="ok" name="decision" value="approve">Approve the run</button>',
                   '<button class="no" name="decision" value="decline">Decline</button>'] : []),
    ...(paused ? [] : ['<button class="no" name="decision" value="pause">Pause the lab</button>']),
  ];
  return P.page(`Job ${j.id}`, `<dl>
<dt>Order</dt><dd>${esc(P.orderSummary(scope, undefined))}</dd>
<dt>Buyer</dt><dd>${esc(j.buyer || 'unknown')}</dd>
<dt>Commitment</dt><dd>${esc(j.commitment_id)}</dd>
<dt>State</dt><dd><strong>${esc(j.state)}</strong>${j.detail ? ` (${esc(j.detail)})` : ''}</dd>
<dt>Approved</dt><dd>${j.approved_by ? `yes, ${esc(j.approved_by)}, ${esc(iso(j.approved_ms))}` : 'not yet'}</dd>
<dt>Deliver before</dt><dd>${esc(iso(j.deliver_by_ms))}</dd>
<dt>Lab</dt><dd>${paused ? 'paused: nothing starts until `roaas ops resume`' : 'not paused'}</dd></dl>
${buttons.length ? `<form method="post">${buttons.join('\n')}</form>` : ''}
<p class="note">Approve: the lab PC runs it after a 10 s warning, unless the lab is paused or off duty. Pause stops any
job from starting (one already moving: the emergency stop); resume with <code>roaas ops resume</code>.</p>`);
}

/** The "delivered" email: the recording is with the buyer; one more email comes when Crow closes the deal. */
export function deliveredEmail(j: Json, bytes: number): string {
  return [
    `The robot's run is recorded, signed and delivered (${Math.round(bytes / 1024)} KB): Crow's seller Worker hands it`,
    'to the buyer, and Crow\'s adjudicators check it against the deal\'s rules.',
    '',
    `Job ${j.id}`, `Commitment ${j.commitment_id}`, '',
    'You get one more email when Crow closes the deal: the payment released to the lab, or refunded to the buyer.',
  ].join('\n');
}

const STEP: Record<string, string> = {
  started: 'paid by the buyer: Crow holds the money',
  claimed: 'taken by the lab PC',
  awaiting_approval: 'checked by the lab PC',
  running: 'the robot moved',
  packaged: 'recording signed and packaged',
  delivered: 'delivered to the buyer through Crow',
  released: 'Crow released the payment to the lab',
  refunded: 'Crow refunded the buyer',
};

/** Times in the operator's zone, or in UTC when that zone is unknown. */
function clock(tz: string): { fmt: (ms: unknown) => string; zone: string } {
  const at = (ms: unknown, show: (d: Date) => string) => (Number.isFinite(Number(ms)) ? show(new Date(Number(ms))) : 'unknown');
  try {
    const f = new Intl.DateTimeFormat('en-GB', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit',
                                                 hour: '2-digit', minute: '2-digit', second: '2-digit' });
    return { fmt: (ms) => at(ms, (d) => f.format(d)), zone: tz };
  } catch {
    return { fmt: (ms) => at(ms, (d) => d.toISOString().replace('T', ' ').slice(0, 19)), zone: 'UTC' };
  }
}

/** New sealed messages for the seller (D49). Their text stays out: it is sealed so that only the seller opens it. */
export function notesEmail(notes: Json[], robot: string, base: string | null, tz: string): { subject: string; text: string } {
  const { fmt, zone } = clock(tz);
  const from = (n: Json) => (/^0x[0-9a-fA-F]{40}$/.test(String(n.from)) ? String(n.from) : 'an unknown address');
  const one = notes.length === 1;
  return {
    subject: one ? `new message from ${from(notes[0]!).slice(0, 10)}…` : `${notes.length} new messages`,
    text: [
      `${one ? 'A private message' : `${notes.length} private messages`} arrived on Crow for the seller of ${robot}.`, '',
      ...notes.slice(0, 20).flatMap((n) => [`From:     ${from(n)}`, `Received: ${fmt(Date.parse(n.receivedAt))} (${zone})`,
                                            `Deleted:  ${fmt(Date.parse(n.expiresAt))}`, '']),
      ...(notes.length > 20 ? [`and ${notes.length - 20} more.`, ''] : []),
      'Read and answer on the inbox page, with the approval credential:',
      base ? `${base}/inbox` : 'the job API\'s address, /inbox', '',
      'The text is not in this email: the message is sealed, and only the page shows it. A message moves no money and starts',
      'nothing. Whoever wrote it is known only by that address.',
    ].join('\n'),
  };
}

/** The last email of a job: Crow has closed its deal. */
export function settledEmail(j: Json, events: Json[], req: Json | null, final: string, dealUrl: string, tz: string): { subject: string; text: string } {
  const { fmt, zone } = clock(tz);
  const price = j.deal_price ? P.tokens(String(j.deal_price)) : (req?.price ? P.tokens(String(req.price)) : '?');
  const scope = JSON.parse(j.scope);
  const lines: string[] = [];
  if (req) {
    lines.push(`  ${fmt(req.received_ms)}  proposal received through Crow's inbox (${P.tokens(String(req.proposed))})`);
    if (req.decided_ms) lines.push(`  ${fmt(req.decided_ms)}  approved ${req.via ?? ''}; offer sent at ${P.tokens(String(req.price ?? req.proposed))}`);
  }
  const seen = new Set<string>();
  for (const e of events) {
    if (seen.has(e.state) && e.state !== 'failed') continue;
    seen.add(e.state);
    const label = STEP[e.state] ?? e.state;
    const extra = e.state === 'packaged' && e.detail ? ` (${Math.round(Number(String(e.detail).split(' ')[0]) / 1024)} KB)` : '';
    lines.push(`  ${fmt(e.ts)}  ${label}${extra}`);
  }
  const ok = final === 'Released';
  const subject = ok ? `job ${j.id} COMPLETED AND PAID: ${price}`
    : final === 'Refunded' ? `job ${j.id} NOT paid: refunded to the buyer` : `job ${j.id} closed on Crow: ${final}`;
  const head = ok
    ? ['Everything went well: the robot ran the job, the buyer received the recording, Crow\'s adjudicators accepted it',
       `and released the payment (${price}) to the lab. Nothing else to do.`]
    : final === 'Refunded'
      ? ['Crow refunded the buyer: the lab is not paid for this job. `roaas ops job ' + j.id + '` shows what happened.']
      : [`Crow's deal ended as "${final}". \`roaas ops job ${j.id}\` shows what happened.`];
  return { subject, text: [
    ...head, '',
    `Result:      ${ok ? `PAID, ${price}` : final}`,
    `Order:       ${P.orderSummary(scope, undefined)}`,
    `Buyer:       ${j.buyer || 'unknown'}`,
    `Approved:    ${j.approved_by ? `${j.approved_by}` : 'at the arm (ENABLE) or by the policy'}`,
    `Job:         ${j.id}`,
    `Commitment:  ${j.commitment_id}`,
    '',
    `What happened (${zone}):`,
    ...lines,
    '',
    `The deal on Crow: ${dealUrl}`,
  ].join('\n') };
}

