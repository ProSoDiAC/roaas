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

export function requestDecided(r: Json, mode: string | null): Response {
  if (r.state === 'approved') {
    return P.page('Approved', `<p>The offer went to the buyer at ${esc(P.tokens(r.price ?? r.proposed))}
(commitment <code>${esc(r.commitment_id)}</code>).</p><p>${esc(afterApproval(mode))}</p>`);
  }
  return P.page('Declined', '<p>No offer is sent. Nothing was paid.</p>');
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
