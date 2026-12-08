// A buyer that goes through Crow's request inbox (ADR-0057), as Crow's buyer does with our seller Worker (D33). Used by
// scripts/staging_e2e.py on Sepolia (D34), and by hand. It uses Crow's own buyer code from CROW_REPO: it reads our
// card, seals a crow-proposal to the card's intake key, signs the Request with a throwaway key that is NOT the buyer
// (the offer must go to the proposal's buyer, never to `from`), posts it to every operator, waits for the offer to its
// buyer, checks it (seller = the card's seller, price = the proposed one), funds it and follows the deal to its end.
//
// It also reports whether the offer's nonce is the request ID. Crow's convention (ADR-0057) asks for it, and Crow's
// procurement runner (tools/procure, T-649) adopts only such an offer; an offer made through the seller adapter's
// POST /quote has a fresh nonce. This buyer finds the offer by its buyer address, so it goes on either way.
//
//   CROW_REPO=<crow> HOLDBACK_OPERATORS=<op1,op2> node scripts/crow_inbox_buyer.mts <card URL> <key store dir>
//       <scope JSON file> <proposed price, base units> <most you pay, base units> [<seconds to wait for the offer>]
//       [<options JSON>]
// The card may be a URL or a file. A card without `intake.address` gets the request at its `seller` address, as Crow's
// runner does; a card whose offer IDs do not name the task gets `dobot_cr3a.<task>`. The buyer's keys are made in the
// key store (testnet only) and funded from the operators' faucet. DELIVERY_TIMEOUT_S (default 2700) bounds the wait
// for the delivery once funded: a real run waits for the operator at the arm.
// Logs JSON lines on stderr, and the result as one JSON line on stdout. Exit 0 when the deal ends Released at the
// proposed price; 4 when no offer came in time; 5 when the offer is not the one asked for; 1 for another outcome.
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const CROW = process.env.CROW_REPO ?? '';
const OPS = (process.env.HOLDBACK_OPERATORS ?? '').split(',').map((s) => s.trim().replace(/\/+$/, '')).filter(Boolean);
const [cardUrl, store, scopeFile, proposed, budget, waitArg, optionsArg] = process.argv.slice(2);
if (!CROW || !OPS.length || !cardUrl || !store || !scopeFile || !proposed || !budget) {
  console.error('usage: CROW_REPO=.. HOLDBACK_OPERATORS=.. node crow_inbox_buyer.mts <card URL> <store> <scope file> <price> <budget> [wait s]');
  process.exit(2);
}
const crowImport = (rel: string) => import(pathToFileURL(join(CROW, rel)).href);
const core = await crowImport('packages/core/dist/index.js');
const sealing = await crowImport('packages/core/dist/crypto/index.js');
const accounts = await crowImport('packages/core/node_modules/viem/_esm/accounts/index.js');
const B = await crowImport('examples/buyer-signer.ts');
const say = (x: unknown) => console.error(JSON.stringify(x));
const getJson = async (url: string) => {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} answered ${r.status}`);
  return r.json();
};

const card = existsSync(cardUrl) ? JSON.parse(readFileSync(cardUrl, 'utf8')) : await getJson(cardUrl);
const to = String(card?.intake?.address ?? card?.seller ?? '').toLowerCase();   // as Crow's runner: intake.address, else seller
if (card?.type !== 'crow-agent' || !card.seller || !card.intake?.encryptionPublicKey) {
  throw new Error(`not a crow-agent card with an intake: ${JSON.stringify(card).slice(0, 300)}`);
}
const scope = JSON.parse(readFileSync(scopeFile, 'utf8'));
// The card's offer for this task (staging lists one per task), else its only offer (production lists `dobot_cr3a`).
const offers: { id: string }[] = card.offers ?? [];
const offer = offers.find((o) => o.id.endsWith(`.${scope.task}`)) ?? (offers.length === 1 ? offers[0] : { id: `dobot_cr3a.${scope.task}` });
mkdirSync(store, { recursive: true });
const signer = await B.makeKeys(store, { seller: card.seller, operators: OPS });
say({ card: cardUrl, seller: card.seller, requestsTo: to, offer: offer.id, buyer: signer.address });

// The proposal, shaped as Crow's procurement runner writes one (tools/procure/vault-offer.ts, proposalOf).
const disc = await getJson(`${OPS[0]}/.well-known/holdback.json`);
const domain = core.holdbackDomain(disc.domain.chainId, disc.domain.verifyingContract);
const token = String(disc.token.id);
const proposal = {
  type: 'crow-proposal', offer: offer.id, buyer: signer.address, buyerEncryptionPublicKey: signer.encryptionPublicKey,
  want: 'one recorded run of this order on the arm', budget: { token, amount: budget, covers: 'total' },
  terms: { price: { token, amount: proposed }, template: 'checks-only', disclosure: 'public' }, scope,
  ...(optionsArg ? { options: JSON.parse(optionsArg) } : {}),
};
say({ proposal: { offer: proposal.offer, price: proposal.terms.price, options: (proposal as { options?: unknown }).options ?? null } });
const sealed = await sealing.sealProposal(new TextEncoder().encode(JSON.stringify(proposal)), card.intake.encryptionPublicKey);
const askerKey = accounts.generatePrivateKey();
const asker = accounts.privateKeyToAccount(askerKey).address.toLowerCase();
const nonce = `0x${Buffer.from(globalThis.crypto.getRandomValues(new Uint8Array(32))).toString('hex')}`;
const expiresAt = new Date((Math.floor(Date.now() / 1000) + 2 * 3600) * 1000).toISOString().replace('.000Z', 'Z');
const unsigned = { type: 'Request', from: asker, to, sealed, nonce, expiresAt };
const request = { ...unsigned, signature: await core.signMessage(askerKey, domain, unsigned) };
const requestId = String(core.requestId(domain, request)).toLowerCase();
for (const op of OPS) {
  const r = await fetch(`${op}/v1/requests`, { method: 'POST', headers: { 'content-type': 'application/json', 'idempotency-key': requestId }, body: JSON.stringify(request) });
  const body = await r.json().catch(() => ({}));
  if (r.status !== 200 || String(body.id).toLowerCase() !== requestId) throw new Error(`${op} did not take the request: ${r.status} ${JSON.stringify(body).slice(0, 300)}`);
  say({ posted: op, requestId, from: asker, proposed });
}

const waitMs = Number(waitArg ?? 600) * 1000;
const t0 = Date.now();
let cid: string | undefined;
while (!cid && Date.now() - t0 < waitMs) {
  const page = await getJson(`${OPS[0]}/v1/commitments?party=${signer.address}&role=buyer`).catch(() => null);
  cid = page?.items?.[0]?.commitmentId;
  if (!cid) await new Promise((r) => setTimeout(r, 2000));
}
if (!cid) {
  say({ error: `no offer to ${signer.address} within ${waitMs / 1000} s` });
  console.log(JSON.stringify({ requestId, buyer: signer.address, offered: false }));
  process.exit(4);
}
const served = await getJson(`${OPS[0]}/v1/commitments/${cid}/terms`);
const terms = served.terms ?? served;
const nonceIsRequestId = String(terms.nonce).toLowerCase() === requestId;
say({ offerFound: cid, afterSec: Math.round((Date.now() - t0) / 1000), nonce: terms.nonce, nonceIsRequestId });

const shown = await signer.readOffer(cid, {});
say({ offer: { seller: shown.seller, price: shown.price, fees: shown.fees?.total, deliverBy: shown.deadlines?.deliverBy } });
const refuse = (why: string) => {
  say({ error: why });
  console.log(JSON.stringify({ commitmentId: cid, requestId, buyer: signer.address, refused: why }));
  process.exit(5);
};
if (String(shown.seller).toLowerCase() !== String(card.seller).toLowerCase()) refuse(`the offer is from ${shown.seller}, not the card's seller ${card.seller}`);
if (shown.price.amount !== proposed || String(shown.price.token).toLowerCase() !== token.toLowerCase()) refuse(`the offer's price ${JSON.stringify(shown.price)} is not the proposed ${proposed} ${token}`);
if (BigInt(shown.fees.total.amount) > BigInt(budget)) refuse(`the offer costs ${shown.fees.total.amount} in all, over the budget ${budget}`);
await signer.checkOffer(cid, shown);
await signer.testFunds(shown.fees.total.amount);
const paid = await signer.agreeAndFund(cid);
say({ funded: cid, paid: paid.total });
const done = await signer.openDelivery(cid, { onReport: say, timeoutMs: Number(process.env.DELIVERY_TIMEOUT_S || 2700) * 1000 });
console.log(JSON.stringify({ commitmentId: cid, requestId, nonce: terms.nonce, nonceIsRequestId, buyer: signer.address,
  seller: shown.seller, price: shown.price, outcome: done.outcome, deliveryBytes: done.work?.length ?? null }));
process.exit(done.outcome === 'Released' ? 0 : 1);
