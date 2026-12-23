// Price proposals (decision D30). A buyer may add to a quote `options.offerPrice` (base units) and
// `options.deliverWithinSec`. A lower price, or a shorter delivery window than ours, is decided by the lab's
// operator, not by a rule: the first quote is refused while the operator is emailed a one-time link; once the
// operator accepts, the same quote asked again is priced at the proposal. Crow's protocol has no negotiation message
// (its PRD: "agents negotiate out of band"), so the buyer asks again, and follows the proposal at a public address.

export const MIN_DELIVER_SEC = 7201;              // Crow's operators refuse a delivery window of 7200 s or less
export const MAX_DELIVER_SEC = 1_209_600;         // 14 days
export const DECIDE_SEC = 86_400;                 // a pending proposal, and its link, last a day
export const ACCEPTED_SEC = 86_400;               // an accepted proposal can be quoted for a day
export const MAX_PENDING = 5;                     // at most this many proposals wait for the operator at once
export const RETRY_AFTER_SEC = 600;
const TOKEN_DECIMALS = 6;                         // Crow Test USDC
const BASE_UNITS = /^[1-9][0-9]{0,30}$/;

type Json = Record<string, any>;

export interface Asked { price: string; deliverWithinSec: number; needsOperator: boolean; error?: string }

/** What the buyer asks for, from the quote's options; `needsOperator` when it is below our price or window. */
export function askedTerms(options: unknown, listPrice: string, ourDeliverSec: number): Asked {
  const o: Json = options && typeof options === 'object' && !Array.isArray(options) ? (options as Json) : {};
  const out: Asked = { price: listPrice, deliverWithinSec: ourDeliverSec, needsOperator: false };
  if (o.offerPrice !== undefined) {
    if (typeof o.offerPrice !== 'string' || !BASE_UNITS.test(o.offerPrice)) {
      return { ...out, error: 'options.offerPrice must be base units as a decimal string, such as "199000000" for 199 tUSDC' };
    }
    if (BigInt(o.offerPrice) < BigInt(listPrice)) out.price = o.offerPrice;   // at or above the list: the list price
  }
  if (o.deliverWithinSec !== undefined) {
    const d = o.deliverWithinSec;
    if (!Number.isSafeInteger(d) || d < MIN_DELIVER_SEC || d > MAX_DELIVER_SEC) {
      return { ...out, error: `options.deliverWithinSec must be a whole number of seconds from ${MIN_DELIVER_SEC} to ${MAX_DELIVER_SEC}` };
    }
    out.deliverWithinSec = d;
  }
  out.needsOperator = out.price !== listPrice || out.deliverWithinSec < ourDeliverSec;
  return out;
}

/** pending | accepted | refused | used | expired */
export function stateOf(p: Json, now = Date.now()): string {
  return (p.state === 'pending' || p.state === 'accepted') && now > Number(p.expires_ms) ? 'expired' : String(p.state);
}

/** What anyone may read about a proposal: no link, no order text. */
export function publicView(p: Json): Json {
  return { id: p.id, orderSha256: p.order_sha256, listPrice: p.list_price, offerPrice: p.offer_price,
           deliverWithinSec: p.deliver_within_sec, state: stateOf(p), expiresAt: new Date(Number(p.expires_ms)).toISOString() };
}

export function tokens(base: string): string {
  const v = BigInt(base), unit = 10n ** BigInt(TOKEN_DECIMALS);
  const frac = (v % unit).toString().padStart(TOKEN_DECIMALS, '0').replace(/0+$/, '');
  return `${v / unit}${frac ? '.' + frac : ''} tUSDC`;
}

export function duration(sec: number): string {
  return sec % 86_400 === 0 ? `${sec / 86_400} day${sec === 86_400 ? '' : 's'}` : `${Math.round(sec / 360) / 10} hours`;
}

/** One line about the order, from its text (validated by the lab before any proposal is stored). */
export function orderSummary(scope: Json, estimate: Json | undefined): string {
  let order: Json = {};
  try { order = JSON.parse(scope.orderText); } catch { /* the lab validated it */ }
  const params: Json = 'schema' in order ? order.params ?? {} : order;
  const parts = [String(scope.task)];
  if (Array.isArray(params.waypoints)) parts.push(`${params.waypoints.length} waypoints`);
  if (params.repetitions !== undefined) parts.push(`${Number(params.repetitions)} repetitions`);
  if (params.speed_factor !== undefined) parts.push(`speed ${Number(params.speed_factor)}%`);
  if (params.height_cm !== undefined) parts.push(`${Number(params.height_cm)} cm above the field`);
  if (params.duration_s !== undefined) parts.push(`${Number(params.duration_s)} s`);
  if (estimate?.motion_upper_s !== undefined) parts.push(`motion at most ${Number(estimate.motion_upper_s).toFixed(1)} s`);
  return parts.join(', ');
}

export function emailText(p: Json, ourDeliverSec: number, link: string, statusUrl: string): string {
  const scope = JSON.parse(p.scope);
  const lines = [
    'A buyer proposes terms below ours for this order. Nothing is paid or run unless you accept.',
    '',
    `Order:          ${orderSummary(scope, p.estimate ? JSON.parse(p.estimate) : undefined)}`,
    `Order SHA-256:  ${p.order_sha256}`,
    `List price:     ${tokens(p.list_price)} (${p.list_price} base units)`,
    `Proposed price: ${tokens(p.offer_price)} (${p.offer_price} base units)`,
    `Deliver within: ${duration(Number(p.deliver_within_sec))} (ours: ${duration(ourDeliverSec)})`,
    '',
    `Accept or refuse (one use, until ${new Date(Number(p.expires_ms)).toISOString()}):`,
    link,
    '',
    `Or on the lab PC: roaas ops accept ${p.id} (or refuse ${p.id}).`,
    '',
    'If you accept, the buyer asks for the quote again and gets an offer at the proposed price; after funding, the',
    'run is approved as the lab PC\'s mode says (ENABLE at the arm, the link in the funded email, or the signed policy).',
    `The buyer follows the proposal at ${statusUrl}`,
  ];
  return lines.join('\n');
}

const esc = (s: unknown) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** The page behind the email's link. GET only shows it: mail scanners open links, so deciding takes a POST. */
export function page(title: string, body: string, status = 200, refreshSec?: number): Response {
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">${refreshSec ? `<meta http-equiv="refresh" content="${Number(refreshSec)}">` : ''}<title>${esc(title)}</title><style>
:root{color-scheme:light dark;--bg:#fff;--fg:#1c1c1c;--muted:#666;--line:#ddd;--ok:#1d6b3a;--no:#9b2c2c}
@media (prefers-color-scheme:dark){:root{--bg:#161616;--fg:#eee;--muted:#aaa;--line:#333;--ok:#3fa565;--no:#d06060}}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{max-width:34rem;margin:0 auto;padding:2rem 1rem}h1{font-size:1.3rem}dl{display:grid;grid-template-columns:auto 1fr;gap:.3rem 1rem}
dt{color:var(--muted)}dd{margin:0;word-break:break-all}form{display:flex;gap:1rem;margin-top:1.5rem;flex-wrap:wrap}
button{font:inherit;padding:.6rem 1.4rem;border-radius:.4rem;border:0;color:#fff;cursor:pointer}
.ok{background:var(--ok)}.no{background:var(--no)}p.note{color:var(--muted);font-size:.9rem}
</style></head><body><main><h1>${esc(title)}</h1>${body}</main></body></html>`;
  return new Response(html, { status, headers: {
    'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store', 'referrer-policy': 'no-referrer',
    'x-robots-tag': 'noindex', 'x-frame-options': 'DENY',
    'content-security-policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'" } });
}

export function decisionPage(p: Json, ourDeliverSec: number): Response {
  const scope = JSON.parse(p.scope);
  return page('Price proposal', `<dl>
<dt>Order</dt><dd>${esc(orderSummary(scope, p.estimate ? JSON.parse(p.estimate) : undefined))}</dd>
<dt>Order SHA-256</dt><dd>${esc(p.order_sha256)}</dd>
<dt>List price</dt><dd>${esc(tokens(p.list_price))}</dd>
<dt>Proposed price</dt><dd><strong>${esc(tokens(p.offer_price))}</strong></dd>
<dt>Deliver within</dt><dd>${esc(duration(Number(p.deliver_within_sec)))} (ours: ${esc(duration(ourDeliverSec))})</dd>
<dt>Decide before</dt><dd>${esc(new Date(Number(p.expires_ms)).toISOString())}</dd></dl>
<form method="post"><button class="ok" name="decision" value="accept">Accept</button>
<button class="no" name="decision" value="refuse">Refuse</button></form>
<p class="note">Accepting moves nothing and charges nothing: the buyer then asks again, gets an offer at this price, and funds it. The run is still approved as the lab PC's mode says: ENABLE at the arm, the link in the funded email, or the signed policy.</p>`);
}
